"""Independent OCCT polygon sweep from the decoded axes and labelled chain."""

import json
import sys
from pathlib import Path

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec

from . import block_proof as solid
from . import prism, turning_proof


def rebuild(spec):
    poly = BRepBuilderAPI_MakePolygon()
    for x, y in spec["loop"]:
        poly.Add(gp_Pnt(*prism.world(spec, x, y, 0)))
    poly.Close()
    n = spec["axes"][2]
    t = spec["thickness"]
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    part = BRepPrimAPI_MakePrism(face, gp_Vec(*n) * t).Shape()
    for x, y, d in spec["bores"]:
        axis = gp_Ax2(gp_Pnt(*prism.world(spec, x, y, -1)), gp_Dir(*n))
        part = solid._cut(part, BRepPrimAPI_MakeCylinder(axis, d / 2, t + 2).Shape())
    return part


def fixture(path, spec):
    solid._write_step(path, rebuild(spec))


def verify(source, spec, output=None):
    return turning_proof.compare(source, rebuild(spec), output)


if __name__ == "__main__":
    source, folder = map(Path, sys.argv[1:])
    spec = json.loads((folder / "displayed.json").read_bytes())
    result = verify(source, spec, folder / "rebuilt.step")
    (folder / "rebuild.json").write_text(
        json.dumps(result, allow_nan=False), encoding="utf8"
    )
