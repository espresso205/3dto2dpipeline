"""Measure the closed meridian of a fully rotational solid and dimension its axial section."""

import math
import re
from collections import defaultdict

import numpy as np
from simplecadapi._cpp._native import _occt as occ
from case_tools.model import indexed
from .sheets import Drawing, FRAMES, fit, n, projection


TOL = 0.0005
DECIMALS = 7


def step_spline_id(source, surface):
    """Identify the original STEP geometry by its complete, unwrapped control net."""
    from .drafting import length_scale

    spline = surface.BSpline().Copy()
    spline.Segment(surface.FirstUParameter(), surface.LastUParameter(),
                   surface.FirstVParameter(), surface.LastVParameter())
    poles = np.array([[spline.Pole(u+1, v+1).Coord() for v in range(spline.NbVPoles())]
                      for u in range(spline.NbUPoles())])
    data = re.sub(rb"/\*.*?\*/", b"", source.read_bytes(), flags=re.S).upper()
    records = re.finditer(rb"#(\d+)\s*=\s*([^;]*);", data)
    points, candidates = {}, []
    for record in records:
        number, entry = int(record[1]), record[2]
        if entry.startswith(b"CARTESIAN_POINT"):
            coord = re.search(rb",\s*\(([^()]*)\)\s*\)", entry)
            if coord:
                points[number] = np.fromstring(coord[1].decode("ascii"), sep=",")
        elif b"B_SPLINE_SURFACE(" in entry:
            net = re.search(rb"B_SPLINE_SURFACE\(\s*(\d+)\s*,\s*(\d+)\s*,\s*\(\s*"
                            rb"((?:\(\s*#\d+(?:\s*,\s*#\d+)*\s*\)\s*,?\s*)+)\)", entry)
            if net and (int(net[1]), int(net[2])) == (spline.UDegree(), spline.VDegree()):
                candidates.append((number, [[int(v) for v in re.findall(rb"#(\d+)", row)]
                                            for row in re.findall(rb"\(([^()]*)\)", net[3])]))
    scale = length_scale(source)
    matches = []
    for number, rows in candidates:
        if len(rows) != len(poles) or any(len(row) != poles.shape[1] for row in rows):
            continue
        if all(key in points and len(points[key]) == 3 and
               np.allclose(scale*points[key], pole, atol=5e-8, rtol=0)
               for keys, strip in zip(rows, poles) for key, pole in zip(keys, strip)):
            matches.append(number)
    return matches[0] if len(matches) == 1 else None


def spline_arc_bound(surface, axis, center, start, circle, radius):
    """Bound the meridian distance over the entire trimmed rational Bézier patch.

    The implicit torus polynomial factors into the meridian circle and the
    circle about the reflected radial centre. Bernstein coefficients bound
    the first factor on the full parameter rectangle, including its boundary.
    """
    from scipy.signal import convolve2d

    spline = surface.BSpline().Copy()
    spline.Segment(surface.FirstUParameter(), surface.LastUParameter(),
                   surface.FirstVParameter(), surface.LastVParameter())
    if spline.NbUKnots() != 2 or spline.NbVKnots() != 2 or circle[1] <= radius:
        return math.inf

    def binomials(shape):
        return np.outer(*[[math.comb(k-1, i) for i in range(k)] for k in shape])

    def product(a, b):
        # Multiplication in tensor-product Bernstein form.
        conv = convolve2d(a*binomials(a.shape), b*binomials(b.shape))
        return conv/binomials(conv.shape)

    poles = np.array([[spline.Pole(i+1, j+1).Coord() for j in range(spline.NbVPoles())]
                      for i in range(spline.NbUPoles())], dtype=np.longdouble)
    weights = np.array([[spline.Weight(i+1, j+1) for j in range(spline.NbVPoles())]
                        for i in range(spline.NbUPoles())], dtype=np.longdouble)
    if weights.min() <= 0:
        return math.inf
    transverse = [i for i in range(3) if i != axis]
    h = (poles[..., axis] - start - circle[0])*weights
    p, q = np.moveaxis((poles[..., transverse]-center)*weights[..., None], -1, 0)
    r2 = product(p, p) + product(q, q)
    w2 = product(weights, weights)
    k = product(h, h) + r2 + (circle[1]**2-radius**2)*w2
    term1, term2 = product(k, k), 4*circle[1]**2*product(r2, w2)
    net = term1-term2
    # Split the V spans at half-parameters. Convex hull bounds improve under
    # subdivision. No sample interpolation is involved.
    def halves(control):
        first, last = [], []
        while control.shape[1]:
            first.append(control[:, 0])
            last.append(control[:, -1])
            control = (control[:, :-1]+control[:, 1:])/2
        return np.stack(first, axis=1), np.stack(last[::-1], axis=1)

    divisor = weights.min()**4 * (circle[1]**2-radius**2) * radius
    rounding = (abs(term1).max()+abs(term2).max())*1e-12
    patches = [net]
    for depth in range(6):
        bound = (max(abs(patch).max() for patch in patches)+rounding)/divisor
        if bound <= TOL or depth == 5:
            return float(bound)
        patches = [half for patch in patches for half in halves(patch)]


