"""Discover and prove solids defined by principal silhouettes, windows and drilled axes."""

import json
import sys
from math import dist, pi, radians, sumprod, tan
from pathlib import Path

from OCP.BOPAlgo import BOPAlgo_COMMON, BOPAlgo_CUT, BOPAlgo_FUSE
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
)
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.GC import GC_MakeArcOfCircle
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line, GeomAbs_Plane
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from shapely import Polygon, union_all

from . import block_proof as solid
from . import plate_frame
from .topology import bounds, explore, extract_topology
from .turning import cross

PLANES = ("YZ", "XZ", "XY")


def number(x):
    return round(x, 9) or 0


def project(p, axis, origin):
    return [number(x - origin[i]) for i, x in enumerate(p) if i != axis]


def orthogonal(vec):
    j = max(range(3), key=lambda i: abs(vec[i]))
    if any(abs(vec[i]) > 1e-8 for i in range(3) if i != j):
        raise ValueError("Axis not aligned with drawing frame")
    return j


def interrupted_outline(face, j, origin):
    """Extend straight stock edges through a countersink breaking out of the face."""
    lines = []
    walk = BRepTools_WireExplorer(BRepTools.OuterWire_s(face), face)
    while walk.More():
        edge = BRepAdaptor_Curve(walk.Current())
        p = BRep_Tool.Pnt_s(walk.CurrentVertex()).Coord()
        if edge.GetType() == GeomAbs_Line:
            a, b = [
                edge.Value(t).Coord()
                for t in (edge.FirstParameter(), edge.LastParameter())
            ]
            q = b if dist(p, a) < dist(p, b) else a
            lines.append((project(p, j, origin), project(q, j, origin)))
        walk.Next()
    if len(lines) < 3:
        return None
    coords = []
    for (a, b), (c, d) in zip(lines, lines[1:] + lines[:1], strict=True):
        if dist(b, c) < 1e-7:
            coords.append(b)
            continue
        u, v = b[0] - a[0], b[1] - a[1]
        r, s = d[0] - c[0], d[1] - c[1]
        cross = u * s - v * r
        if abs(cross) < 1e-9:
            if abs((c[0] - a[0]) * v - (c[1] - a[1]) * u) > 1e-7:
                return None
            continue
        t = ((c[0] - a[0]) * s - (c[1] - a[1]) * r) / cross
        coords.append([number(a[0] + t * u), number(a[1] + t * v)])
    return Polygon(coords) if len(coords) >= 3 else None


def silhouettes(faces, size, origin, body):
    loops = {}
    for j, plane in enumerate(PLANES):
        patches = []
        for f in faces:
            if (
                f["kind"] != "plane"
                or not f["outer_linear"]
                or abs(f["normal"][j]) < 1e-7
            ):
                continue
            p = Polygon([project(x, j, origin) for x in f["outer_points_mm"]])
            if not p.is_valid:
                raise ValueError("Self-intersecting outline")
            patches.append(p)
        shadow = union_all(patches, grid_size=1e-9).simplify(1e-8)
        if shadow.geom_type != "Polygon" or shadow.is_empty:
            for item in explore(body, TopAbs_FACE):
                f = TopoDS.Face_s(item)
                surf = BRepAdaptor_Surface(f)
                if (
                    surf.GetType() == GeomAbs_Plane
                    and abs(surf.Plane().Axis().Direction().Coord()[j]) > 0.999999
                ):
                    p = interrupted_outline(f, j, origin)
                    if p is not None and p.is_valid:
                        patches.append(p)
            shadow = union_all(patches, grid_size=1e-9).simplify(1e-8)
        if shadow.geom_type == "MultiPolygon":
            # Stock can bridge a break in a face. Only keep the bridge when
            # all excess material can subsequently be expressed as named cuts.
            shadow = shadow.convex_hull
        if shadow.geom_type != "Polygon" or shadow.is_empty:
            raise ValueError("No closed polygonal shadow")
        coords = [[number(x), number(y)] for x, y in list(shadow.exterior.coords)[:-1]]
        w, h = [s for i, s in enumerate(size) if i != j]
        if set(map(tuple, coords)) != {(0, 0), (w, 0), (w, h), (0, h)}:
            loops[plane] = coords
    return loops


