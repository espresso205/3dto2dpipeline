"""Measure original STEP geometry independently of the NX drawing."""

from __future__ import annotations

import sys
from itertools import combinations
from math import atan2, dist, hypot, isclose, isfinite, pi, remainder, sumprod, tau
from pathlib import Path

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane
from OCP.gp import gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import (
    TopAbs_COMPOUND,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_FORWARD,
    TopAbs_REVERSED,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
)
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Iterator

if __package__:
    from .prepare import KP08_SHA, SOURCE, save, sha
    from .topology import bounds, explore, extract_topology
else:
    from prepare import KP08_SHA, SOURCE, save, sha
    from topology import bounds, explore, extract_topology


def coil_dimensions(root, topology, box):
    """Measure a constant-radius X-axis coil from opposed circular half sweeps."""
    if sorted(f["kind"] for f in topology["faces"]) != [
        "bspline",
        "bspline",
        "plane",
        "plane",
    ]:
        return None
    surfaces = []
    for item in explore(root, TopAbs_FACE):
        face = TopoDS.Face_s(item)
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Plane:
            surfaces.append((surf, BRepTools.UVBounds_s(face)))
    cy, cz = [(box[j] + box[j + 3]) / 2 for j in (1, 2)]
    trace = []
    prev = None
    angle = 0
    for i in range(513):
        points = []
        for surf, (u, U, v, V) in surfaces:
            for part in (0, 0.25, 0.5, 0.75, 1):
                x, y, z = surf.Value(u + part * (U - u), v + (V - v) * i / 512).Coord()
                points.append((x, y - cy, z - cz))
        x, y, z = points[2]
        if not i:
            wire = dist(points[2], points[7])
            radius = hypot(y, z) - wire / 2
            if wire < 0.001 or radius <= wire / 2:
                return None
        theta = atan2(z, y)
        if prev is not None:
            angle += remainder(theta - prev, tau)
        prev = theta
        if any(
            abs(hypot(a - x, hypot(b, c) - radius) - wire / 2) > 0.001
            or abs(remainder(theta - atan2(c, b), tau)) > 1e-5
            for a, b, c in points
        ):
            return None
        trace.append((x, angle / tau))
    span = trace[-1][0] - trace[0][0]
    turns = trace[-1][1]
    if (
        abs(turns) < 1
        or abs(turns) > 60
        or abs(span) <= wire
        or abs(abs(span) + wire - box[3] + box[0]) > 0.001
    ):
        return None
    pitch = span / turns
    residual = max(abs(x - trace[0][0] - n * pitch) for x, n in trace)
    if residual > 0.001 or abs(pitch) <= wire:
        return None
    return {
        "diameter": round(2 * radius, 5),
        "wire": round(wire, 5),
        "pitch": round(abs(pitch), 6),
        "turns": round(abs(turns), 6),
        "hand": "左旋" if pitch < 0 else "右旋",
        "samples": len(trace),
        "max_axial_residual_mm": residual,
    }


def closed_solid(root):
    # A compound containing a solid plus a loose sheet is not a single part.
    while root.ShapeType() == TopAbs_COMPOUND:
        children = TopoDS_Iterator(root)
        if not children.More():
            return False
        root = children.Value()
        children.Next()
        if children.More():
            return False
    shells = list(explore(root, TopAbs_SHELL))
    return (
        root.ShapeType() == TopAbs_SOLID
        and bool(shells)
        and all(BRep_Tool.IsClosed_s(s) for s in shells)
        and BRepCheck_Analyzer(root).IsValid()
    )


