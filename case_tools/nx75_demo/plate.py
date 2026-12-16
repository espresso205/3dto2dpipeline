"""Make the OCCT plate or a small suite of known STEP boundary cases."""

import argparse
from math import radians
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shell


def plate(reverse=False, counterbore=False):
    solid = BRepPrimAPI_MakeBox(44, 26, 8).Shape()
    cuts = [(10, 8, -1, 9, 5), (32, 18, -1, 5, 4) if reverse else (32, 18, 3, 9, 4)]
    if counterbore:
        cuts.append((10, 8, 6, 9, 9))
    for x, y, low, high, diameter in cuts:
        axis = gp_Ax2(gp_Pnt(x, y, low), gp_Dir(0, 0, 1))
        tool = BRepPrimAPI_MakeCylinder(axis, diameter / 2, high - low).Shape()
        solid = BRepAlgoAPI_Cut(solid, tool).Shape()
    return solid


def write_step(path, *shapes):
    if path.exists():
        raise FileExistsError(path)
    writer = STEPControl_Writer()
    for shape in shapes:
        if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone:
            raise RuntimeError("Cannot transfer fixture")
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Cannot export plate fixture")


def make(path):
    write_step(path, plate())


def suite(folder):
    folder.mkdir(parents=True)
    make(folder / "plate.step")
    write_step(folder / "reverse.step", plate(reverse=True))
    write_step(folder / "counterbore.step", plate(counterbore=True))
    transform = gp_Trsf()
    transform.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(1, 2, 3)), radians(31))
    transform.SetTranslationPart(gp_Vec(13, -5, 9))
    tilted = BRepBuilderAPI_Transform(plate(), transform, True).Shape()
    write_step(folder / "rotated.step", tilted)
    write_step(folder / "shaft.step", BRepPrimAPI_MakeCylinder(6, 36).Shape())
    box = BRepPrimAPI_MakeBox(44, 26, 8).Shape()
    write_step(
        folder / "multi.step",
        box,
        BRepPrimAPI_MakeBox(gp_Pnt(60, 0, 0), 3, 4, 5).Shape(),
    )
    shell = TopoDS_Shell()
    builder = BRep_Builder()
    builder.MakeShell(shell)
    faces = TopExp_Explorer(box, TopAbs_FACE)
    faces.Next()
    while faces.More():
        builder.Add(shell, faces.Current())
        faces.Next()
    write_step(folder / "open.step", shell)
    (folder / "damaged.step").write_bytes((folder / "plate.step").read_bytes()[:1200])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", action="store_true", help="Create a new fixture directory"
    )
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    (suite if args.suite else make)(args.path)