def windows(body, origin):
    """Recover actual inner wires. A full circular ring belongs to the independent bore pass."""
    pairs = {}
    for item in explore(body, TopAbs_FACE):
        face = TopoDS.Face_s(item)
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Plane:
            continue
        outer = BRepTools.OuterWire_s(face)
        for w in explore(face, TopAbs_WIRE):
            if w.IsSame(outer):
                continue
            walk = BRepTools_WireExplorer(TopoDS.Wire_s(w), face)
            axis = orthogonal(surf.Plane().Axis().Direction().Coord())
            runs = []
            while walk.More():
                edge = walk.Current()
                p = BRep_Tool.Pnt_s(walk.CurrentVertex()).Coord()
                z = number(p[axis] - origin[axis])
                row = project(p, axis, origin)
                c = BRepAdaptor_Curve(edge)
                if c.GetType() == GeomAbs_Circle:
                    mid = c.Value((c.FirstParameter() + c.LastParameter()) / 2).Coord()
                    row.extend(project(mid, axis, origin))
                    row.append(number(c.Circle().Radius()))
                elif c.GetType() != GeomAbs_Line:
                    raise ValueError("Noncircular opening")
                runs.append(row)
                walk.Next()
            if not any(len(row) == 2 for row in runs):
                continue
            index = (axis, tuple(sorted(tuple(row[:2]) for row in runs)))
            pairs.setdefault(index, []).append((z, runs))
    data = []
    for (axis, _), sides in pairs.items():
        if len(sides) != 2:
            raise ValueError("Unpaired pocket boundaries")
        (start, path), (end, _) = sorted(sides)
        if start >= end:
            raise ValueError("Coincident window faces")
        data.append({"plane": PLANES[axis], "start": start, "end": end, "path": path})
    return sorted(data, key=lambda e: (e["plane"], e["start"], e["path"][0]))


def drills(faces, holes, origin):
    data = []
    for h in holes:
        if (
            h.get("csink")
            or h.get("spotface")
            or h["bottom"] not in ("through", "flat", "drill_point")
        ):
            raise ValueError("Unsupported hole stack")
        j = orthogonal(h["axis"])
        sign = 1 if h["axis"][j] > 0 else -1
        start = [number(p - o) for p, o in zip(h["location"], origin, strict=True)]
        end = list(start)
        stages = []
        for section in filter(None, (h.get("cbore"), h)):
            d = number(section["diameter"])
            depth = number(section["depth"])
            if not min(d, depth) > 0:
                raise ValueError("Invalid bore size")
            stages.append([d, depth])
            end[j] = number(end[j] + sign * depth)
        bottom = h["bottom"]
        if bottom == "drill_point":
            matches = [
                f
                for f in faces
                if f["kind"] == "cone"
                and f["inward"]
                and abs(f["axis"][j]) > 0.9999999
                and any(
                    dist([x - y for x, y in zip(p, origin, strict=True)], end) < 1e-5
                    and abs(r - d / 2) < 1e-5
                    for p, r in zip(f["rim_centers_mm"], f["end_radii_mm"], strict=True)
                )
            ]
            angles = {round(2 * f["semi_angle_deg"], 6) for f in matches}
            if len(angles) != 1:
                raise ValueError("Unresolved drill point")
            bottom = angles.pop()
        data.append(
            {
                "axis": ("+" if sign > 0 else "-") + "XYZ"[j],
                "start": start,
                "stages": stages,
                "bottom": bottom,
            }
        )
    # On intersecting holes the end of the trimmed cylindrical wall is
    # curved. Dimension the through cut up to the second axis, so a rounded
    # recogniser depth cannot leave a thin membrane at the intersection.
    for h in data:
        if h["bottom"] != "through" or len(h["stages"]) != 1:
            continue
        j = "XYZ".index(h["axis"][1])
        sign = 1 if h["axis"][0] == "+" else -1
        dia, depth = h["stages"][0]
        for other in data:
            k = "XYZ".index(other["axis"][1])
            if j == k or len(other["stages"]) != 1:
                continue
            d, l = other["stages"][0]
            delta = [x - y for x, y in zip(other["start"], h["start"], strict=True)]
            along = delta[k] * (-1 if other["axis"][0] == "+" else 1)
            if (
                d > dia
                and abs(delta[3 - j - k]) < 1e-6
                and dia / 2 <= along <= l - dia / 2
            ):
                target = sign * delta[j]
                if abs(target - depth - ((d / 2) ** 2 - (dia / 2) ** 2) ** 0.5) < 0.01:
                    h["stages"][0][1] = number(target)
                    break
    return sorted(data, key=lambda d: (d["axis"], d["start"]))


