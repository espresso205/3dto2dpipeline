"""Principal-axis blind bores terminating in a full conical drill point."""

import math
from collections import defaultdict

import numpy as np
from simplecadapi._cpp._native import _occt as occ

from case_tools.model import indexed

from .chamfered_plate import detail_shape
from .sheets import ALONG, FRAMES, fit, n, projection

TOL = 1e-5


def ring_profile(face, surface, edge_ids):
    """Finite coaxial boundary rings, including rings split into several circular edges."""
    is_cone = surface.GetType() == occ.GeomAbs_Cone
    axis_surface = surface.Cone() if is_cone else surface.Cylinder()
    normal = np.abs(axis_surface.Axis().Direction().Coord())
    axis = int(normal.argmax())
    if (
        face.Orientation() != occ.TopAbs_REVERSED
        or normal[axis] < 1 - 1e-9
        or abs(surface.LastUParameter() - surface.FirstUParameter() - math.tau) > TOL
        or len(indexed(face, occ.TopAbs_WIRE)) != 1
    ):
        return None
    planar_axes = [i for i in range(3) if i != axis]
    center = np.array(axis_surface.Location().Coord())[planar_axes]
    groups = {}
    for raw in indexed(face, occ.TopAbs_EDGE):
        edge = occ.TopoDS.Edge_s(raw)
        if occ.BRep_Tool.Degenerated_s(edge) or occ.BRep_Tool.IsClosed_s(edge, face):
            continue
        curve = occ.BRepAdaptor_Curve(edge)
        if curve.GetType() != occ.GeomAbs_Circle:
            return None
        circle = curve.Circle()
        xyz = np.array(circle.Location().Coord())
        if (
            abs(circle.Axis().Direction().Coord()[axis]) < 1 - 1e-9
            or np.linalg.norm(xyz[planar_axes] - center) > TOL
        ):
            return None
        level = round(float(xyz[axis]), 6)
        ring = groups.setdefault(
            level, {"radius": circle.Radius(), "sweep": 0.0, "edges": set()}
        )
        if abs(ring["radius"] - circle.Radius()) > TOL:
            return None
        ring["edges"].add(edge_ids.FindIndex(edge))
        ring["sweep"] += curve.LastParameter() - curve.FirstParameter()
    if len(groups) != (1 if is_cone else 2) or any(
        abs(g["sweep"] - math.tau) > TOL for g in groups.values()
    ):
        return None
    return axis, center, groups


def measure(shape, bounds):
    faces = [occ.TopoDS.Face_s(f) for f in indexed(shape, occ.TopAbs_FACE)]
    surfaces = [occ.BRepAdaptor_Surface(f) for f in faces]
    if not any(s.GetType() == occ.GeomAbs_Cone for s in surfaces):
        return []
    edge_ids = occ.TopTools_IndexedMapOfShape()
    occ.TopExp.MapShapes_s(shape, occ.TopAbs_EDGE, edge_ids)
    cones, cylinders = [], defaultdict(list)
    for i, (face, surface) in enumerate(zip(faces, surfaces), 1):
        if surface.GetType() not in (occ.GeomAbs_Cone, occ.GeomAbs_Cylinder):
            continue
        profile = ring_profile(face, surface, edge_ids)
        if profile is None:
            continue
        axis, center, rings = profile
        if surface.GetType() == occ.GeomAbs_Cone:
            rim, ring = next(iter(rings.items()))
            cone = surface.Cone()
            apex = np.array(cone.Apex().Coord())
            vertices = [
                occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(v)).Coord()
                for v in indexed(face, occ.TopAbs_VERTEX)
            ]
            if not any(np.linalg.norm(apex - vertex) < TOL for vertex in vertices):
                continue
            cones.append(
                (i, axis, center, rim, ring, float(apex[axis]), abs(cone.SemiAngle()))
            )
        else:
            for rim, ring in rings.items():
                opening = next(s for s in rings if s != rim)
                cylinders[frozenset(ring["edges"])].append((i, opening))
    points = []
    for cone, axis, center, rim, ring, apex, half_angle in cones:
        # A re-entrant cone shares the *complete* ring with one coaxial cylindrical wall.
        walls = cylinders[frozenset(ring["edges"])]
        if len(walls) != 1:
            continue
        wall, opening = walls[0]
        radius = ring["radius"]
        if (
            (opening - rim) * (rim - apex) <= 0
            or abs(rim - apex) < TOL
            or abs(math.atan2(radius, abs(rim - apex)) - half_angle) > TOL
        ):
            continue
        planar_axes = [j for j in range(3) if j != axis]
        center = center - np.array(bounds[:3])[planar_axes]
        points.append(
            {
                "axis": "XYZ"[axis],
                "center": np.round(center, 6).tolist(),
                "faces": [cone, wall],
                "diameter": round(2 * radius, 6),
                "angle": round(math.degrees(2 * half_angle), 6),
                "rim": round(rim - bounds[axis], 6),
                "apex": round(apex - bounds[axis], 6),
                "opening": round(opening - bounds[axis], 6),
            }
        )
    return sorted(points, key=lambda p: (p["axis"], p["center"]))


