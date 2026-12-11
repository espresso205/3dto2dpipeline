"""Checks the actual DXF that the reconstruction candidate receives."""
import math
import os
import unittest
from pathlib import Path

import ezdxf

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "cases/nema17-r03/public/Q01/drawing.dxf"


class DeliveredDrawing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = ezdxf.readfile(Path(os.environ.get("CASE_DXF", DEFAULT)))
        cls.dims = list(cls.doc.modelspace().query("DIMENSION"))

    def test_both_diameters_are_measurable_in_the_delivered_drawing(self):
        sizes = [round(d.get_measurement(), 5) for d in self.dims if d.dimtype == 3]
        for required in (4.0, 22.5):
            with self.subTest(required=required):
                self.assertIn(required, sizes)

    def test_offset_bores_are_located_from_their_datum(self):
        sizes = [d.get_measurement() for d in self.dims if d.dimtype in (0, 1)]
        for required in (9.5, 13.35, 28.75, 31.0):
            with self.subTest(required=required):
                self.assertTrue(any(math.isclose(v, required, abs_tol=1e-6) for v in sizes), required)

