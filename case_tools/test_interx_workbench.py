"""Workbench contract for a published stock drawing and its independent review."""

import shutil
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from cad_pipeline.auto_review import revision_id
from cad_pipeline.storage import atomic_json, connect, digest, model_path
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.library import ROOT, read


class InterxWorkbench(unittest.TestCase):
    def setUp(self):
        legacy = patch("cad_pipeline.RECIPE", "interx-step-915595c")
        legacy.start()
        self.addCleanup(legacy.stop)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.app = create_app(self.work)
        self.lib = self.app.state.library
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        sample = ROOT / "data/examples-v1"
        member = read(sample / "dataset.json")["members"][0]
        self.sha = member["sha256"]
        self.recipe = "interx-step-915595c"
        old = (sample / member["drawing"]).parent
        self.old_id = f"P-{self.sha[:12]}-{digest(old / 'drawing.dxf')[:12]}"
        step = self.work / model_path(self.sha)
        step.parent.mkdir(parents=True)
        shutil.copyfile(sample / member["step"], step)
        with closing(connect(self.work)) as db, db:
            db.execute("INSERT INTO models VALUES (?,?,?)", (self.sha, step.stat().st_size, "2026-12-12"))
            db.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?, ?,?)",
                       ("local", "v1", "plate.step", step.stat().st_size, "", self.sha, "fetched", "", "2026-12-12"))
            db.execute("INSERT INTO drawings VALUES (?,?,?,?,?)",
                       (self.sha, self.recipe, "converted", "", "2026-12-12"))
        self.folder = self.work / "drawings" / self.recipe / self.sha
        raw = self.folder / "draw"
        raw.mkdir(parents=True)
        for name in ("drawing.dxf", "drawing.pdf", "sheet-1.png", "sheet-2.png"):
            shutil.copyfile(old / name, self.folder / name)
        shutil.copyfile(old / "drawing.dxf", raw / "drawing.dxf")
        # Distinct bytes make an alias to the primary file observable.
        (raw / "hole_detail.dxf").write_bytes((old / "drawing.dxf").read_bytes() + b"\n")
        self.docs = [
            {"number": "S1", "pdf": "draw/drawing.pdf", "dxf": "draw/drawing.dxf", "pages": ["sheet-1.png"]},
            {"number": "S2", "pdf": "draw/hole_detail.pdf", "dxf": "draw/hole_detail.dxf", "pages": ["sheet-2.png"]},
        ]
        for doc in self.docs:
            shutil.copyfile(old / "drawing.pdf", self.folder / doc["pdf"])
        atomic_json(self.folder / "model.json", {"documents": self.docs, "solid_count": 1})
        self.publish("needs_revision")

    def publish(self, status):
        passed = status == "mechanical_checks_passed"
        self.report = dict(schema="cad-drafting.independent-drawing-review/1", status=status, passed=passed,
                           source_sha256=self.sha, expected_source_sha256=self.sha, mechanical_checks_passed=passed,
                           complete_review_passed=False, manufacturing_release=False, native_validation_passed=False,
                           needs_human_review=True, checks=[{"check": "dimension_text_readback", "status": "passed"}],
                           dimensions=[{"file": "drawing.dxf", "handle": str(i)} for i in range(6)],
                           issues=[] if passed else [{"code": "dxf_text_too_small", "message": "Text height",
                                                      "file": "hole_detail.dxf", "count": 21}],
                           questions=[], pdf_pages=[], uncovered_checks=["complete_feature_coverage",
                           "independent_source_dimension_mapping"], scope="Saved derived artifacts only.")
        atomic_json(self.folder / "upstream-review.json", self.report)
        files = {p.relative_to(self.folder).as_posix(): {"bytes": p.stat().st_size, "sha256": digest(p)}
                 for p in self.folder.rglob("*") if p.is_file() and p.name != "manifest.json"}
        atomic_json(self.folder / "manifest.json", dict(schema="step-drawing/1", recipe=self.recipe,
                    source_sha256=self.sha, files=files, template="interx-step", review=status))
        self.key = revision_id(self.folder)
        self.url = "/v1/drawings/" + self.key

    def test_processing_uses_official_state_and_keeps_historical_identity(self):
        for state in ("needs_revision", "mechanical_checks_passed", "needs_input"):
            with self.subTest(state=state):
                self.publish(state)
                result = self.client.get("/v1/library?scope=processing")
                self.assertEqual(result.status_code, 200, result.text[:250])
                part = next(p for p in result.json()["parts"] if p["sha"] == self.sha)
                versions = {v["id"]: v for v in part["versions"]}
                self.assertIn(self.key, versions)
                self.assertEqual(versions[self.key]["review"], state)
                self.assertEqual(versions[self.key]["pages"], 2)
                self.assertIn(self.old_id, versions)
                self.assertFalse(part["eligible"])
                approved = self.client.get("/v1/library").json()["parts"]
                self.assertNotIn(self.key, [v["id"] for p in approved for v in p["versions"]])
        historical = self.client.get(f"/v1/drawings/{self.old_id}/review").json()
        self.assertEqual(historical["status"], "pending")
        self.assertIn(self.key, [v["id"] for v in historical["versions"]])

    def test_saved_report_serves_both_review_routes_without_ai_or_repair(self):
        detail = self.client.get(self.url + "/review")
        self.assertEqual(detail.status_code, 200, detail.text[:250])
        data = detail.json()
        self.assertEqual(data["status"], self.report["status"])
        self.assertEqual(data["upstream_review"], self.report)
        self.assertIsNone(data["total"])
        self.assertIsNone(data["covered"])
        for response in (self.client.get(self.url + "/auto-review"), self.client.post(self.url + "/auto-review")):
            self.assertEqual(response.json()["state"], self.report["status"])
            self.assertFalse(response.json()["mechanical_checks_passed"])
        for kind in ("ai-review", "ai-review-job", "repair"):
            self.assertFalse(any(row.get("revision") == self.key or row.get("parent_revision") == self.key
                                 for row in self.lib.records(kind)))

    def test_complete_pdf_sheets_and_raw_dxf_are_served_verbatim(self):
        detail = self.client.get(self.url + "/review")
        self.assertEqual(detail.status_code, 200, detail.text[:250])
        self.assertEqual(detail.json()["documents"], self.docs)
        for name in ["drawing.pdf", "drawing.dxf", "upstream-review.json",
                     *(d["dxf"] for d in self.docs), *(d["pages"][0] for d in self.docs)]:
            response = self.client.get(self.url + "/assets/" + name)
            self.assertEqual(response.status_code, 200, name)
            self.assertEqual(response.content, (self.folder / name).read_bytes(), name)
        self.assertEqual(self.client.get(self.url + "/print.pdf").content, (self.folder / "drawing.pdf").read_bytes())
        (self.folder / "draw/private.txt").write_text("outside drawing inventory")
        self.assertEqual(self.client.get(self.url + "/assets/draw/private.txt").status_code, 404)

    def test_legacy_operations_cannot_create_evidence_for_stock_drawing(self):
        detail = self.client.get(self.url + "/review")
        self.assertEqual(detail.status_code, 200, detail.text[:250])
        binding = detail.json()["binding"]
        self.assertEqual(self.client.get(self.url + "/assets/reference-1.png").status_code, 404)
        self.assertEqual(self.client.post(self.url + "/repair-tasks").status_code, 409)
        self.assertEqual(self.client.post(self.url + "/revisions", json=dict(binding=binding, note="retry")).status_code, 409)
        self.assertFalse((self.lib.home / "projections" / self.key).exists())
        self.assertFalse(self.lib.records("repair"))

    def test_modified_report_cannot_supply_a_passing_verdict(self):
        atomic_json(self.folder / "upstream-review.json", {**self.report, "status": "mechanical_checks_passed"})
        for response in (self.client.get(self.url + "/review"), self.client.post(self.url + "/auto-review")):
            self.assertIn(response.status_code, (409, 422), response.text[:250])
        processing = self.client.get("/v1/library?scope=processing")
        self.assertEqual(processing.status_code, 200)
        states = {v["id"]: v["review"] for p in processing.json()["parts"] for v in p["versions"]}
        self.assertEqual(states[self.key], "review_unavailable")
        self.assertEqual(states[self.old_id], "pending")

    def test_regenerate_from_a_historical_revision_keeps_the_official_job(self):
        parent = next(r for r in self.lib.revisions().values() if r.benchmark and r.name == "通孔板 01")
        url = "/v1/drawings/" + parent.id
        binding = self.client.get(url + "/review").json()["binding"]
        response = self.client.post(url + "/revisions", json=dict(binding=binding, note="Use stock converter"))
        self.assertEqual(response.status_code, 201, response.text[:250])
        child = self.lib.resolve(response.json()["id"])
        self.assertEqual(child.id, revision_id(child.dxf.parent))
        self.assertEqual(child.parent, parent.id)
        self.assertTrue((child.dxf.parent / "draw/receipt.json").is_file())
        source = Path(read(child.dxf.parent / "draw/receipt.json")["source"]["path"])
        self.assertEqual(digest(source), parent.sha)
        report = read(child.dxf.parent / "upstream-review.json")
        detail = self.client.get(f"/v1/drawings/{child.id}/review").json()
        self.assertEqual(detail["upstream_review"], report)
        self.assertEqual(detail["status"], report["status"])
        self.assertIn("Use stock converter", [v["note"] for v in detail["versions"]])

    def test_historical_repair_keeps_failed_upstream_candidate_and_reason(self):
        parent = "Q01-r02"
        url = "/v1/drawings/" + parent
        binding = self.client.get(url + "/review").json()["binding"]
        queued = []
        self.app.state.repair_queue = SimpleNamespace(submit=lambda *job: queued.append(job))
        self.client.post(url + "/reviews", json=dict(binding=binding, action="returned", author="test",
                                                     note="Check text height")).raise_for_status()
        (run, lib, key), = queued
        with patch("cad_pipeline.visual_review.codex_json", side_effect=AssertionError("unexpected legacy review")):
            result = run(lib, key)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result.get("upstream_status"), "needs_revision", result.get("failure_reason"))
        child = self.lib.resolve(result["upstream_revision"])
        report = self.client.get(f"/v1/drawings/{child.id}/assets/upstream-review.json").json()
        self.assertEqual(report["status"], result["upstream_status"])
        self.assertIn(report["issues"][0]["message"], result["failure_reason"])
        self.assertNotIn("revision", result)
        self.lib.save("ai-review-job", parent, dict(revision=parent, id="historical-review", state="running",
                                                    phase="repair", repair_task=key))
        progress = self.client.get(url + "/auto-review").json()
        self.assertEqual(progress["state"], report["status"])
        self.assertEqual(progress["result_revision"], child.id)

    def test_completed_generation_with_a_mechanical_pass_waits_for_engineering_review(self):
        self.publish("mechanical_checks_passed")
        url = "/v1/drawings/" + self.old_id
        binding = self.client.get(url + "/review").json()["binding"]
        queued = []
        self.app.state.repair_queue = SimpleNamespace(submit=lambda *job: queued.append(job))
        self.client.post(url + "/reviews", json=dict(binding=binding, action="returned", author="test",
                                                     note="Verify tolerances")).raise_for_status()
        (run, lib, key), = queued
        # This test exercises the task transition after the converter has produced its evidence.
        with (patch("cad_pipeline.workbench.repair.generate_upstream", return_value=(self.key, self.report)),
              patch("cad_pipeline.workbench.repair.register_upstream")):
            result = run(lib, key)
        self.assertEqual(result["upstream_status"], "mechanical_checks_passed")
        self.assertEqual(result["state"], "pending_review")
        self.assertFalse(result["failure_reason"])
        self.assertIn("Verify tolerances", result["unresolved"])
        self.assertIn("complete_feature_coverage", result["unresolved"])


if __name__ == "__main__":
    unittest.main()