def axis_geometry(point, bounds):
    axis = "XYZ".index(point["axis"])
    planar_axes = [i for i in range(3) if i != axis]
    apex = np.array(bounds[:3], dtype=float)
    apex[planar_axes] += point["center"]
    apex[axis] += point["apex"]
    # Keep one in-plane coordinate and the drill axis on paper.
    cutting_axis = 0 if axis == 1 else 1
    return axis, planar_axes, apex, cutting_axis


def sheets(drawing, shape, bounds, points):
    for index, point in enumerate(points):
        col = index % 2
        if not col:
            drawing.sheet("盲孔锥底轴向剖面")
        x = 20 + 133 * col
        axis, planar_axes, apex, cutting_axis = axis_geometry(point, bounds)
        slot = ALONG["XYZ"[cutting_axis]]
        axes = list(FRAMES[slot][2])
        diameter = point["diameter"]
        rim = bounds[axis] + point["rim"]
        opening = bounds[axis] + point["opening"]
        sign = 1 if opening > rim else -1
        low, high = apex - 0.9 * diameter, apex + 0.9 * diameter
        low[axis], high[axis] = sorted(
            (
                apex[axis] - sign * diameter * 0.26,
                rim + sign * min(abs(opening - rim), diameter * 0.65),
            )
        )
        box = [low.tolist(), high.tolist()]
        local = projection(detail_shape(shape, box), slot, apex.tolist())
        scale = fit(local, 53, 65)
        paper = drawing.view(local, slot, x + 43, 139, scale, (x, 192))
        drawing.views[-1].update(section=apex.tolist(), plate_detail_box=box)
        a, b = ("XYZ"[j] for j in planar_axes)
        u, v = point["center"]
        drawing.text(x, 183, f"孔心  {a} = {n(u)}    {b} = {n(v)}", 3.2)
        drawing.text(
            x,
            176,
            f"局部剖面通过孔轴，{'XYZ'[cutting_axis]} = "
            f"{n(apex[cutting_axis] - bounds[cutting_axis])}",
            2.5,
        )
        axial = point["axis"]
        lines = [
            f"盲孔  Ø{n(diameter)}　锥顶角 {n(point['angle'])}°",
            f"锥尖 {axial} {n(point['apex'])}　直壁端 {axial} {n(point['rim'])}",
            f"直壁另一端 {axial} {n(point['opening'])}",
            f"孔心 {a} {n(u)}　{b} {n(v)}",
        ]
        target = paper(*apex[axes])
        drawing.callout(
            target,
            x + 55,
            94,
            lines,
            "钻孔锥底",
            point["faces"],
            [
                diameter,
                point["angle"],
                point["apex"],
                point["rim"],
                point["opening"],
                u,
                v,
            ],
            "drill-point",
            line_spacing=5.1,
        )


def verify(points, rows, doc, bounds):
    from .feature_readback import PAPER_TOL, equal, numbers, on_paper

    issues = []
    observed = [r for r in rows if r["kind"] == "drill-point"]
    if len(observed) != len(points):
        issues.append("盲孔锥底数量与 STEP 不符")
    for point in points:
        matches = [r for r in observed if r["faces"] == point["faces"]]
        if len(matches) != 1:
            issues.append("源件盲孔锥底缺少唯一剖面标注")
            continue
        row = matches[0]
        _axis, _, apex, cutting_axis = axis_geometry(point, bounds)
        slot = ALONG["XYZ"[cutting_axis]]
        expected = [point[k] for k in ("diameter", "angle", "apex", "rim", "opening")]
        expected.extend(point["center"])
        row.update(source_values=expected, tolerance_mm=0.001)
        display = row["display"]
        if not equal(numbers(display), expected) or not all(
            word in display
            for word in ("Ø", "锥顶角", "°", "锥尖", "直壁端", "直壁另一端", "孔心")
        ):
            row["issues"].append("盲孔直径、孔心、锥尖、直壁或顶角与原始 STEP 不符")
        # A section cutting a nearby hole can look plausible, so check the plane and apex.
        view = next(
            (
                v
                for v in doc["views"]
                if v["page"] == row["page"]
                and v["name"] == slot
                and v.get("plate_detail_box")
                and v.get("section")
                and np.linalg.norm(np.asarray(v["section"]) - apex) < TOL
            ),
            None,
        )
        if (
            not view
            or not row.get("actual_points")
            or math.dist(
                on_paper(view, apex[list(FRAMES[slot][2])]), row["actual_points"][0]
            )
            > PAPER_TOL
        ):
            row["issues"].append("锥底剖面未通过对应孔轴或引线未落在锥顶")
        if row["issues"]:
            issues.append("钻孔锥底：" + "、".join(row["issues"]))
    return issues