def meridian(face, surface, axis, center, start):
    """Return one oriented boundary segment, only if the entire face is a full turn."""
    others = [i for i in range(3) if i != axis]

    def axial_radius(xyz):
        xyz = np.asarray(xyz)
        return np.stack((xyz[..., axis] - start, np.linalg.norm(xyz[..., others] - center, axis=-1)), axis=-1)

    edges = [occ.TopoDS.Edge_s(e) for e in indexed(face, occ.TopAbs_EDGE)]
    seams = [e for e in edges if occ.BRep_Tool.IsClosed_s(e, face)]
    rings = [e for e in edges if not occ.BRep_Tool.IsClosed_s(e, face)]
    if len(rings) != 2 or len(seams) > 1:
        return
    ends = []
    for edge in rings:
        curve = occ.BRepAdaptor_Curve(edge)
        points = np.array([curve.Value(float(t)).Coord() for t in np.linspace(curve.FirstParameter(), curve.LastParameter(), 97)])
        axial = axial_radius(points)
        angles = np.unwrap(np.arctan2(points[:, others[1]] - center[1], points[:, others[0]] - center[0]))
        if np.max(np.ptp(axial, axis=0)) > TOL or abs(abs(angles[-1] - angles[0]) - math.tau) > 1e-5:
            return
        ends.append(axial[0])
    kind = surface.GetType()
    if kind in (occ.GeomAbs_Cylinder, occ.GeomAbs_Plane):
        obj = surface.Cylinder() if kind == occ.GeomAbs_Cylinder else surface.Plane()
        if abs(obj.Axis().Direction().Coord()[axis]) < 1 - 1e-9:
            return
        return dict(points=ends, curve=[])
    if (kind not in (occ.GeomAbs_Torus, occ.GeomAbs_SurfaceOfRevolution, occ.GeomAbs_BSplineSurface)
            or len(seams) != 1):
        return
    curve = occ.BRepAdaptor_Curve(seams[0])
    profile = axial_radius([curve.Value(float(t)).Coord()
                            for t in np.linspace(curve.FirstParameter(), curve.LastParameter(), 65)])
    relative = profile - profile[0]
    offset, _, rank, _ = np.linalg.lstsq(2 * relative, (relative ** 2).sum(axis=1), rcond=None)
    if rank != 2:
        return
    # Verify exactly the centre and radius that can be recovered from paper.
    origin = np.round(profile[0] + offset, DECIMALS)
    radius = round(float(np.linalg.norm(offset)), DECIMALS)
    profile_error = float(np.max(np.abs(np.linalg.norm(profile-origin, axis=1)-radius)))
    # Validate the complete surface of revolution, including nominally circular STEP splines.
    us = np.linspace(surface.FirstUParameter(), surface.LastUParameter(), 65)
    vs = np.linspace(surface.FirstVParameter(), surface.LastVParameter(), 77)
    grid = axial_radius([[surface.Value(float(u), float(v)).Coord() for v in vs] for u in us])
    surface_error = float(np.max(np.abs(np.linalg.norm(grid - origin, axis=2)-radius)))
    error = max(profile_error, surface_error)
    if kind == occ.GeomAbs_BSplineSurface:
        error = max(error, spline_arc_bound(surface, axis, center, start, origin, radius))
    # Finite trimmed ends are printed at the same precision on both adjacent rows.
    error += max(float(np.linalg.norm(point-np.round(point, DECIMALS))) for point in ends)
    if error > TOL:
        return
    # Centre, endpoints and the minor arc uniquely determine this segment.
    angles = np.unwrap(np.arctan2(profile[:, 1] - origin[1], profile[:, 0] - origin[0]))
    if abs(angles[-1] - angles[0]) >= math.pi - 1e-6:
        return
    return dict(points=ends, curve=[*origin, error, radius],
                spline_degrees=([surface.UDegree(), surface.VDegree()]
                                if kind == occ.GeomAbs_BSplineSurface else []))


