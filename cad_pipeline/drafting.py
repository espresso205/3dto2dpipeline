"""Validated single-solid STEP to editable third-angle projections in model mm."""
import math
import re

from simplecadapi._cpp._native import _occt as occ

from case_tools.compare_step import describe, read_step
from case_tools.model import indexed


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


def generate(source, folder, sha, repair=0, part_name=None, revision=None):
    try:
        scale = length_scale(source)
        shape = read_step(source)
        facts = describe(shape, "source")
    except ValueError as error:
        raise RejectedModel(str(error)) from error
    normalized = folder/"normalized.step"
    exporter = occ.STEPControl_Writer()
    if (exporter.Transfer(shape, occ.STEPControl_AsIs) != occ.IFSelect_RetDone or
            exporter.Write(str(normalized)) != occ.IFSelect_RetDone):
        raise RejectedModel("Failed to write normalized STEP")
    reread = describe(read_step(normalized), "normalized")
    if (reread["solids"] != facts["solids"] or length_scale(normalized) != 1 or
            max(abs(x-y) for x,y in zip(facts["bounds_mm"], reread["bounds_mm"])) > .0001 or
            not math.isclose(facts["volume_mm3"], reread["volume_mm3"], rel_tol=1e-7, abs_tol=1e-6)):
        raise RejectedModel("Normalized STEP round-trip changed the units, bounds, solid count or volume")
    from .storage import digest
    facts.update(source_sha256=sha, source_mm_per_unit=scale, output_unit="mm",
                 normalized=dict(sha256=digest(normalized),bounds_mm=reread["bounds_mm"],
                    volume_mm3=reread["volume_mm3"],source_mm_to_normalized_mm=[
                        [1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]))
    if revision:
        facts["drawing_revision"] = revision
    facts["part_name"] = part_name or source.stem
    from .benchmark_drawing import build
    return build(source, folder, shape, facts, repair)
