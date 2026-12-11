"""Validated single-solid STEP to editable third-angle projections in model mm."""
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import ezdxf
from simplecadapi._cpp._native import _occt as occ
from simplecadapi.dxf_engine import ViewDecl
from simplecadapi.dxf_engine.render import _draw_view_edges
from simplecadapi.dxf_engine.views import build_view, centre_marks, cylinders

from case_tools import draw
from case_tools.compare_step import describe, read_step
from case_tools.model import SOURCE_SHA256, indexed
from .storage import atomic_json
from .features import feature_schedule


class RejectedModel(ValueError):
    """Source is outside the supported single closed solid / explicit unit scope."""


def length_scale(source):
    """Resolve the LENGTH_UNIT of each 3D representation context to mm.

    Other declarations may be conversion factors or unused units. OCCT performs
    the geometry conversion on transfer; applying this factor again would be wrong.
    """
    data = re.sub(rb"/\*.*?\*/", b"", source.read_bytes(), flags=re.S).upper()
    units, contexts = {}, []
    for statement in data.split(b";"):
        if b"UNIT" not in statement:
            continue
        if re.search(rb"GEOMETRIC_REPRESENTATION_CONTEXT\s*\(\s*3\s*\)", statement):
            refs = re.search(rb"GLOBAL_UNIT_ASSIGNED_CONTEXT\s*\(\s*\(([^)]*)\)", statement)
            if not refs:
                raise RejectedModel("3D representation context has no assigned units")
            contexts.append(re.findall(rb"#\d+", refs[1]))
        match = re.match(rb"\s*(#\d+)\s*=(.*)", statement, re.S)
        if match:
            units[match[1]] = match[2]

    def factor(ref, seen):
        entry = units.get(ref, b"")
        if ref in seen:
            raise RejectedModel("Cyclic STEP unit definition")
        si = re.search(rb"SI_UNIT\s*\(\s*(\$|\.[A-Z]+\.)\s*,\s*\.METRE\.\s*\)", entry)
        if si:
            return {b"$": 1000., b".MILLI.": 1., b".CENTI.": 10., b".DECI.": 100.,
                    b".MICRO.": .001, b".NANO.": 1e-6, b".KILO.": 1e6}.get(si[1])
        conv = re.search(rb"CONVERSION_BASED_UNIT\s*\(\s*'[^']*'\s*,\s*(#\d+)", entry)
        if conv:
            measure = units.get(conv[1], b"")
            value = re.search(rb"(?:LENGTH_MEASURE|LENGTH_MEASURE_WITH_UNIT)\s*\(\s*([+.\dEe-]+)\s*\)?\s*,\s*(#\d+)", measure)
            if value:
                base = factor(value[2], seen | {ref})
                if base is not None:
                    return float(value[1]) * base
        return None

    scales = []
    for refs in contexts:
        lengths = [r for r in refs if re.search(rb"\bLENGTH_UNIT\s*\(", units.get(r, b""))]
        scale = factor(lengths[0], set()) if len(lengths) == 1 else None
        if scale is None or not math.isfinite(scale) or scale <= 0:
            raise RejectedModel("Unknown or ambiguous STEP length unit")
        scales.append(scale)
    if not scales or not all(math.isclose(s, scales[0]) for s in scales):
        raise RejectedModel("Missing or mixed STEP length units")
    return scales[0]


# normal points toward observer; horizontal direction fixes the view handedness
VIEWS = (
    ("Front  /  X-Z", (0, -1, 0), (1, 0, 0), (82, 65)),
    ("Right  /  Y-Z", (1, 0, 0), (0, 1, 0), (217, 65)),
    ("Top  /  X-Y", (0, 0, 1), (1, 0, 0), (82, 149)),
    ("Isometric", (1, -1, 1), (1, 1, 0), (217, 149)),
)