def measure(shape, facts, source=None):
    faces = [occ.TopoDS.Face_s(f) for f in indexed(shape, occ.TopAbs_FACE)]
    surfaces = [occ.BRepAdaptor_Surface(f) for f in faces]
    if not any(s.GetType() == occ.GeomAbs_Torus for s in surfaces):
        return
    cylinder = next((s.Cylinder() for s in surfaces if s.GetType() == occ.GeomAbs_Cylinder), None)
    if not cylinder:
        return
    direction = cylinder.Axis().Direction().Coord()
    axis = int(np.argmax(np.abs(direction)))
    if abs(direction[axis]) < 1 - 1e-9:
        return
    origin = list(cylinder.Location().Coord())
    origin[axis] = facts["bounds_mm"][axis]
    others = [i for i in range(3) if i != axis]
    center = np.array(origin)[others]
    segments, vertices, adjacent = [], [], defaultdict(list)
    for index, (face, surface) in enumerate(zip(faces, surfaces), 1):
        segment = meridian(face, surface, axis, center, origin[axis])
        if segment is None:
            return
        ends = []
        for point in segment["points"]:
            key = next((i for i, v in enumerate(vertices) if np.linalg.norm(point - v) <= TOL), len(vertices))
            if key == len(vertices):
                vertices.append(point)
            adjacent[key].append(index - 1)
            ends.append(key)
        degrees = segment.get("spline_degrees", [])
        entity = step_spline_id(source, surface) if source is not None and degrees else None
        segments.append((ends, segment["curve"], degrees, entity))
    if not vertices or any(len(edges) != 2 for edges in adjacent.values()):
        return
    first = min(range(len(vertices)), key=lambda i: tuple(np.round(vertices[i], 4)))
    vertex, rows, used = first, [], set()
    while True:
        edge = next((i for i in adjacent[vertex] if i not in used), None)
        if edge is None:
            break
        ends, curve, degrees, entity = segments[edge]
        other = ends[1] if ends[0] == vertex else ends[0]
        rows.append(dict(face=edge + 1, start=vertices[vertex].tolist(), end=vertices[other].tolist(),
                         curve=curve, spline_degrees=degrees, source_entity=entity))
        used.add(edge)
        vertex = other
    if vertex == first and len(rows) == len(faces):
        return dict(axis=axis, origin=origin, rows=rows)


def arc_midpoint(row):
    center = np.array(row["curve"][:2])
    a, b = np.array(row["start"])-center, np.array(row["end"])-center
    direction = a/np.linalg.norm(a) + b/np.linalg.norm(b)
    return center + row["curve"][3]*direction/np.linalg.norm(direction)