def shifted(shape, offset):
    tr = gp_Trsf()
    tr.SetTranslation(gp_Vec(*offset))
    return shape.Moved(TopLoc_Location(tr))


def round_stages(faces, origin):
    """Separate frustums and coaxial bosses, including truncated countersinks."""
    stages = []
    for f in faces:
        if f["kind"] == "cone":
            radii = f["end_radii_mm"]
            if min(radii) < 1e-6:
                continue
        elif f["kind"] == "cylinder" and not f["inward"]:
            radii = [f["radius_mm"]] * 2
        else:
            continue
        j = orthogonal(f["axis"])
        (a, r), (b, s) = sorted(
            zip(f["rim_centers_mm"], radii, strict=True), key=lambda item: item[0][j]
        )
        row = {
            "operation": "cut" if f["inward"] else "add",
            "axis": "XYZ"[j],
            "start": [number(x - y) for x, y in zip(a, origin, strict=True)],
            "length": number(b[j] - a[j]),
            "d1": number(2 * r),
            "d2": number(2 * s),
        }
        if row not in stages:
            stages.append(row)

    def redundant(a, b):
        if (a["operation"], a["axis"], a["start"], a["d1"]) != (
            b["operation"],
            b["axis"],
            b["start"],
            b["d1"],
        ):
            return False
        return (
            a["length"] < b["length"]
            and abs(a["d2"] - a["d1"] - (b["d2"] - b["d1"]) * a["length"] / b["length"])
            < 1e-7
        )

    return sorted(
        (a for a in stages if not any(redundant(a, b) for b in stages)),
        key=lambda s: (s["operation"], s["axis"], s["start"]),
    )


def tangent_fillets(spec, faces, origin):
    """Find the sharp circular edge from the intersection of tangent supports."""
    index = {f["id"]: f for f in faces}
    for f in faces:
        if f["kind"] != "torus":
            continue
        j = orthogonal(f["axis"])
        axis = "XYZ"[j]
        near = [index[k] for k in f["neighbors"]]
        cyl = next(n for n in near if n["kind"] == "cylinder")
        diameter = number(2 * cyl["radius_mm"])
        p = [number(a - b) for a, b in zip(f["location_mm"], origin, strict=True)]

        def coaxial(t, axis=axis, p=p, j=j):
            return (
                t["axis"][-1] == axis
                and dist(project(p, j, [0] * 3), project(t["start"], j, [0] * 3)) < 1e-6
            )

        if not cyl["inward"]:
            face = next(n for n in near if n["kind"] == "plane")
            p[j] = number(face["location_mm"][j] - origin[j])
        else:
            cone = next(n for n in near if n["kind"] == "cone")
            (a, b) = [v[j] - origin[j] for v in cone["rim_centers_mm"]]
            r, s = cone["end_radii_mm"]
            p[j] = number(a + (b - a) * (diameter / 2 - r) / (s - r))
        row = {
            "axis": axis,
            "center": p,
            "diameter": diameter,
            "radius": number(f["minor_radius_mm"]),
        }
        edges = spec.setdefault("fillets", [])
        if row in edges:
            continue
        edges.append(row)
        if not cyl["inward"]:
            boss = next(
                t
                for t in spec["rounds"]
                if coaxial(t)
                and t["operation"] == "add"
                and t["d1"] == diameter == t["d2"]
            )
            boss["length"] = number(boss["length"] + boss["start"][j] - p[j])
            boss["start"][j] = p[j]
        else:
            sink = next(
                t
                for t in spec["rounds"]
                if coaxial(t) and t["operation"] == "cut" and t["d1"] > diameter
            )
            sink["length"] = number(p[j] - sink["start"][j])
            sink["d2"] = diameter
            bore = next(
                h
                for h in spec["holes"]
                if coaxial(h) and h["axis"][0] == "-" and h["stages"][0][0] == diameter
            )
            bore["stages"][0][1] = number(bore["start"][j] - p[j])


