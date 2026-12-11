"""Black-box regression for the independent STEP verifier. All inputs are synthetic."""

import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from simplecadapi._cpp._native import _occt as occ


ENTRY = Path(__file__).with_name("compare_step.py")
HOLE_VOLUME = math.pi * 0.25**2 * 2


def plate(x=0, hole=4, split=False):
    def slab(start, length):
        return occ.BRepPrimAPI_MakeBox(occ.gp_Pnt(start, 0, 0), length, 8, 2).Shape()

    if split:
        base = occ.BRepAlgoAPI_Fuse(slab(x, 5), slab(x + 5, 5)).Shape()
    else:
        base = slab(x, 10)
    if hole is None:
        return base
    axis = occ.gp_Ax2(occ.gp_Pnt(x + hole, 3, -1), occ.gp_Dir(0, 0, 1))
    drill = occ.BRepPrimAPI_MakeCylinder(axis, 0.25, 4).Shape()
    return occ.BRepAlgoAPI_Cut(base, drill).Shape()


class CompareStepTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def write_step(self, name, shape):
        path = self.folder / name
        writer = occ.STEPControl_Writer()
        self.assertEqual(writer.Transfer(shape, occ.STEPControl_AsIs), occ.IFSelect_RetDone)
        self.assertEqual(writer.Write(str(path)), occ.IFSelect_RetDone)
        return path

    def compare(self, reference, candidate, expected_code, *args):
        output = self.folder / "comparison.json"
        output.unlink(missing_ok=True)
        result = subprocess.run(
            [sys.executable, "-B", str(ENTRY), str(reference), str(candidate),
             "--output", str(output), *args],
            capture_output=True, text=True, timeout=90,
        )
        self.assertTrue(output.is_file(), result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result.returncode, expected_code, report)
        return report

    def test_different_face_partition_and_documented_datum(self):
        ref = self.write_step("reference.step", plate(x=-47))
        cand = self.write_step("candidate.step", plate(split=True))
        unaligned = self.compare(ref, cand, 1)
        self.assertEqual(unaligned["boolean"]["iou"], 0)
        report = self.compare(ref, cand, 0, "--translate-candidate", "-47", "0", "0")
        self.assertEqual(report["status"], "match")
        self.assertNotEqual(report["reference"]["faces"], report["candidate"]["faces"])
        self.assertEqual(report["candidate"]["solids"], 1)
        self.assertTrue(report["candidate"]["shells_closed"])
        self.assertAlmostEqual(report["reference"]["volume_mm3"], 160 - HOLE_VOLUME)
        self.assertAlmostEqual(report["boolean"]["iou"], 1)
        for direction in report["surface"].values():
            self.assertGreater(direction["samples"], 0)
            self.assertLess(direction["max_mm"], 1e-7)

    def test_missing_hole(self):
        ref = self.write_step("reference.step", plate())
        cand = self.write_step("plain.step", plate(hole=None))
        report = self.compare(ref, cand, 1)
        self.assertAlmostEqual(report["boolean"]["candidate_only_mm3"], HOLE_VOLUME)
        self.assertAlmostEqual(report["boolean"]["reference_only_mm3"], 0)
        self.assertAlmostEqual(report["surface"]["reference_to_candidate"]["max_mm"], 1)

    def test_shifted_hole_equal_global_volume_and_bounds(self):
        ref = self.write_step("reference.step", plate())
        cand = self.write_step("shifted.step", plate(hole=6))
        report = self.compare(ref, cand, 1)
        self.assertEqual(report["status"], "mismatch")
        self.assertEqual(report["reference"]["bounds_mm"], report["candidate"]["bounds_mm"])
        self.assertAlmostEqual(report["reference"]["volume_mm3"], report["candidate"]["volume_mm3"])
        for name in ("reference_only_mm3", "candidate_only_mm3"):
            self.assertAlmostEqual(report["boolean"][name], HOLE_VOLUME)
        for direction in report["surface"].values():
            self.assertAlmostEqual(direction["max_mm"], 1)

    def test_surface_only_step_and_unreadable_step(self):
        ref = self.write_step("reference.step", plate())
        face = occ.TopExp_Explorer(plate(), occ.TopAbs_FACE).Current()
        surface = self.write_step("surface.step", face)
        for candidate in (surface, self.folder / "absent.step"):
            with self.subTest(candidate=candidate):
                report = self.compare(ref, candidate, 2)
                self.assertEqual(report["status"], "error")
                self.assertTrue(report["error"])

    def test_unfinished_boolean_and_inconsistent_partition_are_errors(self):
        # Exercise the native failure path and the independent mass-balance guard.
        if __package__:
            from .compare_step import boolean_volume, compare_volumes
        else:
            from compare_step import boolean_volume, compare_volumes

        box = plate(hole=None)
        with self.assertRaisesRegex(ValueError, "Boolean did not complete"):
            boolean_volume(occ.BRepAlgoAPI_Cut, box, occ.TopoDS_Shape(), "invalid cut")
        with self.assertRaisesRegex(ValueError, "partition disagrees"):
            compare_volumes(box, box, 160, 150, 1e-6)


if __name__ == "__main__":
    unittest.main()
