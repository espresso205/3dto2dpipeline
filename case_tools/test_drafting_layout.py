"""A third same-view callout should fit on the original view with its neighbours."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from simplecadapi._cpp._native import _occt as occ
from case_tools.compare_step import describe
from cad_pipeline.engineering import part_document


class FeatureLayout(unittest.TestCase):
    def test_grooved_ring_delivers_its_complete_meridian_on_one_sheet(self):
        # A circular raceway intersects the bore of a plain ring.
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeTorus
        from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir
        from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
        from case_tools.compare_step import read_step
        ring = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(11, 7).Shape(), BRepPrimAPI_MakeCylinder(9, 7).Shape()).Shape()
        groove_axis = gp_Ax2(gp_Pnt(0, 0, 3.5), gp_Dir(0, 0, 1))
        cutter = BRepPrimAPI_MakeTorus(groove_axis, 7.5, 2).Shape()
        with TemporaryDirectory() as temp:
            source = Path(temp) / "race.step"
            writer = STEPControl_Writer()
            writer.Transfer(BRepAlgoAPI_Cut(ring, cutter).Shape(), STEPControl_AsIs)
            writer.Write(str(source))
            ring = read_step(source)
            facts = describe(ring, "raceway")
            doc = part_document(ring, facts, "P001", Path(temp), "ring")
        self.assertEqual(len(doc["sheets"]), 1)
        self.assertFalse(facts["unbound_surfaces"])
        arcs = [a for a in doc["annotations"] if a["label"] == "母线圆弧"]
        self.assertTrue(arcs)
        self.assertTrue(all(abs(a["values_mm"][-1] - 2) < 0.001 for a in arcs))

    def test_three_through_bores_share_overview(self):
        shape = occ.BRepPrimAPI_MakeBox(80, 35, 5).Shape()
        for x in (12, 40, 68):
            axis = occ.gp_Ax2(occ.gp_Pnt(x, 17.5, -1), occ.gp_Dir(0, 0, 1))
            shape = occ.BRepAlgoAPI_Cut(shape, occ.BRepPrimAPI_MakeCylinder(axis, 3, 7).Shape()).Shape()
        with TemporaryDirectory() as temp:
            doc = part_document(shape, describe(shape, 'three holes'), 'P001', Path(temp), 'plate')
        self.assertEqual(len(doc['sheets']), 1)
        self.assertEqual([n['page'] for n in doc['annotations'] if n['kind'] == 'bore'], [1, 1, 1])
