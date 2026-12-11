"""Read the two-strip clamp drawing back from DXF when its source STEP is installed."""

import math
import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from ezdxf import bbox
from ezdxf.math import Vec3

from cad_pipeline import clamp
from cad_pipeline.drawing_checks import check_documents
from cad_pipeline.storage import digest, model_path
from cad_pipeline.visual_review import render_pages
from case_tools.compare_step import read_step


class ClampDrawing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock = (
            Path(__file__).resolve().parents[1]
            / ".pipeline/platform-demo"
            / model_path(clamp.SOURCE)
        )
        cls.source = Path(os.environ.get("CAD_CLAMP_TEST_STEP", stock))
        if not cls.source.is_file():
            raise unittest.SkipTest(
                "Set CAD_CLAMP_TEST_STEP to the reference clamp assembly STEP"
            )
        if digest(cls.source) != clamp.SOURCE:
            raise ValueError("CAD_CLAMP_TEST_STEP has a different source digest")
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        data = clamp.profile(read_step(cls.source))
        cls.drawing = clamp.document(data, cls.folder, "01")
        render_pages(cls.folder, [cls.drawing])
        cls.facts = {
            "source_sha256": clamp.SOURCE,
            "clamp_drawing": clamp.NUMBER,
            "drawing_format": "a4-title-grid-cn/1",
            "clamp_measures": data["measures"],
            "documents": [cls.drawing],
        }

    def test_section_datums_are_explicit_in_delivered_dxf(self):
        drawing = ezdxf.readfile(self.folder / self.drawing["dxf"])
        text = [e.dxf.text for e in drawing.modelspace().query("TEXT")]
        for datum in (
            "切面 x = +17.099",
            "首端（图左）s = 0，首管轴 s = 180",
            "内拱高 8 - 1 = 7",
        ):
            with self.subTest(datum=datum):
                self.assertTrue(any(datum in line for line in text), datum)
        audit = check_documents(self.folder, self.facts, source=self.source)
        self.assertEqual(audit["issues"], [])
        self.assertEqual(audit["covered"], audit["total"])

    def test_displaced_length_and_missing_flank_formula_are_rejected(self):
        drawing = ezdxf.readfile(self.folder / self.drawing["dxf"])
        rows = {r["label"]: r for r in self.drawing["annotations"]}
        dim = drawing.entitydb[rows["总长"]["handles"][0]]
        dim.dxf.defpoint3 = dim.dxf.defpoint3 + Vec3(1, 0, 0)
        formula = next(
            drawing.entitydb[h]
            for h in rows["侧缘定义"]["handles"]
            if "cos" in drawing.entitydb[h].dxf.text
        )
        formula.dxf.text = "15 < u < 45"
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            drawing.saveas(folder / self.drawing["dxf"])
            shutil.copyfile(
                self.folder / self.drawing["pdf"], folder / self.drawing["pdf"]
            )
            audit = check_documents(folder, self.facts, source=self.source)
        self.assertIn("管夹源 STEP 尺寸缺失或错误 · 总长", audit["issues"])
        self.assertIn("管夹曲面或侧缘定义缺漏 · 侧缘定义", audit["issues"])


