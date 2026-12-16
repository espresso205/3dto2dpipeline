"""Independent STEP measurements and offline checks of native topology."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE
from OCP.TopoDS import TopoDS_Shell

from case_tools.nx75_demo import measure
from case_tools.nx75_demo.plate import plate, write_step

CASES = Path(__file__).resolve().parents[1] / "cases"
PLATE = CASES / "nx75-occt-plate/plate-occt.step"


class SourceGeometry(unittest.TestCase):
    def test_round_stock_requires_two_opposed_planar_ends(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "shaft.step"
            write_step(path, BRepPrimAPI_MakeCylinder(6, 36).Shape())
            stock = measure.measure(path)["round_stock"]
            self.assertAlmostEqual(stock["length_mm"], 36)
            self.assertAlmostEqual(stock["diameter_mm"], 12)
            self.assertNotIn("round_stock", measure.measure(PLATE))

    def test_full_kp08_screen_preserves_both_known_interferences(self):
        report = measure.measure()["interference"]
        self.assertEqual(report["pairs"], 595)
        self.assertEqual(report["separated"] + report["boolean_checks"], 595)
        pairs = {tuple(r["solid_indices"]): r["volume_mm3"] for r in report["overlaps"]}
        for index in (32, 33):
            self.assertAlmostEqual(pairs[31, index], 13.803187, places=5)

    def test_polygonal_plate_has_support_vertices_for_rotated_views(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "reverse.step"
            write_step(path, plate(reverse=True))
            facts = measure.measure(path)
            corners = facts["support_vertices_mm"]
            self.assertIn([44, 26, 8], corners)
            self.assertIn([0, 0, 0], corners)

    def test_periodic_cylinders_are_witnessed_twice_on_the_same_face(self):
        step = measure.measure(PLATE)
        self.assertTrue(step["closed_solid"])
        walls = sorted(step["cylinders"], key=lambda c: c["diameter_mm"])
        self.assertEqual([c["diameter_mm"] for c in walls], [4, 5])
        self.assertEqual(sorted(walls[0]["seam_mm"]), [[34, 18, 3], [34, 18, 8]])
        self.assertEqual(sorted(walls[1]["seam_mm"]), [[12.5, 8, 0], [12.5, 8, 8]])

    def test_box_missing_one_face_is_open(self):
        box = BRepPrimAPI_MakeBox(44, 26, 8).Shape()
        shell = TopoDS_Shell()
        builder = BRep_Builder()
        builder.MakeShell(shell)
        for face in list(measure.explore(box, TopAbs_FACE))[1:]:
            builder.Add(shell, face)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "open.step"
            writer = STEPControl_Writer()
            self.assertEqual(writer.Transfer(shell, STEPControl_AsIs), IFSelect_RetDone)
            self.assertEqual(writer.Write(str(path)), IFSelect_RetDone)
            self.assertFalse(measure.measure(path)["closed_solid"])