def section_index(sheet, profile, rows, paper, axes, low, high):
    u, v = axes
    axis, origin = profile["axis"], profile["origin"]
    tips = []
    for row in rows:
        if not row["curve"]:
            continue
        s, r = arc_midpoint(row)
        uv = (origin[u]+s, origin[v]+r) if axis == u else (origin[u]+r, origin[v]+s)
        tips.append((paper(*uv), row))
    narrow = high[0]-low[0] < 10
    for i, (tip, row) in enumerate(sorted(tips, key=lambda pair: pair[0][1 if narrow else 0])):
        if narrow:
            x, y = high[0]+12, tip[1]+3
        else:
            x = 26+(i+.5)*68/len(tips)
            y = high[1]+8
        end = (x-1, y-0.6)
        line = sheet.line(tip, end)
        vec = np.asarray(tip)-end
        vec /= max(np.linalg.norm(vec), 1e-12)
        across = np.array([-vec[1], vec[0]])*.4
        back = np.array(tip)-1.7*vec
        arrow = sheet.m.add_solid([sheet.xy(tip), sheet.xy(back+across), sheet.xy(back-across)],
                                  dxfattribs={"layer": "DIMENSIONS"})
        label = f"F{row['face']}"
        sheet.record("剖面圆弧索引", [line, arrow, sheet.text(x, y, label, 2.55)], label,
                     faces=[row["face"]], points=[sheet.xy(tip), sheet.xy(end)], kind="meridian_index")


def ordinate(value):
    return f"{round(value, DECIMALS)+0.:.{DECIMALS}f}".rstrip("0").rstrip(".")


def document(shape, facts, number, folder, stem, profile):
    sheet = Drawing(number, "回转件轴向剖面", facts.get("part_name") or number, facts.get("drawing_revision", "01"))
    axis, origin = profile["axis"], profile["origin"]
    slot = "right" if axis == 1 else "front"
    u, v = FRAMES[slot][2]
    rows = profile["rows"]
    for first in range(0, len(rows), 17):
        sheet.sheet("轴向剖面与母线尺寸")
        cut = projection(shape, slot, origin)
        scale = fit(cut, 86, 99)
        paper = sheet.view(cut, slot, 61, 128, scale, (16, 188))
        sheet.views[-1]["section"] = origin
        bounds = facts["bounds_mm"]
        low, high = paper(bounds[u], bounds[v]), paper(bounds[u+3], bounds[v+3])
        if axis == u:
            sheet.line((low[0] - 3, paper(origin[u], origin[v])[1]), (high[0] + 3, paper(origin[u], origin[v])[1]))
        else:
            sheet.line((paper(origin[u], origin[v])[0], low[1] - 3), (paper(origin[u], origin[v])[0], high[1] + 3))
        sheet.text(16, 63, "过回转轴的全剖视图", 3)
        width, height = bounds[u+3] - bounds[u], bounds[v+3] - bounds[v]
        sheet.dim("轴向长度" if axis == u else "最大外径", low, (high[0], low[1]), (low[0], low[1]-6), 0, scale, width)
        sheet.dim("轴向长度" if axis == v else "最大外径", low, (low[0], high[1]), (low[0]-6, low[1]), 90, scale, height)
        section_index(sheet, profile, rows[first:first+17], paper, (u, v), low, high)
        sheet.text(16, 52, "轴向坐标 s 自最小 " + "XYZ"[axis] + " 端面起。")
        sheet.text(16, 45, "径向坐标 r 自回转轴起，单位 mm。")
        sheet.text(16, 38, "依表列顺序连接，再绕轴旋转一周。")
        sheet.text(16, 31, "各段由所列两端裁切，全周回转 360°。", 2.5)
        if any(row.get("spline_degrees") for row in rows):
            sheet.text(14, 23, "样条与圆弧的全域误差上界列于 e 栏。", 2.5)
            sheet.text(14, 17, "由源面有理 Bézier 系数包络核验。", 2.45)
        sheet.text(110, 190, "轴向截面母线　(s, r)", 3.4)
        columns = (110, 141, 181, 218, 248, 261)
        for x, title in zip(columns, ("源面", "起点", "终点", "圆心", "R", "e（mm）")):
            sheet.text(x, 181, title, 2.8)
        sheet.line((110, 177), (283, 177))
        for i, row in enumerate(rows[first:first+17]):
            y = 172 - 6.1 * i
            label = "母线圆弧" if row["curve"] else "母线直线"
            values = [*row["start"], *row["end"], *row["curve"]]
            kind = "样条弧" if row.get("spline_degrees") else label[2:]
            reference = f" #{row['source_entity']}" if row.get("source_entity") else ""
            labels = [f"F{row['face']} {kind}{reference}", ", ".join(ordinate(x) for x in row["start"]),
                      ", ".join(ordinate(x) for x in row["end"])]
            if row["curve"]:
                # Round upper bounds upwards. A nonzero residual may never be printed as zero.
                e = math.ceil(row["curve"][2]*1e6)/1e6
                labels.extend([", ".join(ordinate(x) for x in row["curve"][:2]),
                               ordinate(row["curve"][3]), f"≤{e:.6f}"])
            cells = [sheet.text(x, y, value, 2.4) for x, value in zip(columns, labels)]
            sheet.record(label, cells, " | ".join(labels), faces=[row["face"]], values_mm=values, kind="meridian")
            if row.get("spline_degrees"):
                degrees = row["spline_degrees"]
                sheet.text(14, 70, f"F{row['face']}　有理 B 样条面　U / V 次数 {degrees[0]} / {degrees[1]}", 2.35)
    doc = sheet.save(folder, stem)
    doc["turned_section"] = True
    doc["meridian_indices"] = True
    return doc