class UploadedClamp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cad_pipeline.benchmark_drawing import build
        from cad_pipeline.swept_clamp import SOURCE
        from case_tools.compare_step import describe

        stock = (
            Path(__file__).resolve().parents[1]
            / ".pipeline/platform-demo"
            / model_path(SOURCE)
        )
        cls.source = Path(os.environ.get("CAD_UPLOADED_CLAMP_TEST_STEP", stock))
        if not cls.source.is_file():
            raise unittest.SkipTest(
                "Set CAD_UPLOADED_CLAMP_TEST_STEP to the originally uploaded STEP"
            )
        shape = read_step(cls.source)
        cls.facts = describe(shape, "uploaded") | {
            "source_sha256": SOURCE,
            "part_name": "管夹",
        }
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        build(cls.source, cls.folder, shape, cls.facts, 0)
        cls.drawing = cls.facts["documents"][0]

    def setUp(self):
        self.native = ezdxf.readfile(self.folder / self.drawing["dxf"])
        self.rows = {row["label"]: row for row in self.drawing["annotations"]}

    def test_native_profile_and_mirrored_instance_bind_to_uploaded_model(self):
        self.assertEqual(self.drawing["number"], clamp.NUMBER)
        self.assertEqual(len(self.drawing["pages"]), 2)
        self.assertNotIn("clamp_sections", self.drawing)
        profile = list(self.native.modelspace().query("SPLINE"))
        self.assertEqual(len(profile), 4)
        self.assertEqual(
            sorted(len(s.control_points) for s in profile), [349, 349, 350, 350]
        )
        self.assertTrue(all(s.dxf.degree == 3 for s in profile))
        self.assertTrue(
            {"中线成形宽", "管座内面位置", "管座全高", "首管实测 40"}
            <= self.rows.keys()
        )
        audit = check_documents(self.folder, self.facts, self.source)
        self.assertEqual(audit["issues"], [])
        self.assertEqual(audit["covered"], audit["total"])
        pole = profile[0].control_points[50]
        profile[0].control_points[50] = (pole[0], pole[1] + 0.1, pole[2])
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            self.native.saveas(folder / self.drawing["dxf"])
            shutil.copyfile(
                self.folder / self.drawing["pdf"], folder / self.drawing["pdf"]
            )
            edited = check_documents(folder, self.facts, self.source)
        self.assertTrue(any("样条" in issue for issue in edited["issues"]))

    def test_one_strip_height_is_dimensioned_between_its_actual_extrema(self):
        self.assertIn("单片总高", self.rows)
        row = self.rows["单片总高"]
        dim = self.native.entitydb[row["handles"][0]]
        self.assertEqual(row["page"], 1)
        self.assertAlmostEqual(
            dim.get_measurement() * dim.override().get("dimlfac"), 26.03917746, places=6
        )
        vertices = [
            xy
            for poly in self.native.modelspace().query(
                'LWPOLYLINE[layer=="01_THICK_SOLID"]'
            )
            for xy in poly.get_points("xy")
        ]
        for witness in (dim.dxf.defpoint2, dim.dxf.defpoint3):
            self.assertLess(
                min(math.dist(xy, tuple(witness)[:2]) for xy in vertices), 0.001
            )
        labels = " ".join(e.dxf.text for e in self.native.modelspace().query("TEXT"))
        for coordinate in ("1352.137", "0.015", "1619.985", "26.054"):
            self.assertIn(coordinate, labels)

    def test_height_numeral_lands_above_the_upper_witness(self):
        dim = self.native.entitydb[self.rows["单片总高"]["handles"][0]]
        text = bbox.extents(dim.get_geometry_block().query("MTEXT"))
        self.assertGreater(
            text.extmin.y, max(dim.dxf.defpoint2.y, dim.dxf.defpoint3.y) + 1
        )

    def test_width_text_clears_the_plan_and_its_section_line(self):
        row = self.rows["夹片全宽"]
        dim = self.native.entitydb[row["handles"][0]]
        box = bbox.extents(dim.get_geometry_block().query("MTEXT"))
        plan = next(
            bbox.extents([poly])
            for poly in self.native.modelspace().query(
                'LWPOLYLINE[layer=="01_THICK_SOLID"]'
            )
            if poly.closed and bbox.extents([poly]).size.x > 200
        )
        self.assertAlmostEqual(dim.dxf.defpoint2.y, plan.extmin.y, places=5)
        self.assertAlmostEqual(dim.dxf.defpoint3.y, plan.extmax.y, places=5)
        cut = next(
            bbox.extents([line])
            for line in self.native.modelspace().query("LINE")
            if line.dxf.start.y == line.dxf.end.y == plan.center.y
            and abs(line.dxf.end.x - line.dxf.start.x) >= plan.size.x
        )
        for obstacle in (plan, cut):
            self.assertTrue(
                box.extmin.x > obstacle.extmax.x + 1
                or box.extmax.x < obstacle.extmin.x - 1
                or box.extmin.y > obstacle.extmax.y + 1
                or box.extmax.y < obstacle.extmin.y - 1,
                (box, obstacle),
            )

    def test_bom_identifies_both_strips_and_maps_parent_numbers(self):
        labels = [e.dxf.text for e in self.native.modelspace().query("TEXT")]
        for index, part in ((1, "上夹片"), (2, "下夹片")):
            self.assertTrue(
                any(
                    part in item
                    and f"{clamp.NUMBER}-({index})" in item
                    and "1 件" in item
                    for item in labels
                ),
                part,
            )
        self.assertTrue(any("A001" in item and "总装" in item for item in labels))
        self.assertTrue(any("P001" in item and "共用" in item for item in labels))

    def test_audit_rejects_a_shifted_height_witness_and_width_numeral_on_cut(self):
        from copy import deepcopy

        facts = deepcopy(self.facts)
        rows = {row["label"]: row for row in facts["documents"][0]["annotations"]}
        height = self.native.entitydb[rows["单片总高"]["handles"][0]]
        height.dxf.defpoint2 = height.dxf.defpoint2 + Vec3(3, 0, 0)
        rows["单片总高"]["points"][0] = list(height.dxf.defpoint2)[:2]
        width = self.native.entitydb[rows["夹片全宽"]["handles"][0]]
        width.get_geometry_block().query("MTEXT")[0].dxf.insert = Vec3(70, 131, 0)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            self.native.saveas(folder / self.drawing["dxf"])
            shutil.copyfile(
                self.folder / self.drawing["pdf"], folder / self.drawing["pdf"]
            )
            audit = check_documents(folder, facts, self.source)
        self.assertTrue(
            any("单片总高" in issue for issue in audit["issues"]), audit["issues"]
        )
        self.assertTrue(
            any("夹片全宽" in issue for issue in audit["issues"]), audit["issues"]
        )
