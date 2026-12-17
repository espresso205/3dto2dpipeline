"""Revolve the closed meridian decoded from the front view and axial section."""

import json
import sys
from math import pi, radians, tan, tau
from pathlib import Path

from OCP.BOPAlgo import BOPAlgo_COMMON, BOPAlgo_CUT
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeRevol
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt

from . import block_proof as solid
from . import turning, turning_proof


def rebuild(spec):
    v = spec["values"]
    length, c, r, h = v["LENGTH"], v["CHAMFER"], v["OUTER_D"] / 2, v["BORE_D"] / 2
    slope = tan(radians(spec["angle"] / 2))
    contour = [(0, r - c), (c, r), (length - c, r), (length, r - c)]
    if "DEPTH" in v:
        bottom = length - v["DEPTH"]
        contour.extend([(length, h), (bottom, h), (bottom - h / slope, 0), (0, 0)])
    else:
        mouth = v["MOUTH_D"] / 2
        contour.extend([(length, mouth), (length - (mouth - h) / slope, h), (0, h)])
    o, n = spec["origin"], spec["axis"]
    ref = [0, 0, 0]
    ref[min(range(3), key=lambda k: abs(n[k]))] = 1
    radial = turning.cross(n, ref)
    wire = BRepBuilderAPI_MakePolygon()
    for z, radius in contour:
        p = turning.offset(turning.offset(o, n, z), radial, radius)
        wire.Add(gp_Pnt(*p))
    wire.Close()
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakeRevol(face, gp_Ax1(gp_Pnt(*o), gp_Dir(*n)), tau).Shape()


def verify(source, spec, output=None):
    v = spec["values"]
    part = rebuild(spec)
    if "DEPTH" not in v:
        return turning_proof.compare(source, part, output)
    model = solid._read_step(source)
    if output:
        if output.resolve() == source.resolve():
            raise ValueError("Cannot overwrite input")
        solid._write_step(output, part)
        part = solid._read_step(output)
    # Coincident cone poles cause OCCT orientation warnings. Compare the complements
    # exactly and charge the ENTIRE clipping cylinder to the symmetric difference.
    tip = v["LENGTH"] - v["DEPTH"] - v["BORE_D"] / 2 / tan(radians(spec["angle"] / 2))
    point = turning.offset(spec["origin"], spec["axis"], tip - 0.01)
    axis = gp_Ax2(gp_Pnt(*point), gp_Dir(*spec["axis"]))
    radius, height = 0.005, 0.02
    bound = pi * radius**2 * height
    clip = BRepPrimAPI_MakeCylinder(axis, radius, height).Shape()
    left, right = [
        solid._single_solid(solid._boolean(BOPAlgo_CUT, m, clip)) for m in (model, part)
    ]
    a, b, c, d = map(solid._volume, (model, part, left, right))
    missing = solid._difference_volume(left, right)
    extra = solid._difference_volume(right, left)
    common = solid._volume(
        solid._single_solid(solid._boolean(BOPAlgo_COMMON, left, right))
    )
    upper = missing + extra + bound
    if max(
        upper, abs(a - b), abs(common + missing - c), abs(common + extra - d)
    ) > solid.VOLUME_TOL_MM3 or not all(
        -1e-7 <= loss <= bound + 1e-7 for loss in (a - c, b - d)
    ):
        raise ValueError("Reconstructed drill profile differs from STEP")
    return {
        "source_volume_mm3": a,
        "rebuilt_volume_mm3": b,
        "symmetric_difference_mm3": upper,
        "difference_is_upper_bound": True,
        "tip_bound_mm3": bound,
        "complement_difference_mm3": missing + extra,
    }


if __name__ == "__main__":
    source, folder = map(Path, sys.argv[1:])
    result = verify(
        source,
        json.loads((folder / "displayed.json").read_bytes()),
        folder / "rebuilt.step",
    )
    (folder / "rebuild.json").write_text(
        json.dumps(result, allow_nan=False), encoding="utf8"
    )
