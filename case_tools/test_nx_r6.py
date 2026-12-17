"""Source-first acceptance tests for reoriented NX drawings."""

import json
import unittest
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopLoc import TopLoc_Location

from cad_pipeline import NX_R6, nx_features
from cad_pipeline.storage import check_drawing
from cad_pipeline.workbench.bore_review import schedule
from cad_pipeline.workbench.design import blockers
from case_tools.nx75_demo import block
from case_tools.nx75_demo import block_proof as proof
from case_tools.nx75_demo.measure import measure


def posed(path, slot=True):
    spec = proof.fixture_spec()
    spec["holes"] = spec["holes"][:4]
    spec["slots"] = [{"a": [110, 38], "b": [126, 62], "width": 12}] if slot else []
    tr = gp_Trsf()
    tr.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(2, 3, 7)), 0.61)
    tr.SetTranslationPart(gp_Vec(-32, 85, 76))
    proof._write_step(path, proof._rebuild(spec).Moved(TopLoc_Location(tr)))
    holes = [
        {
            "location": gp_Pnt(h["x"], h["y"], 16).Transformed(tr).Coord(),
            "axis": gp_Dir(0, 0, -1).Transformed(tr).Coord(),
            "diameter": 8,
            "depth": 10,
            "bottom": "through",
            "cbore": h["cbore"],
            "csink": None,
            "spotface": None,
        }
        for h in spec["holes"]
    ]
    step = measure(path)
    q = {
        "source_sha256": step["source_sha256"],
        "solids": [{"errors": [], "holes": holes, "chamfers": []}],
    }
    return step, q