def residual_window(piece):
    """Try every end plane of a missing cut. Confirm extrusion against the whole cut."""
    box = [round(v, 6) for v in bounds(piece)]
    for item in explore(piece, TopAbs_FACE):
        face = TopoDS.Face_s(item)
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Plane:
            continue
        try:
            j = orthogonal(surf.Plane().Axis().Direction().Coord())
        except ValueError:
            continue
        lo, hi = box[j], box[j + 3]
        if min(abs(surf.Plane().Location().Coord()[j] - v) for v in [lo, hi]) > 1e-6:
            continue
        walk = BRepTools_WireExplorer(BRepTools.OuterWire_s(face), face)
        path = []
        while (
            walk.More() and BRepAdaptor_Curve(walk.Current()).GetType() == GeomAbs_Line
        ):
            pt = BRep_Tool.Pnt_s(walk.CurrentVertex()).Coord()
            path.append(project(pt, j, [0, 0, 0]))
            walk.Next()
        if walk.More() or len(path) < 3:
            continue
        tool = prism(PLANES[j], path, lo, hi)
        if abs(solid._volume(tool) - solid._volume(piece)) > solid.VOLUME_TOL_MM3:
            continue
        if (
            solid._difference_volume(piece, tool)
            + solid._difference_volume(tool, piece)
            <= solid.VOLUME_TOL_MM3
        ):
            return {"plane": PLANES[j], "start": lo, "end": hi, "path": path}
    raise ValueError("Residual cut is not a polygonal prism")


def local_bevels(faces, origin, stock, model):
    """Bound a straight edge break by the ends of its planar face."""
    for f in faces:
        if f["kind"] != "plane" or not f["outer_linear"]:
            continue
        normal = f["normal"]
        parallel = [i for i, v in enumerate(normal) if abs(v) < 1e-8]
        if len(parallel) != 1:
            continue
        j = parallel[0]
        points = f["outer_points_mm"]
        pairs = sorted({tuple(project(x, j, origin)) for x in points})
        if len(pairs) != 2:
            continue
        lo, hi = [
            number(x - origin[j])
            for x in (min(p[j] for p in points), max(p[j] for p in points))
        ]
        if hi - lo < 1e-6:
            continue
        corner = [
            (min if v < 0 else max)(pair)
            for pair, v in zip(
                zip(*pairs, strict=True),
                [n for k, n in enumerate(normal) if k != j],
                strict=True,
            )
        ]
        path = [*map(list, pairs), corner]
        tool = prism(PLANES[j], path, lo, hi)
        try:
            if list(solid._solids(solid._boolean(BOPAlgo_COMMON, model, tool))):
                continue
            if list(solid._solids(solid._boolean(BOPAlgo_COMMON, stock, tool))):
                yield {"plane": PLANES[j], "path": path, "start": lo, "end": hi}
        except ValueError:
            continue


def pose(frame):
    tr = gp_Trsf()
    tr.SetValues(
        *(
            x
            for row, offset in zip(
                zip(*frame["axes"], strict=True), frame["origin"], strict=True
            )
            for x in (*row, offset)
        )
    )
    return tr


