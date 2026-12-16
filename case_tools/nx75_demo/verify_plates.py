"""Rebuild the three acceptance plates from reopened dimensions and compare solids."""

import json

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader

from .prepare import REPO, save, sha


def rebuild(dims):
    """Draw in the front view frame with its lower left back corner as origin."""
    w, h, t = map(dims.__getitem__, ("OVERALL_U", "OVERALL_V", "THICKNESS"))
    body = BRepPrimAPI_MakeBox(w, h, t).Shape()
    for hole in ("H01", "H02"):
        x, y, r = (dims[hole + "_U"], dims[hole + "_V"], dims[hole + "_D"] / 2)
        # The A-A section in all three drawings shows a flat floor and a
        # front opening. The unsectioned bore is dimensioned through.
        depth = dims.get(hole + "_DEPTH", t + 1)
        axis = gp_Ax2(gp_Pnt(x, y, t + 1), gp_Dir(0, 0, -1))
        tool = BRepPrimAPI_MakeCylinder(axis, r, depth + 1).Shape()
        body = BRepAlgoAPI_Cut(body, tool).Shape()
    return body


def volume(solid):
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, p, 1e-8)
    return p.Mass()


def compare(source, folder):
    check = json.loads((folder / "nx-check.json").read_bytes())
    dims = {
        d["id"]: round(d["actual_mm"], d["decimal_places"]) for d in check["dimensions"]
    }
    part = rebuild(dims)
    # Only the rigid placement uses view orientation and the picked datum.
    m = next(v for v in check["views"] if v["id"] == "IX75_FRONT")["matrix"]
    p = next(d for d in check["dimensions"] if d["id"] == "OVERALL_U")[
        "association_witnesses"
    ][0]["pick_mm"]
    tr = gp_Trsf()
    tr.SetValues(
        *(
            v
            for i in range(3)
            for v in (m[i], m[3 + i], m[6 + i], p[i] - m[6 + i] * dims["THICKNESS"])
        )
    )
    aligned = BRepBuilderAPI_Transform(part, tr, True).Shape()
    reader = STEPControl_Reader()
    if (
        reader.ReadFile(str(source)) != IFSelect_RetDone
        or not reader.TransferRoots()
        or sha(source) != check["source_sha256"]
    ):
        raise ValueError("Unexpected comparison source")
    original = reader.OneShape()
    overlap = BRepAlgoAPI_Common(aligned, original)
    if not overlap.IsDone():
        raise ValueError("Plate Boolean intersection failed")
    difference = abs(volume(original) + volume(aligned) - 2 * volume(overlap.Shape()))
    if difference > 1e-4:
        raise ValueError(f"Rebuilt plate residual {difference} mm³")
    return {
        "source_sha256": sha(source),
        "dimension_count": len(dims),
        "rebuilt_volume_mm3": volume(aligned),
        "symmetric_difference_mm3": difference,
    }


if __name__ == "__main__":
    cases = REPO / "cases/nx75-single-sheet"
    data = {}
    for key, file in (
        ("plate", "plate-occt.step"),
        ("rotated", "rotated/rotated.step"),
        ("reverse", "reverse/reverse.step"),
    ):
        data[key] = compare(REPO / "cases/nx75-occt-plate" / file, cases / key)
    save(cases / "plate-comparison.json", data)
