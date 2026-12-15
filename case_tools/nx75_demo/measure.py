"""Independent KP08 checks, using OCCT on the STEP instead of NX drawing values."""

from __future__ import annotations

import sys
from math import isclose
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from prepare import KP08_SHA, SOURCE, save, sha


def explore(shape, kind):
    it = TopExp_Explorer(shape, kind)
    while it.More():
        yield it.Current()
        it.Next()


def bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return [round(x, 7) for x in box.Get()]


def measure(source=SOURCE):
    reader = STEPControl_Reader()
    digest = sha(source)
    if reader.ReadFile(str(source)) != IFSelect_RetDone or reader.TransferRoots() == 0:
        raise ValueError("OCCT cannot read STEP")
    root = reader.OneShape()
    box = bounds(root)
    solids = list(explore(root, TopAbs_SOLID))
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(root, props, 1e-8)
    result = {
        "source_sha256": digest,
        "reader": "OCCT STEPControl",
        "solids": len(solids),
        "bbox_mm": box,
        "volume_sum_mm3": props.Mass(),
    }
    if digest != KP08_SHA:
        # Independent envelope and cylinder evidence for the generic planner.
        walls = []
        for face in explore(root, TopAbs_FACE):
            surf = BRepAdaptor_Surface(TopoDS.Face_s(face))
            if surf.GetType() == GeomAbs_Cylinder:
                c = surf.Cylinder()
                walls.append(
                    {
                        "diameter_mm": 2 * c.Radius(),
                        "axis": c.Axis().Direction().Coord(),
                        "center": c.Location().Coord(),
                        "bounds_mm": bounds(face),
                    }
                )
        result.update(cylinders=walls)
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
    collisions = []
    for i, solid in enumerate(solids):
        if bounds(solid)[0] <= outer_box[3]:
            continue
        common = BRepAlgoAPI_Common(solids[inner], solid)
        if not common.IsDone():
            raise ValueError("OCCT interference check failed")
        BRepGProp.VolumeProperties_s(common.Shape(), props, 1e-8)
        if props.Mass() > 1e-6:
            collisions.append(
                {"solid_indices": [inner, i], "volume_mm3": round(props.Mass(), 6)}
            )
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
        "interference": {
            "scope": "inner ring vs outboard set screws",
            "overlaps": collisions,
        },
        "expected_mm": {k: round(v, 6) for k, v in fields.items()},
    }


if __name__ == "__main__":
    save(Path(sys.argv[1]), measure(Path(sys.argv[2]) if len(sys.argv) > 2 else SOURCE))
