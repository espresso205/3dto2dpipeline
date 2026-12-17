"""Check annotation links against the original source faces and actual NX readback."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile

from cad_pipeline import nx_links

BASE = Path(__file__).resolve().parents[1] / "cases/benchcad-t5-nx75/r8"


def cases():
    with ZipFile(BASE / "nx75-r8.zip") as archive:
        for row in json.loads(archive.read("verification.json")):
            n = row["part"]
            name = "part_" + n if n != "assembly" else "BenchCAD-T5-cutting-assembly"
            prefix = row["category"] + "/" + name + "/"
            yield (
                n,
                tuple(
                    json.loads(archive.read(prefix + key + ".json"))
                    for key in ("step", "nx-check", "intent")
                ),
            )


class Links(unittest.TestCase):
    def test_r9_published_graph_and_annotations(self):
        from tempfile import TemporaryDirectory

        from cad_pipeline import NX_R9
        from cad_pipeline.storage import check_drawing

        root = BASE.parent / "r9"
        with ZipFile(root / "nx75-r9.zip") as archive, TemporaryDirectory() as tmp:
            rows = json.loads(archive.read("verification.json"))
            self.assertEqual(len(rows), 22)
            self.assertIsNone(archive.testzip())
            for entry in rows:
                n = entry["part"]
                with self.subTest(part=n):
                    name = (
                        "part_" + n
                        if n != "assembly"
                        else "BenchCAD-T5-cutting-assembly"
                    )
                    prefix = entry["category"] + "/" + name + "/"
                    folder = Path(tmp) / n
                    folder.mkdir()
                    for key in archive.namelist():
                        if key.startswith(prefix):
                            (folder / Path(key).name).write_bytes(archive.read(key))
                    check_drawing(folder, entry["source_sha256"], NX_R9)
                    graph = json.loads((folder / "feature-graph.json").read_bytes())
                    links = graph["annotation_links"]
                    self.assertFalse(links["unresolved"])
                    self.assertEqual(len(links["rows"]), entry["linked"])
                    self.assertEqual(entry["linked"], entry["annotations"])
                    self.assertEqual(entry["coordinate_rows"], 0)

    def test_complete_sheet_set(self):
        total = 0
        for name, (step, native, intent) in cases():
            with self.subTest(part=name):
                links = nx_links.build(step, native, intent)
                rows = links["rows"]
                faces = {f["id"] for f in step["topology"]["faces"]}
                self.assertEqual(links["source_sha256"], step["source_sha256"])
                self.assertFalse(links["unresolved"])
                self.assertGreaterEqual(len(rows), len(native["dimensions"]))
                self.assertEqual(len(rows), len({r["id"] for r in rows}))
                for row in rows:
                    self.assertTrue(row["faces"] and set(row["faces"]) <= faces)
                    self.assertTrue(row["marks"])
                    for m in row["marks"]:
                        x, y, w, h = m["rect"]
                        self.assertTrue(0 <= x < x + w <= 1 and 0 <= y < y + h <= 1)
                total += len(rows)
        self.assertEqual(total, 420)

    def test_missing_wall_keeps_callout_unresolved(self):
        step, native, intent = dict(cases())["16"]
        rows = nx_links.build(step, native, intent)["rows"]
        ids = next(r for r in rows if r["id"] == "DIA_7")["faces"]
        self.assertEqual(len(ids), 2)
        for f in step["topology"]["faces"]:
            if f["id"] in ids:
                f["diameter_mm"] += 1
        changed = nx_links.build(step, native, intent)
        self.assertIn("DIA_7", changed["unresolved"])
        self.assertFalse(
            next(r for r in changed["rows"] if r["id"] == "DIA_7")["faces"]
        )

    def test_anchor_positions_and_projection(self):
        step, native, _intent = dict(cases())["14"]
        anchors = nx_links.paper_anchors(step, native)
        circles = anchors["DIA_1"]
        self.assertEqual(len(set(map(tuple, circles))), 8)
        self.assertEqual(len(anchors["SIZE_X"]), 2)
        self.assertLess(anchors["SIZE_X"][0][0], anchors["SIZE_X"][1][0])
        a, b = circles[:2]
        self.assertEqual(a[0], b[0])
        self.assertGreater(a[1], b[1])
        self.assertAlmostEqual(a[2] * native["sheets"][0]["width_mm"], 22)
        self.assertIn("R02_TIP_1", anchors)

    def test_compare_face_occurrences_before_highlighting(self):
        from tempfile import TemporaryDirectory

        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

        from cad_pipeline.workbench.inspection import read_step, source_faces
        from case_tools.nx75_demo.block_proof import _write_step
        from case_tools.nx75_demo.measure import measure

        with TemporaryDirectory() as folder:
            path = Path(folder) / "cube.step"
            _write_step(path, BRepPrimAPI_MakeBox(17, 24, 31).Shape())
            topo = measure(path)["topology"]
            shape = read_step(path)
            self.assertEqual(len(source_faces(shape, topo)), 6)
            topo["faces"][1]["centroid_mm"][2] += 1
            with self.assertRaises(ValueError):
                source_faces(shape, topo)

    def test_grouped_holes_are_individually_addressable(self):
        step, native, intent = dict(cases())["14"]
        result = nx_links.build(step, native, intent)
        group = next(r for r in result["rows"] if r["id"] == "DIA_1")
        self.assertEqual(len(group["targets"]), 8)
        seen = set()
        for t in group["targets"]:
            self.assertFalse(seen.intersection(t["faces"]))
            seen.update(t["faces"])
            self.assertEqual(
                {
                    f.get("diameter_mm")
                    for f in step["topology"]["faces"]
                    if f["id"] in t["faces"] and f["kind"] == "cylinder"
                },
                {11, 6.5},
            )
        wrong = deepcopy(result)
        wrong["rows"][-1]["faces"] = ["B999.F1"]
        with self.assertRaises(ValueError):
            nx_links.validate(step, native, intent, wrong)
        native["source_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            nx_links.build(step, native, intent)
