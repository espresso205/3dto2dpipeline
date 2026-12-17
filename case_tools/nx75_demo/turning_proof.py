"""Build journals only from displayed values and compare both Boolean differences."""

import json
import sys
from pathlib import Path

from OCP.BOPAlgo import BOPAlgo_COMMON, BOPAlgo_FUSE
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from . import block_proof as solid
from .turning import offset


def rebuild(spec):
    axis = spec["axis"]
    p = spec["origin"]

    def cylinder(start, d, l):
        if d <= 0 or l <= 0:
            raise ValueError("Invalid journal")
        return BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(*start), gp_Dir(*axis)), d / 2, l
        ).Shape()

    result = None
    for d, l in zip(spec["diameters"], spec["lengths"], strict=True):
        journal = cylinder(p, d, l)
        result = (
            journal
            if result is None
            else solid._single_solid(solid._boolean(BOPAlgo_FUSE, result, journal))
        )
        p = offset(p, axis, l)
    if spec["bore"]:
        result = solid._cut(
            result,
            cylinder(
                offset(spec["origin"], axis, -1), spec["bore"], sum(spec["lengths"]) + 2
            ),
        )
    return result


def fixture(path, spec):
    solid._write_step(path, rebuild(spec))


def verify(source, spec, output=None):
    return compare(source, rebuild(spec), output)


def compare(source, part, output):
    model = solid._read_step(source)
    if output:
        if output.resolve() == source.resolve():
            raise ValueError("Cannot overwrite input")
        solid._write_step(output, part)
        part = solid._read_step(output)
    a, b = map(solid._volume, (model, part))
    missing = solid._difference_volume(model, part)
    extra = solid._difference_volume(part, model)
    common = solid._volume(
        solid._single_solid(solid._boolean(BOPAlgo_COMMON, model, part))
    )
    if (
        max(
            abs(a - b),
            missing + extra,
            abs(common + missing - a),
            abs(common + extra - b),
        )
        > solid.VOLUME_TOL_MM3
    ):
        raise ValueError("Rebuilt solid differs from STEP")
    return {
        "source_volume_mm3": a,
        "rebuilt_volume_mm3": b,
        "symmetric_difference_mm3": missing + extra,
    }


if __name__ == "__main__":
    source, folder = map(Path, sys.argv[1:])
    spec = json.loads((folder / "displayed.json").read_bytes())
    result = verify(source, spec, folder / "rebuilt.step")
    (folder / "rebuild.json").write_text(
        json.dumps(result, allow_nan=False), encoding="utf8"
    )