def stock_axes(body, faces):
    """Orient the drawing using two large perpendicular planar supports."""
    normals = []
    for f in sorted(faces, key=lambda a: -a["area_mm2"]):
        if f["kind"] != "plane":
            continue
        normal = plate_frame._positive(f["normal"])
        if not normals or abs(sumprod(normals[0], normal)) < 1e-8:
            normals.append(normal)
        if len(normals) == 2:
            break
    if len(normals) != 2:
        raise ValueError("No orthogonal stock directions")
    z, y = normals
    x = cross(y, z)
    axes = [x, cross(z, x), z]
    if all(max(map(abs, a)) > 1 - 1e-14 for a in axes):
        raise ValueError("Axis-aligned dimensions are outside the display range")
    tr = pose({"axes": axes, "origin": [0] * 3})
    box = bounds(body.Moved(TopLoc_Location(tr.Inverted())))
    # Use exact extrema from linear vertices when OCCT inflated the bounds
    # by its modelling precision.
    lo = list(box[:3])
    for j, axis in enumerate(axes):
        vertices = [
            sumprod(axis, p)
            for f in faces
            if f["kind"] == "plane"
            for p in f["outer_points_mm"]
        ]
        if vertices and abs(min(vertices) - lo[j]) < 1e-6:
            lo[j] = min(vertices)
    return {"axes": axes, "origin": list(gp_Pnt(*lo).Transformed(tr).Coord())}


def extract(source, step, q):
    if (
        not step.get("closed_solid")
        or step["source_sha256"] != q["source_sha256"]
        or len(q["solids"]) != 1
    ):
        raise ValueError("Expected one source-bound part")
    faces = step["topology"]["faces"]
    if any(f["kind"] not in ("plane", "cylinder", "cone", "torus") for f in faces):
        raise ValueError("Unsupported surface family")
    body = solid._read_step(source)
    origin = [round(v, 6) for v in step["bbox_mm"][:3]]
    size = [round(v - a, 6) for a, v in zip(origin, step["bbox_mm"][3:], strict=True)]
    holes = q["solids"][0]["holes"]
    frame = None
    if any(x != round(x, 3) for x in size) or any(
        max(map(abs, h["axis"])) < 1 - 1e-10 for h in holes
    ):
        frame = stock_axes(body, faces)
        body = body.Moved(TopLoc_Location(pose(frame).Inverted()))
        origin = [0, 0, 0]
        size = [round(v, 6) for v in bounds(body)[3:]]
        faces = extract_topology(body)["faces"]
        holes = [
            dict(
                h,
                axis=[sumprod(h["axis"], a) for a in frame["axes"]],
                location=[
                    round(v, 6) if abs(v - round(v, 6)) < 2e-9 else number(v)
                    for v in plate_frame.local(frame, h["location"])
                ],
            )
            for h in holes
        ]
    if min(size) <= 0 or any(x != round(x, 3) for x in size):
        raise ValueError("Overall dimensions need a different frame")
    spec = {
        "size": size,
        "loops": silhouettes(faces, size, origin, body),
        "windows": windows(body, origin),
        "holes": drills(faces, holes, origin),
    }
    if frame:
        spec["frame"] = frame

    # A cross-drill can trim away the apex of a drill point. The remaining
    # frustum has already been accounted for in the originating hole.
    def included_tip(stage):
        if stage["operation"] != "cut":
            return False
        j = "XYZ".index(stage["axis"])
        for h in spec["holes"]:
            if h["axis"][1] != stage["axis"] or not isinstance(
                h["bottom"], (int, float)
            ):
                continue
            sign = 1 if h["axis"][0] == "+" else -1
            end = h["start"].copy()
            end[j] += sign * sum(s[1] for s in h["stages"])
            rim = stage["start"].copy()
            if sign < 0:
                rim[j] += stage["length"]
            d = stage["d1" if sign > 0 else "d2"]
            if (
                dist(rim, end) < 1e-6
                and abs(d - h["stages"][-1][0]) < 1e-6
                and abs(
                    abs(stage["d2"] - stage["d1"])
                    - 2 * stage["length"] * tan(radians(h["bottom"] / 2))
                )
                < 1e-6
            ):
                return True
        return False

    if stages := [s for s in round_stages(faces, origin) if not included_tip(s)]:
        spec["rounds"] = stages
    tangent_fillets(spec, faces, origin)
    initial, _ = rebuild(spec)
    local = shifted(body, [-x for x in origin])
    if solid._volume(initial) - solid._volume(body) > 0.001:
        for window in local_bevels(faces, origin, initial, local):
            spec["windows"].append(window)
        initial, _ = rebuild(spec)
    if solid._volume(initial) - solid._volume(body) > 0.001:
        residual = solid._boolean(BOPAlgo_CUT, initial, local)
        for piece in solid._solids(residual):
            spec["windows"].append(residual_window(piece))
    return spec


