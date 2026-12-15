"""Generate an independent test plate with a plain through hole and a flat blind hole."""

import sys
from pathlib import Path

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer


def make(path):
    if path.exists():
        raise FileExistsError(path)
    solid = BRepPrimAPI_MakeBox(44, 26, 8).Shape()
    for x, y, z, diameter in [(10, 8, -1, 5), (32, 18, 3, 4)]:
        axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1))
        tool = BRepPrimAPI_MakeCylinder(axis, diameter / 2, 9 - z).Shape()
        solid = BRepAlgoAPI_Cut(solid, tool).Shape()
    writer = STEPControl_Writer()
    if (
        writer.Transfer(solid, STEPControl_AsIs) != IFSelect_RetDone
        or writer.Write(str(path)) != IFSelect_RetDone
    ):
        raise RuntimeError("Cannot export plate fixture")


if __name__ == "__main__":
    make(Path(sys.argv[1]))
