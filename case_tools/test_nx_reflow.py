"""The planner must keep nominal values, anchors and text size intact."""

import unittest

from case_tools.nx75_demo import reflow


class Reflow(unittest.TestCase):
    def test_two_labels_and_title_band(self):
        rows = [
            {"id": k, "x_mm": 120, "y_mm": 100, "text_box_mm": [115, 98, 10, 4]}
            for k in "AB"
        ]
        layout = {"bounds": [25, 68, 415, 292], "leaders": {}, "notes": []}
        self.assertTrue(reflow.inspect(rows, layout))
        changes = reflow.solve(rows, layout, {"A": "horizontal", "B": "horizontal"})
        self.assertEqual(len(changes), 1)
        moved = reflow.displaced(rows, changes)
        self.assertFalse(reflow.inspect(moved, layout))
        self.assertEqual(moved[0]["text_box_mm"][2:], [10, 4])
        self.assertEqual(rows[0]["y_mm"], 100)
        self.assertTrue(
            reflow.inspect(reflow.displaced(moved, {"A": [0, -65]}), layout)
        )

    def test_leaders_crossing(self):
        rows = [
            {"id": k, "x_mm": x, "y_mm": 100, "text_box_mm": [x - 5, 102, 10, 4]}
            for k, x in [("A", 160), ("B", 130)]
        ]
        layout = {
            "bounds": [25, 68, 415, 292],
            "leaders": {"A": [130, 80], "B": [160, 80]},
            "notes": [],
        }
        self.assertIn("leader_crossing", [r[0] for r in reflow.inspect(rows, layout)])