def cylinder_seam(face, surf):
    """Require two opposite coedges of one straight seam and two complete rims."""
    if not surf.IsUPeriodic() or not isclose(
        surf.LastUParameter() - surf.FirstUParameter(), tau, abs_tol=1e-8
    ):
        return None
    seam, rims = [], []
    for item in explore(face, TopAbs_EDGE):
        edge = TopoDS.Edge_s(item)
        curve = BRepAdaptor_Curve(edge)
        if BRep_Tool.IsClosed_s(edge, face) and curve.GetType() == GeomAbs_Line:
            seam.append(edge)
        elif curve.GetType() == GeomAbs_Circle and isclose(
            curve.LastParameter() - curve.FirstParameter(), tau, abs_tol=1e-8
        ):
            rims.append(edge)
        else:
            return None
    if (
        len(rims) != 2
        or rims[0].IsSame(rims[1])
        or len(seam) != 2
        or not seam[0].IsSame(seam[1])
        or {e.Orientation() for e in seam} != {TopAbs_FORWARD, TopAbs_REVERSED}
    ):
        return None
    line = BRepAdaptor_Curve(seam[0])
    return [
        list(line.Value(t).Coord())
        for t in (line.FirstParameter(), line.LastParameter())
    ]


def interference(solids):
    """Screen every unordered pair. Tangency alone has zero common volume."""
    boxes = [bounds(s) for s in solids]
    separated, checks, overlaps, results = 0, 0, [], []
    for i, j in combinations(range(len(solids)), 2):
        a, b = boxes[i], boxes[j]
        if any(max(a[k], b[k]) - min(a[k + 3], b[k + 3]) > 1e-6 for k in range(3)):
            separated += 1
            continue
        common = BRepAlgoAPI_Common(solids[i], solids[j])
        if not common.IsDone() or common.Shape().IsNull():
            raise ValueError(f"OCCT interference check failed for {i}, {j}")
        checks += 1
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(common.Shape(), props, 1e-8)
        volume = props.Mass()
        if not isfinite(volume) or volume < -1e-6:
            raise ValueError(f"Invalid common volume for {i}, {j}")
        results.append({"solid_indices": [i, j], "volume_mm3": volume})
        if volume > 1e-6:
            overlaps.append({"solid_indices": [i, j], "volume_mm3": round(volume, 6)})
    return {
        "scope": "all STEP solids",
        "pairs": separated + checks,
        "separated": separated,
        "boolean_checks": checks,
        "results": results,
        "volume_threshold_mm3": 1e-6,
        "overlaps": overlaps,
    }


