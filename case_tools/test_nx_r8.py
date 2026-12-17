"""R8 projection and dimensioning regression checks."""

import json
import unittest
from copy import deepcopy
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from case_tools.nx75_demo import on_view, reflow


class OnView(unittest.TestCase):
    def test_oblique_slot_tangency(self):
        path = [[3, -4, -4, -3, 5], [-3, 4], [13, 16, 20, 15, 5], [19, 8]]
        self.assertEqual(on_view.slot(path), ([[0, 0], [16, 12]], 5))
        # Both straight edges have the expected length, but the wrong
        # direction at the caps. They are not tangent.
        path = [[0, -5, -5, 0, 5], [0, 5], [16, 17, 21, 12, 5], [16, 7]]
        self.assertIsNone(on_view.slot(path))

    def test_sloped_datum_trim(self):
        points = [[0, 80], [256, 0], [4.907277115, 49.041547438], [0, 56.330997911]]
        self.assertEqual(list(on_view.oblique_chamfers(points)), [(2, 3, 50, 5)])
        self.assertEqual(list(on_view.oblique_chamfers(points[::-1])), [(1, 0, 50, 5)])
        points[2][0] += 0.0001
        self.assertFalse(list(on_view.oblique_chamfers(points)))

    def test_delivery_and_returned_annotations(self):
        from cad_pipeline import NX_R8
        from cad_pipeline.storage import check_drawing

        base = Path(__file__).resolve().parents[1] / "cases/benchcad-t5-nx75/r8"
        data = json.loads((base / "verification.json").read_bytes())
        self.assertEqual(
            {r["part"] for r in data}, {"assembly", *[f"{i:02}" for i in range(1, 22)]}
        )
        with TemporaryDirectory() as tmp, ZipFile(base / "nx75-r8.zip") as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(json.loads(archive.read("verification.json")), data)
            for row in data:
                n = row["part"]
                with self.subTest(part=n):
                    category = (
                        "assembly"
                        if n == "assembly"
                        else "partial"
                        if n in ("07", "09")
                        else "pending"
                        if n in ("01", "02", "14", "17")
                        else "verified"
                    )
                    self.assertEqual(category, row["category"])
                    key = (
                        "BenchCAD-T5-cutting-assembly"
                        if n == "assembly"
                        else "part_" + n
                    )
                    prefix = category + "/" + key + "/"
                    folder = Path(tmp) / n
                    folder.mkdir()
                    for name in archive.namelist():
                        if name.startswith(prefix):
                            (folder / Path(name).name).write_bytes(archive.read(name))
                    check_drawing(folder, row["source_sha256"], NX_R8)
                    report, native, step = [
                        json.loads((folder / f).read_bytes())
                        for f in ("upstream-review.json", "nx-check.json", "step.json")
                    ]
                    self.assertEqual(
                        report["mechanical_checks_passed"], category == "verified"
                    )
                    self.assertEqual(row["dimensions"], report["dimension_count"])
                    self.assertEqual(report["coordinate_rows"], 0)
                    self.assertEqual(report["layout_check"]["remaining"], 0)
                    self.assertFalse(native.get("review_table"))
                    self.assertFalse(report["questions"])
                    self.assertFalse(
                        any(
                            t["id"].startswith(("R02_CELL", "R02_WALL", "R02_TABLE"))
                            for t in native.get("notes", [])
                        )
                    )
                    if n == "09":
                        self.assertEqual(len(step["partial_bores"]["holes"]), 12)
                        self.assertGreaterEqual(row["dimensions"], 21)
                    if n == "14":
                        self.assertEqual(len(step["coordinate_spec"]["holes"]), 33)
                        self.assertEqual(len(step["coordinate_spec"]["windows"]), 8)
                    if category == "pending":
                        self.assertGreater(row["volume_delta_mm3"], 1e-4)
                    notes = [
                        t for t in native.get("notes", []) if "leader_paper_mm" in t
                    ]
                    self.assertEqual(len(notes), row["leaders"])
                    boxes = [
                        [
                            t["x_mm"],
                            t["y_mm"] - 4,
                            t["x_mm"] + 3.5 * len(t["text"][0]),
                            t["y_mm"] + 1,
                        ]
                        for t in notes
                    ]
                    for a, b in combinations(boxes, 2):
                        self.assertGreaterEqual(reflow.gap(a, b), 1.5)
                    if n == "16":
                        self.check_mutations(step, native)

    def check_mutations(self, step, native):
        for kind in (
            "depth",
            "qty",
            "tip",
            "note",
            "plane",
            "station",
            "duplicate",
            "table",
        ):
            with self.subTest(mutation=kind):
                bad = deepcopy(native)
                diameter = next(
                    d
                    for d in bad["dimensions"]
                    if d["before_text"] and d["id"].startswith("DIA_")
                )
                linear = next(
                    d for d in bad["dimensions"] if d["id"].startswith("HOLE_")
                )
                tip = next(t for t in bad["notes"] if "leader_paper_mm" in t)
                if kind == "depth":
                    diameter["after_text"] = [" DP99"]
                elif kind == "qty":
                    diameter["before_text"] = ["100X "]
                elif kind == "tip":
                    tip["leader_paper_mm"][0][0] += 1
                elif kind == "note":
                    tip["text"] = ["C9"]
                elif kind == "plane":
                    linear["association_witnesses"][0]["view"] = "IX75_ISO"
                elif kind == "station":
                    linear["actual_mm"] += 1
                elif kind == "duplicate":
                    bad["dimensions"].append(diameter)
                else:
                    bad["notes"].append({"id": "R02_CELL_1", "text": ["9"]})
                with self.assertRaises(ValueError):
                    on_view.readback(step, bad)

    def test_identical_countersinks_share_a_leader_on_the_correct_side(self):
        spec = {
            "size": [55, 45, 12],
            "loops": {},
            "holes": [],
            "windows": [],
            "rounds": [
                {
                    "axis": "Z",
                    "operation": "cut",
                    "start": [x, 10, 10],
                    "d1": 4,
                    "d2": 8,
                    "length": 2,
                }
                for x in (5, 22, 40)
            ]
            + [
                {
                    "axis": "Z",
                    "operation": "cut",
                    "start": [40, 25, 0],
                    "d1": 8,
                    "d2": 4,
                    "length": 2,
                }
            ],
        }
        calls = on_view.requirements(spec)["calls"]
        self.assertEqual(len(calls), 2)
        self.assertIn("3X ", calls[0]["text"])
        self.assertNotIn("反面", calls[0]["text"])
        self.assertIn("反面", calls[1]["text"])
        self.assertIn("90度", calls[1]["text"])

    def test_returned_hole_stack_uses_cumulative_depth(self):
        h = {
            "axis": "+Z",
            "start": [5, 10, 0],
            "stages": [[8, 3], [4, 6]],
            "bottom": 118,
        }
        d = {
            "actual_mm": 8.0000001,
            "decimal_places": 0,
            "after_text": [" REV DP3  <O>4 DP9 118 DEG"],
        }
        self.assertEqual(on_view.decode_stages(h, d), h["stages"])
        d["after_text"] = [" REV DP3  <O>4 DP1 118 DEG"]
        with self.assertRaises(ValueError):
            on_view.decode_stages(h, d)

    def test_slot_with_split_semicircle(self):
        path = [
            [238.5, 76, 236.5, 74, 2],
            [238.5, 72],
            [241.5, 72, 242.914213562, 72.585786438, 2],
            [243.5, 74, 242.914213562, 75.414213562, 2],
            [241.5, 76],
        ]
        self.assertEqual(on_view.slot(path), ([[238.5, 74], [241.5, 74]], 2))
        path[2][-1] = 1
        self.assertIsNone(on_view.slot(path))

    def test_separate_opposed_holes(self):
        holes = [
            {
                "axis": axis,
                "start": [x, 10, 0 if axis == "+Z" else 12],
                "stages": [[6, 9]],
                "bottom": 118,
            }
            for axis, x in [("+Z", 10), ("+Z", 30), ("-Z", 50)]
        ]
        spec = {"size": [70, 20, 12], "loops": {}, "holes": holes, "windows": []}
        data = on_view.requirements(spec)
        self.assertEqual(len(data["bores"]), 2)
        self.assertEqual(sorted(len(h["members"]) for h in data["bores"]), [1, 2])
        self.assertTrue(all("118" in h["suffix"] for h in data["bores"]))
        self.assertFalse(any(k.startswith("CELL_") for k in on_view.keys(data)))
