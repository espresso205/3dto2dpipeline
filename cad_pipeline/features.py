"""Axis-aligned nominal features measured in model coordinates from a closed solid."""

import math
from collections import defaultdict

from simplecadapi._cpp._native import _occt as occ

from case_tools.model import indexed


def feature_schedule(shape, bounds):
    """Trace planar levels, coaxial shoulders and slots with two common flat flanks."""
    faces = indexed(shape, occ.TopAbs_FACE)
    planes, cylinders, halves = [], [], []
    adjacent = defaultdict(set)
    edge_ids = occ.TopTools_IndexedMapOfShape()
    occ.TopExp.MapShapes_s(shape, occ.TopAbs_EDGE, edge_ids)
    for fid, face in enumerate(faces, 1):
        for edge in indexed(face, occ.TopAbs_EDGE):
            adjacent[edge_ids.FindIndex(edge)].add(fid)

    for fid, face in enumerate(faces, 1):
        surface = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(face))
        kind = surface.GetType()
        if kind not in (occ.GeomAbs_Plane, occ.GeomAbs_Cylinder):
            continue
        item = surface.Plane() if kind == occ.GeomAbs_Plane else surface.Cylinder()
        direction = item.Axis().Direction().Coord()
        axis = max(range(3), key=lambda i: abs(direction[i]))
        if abs(direction[axis]) < 1 - 1e-8:
            continue
        axis_name = "XYZ"[axis]
        point = item.Location().Coord()
        if kind == occ.GeomAbs_Plane:
            planes.append((fid, axis_name, point[axis] - bounds[axis]))
            continue
        span = surface.LastUParameter() - surface.FirstUParameter()
        stations = sorted(
            {
                round(occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(v)).Coord()[axis] - bounds[axis], 6)
                for v in indexed(face, occ.TopAbs_VERTEX)
            }
        )
        if len(stations) != 2:
            continue
        uv = [round(point[i] - bounds[i], 6) for i in range(3) if i != axis]
        row = dict(
            faces=[fid],
            axis=axis_name,
            uv=uv,
            start=stations[0],
            end=stations[-1],
            diameter=round(item.Radius() * 2, 6),
        )
        if math.isclose(span, math.tau, abs_tol=1e-6) and face.Orientation() == occ.TopAbs_FORWARD:
            cylinders.append(row)
        elif math.isclose(span, math.pi, abs_tol=1e-6) and face.Orientation() == occ.TopAbs_REVERSED:
            neighbors = set().union(*(adjacent[edge_ids.FindIndex(e)] for e in indexed(face, occ.TopAbs_EDGE)))
            halves.append((row, neighbors))

    rows = []
    levels = defaultdict(list)
    for fid, axis, location in planes:
        levels[axis, round(location, 6)].append(fid)
    for (axis, station), ids in sorted(levels.items()):
        i = "XYZ".index(axis)
        if 0.001 < station < bounds[i + 3] - bounds[i] - 0.001:
            rows.append(dict(kind="plane", axis=axis, faces=ids, values=[station]))
    for c in cylinders:
        rows.append(
            dict(
                kind="outer cylinder",
                axis=c["axis"],
                faces=c["faces"],
                values=[*c["uv"], c["diameter"], c["start"], c["end"]],
            )
        )
    for index, (a, neighbors) in enumerate(halves):
        for b, others in halves[index + 1 :]:
            if any(a[k] != b[k] for k in ("axis", "start", "end", "diameter")):
                continue
            flanks = [fid for fid, axis, _ in planes if fid in neighbors & others and axis != a["axis"]]
            if len(flanks) == 2 and a["uv"] != b["uv"]:
                rows.append(
                    dict(
                        kind="slot",
                        axis=a["axis"],
                        faces=a["faces"] + b["faces"] + flanks,
                        values=[*a["uv"], *b["uv"], a["diameter"], a["start"], a["end"]],
                    )
                )
    return rows
