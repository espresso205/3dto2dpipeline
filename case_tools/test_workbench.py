"""Regression coverage for drawing identity, negative fixtures, release gates, and worker leases."""

import base64
import os
import shutil
import unittest
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import ezdxf
from fastapi.testclient import TestClient

from cad_pipeline.storage import atomic_json, digest
from cad_pipeline.workbench import fusion, maintenance, packs
from types import SimpleNamespace
from cad_pipeline.workbench.api import Build, create_app
from cad_pipeline.workbench.contours import compare
from cad_pipeline.workbench.inspection import inspect
from cad_pipeline.workbench.library import ROOT, read
from cad_pipeline.workbench.releases import Conflict
from case_tools.calibration import check


class Workbench(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = create_app(self.root / "work")
        self.lib = self.app.state.library
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.revs = self.lib.revisions()

    def test_revision_specific_geometry_and_artifacts(self):
        for key, handles in (("Q01-r03", {"1D1", "FA"}), ("Q01-r02", {"17A", "AB"})):
            data = self.client.get(f"/v1/drawings/{key}/review").json()
            bore = next(r for r in data["rows"] if r["id"] == "bore_d")
            self.assertEqual((data["covered"], set(bore["handles"]), bore["faces"]), (29, handles, [41]))
        self.assertEqual(inspect(self.revs["Q01-r01"])["covered"], 3)
        self.assertTrue(
            self.client.get("/v1/drawings/Q01-r03/assets/reference-2.png").content.startswith(b"\x89PNG")
        )
        self.assertEqual(self.client.get("/v1/evaluations/r03-probe").json()["model_called"], False)
        self.assertEqual(self.client.get("/v1/evaluations/r02-reopened").json()["score"], 99.791)
        week = self.client.get("/v1/metrics/weekly?start=2026-12-05").json()
        self.assertEqual((week["exports"], week["scored"], week["full_measurement"]), (1, 2, 2))

    def test_managed_run_artifacts_bind_to_plugin_hash(self):
        directory = self.lib.home / "fusion-runs" / "test-job"
        workspace = directory / "ledger" / "candidate" / "Q01"
        workspace.mkdir(parents=True)
        part = workspace / "submission.f3d"
        part.write_bytes(b"protocol-test-candidate")
        expected = digest(part)
        run = dict(id="eval-test", cases=["Q01"])
        row = dict(case_id="Q01", state="candidate_frozen", workspace=str(workspace), f3d_sha256=expected)
        atomic_json(directory / "pipeline-status.json", dict(cases=[row]))
        fusion.capture_evidence(self.lib, run, dict(run_path=str(directory)))
        self.lib.save("evaluation", run["id"], run)
        self.assertEqual(
            self.client.get("/v1/evaluations/eval-test/files/Q01-submission.f3d").content, part.read_bytes()
        )
        part.write_bytes(b"changed")
        with self.assertRaises(Conflict):
            fusion.capture_evidence(self.lib, run, dict(run_path=str(directory)))

    def test_swapped_png_or_review_blocks_freeze(self):
        r = self.revs["Q01-r03"]
        drawing = self.root / "drawing"
        shutil.copytree(r.dxf.parent, drawing)
        evi = self.root / "evidence"
        evi.mkdir()
        for name in ("model.json", "catalog.json", "drawing-review.json", "format-review.json"):
            shutil.copyfile(r.evidence / name, evi / name)
        rev = replace(
            r,
            dxf=drawing / "drawing.dxf",
            pages=[drawing / p.name for p in r.pages],
            manifest=drawing / "inputs.json",
            facts=evi / "model.json",
            evidence=evi,
        )
        with patch.object(self.lib, "revisions", return_value={r.id: rev}):
            plan = packs.preview(self.lib, Build(dataset="tamper", revisions=[r.id]).model_dump())
            for name in ("sheet-1.png", "drawing-review.json"):
                damaged = (evi if name.endswith("json") else drawing) / name
                clean = damaged.read_bytes()
                other = self.revs["Q01-r02"]
                shutil.copyfile(other.evidence / name if name.endswith("json") else other.pages[0], damaged)
                with self.assertRaises(Conflict):
                    packs.freeze(self.lib,"tamper",SimpleNamespace(plan_id=plan["plan_id"],
                                 plan_digest=plan["plan_digest"],version="v1"))
                damaged.write_bytes(clean)

    def test_freeze_download_withdrawal_and_restore(self):
        with patch.object(fusion, "installation", side_effect=Conflict("offline")):
            p = self.client.post(
                "/v1/dataset-builds/preview", json={"revisions": ["Q01-r03", "Q01-r02"]}
            ).json()
            self.assertTrue(all("split" not in m for m in p["members"]))
            body = dict(plan_id=p["plan_id"], plan_digest=p["plan_digest"], version="one")
            response = self.client.post("/v1/datasets/mechanical/releases", json=body)
            self.assertEqual(response.status_code, 201, response.text)
            snap = response.json()
            self.assertEqual(self.client.post("/v1/datasets/mechanical/releases", json=body).json(), snap)
        url = "/v1/releases/" + snap["id"] + "/public.zip"
        names = ZipFile(BytesIO(self.client.get(url).content)).namelist()
        self.assertNotIn("gt.step", str(names))
        self.assertEqual(names.count("public/Q002/inputs.json"), 1)
        paired=ZipFile(BytesIO(self.client.get(url.replace("public.zip","paired.zip")).content))
        self.assertIn("gt/Q002/gt.step",paired.namelist())
        self.assertEqual(maintenance.verify(self.lib)["issues"], [])
        backup = self.root / "backup"
        maintenance.checkpoint(self.lib.work, backup)
        maintenance.checkpoint(backup, self.root / "restored", restore=True)
        pr = self.lib.revisions()["Q01-r03"]
        self.client.post(
            "/v1/drawings/Q01-r03/reviews",
            json=dict(
                action="withdrawn",
                author="automated test",
                note="test withdrawal",
                page=1,
                binding=inspect(pr)["binding"],
            ),
        ).raise_for_status()
        self.assertEqual(self.client.get(url).status_code, 409)
        private = self.lib.home / "packs" / snap["id"] / "gt/Q001/gt.step"
        private.write_text("{}", encoding="utf-8")
        self.assertTrue(maintenance.verify(self.lib)["issues"])

    def test_ten_analytic_fixtures_and_added_negative_cases(self):
        data = read(ROOT / "data/calibration-v1/dataset.json")
        rows = {r.sha: r for r in self.revs.values() if r.calibrated}
        self.assertEqual(len(rows), 10)
        for m in data["members"]:
            r = rows[m["sha256"]]
            facts = read(r.facts)
            check(facts, m["nominals"])
            self.assertTrue(compare(r)["passed"])
            self.assertEqual(inspect(r)["covered"], inspect(r)["total"])
        blind = next(r for r in rows.values() if r.name.startswith("盲孔"))
        facts = read(blind.facts)
        spec = next(m["nominals"] for m in data["members"] if m["sha256"] == blind.sha)
        wrong = deepcopy(facts)
        wrong["bounds_mm"] = [n * 25.4 for n in wrong["bounds_mm"]]
        with self.assertRaisesRegex(ValueError, "单位"):
            check(wrong, spec)
        xml = ezdxf.readfile(blind.dxf)
        image = xml.modelspace()
        a, b = map(float, facts["paper_scale"].split(":"))
        depth = next(
            e
            for e in image.query("TEXT")
            if abs(e.dxf.insert.x - (310 + 242) * b / a) < 0.001 and abs(e.dxf.insert.y - 129 * b / a) < 0.001
        )
        image.delete_entity(depth)
        target = self.root / "changed.dxf"
        xml.saveas(target)
        report = inspect(replace(blind, dxf=target))
        self.assertTrue(any("单元格" in issue for row in report["rows"] for issue in row["issues"]))
        from ezdxf.math import Matrix44

        ox = read(blind.facts)["views"][2]["offset_mm"][0]
        center = ox + (facts["bounds_mm"][3] + facts["bounds_mm"][0]) / 2
        for e in list(image.query("CIRCLE")):
            if e.dxf.layer == "01_THICK_SOLID":
                e.transform(Matrix44.chain(Matrix44.scale(-1, 1, 1), Matrix44.translate(2 * center, 0, 0)))
        xml.saveas(target)
        self.assertFalse(compare(replace(blind, dxf=target))["passed"])
        from case_tools.sheet_format import check_print_layout

        for modification in ("clip", "overflow"):
            doc = ezdxf.readfile(self.revs["Q01-r03"].dxf)
            ref = doc.modelspace().query('INSERT[name=="A4_TITLE_GRID"]')[0]
            text = ref.get_attrib("DESC_1")
            if modification == "clip":
                vp = next(v for v in doc.layouts.get("Q01-01").query("VIEWPORT") if v.dxf.id > 1)
                vp.dxf.width = 190
            else:
                text.dxf.text = "越界文字" * 80
            doc.saveas(target)
            with self.assertRaises(ValueError):
                check_print_layout(target)

    def test_nx_claim_resume_and_content_addressed_completion(self):
        c = self.client
        params = dict(revision="Q01-r03", rule_version="test", views=["front"])
        job = c.post("/v1/nx/jobs", json=params).json()
        self.assertEqual(c.post("/v1/nx/jobs", json=params).json()["id"], job["id"])
        station = dict(worker="test-station", models=["step"], exports=["dxf", "prt"], views=["front"])
        claim = c.post("/v1/nx/claim", json=station).json()
        self.assertIsNone(c.post("/v1/nx/claim", json=station | {"worker": "another"}).json())
        payload = dict(lease=claim["lease"], workflow_id="test-workflow")
        prefix = "/v1/nx/jobs/" + job["id"]
        c.post(prefix + "/progress", json=payload).raise_for_status()
        self.assertEqual(c.post("/v1/nx/claim", json=station).json()["workflow_id"], "test-workflow")
        artifact = dict(
            sha256=digest(self.revs["Q01-r03"].dxf),
            data=base64.b64encode(self.revs["Q01-r03"].dxf.read_bytes()).decode(),
        )
        receipt = dict(reopened=True, native_sha256=artifact["sha256"], exchange_sha256=artifact["sha256"])
        c.post(
            prefix + "/complete",
            json=payload | dict(native=artifact, exchange=artifact, reopen_receipt=receipt),
        ).raise_for_status()
        self.assertEqual(c.get(prefix + "/files/drawing.dxf").content, self.revs["Q01-r03"].dxf.read_bytes())

    def test_blind_pack_and_observation_binding(self):
        r = self.client.post("/v1/blind-reviews", json=dict(count=20, seed=42)).json()
        base = "/v1/blind-reviews/" + r["id"]
        archive = ZipFile(BytesIO(self.client.get(base + "/sheets.zip").content))
        self.assertEqual(len(archive.namelist()), 21)
        self.assertNotIn("Q01-r03", archive.read("review.html").decode())
        ref = r["sheets"][0]
        form = dict(
            pack=r["id"],
            reviewer="automated integration test",
            observations=[
                dict(sheet=ref["sheet"], png_sha256=ref["png_sha256"], verdict="return", note="fixture")
            ],
        )
        self.client.post(base + "/responses", json=form).raise_for_status()
        self.assertEqual(self.client.get("/v1/blind-reviews").json()[0]["reviewed"], 1)
        form["observations"][0]["png_sha256"] = "0" * 64
        self.assertEqual(self.client.post(base + "/responses", json=form).status_code, 409)

    @unittest.skipUnless(os.environ.get("CAD_DRAFTING_UPSTREAM"), "pinned upstream checkout required")
    def test_derived_drawing_is_immutable_and_requires_review(self):
        rev = self.revs["Q01-r03"]
        data = self.client.post(
            "/v1/drawings/Q01-r03/revisions",
            json=dict(binding=inspect(rev)["binding"], note="revision fixture"),
        ).json()
        self.assertEqual(data["parent"], rev.id)
        child = self.client.get("/v1/drawings/" + data["id"] + "/review").json()
        version=f"{1+max(int(r.version) for r in self.revs.values() if r.sha==rev.sha):02}"
        self.assertEqual((child["status"], child["covered"], child["version"]), ("pending", 29, version))
        self.assertEqual(child["format_report"]["pages"][0]["fields"]["REVISION"], version)
        self.assertNotEqual(child["dxf_sha256"], digest(rev.dxf))
