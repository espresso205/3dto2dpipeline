"""Replay published R5 receipts and challenge independent checks off the NX host."""

import unittest
from pathlib import Path

from cad_pipeline import NX_RECIPE, nx_features, nx_rules
from cad_pipeline.nx_audit import read, reconcile
from cad_pipeline.storage import check_drawing, digest
from case_tools.nx75_demo import details
from case_tools.nx75_demo.measure import measure

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases/nx75-direct"


def inputs(name):
    return [
        read(CASES / name / (n + ".json"))
        for n in ("step", "quiddity", "draftwright", "nx-check")
    ]


class SourceRequirements(unittest.TestCase):
    def test_public_replays(self):
        for name, count in (("advanced", 30), ("shaft", 11), ("prism", 14)):
            with self.subTest(name=name):
                folder = CASES / name
                check_drawing(folder, digest(CASES / (name + ".step")), NX_RECIPE)
                step, q, draft, native = inputs(name)
                intent = nx_features.inventory(step, q, draft)
                self.assertEqual(intent, read(folder / "intent.json"))
                self.assertEqual(
                    {f["id"] for f in step["topology"]["faces"]},
                    {f for n in intent["features"] for f in n["faces"]},
                )
                self.assertEqual(len(native["sheets"]), 1)
                self.assertEqual(len(native["dimensions"]), count)
                self.assertLessEqual(
                    native["reconstruction"]["symmetric_difference_mm3"], 1e-4
                )
                layout = nx_rules.placement(native)
                self.assertEqual(layout["remaining"], 0)
                if name != "shaft":
                    self.assertGreater(layout["initial"], 0)
                    self.assertTrue(layout["moved"])
                rows, _ = reconcile(step, q, native)
                result = nx_features.coverage(step, intent, native, rows)
                self.assertEqual(result["mode"], "solid_verified")
                # A perfect match on all surviving labels cannot cover a missing dimension.
                result = nx_features.coverage(step, intent, native, rows[1:])
                self.assertEqual(result["mode"], "partial")
                self.assertGreater(result["unresolved"], 0)

    def test_wrong_face_still_has_the_right_value(self):
        step, q, draft, native = inputs("advanced")
        intent = nx_features.inventory(step, q, draft)
        d = next(r for r in native["dimensions"] if r["id"] == "H1_D")
        d["association_witnesses"][0]["view"] = "IX75_FRONT"
        with self.assertRaisesRegex(ValueError, "entry view"):
            nx_rules.check_anchors(step, intent, native)

    def test_same_centre_and_different_diameters_are_valid(self):
        step, q, draft, native = inputs("shaft")
        intent = nx_features.inventory(step, q, draft)
        nx_rules.check_anchors(step, intent, native)
        d = next(r for r in native["dimensions"] if r["id"] == "AXIAL_BORE")
        d["actual_mm"] = 24
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            nx_rules.check_anchors(step, intent, native)

    def test_reject_false_zero_conflict_claim(self):
        *_, native = inputs("advanced")
        native["placement"]["selected"] = 0
        with self.assertRaises(ValueError):
            nx_rules.placement(native)

    def test_nema_slot_order_and_remaining_profiles(self):
        step = measure(ROOT / "docs/sample/nema17.step")
        slots = details.slots(step)
        self.assertEqual(len(slots), 2)
        self.assertFalse(set(slots[0]["faces"]) & set(slots[1]["faces"]))
        self.assertEqual(
            {r["id"]: r["value"] for r in details.candidates(step)},
            {
                "BASE_WALL": 3,
                "SIDE_WALL": 3,
                "SLOT_X": 10,
                "SLOT_Y1": 10,
                "SLOT_Y2": 30,
                "SLOT_WIDTH": 4,
                "SLOT_PITCH": 30,
            },
        )
        step["topology"]["faces"].reverse()
        self.assertEqual(slots, details.slots(step))