def verify(profile, rows, doc=None):
    from .feature_readback import equal, numbers
    if profile is None:
        return ["源件未能复现闭合回转截面"]
    issues = []
    for segment in profile["rows"]:
        curve = segment["curve"]
        kind = "圆弧" if curve else "直线"
        values = [*segment["start"], *segment["end"], *curve]
        matches = [row for row in rows if row["label"] == "母线" + kind and row["faces"] == [segment["face"]]]
        if len(matches) != 1:
            issues.append("截面表缺少或重复 " + kind + " 行")
            continue
        row = matches[0]
        row.update(source_values=values, tolerance_mm=0.001, view="轴向全剖")
        cells = row["display"].split(" | ")
        if cells[0] == kind:  # Existing native tables used a separate e/R cell.
            valid = equal(numbers(row["display"]), values)
        else:
            cell_kind = "样条弧" if segment.get("spline_degrees") else kind
            reference = f" #{segment['source_entity']}" if segment.get("source_entity") and doc and doc.get("meridian_indices") else ""
            valid = (len(cells) == (6 if curve else 3) and cells[0] == f"F{segment['face']} {cell_kind}{reference}"
                     and equal(numbers(" | ".join(cells[1:3])), values[:4]))
            if valid and curve:
                errors = numbers(cells[5])
                valid = (equal(numbers(cells[3]), curve[:2]) and equal(numbers(cells[4]), [curve[3]])
                         and cells[5].startswith("≤") and len(errors) == 1
                         and curve[2]-1e-12 <= errors[0] <= min(TOL, curve[2]+1.00001e-6))
                if valid and doc and doc.get("meridian_indices"):
                    printed_center, radius = numbers(cells[3]), numbers(cells[4])[0]
                    valid = all(abs(math.dist(numbers(cell), printed_center)-radius) <= errors[0]+1e-12
                                for cell in cells[1:3])
        if curve and doc and doc.get("meridian_indices"):
            from .feature_readback import check_anchor, view_for
            axis, origin = profile["axis"], profile["origin"]
            slot = "right" if axis == 1 else "front"
            u, v = FRAMES[slot][2]
            s, r = arc_midpoint(segment)
            target = (origin[u]+s, origin[v]+r) if axis == u else (origin[u]+r, origin[v]+s)
            tags = [r for r in rows if r["kind"] == "meridian_index" and r["faces"] == [segment["face"]]]
            if len(tags) != 1 or tags[0]["display"] != f"F{segment['face']}":
                issues.append(f"剖面缺少 F{segment['face']} 曲线索引")
            else:
                check_anchor(tags[0], view_for(doc, row["page"], slot), target)
                issues.extend(tags[0]["issues"])
        if not valid:
            row["issues"].append("截面表坐标或半径与源件不符")
            issues.extend(row["issues"])
    return issues