def paper_scale(views):
    needed = max(max((x1-x0)/98, (y1-y0)/55) for x0, y0, x1, y1 in (v["lbox"] for v in views))
    power = 10 ** math.floor(math.log10(needed))
    return next(m * power for m in (1, 2, 2.5, 4, 5, 10) if m * power >= needed)


def bore_walls(shape, bounds):
    """Full cylindrical inner walls with two circular ends and a principal axis."""
    walls = []
    for face_id, face in enumerate(indexed(shape, occ.TopAbs_FACE), 1):
        surface = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(face))
        if (surface.GetType() != occ.GeomAbs_Cylinder or face.Orientation() != occ.TopAbs_REVERSED
                or not math.isclose(surface.LastUParameter()-surface.FirstUParameter(), math.tau, abs_tol=1e-6)):
            continue
        cyl = surface.Cylinder()
        direction = cyl.Axis().Direction().Coord()
        axis = max(range(3), key=lambda i: abs(direction[i]))
        if abs(direction[axis]) < 1-1e-10:
            continue
        ends = []
        for edge in indexed(face, occ.TopAbs_EDGE):
            curve = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(edge))
            if curve.GetType() == occ.GeomAbs_Circle and math.isclose(
                    curve.LastParameter()-curve.FirstParameter(), math.tau, abs_tol=1e-6):
                ends.append(curve.Circle().Location().Coord()[axis] - bounds[axis])
        if len(ends) == 2 and len(indexed(face, occ.TopAbs_WIRE)) == 1:
            center = cyl.Location().Coord()
            axes = [i for i in range(3) if i != axis]
            walls.append(dict(face=face_id, axis="XYZ"[axis], diameter_mm=2*cyl.Radius(),
                              center_uv_mm=[center[i]-bounds[i] for i in axes],
                              axial_interval_mm=sorted(ends)))
    return sorted(walls, key=lambda w: (w["axis"], w["center_uv_mm"], w["diameter_mm"]))


def bore_table(m, x, scale, walls):
    def text(u, v, value, height=3.0):
        draw.label(m, ((x+u)*scale, v*scale), value, height*scale)

    text(16, 173, "Coordinates are measured from the minimum X, Y and Z of the part.")
    text(16, 164, "U / V axes:  X bore = Y / Z,   Y bore = X / Z,   Z bore = X / Y.")
    text(16, 155, "Start and end locate the straight cylindrical wall along its axis.")
    columns = (16, 48, 78, 117, 155, 198, 242)
    for u, name in zip(columns, ("Face", "Axis", "U (mm)", "V (mm)", "Dia (mm)", "Start (mm)", "End (mm)")):
        text(u, 139, name)
    for i, wall in enumerate(walls):
        y = 129-8*i
        numbers = (*wall["center_uv_mm"], wall["diameter_mm"], *wall["axial_interval_mm"])
        values = [f"F{wall['face']}", wall["axis"], *(f"{v:.3f}".rstrip("0").rstrip(".") for v in numbers)]
        for u, value in zip(columns, values):
            text(u, y, value)
        draw.line(m, ((x+15)*scale, (y-2)*scale), ((x+282)*scale, (y-2)*scale), "BORDER")