def prism(plane, path, start, end):
    j = PLANES.index(plane)

    def point(p):
        xyz = list(p[:2])
        xyz.insert(j, start)
        return gp_Pnt(*xyz)

    wire = BRepBuilderAPI_MakeWire()
    for a, b in zip(path, path[1:] + path[:1], strict=True):
        if len(a) == 5:
            arc = GC_MakeArcOfCircle(point(a), point(a[2:]), point(b)).Value()
            if abs(arc.BasisCurve().Radius() - a[4]) > 1e-5:
                raise ValueError("Arc radius disagrees with printed points")
            edge = BRepBuilderAPI_MakeEdge(arc)
        else:
            edge = BRepBuilderAPI_MakeEdge(point(a), point(b))
        wire.Add(edge.Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    vec = [0, 0, 0]
    vec[j] = end - start
    return BRepPrimAPI_MakePrism(face, gp_Vec(*vec)).Shape()


def rebuild(spec):
    size = spec["size"]
    body = BRepPrimAPI_MakeBox(*size).Shape()
    for plane, path in spec["loops"].items():
        tool = prism(plane, path, -1, size[PLANES.index(plane)] + 1)
        body = solid._single_solid(solid._boolean(BOPAlgo_COMMON, body, tool))
    for stage in spec.get("rounds", []):
        axis = gp_Ax2(
            gp_Pnt(*stage["start"]), gp_Dir(*[int(a == stage["axis"]) for a in "XYZ"])
        )
        r, s, length = stage["d1"] / 2, stage["d2"] / 2, stage["length"]
        tool = (
            BRepPrimAPI_MakeCylinder(axis, r, length)
            if r == s
            else BRepPrimAPI_MakeCone(axis, r, s, length)
        ).Shape()
        if stage["operation"] == "add":
            body = solid._single_solid(solid._boolean(BOPAlgo_FUSE, body, tool))
        else:
            body = solid._cut(body, tool)
    for w in spec["windows"]:
        body = solid._cut(body, prism(w["plane"], w["path"], w["start"], w["end"]))
    tips = []
    for hole in spec["holes"]:
        j = "XYZ".index(hole["axis"][1])
        sign = 1 if hole["axis"][0] == "+" else -1
        n = [0, 0, 0]
        n[j] = sign
        p = hole["start"][:]
        axis = gp_Ax2(gp_Pnt(*p), gp_Dir(*n))
        depth = 0
        for index, (dia, length) in enumerate(hole["stages"], 1):
            depth += length
            radius = dia / 2
            tool = BRepPrimAPI_MakeCylinder(axis, radius, depth).Shape()
            if index == len(hole["stages"]) and isinstance(
                hole["bottom"], (float, int)
            ):
                p[j] += sign * depth
                height = radius / tan(radians(hole["bottom"] / 2))
                tip = BRepPrimAPI_MakeCone(
                    gp_Ax2(gp_Pnt(*p), gp_Dir(*n)), radius, 0, height
                ).Shape()
                tool = solid._boolean(BOPAlgo_FUSE, tool, tip)
                p[j] += sign * height
                tips.append((p, n))
            body = solid._cut(body, tool)
    for fillet in spec.get("fillets", []):
        for item in explore(body, TopAbs_EDGE):
            edge = TopoDS.Edge_s(item)
            curve = BRepAdaptor_Curve(edge)
            if curve.GetType() != GeomAbs_Circle:
                continue
            circle = curve.Circle()
            if (
                dist(circle.Location().Coord(), fillet["center"]) > 1e-6
                or abs(2 * circle.Radius() - fillet["diameter"]) > 1e-6
            ):
                continue
            if "XYZ"[orthogonal(circle.Axis().Direction().Coord())] != fillet["axis"]:
                continue
            maker = BRepFilletAPI_MakeFillet(body)
            maker.Add(fillet["radius"], edge)
            maker.Build()
            body = solid._single_solid(maker.Shape())
            break
        else:
            raise ValueError("No circular edge for fillet")
    return body, tips


def verify(source, spec, output=None, *, allow_pending=False):
    model = solid._read_step(source)
    part, tips = rebuild(spec)
    origin = [round(x, 6) for x in bounds(model)[:3]]
    if frame := spec.get("frame"):
        part = part.Moved(TopLoc_Location(pose(frame)))
        tips = [
            (
                plate_frame.world(frame, *p),
                [sumprod(axis, n) for axis in zip(*frame["axes"], strict=True)],
            )
            for p, n in tips
        ]
        origin = [0, 0, 0]
    else:
        part = shifted(part, origin)
    if output:
        if output.resolve() == source.resolve():
            raise ValueError("Cannot overwrite input")
        solid._write_step(output, part)
        part = solid._read_step(output)
    a, b = map(solid._volume, (model, part))
    if abs(a - b) > solid.VOLUME_TOL_MM3:
        # Preserve a drawing for investigation only. No geometric pass or
        # difference bound can be inferred from a small net volume difference.
        if allow_pending:
            review = {"pending": True, "source_volume_mm3": a, "rebuilt_volume_mm3": b}
            if abs(a - b) < 0.001:
                return review
            if (
                solid._difference_volume(model, part)
                == solid._difference_volume(part, model)
                == 0
            ):
                return dict(review, empty_cuts=True)
        raise ValueError(f"Volume mismatch {a - b:g}")
    # Remove identical pole neighbourhoods from both operands, charging the
    # full volume of each neighbourhood to the final error bound.
    bound = 0
    for p, n in tips:
        pos = [x + y - 0.01 * z for x, y, z in zip(origin, p, n, strict=True)]
        clip = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(*pos), gp_Dir(*n)), 0.005, 0.02
        ).Shape()
        model, part = [
            solid._single_solid(solid._boolean(BOPAlgo_CUT, v, clip))
            for v in (model, part)
        ]
        bound += pi * 0.005**2 * 0.02
    c, d = map(solid._volume, (model, part))
    missing = solid._difference_volume(model, part)
    extra = solid._difference_volume(part, model)
    common = solid._volume(
        solid._single_solid(solid._boolean(BOPAlgo_COMMON, model, part))
    )
    upper = missing + extra + bound
    if max(
        upper, abs(c - common - missing), abs(d - common - extra)
    ) > solid.VOLUME_TOL_MM3 or not all(
        -1e-7 <= loss <= bound + 1e-7 for loss in (a - c, b - d)
    ):
        raise ValueError("Solid does not match the plotted description")
    return {
        "source_volume_mm3": a,
        "rebuilt_volume_mm3": b,
        "symmetric_difference_mm3": upper,
        "difference_is_upper_bound": bool(tips),
        "complement_difference_mm3": missing + extra,
        "tip_bound_mm3": bound,
        "common_mm3": common,
    }


if __name__ == "__main__":
    source, folder = map(Path, sys.argv[1:])
    if (folder / "displayed.json").exists():
        spec = json.loads((folder / "displayed.json").read_bytes())
        report = verify(source, spec, folder / "rebuilt.step", allow_pending=True)
        (folder / "rebuild.json").write_text(
            json.dumps(report, allow_nan=False), encoding="utf8"
        )
    else:
        step, q = [
            json.loads((folder / f).read_bytes())
            for f in ("step.json", "quiddity.json")
        ]
        spec = extract(source, step, q)
        report = verify(source, spec, folder / "preflight.step", allow_pending=True)
        if report.get("pending"):
            (folder / "pending.json").write_text(json.dumps(report), encoding="utf8")
        (folder / "contour.json").write_text(
            json.dumps(spec, allow_nan=False), encoding="utf8"
        )
