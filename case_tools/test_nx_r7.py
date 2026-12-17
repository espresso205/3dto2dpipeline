"""Named geometry on the sheet, independent material checks in OCCT."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from case_tools.nx75_demo import block_proof as bp
from case_tools.nx75_demo.measure import measure


class CoordinateDrawing(unittest.TestCase):
    def test_public_assembly_and_all_21_drawings(self):
        from cad_pipeline import NX_R7
        from cad_pipeline.storage import check_drawing
        from case_tools.nx75_demo import contour

        base = Path(__file__).resolve().parents[1] / "cases/benchcad-t5-nx75/r7"
        data = json.loads((base / "verification.json").read_bytes())
        self.assertEqual(
            {r["part"] for r in data}, {"assembly", *[f"{i:02}" for i in range(1, 22)]}
        )
        with TemporaryDirectory() as tmp, ZipFile(base / "nx75-r7.zip") as archive:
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
                    prefix = (
                        category
                        + "/"
                        + (
                            "BenchCAD-T5-cutting-assembly"
                            if n == "assembly"
                            else "part_" + n
                        )
                        + "/"
                    )
                    folder = Path(tmp) / n
                    folder.mkdir()
                    for name in archive.namelist():
                        if name.startswith(prefix):
                            (folder / Path(name).name).write_bytes(archive.read(name))
                    check_drawing(folder, row["source_sha256"], NX_R7)
                    report, native, step = [
                        json.loads((folder / f).read_bytes())
                        for f in ("upstream-review.json", "nx-check.json", "step.json")
                    ]
                    self.assertFalse(report["questions"])
                    self.assertEqual(
                        report["mechanical_checks_passed"], category == "verified"
                    )
                    self.assertEqual(row["dimensions"], report["dimension_count"])
                    self.assertEqual(row["coordinate_rows"], report["coordinate_rows"])
                    if n == "07":
                        self.assertEqual(step["coil"]["turns"], 10.5)
                        self.assertEqual(
                            sum(
                                r["id"].startswith("R02_COIL") for r in native["notes"]
                            ),
                            3,
                        )
                    if n == "09":
                        self.assertEqual(len(native["review_table"]), 12)
                    if n == "14":
                        self.assertEqual(len(step["coordinate_spec"]["windows"]), 8)
                        self.assertEqual(len(step["coordinate_spec"]["holes"]), 33)
                    if category == "pending":
                        self.assertGreater(row["volume_delta_mm3"], 1e-4)
                        self.assertEqual(
                            report["feature_coverage"]["mode"], "reconstruction_pending"
                        )
                    if "coordinate_spec" in step and row["coordinate_rows"]:
                        bad = deepcopy(native["notes"])
                        next(t for t in bad if t["id"] == "R02_CELL_0_1")["text"] = [
                            "9999"
                        ]
                        with self.assertRaises(ValueError):
                            contour.readback(
                                step["coordinate_spec"], native["dimensions"], bad
                            )

    def test_local_notch_and_axis_aligned_chamfer(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt

        from case_tools.nx75_demo import contour
        from case_tools.nx75_demo import contour_proof as cp

        with TemporaryDirectory() as temp:
            src = Path(temp) / "notched.step"
            body = BRepPrimAPI_MakeBox(60, 48, 24).Shape()
            notch = BRepPrimAPI_MakeBox(gp_Pnt(7, 35, 11), 24, 15, 15).Shape()
            bevel = cp.prism("XY", [[0, 0], [0, 3], [3, 0]], 7, 24)
            bp._write_step(src, bp._cut(bp._cut(body, notch), bevel))
            step = measure(src)
            q = {"source_sha256": step["source_sha256"], "solids": [{"holes": []}]}
            spec = cp.extract(src, step, q)
            self.assertEqual(len(spec["windows"]), 2)
            cp.verify(src, contour.decode(contour.rows(spec), spec["size"]))
            spec["windows"].pop()
            with self.assertRaises(ValueError):
                cp.verify(src, spec)

    def test_no_complete_status_for_uncertain_solid(self):
        from cad_pipeline.nx_features import coverage
        from case_tools.nx75_demo import contour

        result = coverage(
            {},
            {"route": contour.KIND, "features": [], "face_count": 9},
            {
                "certificate_kind": contour.KIND,
                "notes": [],
                "reconstruction": {"pending": True},
            },
            [],
        )
        self.assertEqual(result["mode"], "reconstruction_pending")

    def test_rotated_notch_with_cross_drill(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
        from OCP.TopLoc import TopLoc_Location

        from case_tools.nx75_demo import contour_proof as cp

        with TemporaryDirectory() as temp:
            path = Path(temp) / "angled.step"
            tr = gp_Trsf()
            tr.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(5, 3, 7)), 0.692)
            tr.SetTranslationPart(gp_Vec(-31, 14, 77))
            box = BRepPrimAPI_MakeBox(90, 60, 12).Shape()
            notch = BRepPrimAPI_MakeBox(gp_Pnt(-1, 13, -1), 11, 37, 14).Shape()
            drill = BRepPrimAPI_MakeCylinder(
                gp_Ax2(gp_Pnt(70, -1, 6), gp_Dir(0, 1, 0)), 2, 10
            ).Shape()
            body = bp._cut(bp._cut(box, notch), drill)
            bp._write_step(path, body.Moved(TopLoc_Location(tr)))
            step = measure(path)
            hole = {
                "axis": gp_Dir(0, 1, 0).Transformed(tr).Coord(),
                "location": gp_Pnt(70, 0, 6).Transformed(tr).Coord(),
                "diameter": 4,
                "depth": 9,
                "bottom": "flat",
            }
            spec = cp.extract(
                path,
                step,
                {"source_sha256": step["source_sha256"], "solids": [{"holes": [hole]}]},
            )
            self.assertEqual(sorted(spec["size"]), [12, 60, 90])
            self.assertEqual(len(spec["holes"]), 1)
            cp.verify(path, spec, Path(temp) / "reconstructed.step")
            spec["frame"]["origin"][0] += 1
            with self.assertRaises(ValueError):
                cp.verify(path, spec)

    def test_oblique_slot_and_cross_drill(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        from case_tools.nx75_demo import contour, contour_proof

        with TemporaryDirectory() as temp:
            source = Path(temp) / "slot.step"
            s = bp._rebuild(
                {
                    "size": [134, 82, 20],
                    "holes": [],
                    "slots": [{"a": [56, 30], "b": [91, 51], "width": 9}],
                }
            )
            drill = BRepPrimAPI_MakeCylinder(
                gp_Ax2(gp_Pnt(16, -1, 10), gp_Dir(0, 1, 0)), 3, 19
            ).Shape()
            bp._write_step(source, bp._cut(s, drill))
            step = measure(source)
            q = {
                "source_sha256": step["source_sha256"],
                "solids": [
                    {
                        "holes": [
                            {
                                "location": [16, 0, 10],
                                "axis": [0, 1, 0],
                                "depth": 18,
                                "diameter": 6,
                                "bottom": "flat",
                            }
                        ]
                    }
                ],
            }
            spec = contour_proof.extract(source, step, q)
            self.assertEqual(len(spec["windows"]), 1)
            self.assertEqual(len(spec["holes"]), 1)
            rows = contour.rows(spec)
            self.assertEqual(contour.decode(rows, spec["size"]), spec)
            wrong = deepcopy(rows)
            wrong[-1][-1] = "invalid"
            with self.assertRaises(ValueError):
                contour.decode(wrong, spec["size"])
            contour_proof.verify(source, spec)
            spec["holes"][0]["start"][0] += 1
            with self.assertRaises(ValueError):
                contour_proof.verify(source, spec)
