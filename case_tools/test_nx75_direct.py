"""Dimension coverage and off-host checks for direct annotation."""

import json
import unittest
from pathlib import Path

from case_tools.nx75_demo import clamp_sheet

ROOT = Path(__file__).resolve().parents[1]
DIRECT = ROOT / "cases/nx75-direct"


def sample_profile():
    return {
        "source_sha256": clamp_sheet.SOURCE,
        "length": 1200,
        "width": 60,
        "thickness": 4,
        "gap": 0.1,
        "first": 100,
        "last": 110,
        "min_gap": 0.05,
        "height": 52,
        "stations": [
            [100 + 110 * i + i % 2 * 0.01, 22, 100 + 110 * i, 26] for i in range(10)
        ],
        "control_points": [349, 350, 350, 349],
        "reconstruction": {
            "closed_solids": 2,
            "samples": 32776,
            "max_deviation_mm": 0,
            "source_volume_mm3": 500000,
            "rebuilt_volume_mm3": 500000,
        },
    }


def sample_step():
    return {
        "source_sha256": clamp_sheet.SOURCE,
        "clamp": sample_profile(),
        "solids": 2,
        "body_bounds_mm": [
            [0, -30, -26, 1200, 30, -0.025],
            [0, -30, 0.025, 1200, 30, 26],
        ],
    }


class DirectDimensions(unittest.TestCase):
    def test_seat_chain_preserves_measured_pitches(self):
        p = sample_profile()
        vals = clamp_sheet.direct_values(p)
        self.assertAlmostEqual(vals["FIRST"], p["first"])
        self.assertAlmostEqual(
            sum(vals[f"PITCH_{i}"] for i in range(1, 10)) + p["first"],
            p["stations"][-1][0],
        )
        self.assertNotEqual(vals["PITCH_1"], vals["PITCH_2"])
        self.assertAlmostEqual(vals["HEIGHT"], p["height"])
        self.assertAlmostEqual(vals["MIN_CLEAR"], p["min_gap"])

    def test_full_article_from_visible_dimensions_and_reject_altered_geometry(self):
        from cad_pipeline import NX_RECIPE
        from cad_pipeline.nx_audit import reconcile
        from cad_pipeline.storage import check_drawing, digest
        from case_tools.nx75_demo import block, block_proof

        source = DIRECT / "flange.step"
        folder = DIRECT / "flange"
        check_drawing(folder, digest(source), NX_RECIPE)
        step, q, native = [
            json.loads((folder / (k + ".json")).read_bytes())
            for k in ("step", "quiddity", "nx-check")
        ]
        spec = block.feature_spec(step, q)
        self.assertEqual(len(native["dimensions"]), 19)
        self.assertEqual(len(native["sheets"]), 1)
        self.assertFalse(
            any(n["id"].startswith(("R02_BORE_", "R02_TABLE")) for n in native["notes"])
        )
        spec = block.decode(spec, native["dimensions"])
        self.assertLessEqual(
            block_proof.verify(source, spec)["symmetric_difference_mm3"], 1e-4
        )
        row = next(d for d in native["dimensions"] if d["id"] == "H1_CB")
        row["before_text"] = ["2X "]
        with self.assertRaisesRegex(ValueError, "repeat count"):
            reconcile(step, q, native)
        row["before_text"] = ["4X "]
        native["dimensions"].pop()
        with self.assertRaisesRegex(ValueError, "Incomplete plate"):
            reconcile(step, q, native)

    def test_old_recipe_cannot_accidentally_launch_interx(self):
        from cad_pipeline import NX_R3, batch

        with self.assertRaisesRegex(ValueError, "历史配方"):
            batch.worker(["--check"], 5, recipe=NX_R3)
