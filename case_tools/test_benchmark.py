"""Missing hole depth, misplaced instances, global rotation and per-drawing PDF contracts."""

from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import unittest

import ezdxf
import numpy as np
import pymupdf
from simplecadapi._cpp._native import _occt as occ

from cad_pipeline.workbench.library import Library, read
from cad_pipeline.drawing_checks import check_documents
from cad_pipeline.step_score import score, rigid
from case_tools.twin_pin import assembly


class Reconstruction(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.revisions = [r for r in Library(self.work).revisions().values() if r.benchmark]

    def test_depth_and_instance_errors(self):
        for name, keyword in (("盲孔板 01", "DEPTH"), ("双销定位装配", "O   ")):
            rev = next(r for r in self.revisions if r.name == name)
            folder = self.work / rev.sha
            shutil.copytree(rev.dxf.parent, folder)
            facts = read(folder / "model.json")
            dxf = folder / "drawing.dxf"
            d = ezdxf.readfile(dxf)
            text = next(e for e in d.modelspace().query("TEXT") if e.dxf.text.startswith(keyword))
            text.dxf.text = "?"
            d.saveas(dxf)
            audit = check_documents(folder, facts)
            self.assertLess(audit["covered"], audit["total"])
            if name.startswith("盲孔"):
                facts["documents"][0]["annotations"] = [
                    a for a in facts["documents"][0]["annotations"] if a["label"] != "bore"
                ]
                self.assertTrue(any("深度未覆盖" in s for s in check_documents(folder, facts)["issues"]))

    def test_assembly_pose_and_exchangeable_parts(self):
        rev = next(r for r in self.revisions if r.name == "双销定位装配")
        a = 0.67
        rot = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
        for x, expected in ((33, 100), (29, 99)):
            candidate = self.work / f"pin-{x}.step"
            writer = occ.STEPControl_Writer()
            writer.Transfer(
                rigid(assembly(x, reverse=True), rot, np.array([120.0, 22.0, 37.0])), occ.STEPControl_AsIs
            )
            writer.Write(str(candidate))
            result = score(rev.step, candidate)
            if expected == 100:
                self.assertGreater(result["score"], 99.99)
            else:
                self.assertLess(result["score"], 99)
                self.assertGreater(result["geometry_iou"], 0.999)

    def test_document_boundaries_and_reviews(self):
        for r in self.revisions:
            facts = read(r.facts)
            pages = []
            for d in facts["documents"]:
                with pymupdf.open(r.dxf.parent / d["pdf"]) as pdf:
                    self.assertEqual(len(pdf), len(d["pages"]))
                pages.extend(d["pages"])
            self.assertEqual(pages, [p.name for p in r.pages])
        fixture = next(r for r in self.revisions if r.name == "双销定位装配")
        docs = read(fixture.facts)["documents"]
        self.assertEqual(
            [(d["number"], len(d["pages"])) for d in docs], [("A001", 2), ("P001", 1), ("P002", 1)]
        )