class LocalPlate(unittest.TestCase):
    def test_published_eight_parts(self):
        base = Path(__file__).resolve().parents[1] / "cases/benchcad-t5-nx75/r6"
        expected = {"03": 23, "18": 5, "20": 5, "21": 26}
        incomplete = {"13": 16, "14": 27, "15": 7, "16": 12}
        cases = json.loads((base / "verification.json").read_bytes())
        self.assertEqual(
            {r["part"] for r in cases}, expected.keys() | incomplete.keys()
        )
        with TemporaryDirectory() as tmp, ZipFile(base / "nx75-r6.zip") as archive:
            for row in cases:
                n = row["part"]
                with self.subTest(part=n):
                    prefix = (
                        ("verified" if n in expected else "partial")
                        + "/part_"
                        + n
                        + "/"
                    )
                    folder = Path(tmp) / n
                    folder.mkdir()
                    for name in archive.namelist():
                        if name.startswith(prefix):
                            (folder / Path(name).name).write_bytes(archive.read(name))
                    check_drawing(folder, row["source_sha256"], NX_R6)
                    report = json.loads((folder / "upstream-review.json").read_bytes())
                    self.assertFalse(report["manufacturing_release"])
                    self.assertEqual(bool(blockers(report)), n in incomplete)
                    if n in expected:
                        self.assertEqual(report["dimensions_verified"], expected[n])
                        self.assertEqual(report["feature_coverage"]["unresolved"], 0)
                    else:
                        data = [
                            json.loads((folder / file).read_bytes())
                            for file in ("step.json", "quiddity.json")
                        ]
                        self.assertEqual(len(schedule(*data)), incomplete[n])

    def test_outline_and_hole_chamfer_are_required(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "chamfer.step"
            spec = {
                "size": [70, 60, 12],
                "loop": [[0, 0], [65, 0], [70, 5], [70, 60], [0, 60]],
                "holes": [
                    {
                        "x": 20,
                        "y": 20,
                        "diameter": 8,
                        "cbore": {"diameter": 14, "depth": 6},
                        "side": "top",
                        "depth": 12,
                        "bevel": {"top": 0.5},
                    }
                ],
                "slots": [],
            }
            proof._write_step(src, proof._rebuild(spec))
            step = measure(src)
            hole = {
                "location": [20, 20, 11.5],
                "axis": [0, 0, -1],
                "diameter": 8,
                "depth": 6,
                "bottom": "through",
                "cbore": {"diameter": 14, "depth": 5.5},
                "csink": None,
                "spotface": None,
            }
            q = {
                "source_sha256": step["source_sha256"],
                "solids": [{"holes": [hole], "chamfers": [{}], "errors": []}],
            }
            plan = block.feature_spec(step, q)
            self.assertEqual(hole["cbore"]["depth"], 5.5)
            self.assertEqual(plan["holes"][0]["bevel"], {"top": 0.5})
            rows = [
                {"id": k, "actual_mm": v, "decimal_places": 3}
                for k, v in block.layout(plan)[0].items()
            ]
            with self.assertRaisesRegex(ValueError, "chamfer"):
                block.decode(plan, rows)
            notes = [
                {"id": "R02_BEVEL", "text": ["沉孔直径14正面 C0.5。倒角均为 45 度。"]}
            ]
            self.assertLessEqual(
                proof.verify(src, block.decode(plan, rows, notes))[
                    "symmetric_difference_mm3"
                ],
                1e-4,
            )

            self.assertEqual(schedule(step, q)[0]["stages"], [[14, 5.5], [8, 6]])
            hole["depth"] -= 1
            self.assertEqual(schedule(step, q), [])

    def test_round_stock_with_conical_bore(self):
        from case_tools.nx75_demo import axial, axial_proof

        for through in (False, True):
            with self.subTest(through=through), TemporaryDirectory() as tmp:
                source = Path(tmp) / "bore.step"
                vals = {"OUTER_D": 12, "LENGTH": 25, "CHAMFER": 0.5, "BORE_D": 4}
                vals.update({"MOUTH_D": 8} if through else {"DEPTH": 14})
                spec = {
                    "origin": [1, 5, -3],
                    "axis": [0, 1, 0],
                    "angle": 90 if through else 118,
                    "values": vals,
                }
                proof._write_step(source, axial_proof.rebuild(spec))
                measured = measure(source)
                result = axial.recognize(measured)
                self.assertEqual(result["values"], vals)
                self.assertEqual(result["angle"], spec["angle"])
                self.assertLessEqual(
                    axial_proof.verify(source, result)["symmetric_difference_mm3"], 1e-4
                )
                measured["topology"]["faces"].pop()
                self.assertIsNone(axial.recognize(measured))

    def test_tilted_slot_and_counterbores_roundtrip(self):
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "rotated.step"
            step, q = posed(src)
            draft = {
                "binding": {"source_sha256": step["source_sha256"]},
                "dimensions": [],
                "problems": [],
            }
            intent = nx_features.inventory(step, q, draft)
            self.assertEqual(intent["route"], block.KIND)
            (slot,) = [f for f in intent["features"] if f["label"] == "贯通长圆槽"]
            self.assertEqual(len(slot["faces"]), 4)
            spec = intent["spec"]
            self.assertEqual(spec["size"], [160, 100, 16])
            a = spec["slots"][0]
            self.assertAlmostEqual(dist(a["a"], a["b"]), dist([110, 38], [126, 62]))
            dims = [
                {"id": k, "actual_mm": v, "decimal_places": 3}
                for k, v in block.layout(spec)[0].items()
            ]
            decoded = block.decode(spec, dims)
            self.assertLessEqual(
                proof.verify(src, decoded)["symmetric_difference_mm3"], 1e-4
            )
            next(d for d in dims if d["id"] == "S1_WIDTH")["actual_mm"] += 0.25
            with self.assertRaises(ValueError):
                proof.verify(src, block.decode(spec, dims))

    def test_mislocated_bore_rejected(self):
        with TemporaryDirectory() as tmp:
            step, q = posed(Path(tmp) / "bad.step", False)
            self.assertIsNotNone(block.feature_spec(step, q))
            q["solids"][0]["holes"][0]["location"] = [0, 0, 0]
            self.assertIsNone(block.feature_spec(step, q))