def orthographic(shape, facts, sha, folder):
    views = [build_view(ViewDecl(name, shape, n, xd)) for name, n, xd, _ in VIEWS]
    scale = paper_scale(views)  # model mm per paper mm; edges stay full size
    doc = draw.document("02")
    doc.layers.get("08_DASHED").dxf.linetype = "DASHED"
    doc.layers.get(draw.LIGHT).dxf.linetype = "CENTER"
    doc.layers.new("VIEWPORTS", dxfattribs={"plot": 0})
    doc.header["$LTSCALE"] = scale * .35
    style = doc.dimstyles.get(draw.STYLE)
    style.dxf.dimscale = scale
    style.dxf.dimdec = 3
    m = doc.modelspace()
    bounds = facts["bounds_mm"]
    walls = bore_walls(shape, bounds)
    features = feature_schedule(shape, bounds)
    bore_pages = (len(walls)+11)//12
    pages = 1 + bore_pages + (len(features)+11)//12

    def pt(x, y):
        return x * scale, y * scale

    def caption(x, y, text, height=2.8):
        draw.label(m, pt(x, y), text, height * scale)

    ratio = f"1:{scale:g}" if scale >= 1 else f"{1/scale:g}:1"
    windows = []
    doc.layouts.rename("Layout1", "A4-01")
    for page in range(pages):
        x = 310*page
        m.add_lwpolyline([pt(x+10, 10), pt(x+287, 10), pt(x+287, 200), pt(x+10, 200)],
                         close=True, dxfattribs={"layer": "BORDER"})
        for y in (22, 185):
            draw.line(m, pt(x+10, y), pt(x+287, y), "BORDER")
        caption(x+15, 190, "Orthographic drawing" if page == 0 else
                "Cylindrical bore measurements" if page <= bore_pages else "Feature coordinates", 4.5)
        caption(x+15, 14, f"Third angle     /     mm     /     {ratio}     /     A4")
        caption(x+198, 14, f"For review     /     Sheet {page+1} of {pages}")
        if 0 < page <= bore_pages:
            bore_table(m, x, scale, walls[(page-1)*12:page*12])
        if page > bore_pages:
            start = 12*(page-bore_pages-1)
            for i, note in enumerate(("Origin: minimum X, Y, Z. All dimensions in mm.",
                    "Transverse axes U,V: X -> Y,Z; Y -> X,Z; Z -> X,Y.",
                    "Plane: axial station. Cylinder: U, V, diameter, start, end.",
                    "Slot: U1, V1, U2, V2 (end centres), width, axial start, end.")):
                caption(x+16, 174-i*8, note)
            for i, row in enumerate(features[start:start+12]):
                y = 134-i*8
                caption(x+16, y, row["kind"]+"   "+row["axis"])
                numbers = "    ".join(f"{n:.3f}".rstrip("0").rstrip(".") or "0" for n in row["values"])
                entity = draw.label(m, pt(x+90, y), numbers, 2.8*scale)
                row.update(handle=entity.dxf.handle, page=page+1, text=numbers)
        name = f"A4-{page+1:02}"
        layout = doc.layouts.new(name) if page else doc.layouts.get(name)
        layout.page_setup(size=(297, 210), units="mm", scale=(1, 1), name="A4")
        viewport = layout.add_viewport(center=(148.5, 105), size=(296, 209),
                                       view_center_point=pt(x+148.5, 105), view_height=209*scale,
                                       dxfattribs={"layer": "VIEWPORTS"})
        viewport.dxf.flags |= 16384
        windows.append((*pt(x, 0), *pt(x+297, 210)))
    cyls = cylinders(shape)
    w, d, h = (bounds[i+3] - bounds[i] for i in range(3))
    dimensions, plans = [], []

    def dimension(p, q, base, angle, expected):
        dim = m.add_linear_dim(base=base, p1=p, p2=q, angle=angle, dimstyle=draw.STYLE,
                               dxfattribs={"layer": draw.DIM})
        dim.render()
        dimensions.append((dim.dimension.dxf.handle, expected))

    for i, ((name, normal, right, center), view) in enumerate(zip(VIEWS, views)):
        x0, y0, x1, y1 = view["lbox"]
        cx, cy = pt(*center)
        # Align all principal views to the same XYZ envelope, even on curved parts.
        if i < 3:
            ax, ay = ((0, 2), (1, 2), (0, 1))[i]
            x0, x1, y0, y1 = bounds[ax], bounds[ax+3], bounds[ay], bounds[ay+3]
        ox, oy = cx-(x0+x1)/2, cy-(y0+y1)/2
        view.update(ox=ox, oy=oy)
        if i == 3:
            view["edges"] = [edge for edge in view["edges"] if edge[2]]
        if not any(edge[2] for edge in view["edges"]):
            raise ValueError(f"No visible projected geometry for {name}")
        _draw_view_edges(m, SimpleNamespace(s=1), view)
        if i < 3:
            for a, b in centre_marks(cyls, view["frame"], 1.5 * scale):
                draw.line(m, draw.add(a, (ox, oy)), draw.add(b, (ox, oy)), draw.LIGHT)
        caption(center[0]-49, center[1]+29, name, 3.0)
        left, low, right_x, high = ox+x0, oy+y0, ox+x1, oy+y1
        if i < 2:
            dimension((left, low), (right_x, low), (cx, low-6*scale), 0, (w, d)[i])
        if i == 0:
            dimension((left, low), (left, high), (left-7*scale, cy), 90, h)
        plans.append(dict(name=name, normal=normal, right=right, offset_mm=[ox, oy],
                          visible_edges=sum(e[2] for e in view["edges"])))

    doc.set_modelspace_vport(height=215*scale, center=pt(148.5, 105))
    doc.layouts.set_active_layout("A4-01")
    doc.header["$TILEMODE"] = 0
    dxf = folder / "drawing.dxf"
    doc.saveas(dxf)
    saved = ezdxf.readfile(dxf)
    if saved.audit().has_errors:
        raise ValueError("Saved DXF failed audit")
    for handle, expected in dimensions:
        if not math.isclose(saved.entitydb[handle].get_measurement(), expected, abs_tol=1e-5):
            raise ValueError(f"DXF dimension {handle} differs from STEP envelope")
    draw.render(dxf, folder, "03", sheet_windows=windows)
    return dict(template="third-angle-a4", views=plans, paper_scale=ratio, review="needs_feature_review",
                dimensions=[dict(handle=k, value_mm=v) for k, v in dimensions], bore_walls=walls,
                feature_schedule=features)


