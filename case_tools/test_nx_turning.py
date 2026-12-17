"""Exercise the general coaxial path with and without a through bore."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from case_tools.nx75_demo import turning, turning_proof
from case_tools.nx75_demo.measure import measure

SAMPLE = {
    "origin": [15.0, -9.0, -38.0],
    "axis": [0.0, 0.0, 1.0],
    "lengths": [24.0, 20.0, 16.0, 30.0, 20.0],
    "diameters": [24.0, 32.0, 48.0, 36.0, 22.0],
    "bore": 12.0,
}


class Turning(unittest.TestCase):
    def test_reconstruct_translated_or_rotated(self):
        with TemporaryDirectory() as d:
            source = Path(d) / "turned.step"
            for axis, bore in (([0.0, 0.0, 1.0], 12.0), ([0.6, 0.8, 0.0], 0.0)):
                data = dict(SAMPLE, axis=axis, bore=bore)
                turning_proof.fixture(source, data)
                step = measure(source)
                spec = turning.recognize(step)
                self.assertIsNotNone(spec)
                dims = [
                    {"id": k, "actual_mm": v, "decimal_places": 2}
                    for k, v in turning.values(spec).items()
                ]
                self.assertEqual(len(dims), 10 + int(bool(bore)))
                result = turning_proof.verify(source, turning.decode(spec, dims))
                self.assertLessEqual(result["symmetric_difference_mm3"], 1e-4)
                dims[1]["actual_mm"] += 0.02
                with self.assertRaises(ValueError):
                    turning_proof.verify(source, turning.decode(spec, dims))
                other = copy.deepcopy(step)
                other["cylinders"][0]["rim_centers_mm"][0] = [15, 50, 2]
                self.assertIsNone(turning.recognize(other))
                step["volume_sum_mm3"] += 1
                self.assertIsNone(turning.recognize(step))

    def test_broken_chain_not_deduced_from_source(self):
        with self.assertRaises((KeyError, ValueError)):
            turning.decode(SAMPLE, [])