def measure(source=SOURCE):
    reader = STEPControl_Reader()
    digest = sha(source)
    if (
        reader.ReadFile(str(source)) != IFSelect_RetDone
        or not reader.NbRootsForTransfer()
        or reader.TransferRoots() != reader.NbRootsForTransfer()
    ):
        raise ValueError("OCCT cannot read STEP")
    root = reader.OneShape()
    box = bounds(root)
    solids = list(explore(root, TopAbs_SOLID))
    # Integrating a loose face can add a spurious signed volume. Keep the
    # original whole-shape integration for parts and all-solid assemblies.
    loose_faces = TopExp_Explorer(root, TopAbs_FACE, TopAbs_SOLID).More()
    volume = 0.0
    for shape in solids if loose_faces else (root,):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props, 1e-8)
        volume += props.Mass()
    if not isfinite(volume):
        raise ValueError("Non-finite STEP volume")
    result = {
        "measurement_version": 6,
        "source_sha256": digest,
        "reader": "OCCT STEPControl",
        "solids": len(solids),
        "bbox_mm": box,
        "volume_sum_mm3": volume,
        "topology": extract_topology(root),
    }
    if digest != KP08_SHA:
        # Independent envelope and cylinder evidence for the generic planner.
        closed = len(solids) == 1 and closed_solid(root)
        if closed and (coil := coil_dimensions(root, result["topology"], box)):
            result["coil"] = coil
        if len(solids) > 1 and not loose_faces and all(closed_solid(s) for s in solids):
            result["body_bounds_mm"] = [bounds(s) for s in solids]
            result["interference"] = interference(solids)
        walls, planes = [], []
        polygonal = closed
        for item in explore(root, TopAbs_FACE) if closed else ():
            face = TopoDS.Face_s(item)
            surf = BRepAdaptor_Surface(face)
            if surf.GetType() == GeomAbs_Cylinder:
                c = surf.Cylinder()
                walls.append(
                    {
                        "diameter_mm": 2 * c.Radius(),
                        "axis": c.Axis().Direction().Coord(),
                        "center": c.Location().Coord(),
                        "bounds_mm": bounds(face),
                        "seam_mm": cylinder_seam(face, surf),
                        "inward": face.Orientation() == TopAbs_REVERSED,
                        "rim_centers_mm": [
                            c.Location()
                            .Translated(gp_Vec(c.Axis().Direction()) * t)
                            .Coord()
                            for t in (surf.FirstVParameter(), surf.LastVParameter())
                        ],
                    }
                )
                polygonal &= walls[-1]["inward"] and walls[-1]["seam_mm"] is not None
            elif surf.GetType() == GeomAbs_Plane:
                plane = surf.Plane()
                sign = -1 if face.Orientation() == TopAbs_REVERSED else 1
                planes.append(
                    (
                        plane.Location().Coord(),
                        [sign * x for x in plane.Axis().Direction().Coord()],
                    )
                )
            else:
                polygonal = False
        if (
            len(walls) == 1
            and not walls[0]["inward"]
            and walls[0]["seam_mm"]
            and len(planes) == 2
            and len(list(explore(root, TopAbs_FACE))) == 3
        ):
            wall = walls[0]
            ends = wall["rim_centers_mm"]
            length, diameter = dist(*ends), wall["diameter_mm"]
            normals = [[sign * x for x in wall["axis"]] for sign in (-1, 1)]
            if all(
                any(
                    dist(normal, n) < 1e-7
                    and abs(sumprod(center, n) - sumprod(point, n)) < 1e-6
                    for point, n in planes
                )
                for center, normal in zip(ends, normals, strict=True)
            ) and isclose(volume, pi * (diameter / 2) ** 2 * length, rel_tol=1e-8):
                result["round_stock"] = {
                    "length_mm": length,
                    "diameter_mm": diameter,
                    "normals": normals,
                }
        # With only flat exterior faces and bounded straight bores all
        # directional extrema occur at vertices, even for tilted plates.
        if polygonal:
            result["support_vertices_mm"] = [
                list(p)
                for p in sorted(
                    {
                        BRep_Tool.Pnt_s(TopoDS.Vertex_s(v)).Coord()
                        for v in explore(root, TopAbs_VERTEX)
                    }
                )
            ]
        result.update(cylinders=walls, closed_solid=closed)
        return result
    if len(solids) != 35:
        raise ValueError("Unexpected KP08 solid count")
    cylinders, holes, planes = [], [], []
    seats, chamfers, slots = [], [], []
    for index, solid in enumerate(solids):
        s = bounds(solid)
        housing = s[1] == box[1] and s[4] == box[4]
        if housing:
            foot = s
        for face in explore(solid, TopAbs_FACE):
            surf = BRepAdaptor_Surface(TopoDS.Face_s(face))
            b = bounds(face)
            if surf.GetType() == GeomAbs_Cylinder:
                cylinder = surf.Cylinder()
                point, axis = cylinder.Location(), cylinder.Axis().Direction()
                if (
                    abs(axis.X()) > 0.999999
                    and abs(point.Y()) < 1e-6
                    and abs(point.Z()) < 1e-6
                ):
                    (seats if housing else cylinders).append(
                        (cylinder.Radius(), point.Z(), b, index)
                    )
                if housing and abs(axis.Z()) > 0.999999:
                    holes.append((point.Y(), 2 * cylinder.Radius(), b))
            elif housing and surf.GetType() == GeomAbs_Plane:
                x, y, z = map(abs, surf.Plane().Axis().Direction().Coord())
                if b[2] == b[5] and b[0] < 0 < b[3]:
                    planes.append(b)
                if z < 1e-7 and abs(x - y) < 1e-7 and b[2] == box[2]:
                    chamfers.append(b)
                if (
                    b[0] == b[3]
                    and 0 < b[0] < s[3]
                    and box[2] < b[2] < b[5] < 0
                    and b[1] * b[4] > 0
                ):
                    slots.append(b)
    bore, axis_z, bore_bounds, inner = min(cylinders)
    outer_radius, _, _, outer = max(cylinders)
    inner_box, outer_box = bounds(solids[inner]), bounds(solids[outer])
    collar = max(r for r, _, _, i in cylinders if i == inner)
    (seat,) = [r for r, _, _, _ in seats if isclose(r, outer_radius, abs_tol=1e-6)]
    (bridge,) = [b for b in planes if b[1] < 0 < b[4] and b[2] < 0]
    if (
        len(chamfers) != 4
        or len({round(b[j + 3] - b[j], 6) for b in chamfers for j in [0, 1]}) != 1
    ):
        raise ValueError("Expected four equal 45 degree foot chamfers")
    if (
        len(slots) != 2
        or len({(b[0], abs(b[1] + b[4]), b[4] - b[1], b[2], b[5]) for b in slots}) != 1
    ):
        raise ValueError("Expected two matching side slots")
    slot = slots[0]
    (yl, dl, left), (yr, _dr, right) = sorted(holes)
    feet = []
    for y, dia, b in sorted(holes):
        (ledge,) = [p for p in planes if p[2] == b[2] and p[1] < y < p[4]]
        (bottom,) = [p for p in planes if p[2] == box[2] and p[1] < y < p[4]]
        feet.append(
            {
                "HOLE_DIA": dia,
                "RECESS_LENGTH": ledge[4] - ledge[1],
                "RECESS_WIDTH": ledge[3] - ledge[0],
                "RECESS_OFFSET": abs(y) - abs((ledge[4] + ledge[1]) / 2),
                "FOOT_THICKNESS": b[5] - bottom[2],
                "ROUND_DEPTH": b[5] - b[2],
                "RECESS_DEPTH": ledge[2] - bottom[2],
            }
        )
    if any(not isclose(v, feet[1][k], abs_tol=1e-6) for k, v in feet[0].items()):
        raise ValueError("Mounting geometry differs between feet")
    fields = dict(
        SHAFT_BORE=2 * bore,
        SHAFT_CENTER_HEIGHT=axis_z - box[2],
        FOOT_DIAMETER=dl,
        FOOT_PITCH=yr - yl,
        HOLE_PITCH=yr - yl,
        TOTAL_WIDTH=box[3] - box[0],
        TOTAL_LENGTH=box[4] - box[1],
        TOTAL_HEIGHT=box[5] - box[2],
        INNER_RING_WIDTH=inner_box[3] - inner_box[0],
        OUTER_RING_WIDTH=outer_box[3] - outer_box[0],
        COLLAR_DIA=2 * collar,
        SEAT_DIA=2 * seat,
        FOOT_WIDTH=foot[3] - foot[0],
        WEB_GAP=bridge[2] - box[2],
        CHAMFER_SIZE=chamfers[0][3] - chamfers[0][0],
        SIDE_SLOT_LENGTH=slot[4] - slot[1],
        SIDE_SLOT_HEIGHT=slot[5] - slot[2],
        SIDE_SLOT_DEPTH=foot[3] - slot[0],
        SIDE_SLOT_END_MARGIN=foot[4] - max(abs(slot[1]), abs(slot[4])),
        SIDE_SLOT_BASE_MARGIN=slot[2] - foot[2],
        **feet[0],
    )
    return {
        **result,
        "bore_bbox_mm": bore_bounds,
        "mounting_cylinder_bounds_mm": [left, right],
        "side_slots_mm": slots,
        "chamfers_mm": chamfers,
        "interference": interference(solids),
        "expected_mm": {k: round(v, 6) for k, v in fields.items()},
    }


if __name__ == "__main__":
    save(Path(sys.argv[1]), measure(Path(sys.argv[2]) if len(sys.argv) > 2 else SOURCE))
