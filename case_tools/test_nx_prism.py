"""Verify nonrectangular, translated profiles with re-entrant corners."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from case_tools.nx75_demo import prism, prism_proof
from case_tools.nx75_demo.measure import measure

EXAMPLE = {
    "origin": [14, -5, 23],
    "axes": [[0.6, 0.8, 0], [-0.64, 0.48, 0.6], [0.48, -0.36, 0.8]],
    "thickness": 12,
    "loop": [
        [0, 0],
        [120, 0],
        [120, 36],
        [90, 36],
        [90, 72],
        [54, 72],
        [54, 54],
        [18, 54],
        [0, 36],
    ],
    "bores": [[18, 18, 8], [54, 18, 12], [90, 18, 8], [72, 54, 8]],
}


class Prisms(unittest.TestCase):
    def test_readback_loop(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "irregular.step"
            prism_proof.fixture(path, EXAMPLE)
            step = measure(path)
            spec = prism.recognize(step)
            dims = [
                {"id": k, "decimal_places": 2, "actual_mm": v}
                for k, v in prism.values(spec).items()
            ]
            self.assertEqual(len(spec["bores"]), 4)
            self.assertEqual(len(spec["loop"]), 9)
            proof = prism_proof.verify(path, prism.decode(spec, dims))
            self.assertLessEqual(proof["symmetric_difference_mm3"], 1e-4)
            dims[-1]["actual_mm"] += 1
            with self.assertRaises(ValueError):
                prism_proof.verify(path, prism.decode(spec, dims))
            step["volume_sum_mm3"] -= 2
            self.assertIsNone(prism.recognize(step))
