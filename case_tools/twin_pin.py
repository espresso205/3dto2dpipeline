"""Analytic assembly fixture. A 42 x 20 x 5 base and two Ø6 x 12 pins seated on its top."""

from simplecadapi._cpp._native import _occt as occ
from .calibration import cylinder


def assembly(second_x=33, reverse=False):
    solids = [
        occ.BRepPrimAPI_MakeBox(42.0, 20.0, 5.0).Shape(),
        cylinder(8, 10, 5, 3, 12),
        cylinder(second_x, 10, 5, 3, 12),
    ]
    compound = occ.TopoDS_Compound()
    builder = occ.BRep_Builder()
    builder.MakeCompound(compound)
    for part in reversed(solids) if reverse else solids:
        builder.Add(compound, part)
    return compound
