"""Local review records must stay bound to the inspected STEP and drawing."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pymupdf

from cad_pipeline.storage import digest
from cad_pipeline.workbench import design
from cad_pipeline.workbench.library import Library, Revision, fingerprint, read
from cad_pipeline.workbench.releases import Conflict

SOURCE = Path(__file__).resolve().parents[1] / "cases/nx75-direct"


class DesignReview(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lib = Library(temp.name)
        root = SOURCE / "advanced"
        self.rev = SimpleNamespace(
            step=SOURCE / "advanced.step",
            id="sample",
            version="04",
            sha=digest(SOURCE / "advanced.step"),
            dxf=root / "drawing.dxf",
            pdf=root / "drawing.pdf",
            upstream_manifest=read(root / "manifest.json"),
            name="测试板",
        )
        self.rev.upstream_asset = lambda name: Revision.upstream_asset(self.rev, name)
        self.rev.upstream_report = lambda: Revision.upstream_report(self.rev)
        self.req = {
            "binding": fingerprint(self.rev.upstream_manifest),
            "token": "",
            "material": "试验材料",
            "tolerance": "测试公差",
            "interfaces": "按试验图执行",
            "surface": "试验表面",
            "process": "试验工艺",
            "author": "测试设计",
            "limits": [{"key": "LENGTH", "low": -0.02, "high": 0.03}],
        }

    def save(self, **options):
        return design.save(
            self.lib, self.rev, design.Requirements(**(self.req | options))
        )

    def test_limits_and_revision_binding(self):
        with self.assertRaises(Conflict):
            self.save(binding="old")
        for key, lo, hi in [("bad", 0, 1), ("LENGTH", 1, 0), ("LENGTH", -300, 0)]:
            with self.assertRaises(ValueError):
                self.save(limits=[{"key": key, "low": lo, "high": hi}])

    def test_no_signoff_if_partial_or_conflicts(self):
        for row in [
            {"mechanical_checks_passed": False},
            {"layout_check": {"remaining": 1}},
            {"feature_coverage": {"mode": "partial", "unresolved": 1}},
        ]:
            self.assertTrue(design.blockers(self.rev.upstream_report() | row))

    def test_draft_approval_and_change(self):
        state = self.save()
        with self.assertRaises(Conflict):
            self.save()

        def sign(token):
            return design.sign(
                self.lib,
                self.rev,
                design.Signoff(token=token, reviewer="测试复核", confirmed=True),
            )

        signed = sign(state["token"])
        self.assertTrue(signed["reviewer"])
        raw = design.pdf(self.lib, self.rev, signed["token"])
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            self.assertEqual(len(doc), 2)
            self.assertIn("测试复核", doc[0].get_text())
        updated = self.save(token=signed["token"], material="变更材料")
        self.assertFalse(updated["reviewer"])
        with self.assertRaises(Conflict):
            sign(state["token"])
        with self.assertRaises(Conflict):
            design.pdf(self.lib, self.rev, signed["token"])