def generate(source, folder, sha):
    try:
        scale = length_scale(source)
        shape = read_step(source)
        facts = describe(shape, "source")
        if facts["solids"] != 1:
            raise RejectedModel(f"Expected one solid, found {facts['solids']}")
    except ValueError as error:
        raise RejectedModel(str(error)) from error
    normalized = folder/"normalized.step"
    exporter = occ.STEPControl_Writer()
    if (exporter.Transfer(shape, occ.STEPControl_AsIs) != occ.IFSelect_RetDone or
            exporter.Write(str(normalized)) != occ.IFSelect_RetDone):
        raise RejectedModel("Failed to write normalized STEP")
    reread = describe(read_step(normalized), "normalized")
    if (reread["solids"] != 1 or length_scale(normalized) != 1 or
            max(abs(x-y) for x,y in zip(facts["bounds_mm"], reread["bounds_mm"])) > .0001 or
            not math.isclose(facts["volume_mm3"], reread["volume_mm3"], rel_tol=1e-7, abs_tol=1e-6)):
        raise RejectedModel("Normalized STEP round-trip changed the units, bounds, solid count or volume")
    from .storage import digest
    facts.update(source_sha256=sha, source_mm_per_unit=scale, output_unit="mm",
                 normalized=dict(sha256=digest(normalized),bounds_mm=reread["bounds_mm"],
                    volume_mm3=reread["volume_mm3"],source_mm_to_normalized_mm=[
                        [1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]))
    if sha == SOURCE_SHA256:
        # Run the actual geometry-bound recipe, including its saved-layout check.
        with TemporaryDirectory(dir=folder) as tmp:
            stage = Path(tmp)
            draw.write_artifacts(source, stage, "03")
            for path in (stage/"public/Q01").iterdir():
                if path.suffix in {".dxf", ".png"}:
                    path.rename(folder / path.name)
            for name in ("drawing.pdf", "format-review.json", "dimension-map.json"):
                (stage/"evidence"/name).rename(folder/name)
        plan = dict(template="nema17-r03", review="layout_verified")
    else:
        plan = orthographic(shape, facts, sha, folder)
    atomic_json(folder/"model.json", facts | plan)
    return plan["template"], plan["review"]
