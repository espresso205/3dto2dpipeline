"""Run with python -B -m unittest case_tools.test_upstream_review.

Set CAD_DRAFTING_UPSTREAM to the local Git repository containing the pin.
"""
import hashlib
import os
from pathlib import Path
import re
import tempfile
import unittest

import ezdxf

from case_tools.upstream_review import review
from case_tools.case_catalog import build_catalog


SAMPLE = Path(__file__).resolve().parents[1] / "docs" / "sample"


class BracketReview(unittest.TestCase):
    def setUp(self):
        self.model = SAMPLE / "nema17.step"
        self.legacy = SAMPLE / "nema17-review.dxf"
        self.upstream = Path(os.environ["CAD_DRAFTING_UPSTREAM"])
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "bore-detail.dxf"
        model = self.model.read_bytes()
        radius = re.search(rb"#2618 = CYLINDRICAL_SURFACE\('',#2619,([0-9.]+)\);", model)
        self.catalog = {
            "model_sha256": hashlib.sha256(model).hexdigest(),
            "dimensions": [{"id": "center_bore", "feature": "STEP #2618",
                            "expected_mm": 2 * float(radius[1]), "tolerance_mm": .01,
                            "view": "motor face", "display_template": "Ø{value}"}],
        }

    def check_drawing(self, path):
        return review(dxf=path, catalog=self.catalog, model=self.model, upstream=self.upstream)

    def test_real_bore_missing_corrected_corrupted(self):
        self.assertEqual(self.check_drawing(self.legacy)["coverage"]["covered_information_items"], 0)
        doc = ezdxf.readfile(self.legacy)
        circle = doc.entitydb["1AA"]
        dim = doc.modelspace().add_diameter_dim(
            center=circle.dxf.center, radius=circle.dxf.radius, angle=45, text="Ø22.5",
        )
        dim.render()
        doc.appids.add("R02_DIM")
        dim.dimension.set_xdata("R02_DIM", [(1000, "center_bore")])
        doc.saveas(self.path)
        corrected = self.check_drawing(self.path)
        self.assertTrue(corrected["dimensions_verified"], corrected["items"])
        self.assertEqual(corrected["coverage"]["covered_information_items"], 1)
        self.assertFalse(corrected["coverage"]["native_association_verified"])
        block_text = dim.dimension.get_geometry_block().query("MTEXT TEXT").first
        block_text.dxf.text = "Ø25"
        doc.saveas(self.path)
        corrupted = self.check_drawing(self.path)
        self.assertEqual(corrupted["coverage"]["covered_information_items"], 0)
        self.assertIn("display_value_mismatch", corrupted["items"][0]["issues"])

    def test_text_callout_checks_literal_quantity_and_through(self):
        self.catalog["dimensions"][0]["display_template"] = "1X Ø{value} THRU"
        doc = ezdxf.readfile(self.legacy)
        doc.appids.add("R02_DIM")
        label = doc.modelspace().add_text("1X Ø22.5 THRU")
        label.set_xdata("R02_DIM", [(1000, "center_bore"), (1040, 22.5)])
        for text, valid in [("1X Ø22.5 THRU", True), ("2X Ø22.5 THRU", False),
                            ("1X Ø22.5", False), ("1X Ø25 THRU", False)]:
            with self.subTest(text=text):
                label.dxf.text = text
                doc.saveas(self.path)
                self.assertEqual(self.check_drawing(self.path)["dimensions_verified"], valid)

    def test_catalog_bound_to_model(self):
        self.catalog["model_sha256"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "model_sha256"):
            self.check_drawing(self.legacy)

    def test_complete_delivered_case_and_changed_bore_geometry(self):
        corrected = SAMPLE.parents[1] / "cases/nema17-r02/public/Q01/drawing.dxf"
        catalog = build_catalog(self.model)
        def check(path):
            return review(dxf=path, model=self.model, upstream=self.upstream, catalog=catalog)
        self.assertEqual(check(self.legacy)["coverage"]["covered_information_items"], 3)
        result = check(corrected)
        self.assertTrue(result["dimensions_verified"], [i for i in result["items"] if i["issues"]])
        self.assertEqual(result["coverage"]["covered_information_items"], 29)
        doc = ezdxf.readfile(corrected)
        bore = next(e for e in doc.modelspace().query("CIRCLE") if e.dxf.radius == 11.25)
        bore.dxf.radius = 12
        doc.saveas(self.path)
        damaged = check(self.path)
        self.assertEqual(damaged["coverage"]["covered_information_items"], 28)
        item = next(i for i in damaged["items"] if i["id"] == "bore_d")
        self.assertIn("projected_circle_missing", item["issues"])
