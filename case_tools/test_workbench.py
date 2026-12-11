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

    def test_pending_legacy_revision_can_request_one_bound_ai_review(self):
        from threading import Event
        from time import monotonic, sleep

        rev = next(r for r in self.revs.values() if r.name == "L 形五孔连接板" and not r.benchmark)
        endpoint = f"/v1/drawings/{rev.id}/auto-review"
        self.assertEqual(self.client.get(f"/v1/drawings/{rev.id}/review").json()["status"], "pending")
        started, finish = Event(), Event()
        observed = []

        def visual(prompt, schema, images, **kwargs):
            observed.append([digest(image) for image in images])
            started.set()
            finish.wait(6)
            return dict(decision="returned", reason="孔位需要补充", repair="missing_geometry",
                        pages=[dict(page=i, observed="已核对本页孔位", issues=["定位尺寸不足"])
                               for i in range(1, len(images) + 1)])

        failed_repair = dict(id="repair-test", state="failed", stage="修图未通过复核", failure_reason="孔位不足", attempt=1)
        with (patch("cad_pipeline.visual_review.codex_json", side_effect=visual),
              patch("cad_pipeline.workbench.repair.run", return_value=failed_repair) as auto_repair):
            try:
                first = self.client.post(endpoint, json={})
                self.assertEqual(first.status_code, 202, first.text)
                self.assertTrue(started.wait(5))
                again = self.client.post(endpoint, json={})
                self.assertEqual(again.status_code, 202)
                self.assertEqual(first.json()["id"], again.json()["id"])
                running = self.client.get(endpoint).json()
                self.assertEqual((running["state"], running["phase"], running["pages_total"]), ("running", "visual", 2))
            finally:
                finish.set()
            end = monotonic() + 8
            while monotonic() < end:
                if self.client.get(endpoint).json()["state"] == "returned":
                    break
                sleep(0.05)
        self.assertEqual(len(observed), 1)
        auto_repair.assert_called_once()
        report = self.client.get(f"/v1/drawings/{rev.id}/review").json()
        self.assertEqual(report["status"], "returned")
        self.assertEqual(report["binding"], report["ai_review"]["binding"])
        self.assertEqual(report["ai_review"]["revision"], rev.id)
        self.assertEqual(report["ai_review"]["documents"][0]["pdf_sha256"], digest(rev.pdf))
        self.assertEqual(observed[0], [p["image_sha256"] for p in report["ai_review"]["pages"]])

    def test_requested_visual_review_keeps_geometry_return_even_when_ai_approves(self):
        from cad_pipeline import visual_review

        rev = next(r for r in self.revs.values() if r.name == "L 形五孔连接板" and not r.benchmark)
        shutil.copyfile(rev.pdf, self.root / "drawing.pdf")
        docs = [dict(number="P001", pdf="drawing.pdf")]
        visual_review.render_pages(self.root, docs)
        answer = dict(decision="approved", reason="", repair="none", pages=[
            dict(page=i, observed="轮廓清晰", issues=[]) for i in range(1, len(rev.pages) + 1)
        ])
        with patch.object(visual_review, "codex_json", return_value=answer) as agent:
            result = visual_review.review(self.root, docs, {}, ["曲面缺少定形尺寸"], review_all_pages=True)
        self.assertEqual(agent.call_count, 1)
        self.assertEqual(len(result["pages"]), len(rev.pages))
        self.assertEqual((result["state"], result["repair"]), ("returned", "missing_geometry"))
        self.assertIn("曲面缺少定形尺寸", result["issues"])

    def test_visual_batch_contains_assembly_and_referenced_detail_pages(self):
        from cad_pipeline import visual_review
        from cad_pipeline.workbench.catalogue import documents

        rev = next(r for r in self.revs.values() if r.benchmark and r.name == "双销定位装配")
        docs = documents(rev)
        import pymupdf
        combined = self.client.get(f"/v1/drawings/{rev.id}/print.pdf")
        self.assertEqual(combined.status_code, 200)
        with pymupdf.open(stream=combined.content, filetype="pdf") as pdf:
            self.assertEqual(len(pdf), sum(len(d["pages"]) for d in docs))
            self.assertEqual([page.get_pixmap().samples for page in pdf], [
                page.get_pixmap().samples for d in docs
                for page in pymupdf.open(rev.dxf.parent / d["pdf"])
            ])
        expected = [(d["number"], i, page) for d in docs for i, page in enumerate(d["pages"], 1)]

        def answer(prompt, schema, images, **kwargs):
            return dict(decision="approved", reason="", repair="none", pages=[
                dict(page=i, observed="已读图", issues=[]) for i in range(1, len(images) + 1)
            ])

        with patch.object(visual_review, "codex_json", side_effect=answer) as agent:
            result = visual_review.review(rev.dxf.parent, docs, {}, [], review_all_pages=True)
        self.assertEqual(agent.call_count, 1)
        self.assertEqual(result["state"], "approved")
        self.assertEqual([(p["number"], p["page"], p["image"]) for p in result["pages"]], expected)

    def test_large_visual_review_keeps_complete_feature_rows_with_their_printed_page(self):
        import pymupdf
        from cad_pipeline import visual_review

        docs = [dict(number="P001", pdf="drawing.pdf")]
        with pymupdf.open() as pdf:
            for _ in range(9):
                pdf.new_page(width=200, height=150)
            pdf.save(self.root / "drawing.pdf")
        visual_review.render_pages(self.root, docs)
        features = {page: [f"surface-{page} " + "123.456 " * 185 + f"end-{page}"]
                    for page in range(1, 10)}
        prompts = []
        def answer(prompt, schema, images, **kwargs):
            first = 1 if not prompts else 9
            prompts.append(prompt)
            return dict(decision="approved", reason="", repair="none", pages=[
                dict(page=i, observed="轮廓及标注已读", issues=[])
                for i in range(first, first + len(images))
            ])
        with patch.object(visual_review, "codex_json", side_effect=answer):
            result = visual_review.review(self.root, docs, {"P001": {"by_page": features}}, [])
        self.assertEqual(result["state"], "approved")
        self.assertEqual(len(prompts), 2)
        self.assertIn("end-8", prompts[0])
        self.assertNotIn("surface-9", prompts[0])
        self.assertIn("end-9", prompts[1])
        self.assertNotIn("surface-8", prompts[1])

    def test_approved_legacy_pdf_exports_the_pngs_seen_by_ai(self):
        from cad_pipeline.workbench import review_jobs

        rev = next(r for r in self.revs.values() if r.name == "L 形五孔连接板" and not r.benchmark)
        answer = dict(decision="approved", reason="", repair="none", pages=[
            dict(page=i, observed="轮廓清晰", issues=[]) for i in range(1, len(rev.pages) + 1)
        ])
        with patch("cad_pipeline.visual_review.codex_json", return_value=answer):
            review_jobs.request(self.lib, rev, SimpleNamespace(submit=lambda fn, *args: fn(*args)))
        receipt = self.lib.record("ai-review", rev.id)
        self.assertEqual(receipt["state"], "approved")
        reviewed = [p["image_sha256"] for p in receipt["pages"]]
        self.assertNotEqual(reviewed, [digest(p) for p in rev.pages])
        plan = packs.preview(self.lib, dict(dataset="test", revisions=[rev.id], format="png", include_dxf=False))
        self.assertFalse(plan["excluded"], plan["excluded"])
        pack = packs.freeze(self.lib, "test", SimpleNamespace(
            plan_id=plan["plan_id"], plan_digest=plan["plan_digest"], version="test"))
        folder = self.lib.home / "packs" / pack["id"] / "public" / "Q001"
        self.assertEqual([digest(p) for p in sorted(folder.glob("*.png"))], reviewed)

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

    def test_spot_check_cannot_admit_a_pending_revision(self):
        rev = next(r for r in self.revs.values() if r.name == "L 形五孔连接板" and not r.benchmark)
        url = "/v1/drawings/" + rev.id
        self.client.post(url + "/reviews", json=dict(binding=inspect(rev)["binding"], action="approved",
                         author="抽检员", note="图框规范", page=1)).raise_for_status()
        audit = self.client.get(url + "/review").json()
        self.assertEqual(audit["decisions"][0]["action"], "approved")
        self.assertEqual(audit["status"], "pending")
        library = self.client.get("/v1/library").json()
        self.assertNotIn(rev.id, [v["id"] for p in library["parts"] for v in p["versions"]])
        self.assertIn(rev.id, [v["id"] for p in self.client.get("/v1/library?scope=processing").json()["parts"]
                               for v in p["versions"]])

    def test_review_poll_tracks_its_own_repair_after_worker_restart(self):
        key = "Q01-r02"
        active = dict(id="review-resumed", revision=key, state="running", phase="repair", repair_task="repair-a")
        self.lib.save("ai-review-job", key, active)
        task = dict(id="repair-a", parent_revision=key, state="verifying", stage="正在审阅修订图",
                    updated="2026-12-12", pages_done=4, pages_total=7)
        self.lib.save("repair", task["id"], task)
        self.lib.save("repair", "repair-b", dict(task, id="repair-b", state="failed", stage="上一次尝试"))
        endpoint = "/v1/drawings/" + key + "/auto-review"
        job = self.client.get(endpoint).json()
        self.assertEqual((job["repair_task"], job["stage"], job.get("pages_done")), ("repair-a", task["stage"], 4))
        self.lib.save("repair", task["id"], dict(task, state="completed", revision="approved-child"), replace=True)
        final = self.client.get(endpoint).json()
        self.assertEqual((final["state"], final["result_revision"]), ("approved", "approved-child"))
        self.assertEqual(self.lib.record("ai-review-job", key)["state"], "approved")
    def test_removed_pack_and_evaluation_are_hidden_and_restorable(self):
        pack = self.client.get("/v1/releases").json()[0]
        self.lib.save("evaluation", "test-record", dict(id="test-record", title="抽查", state="completed"))
        for endpoint, key in (("releases", pack["id"]), ("evaluations", "test-record")):
            url = "/v1/" + endpoint
            self.client.delete(url + "/" + key).raise_for_status()
            self.assertNotIn(key, [r["id"] for r in self.client.get(url).json()])
            self.assertEqual(self.client.get(url + "/" + key).status_code, 404)
            deleted = self.client.get("/v1/trash/" + endpoint).json()
            self.assertIn(key, [r["id"] for r in deleted])
            if endpoint == "releases":
                self.assertEqual(self.client.get(url + "/" + key + "/public.zip").status_code, 404)
            self.client.post("/v1/trash/" + endpoint + "/" + key + "/restore").raise_for_status()
            self.assertIn(key, [r["id"] for r in self.client.get(url).json()])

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

    def test_connection_probe_records_a_handshake_failure_without_dispatch(self):
        config = self.root / "coordinator.json"
        atomic_json(config, dict(provider="claude", model="requested", execution_backend="unified_gateway"))
        report = dict(status="failed", model_called=False, error_type="CadCallUnknown",
                      error="MCP initialize unconfirmed", mcp_handshake=dict(status="failed"),
                      cad_connection=dict(status="not_tested"))
        def probe(args, **kwargs):
            self.assertIn("cad-probe", args)
            self.assertNotIn("--launch-cad", args)
            output = Path(args[args.index("--output") + 1])
            atomic_json(output / "probe.json", report)
            return SimpleNamespace(returncode=2)
        with patch.object(fusion, "installation", return_value=(self.root, Path("python"), config)), \
             patch.object(fusion.subprocess, "run", side_effect=probe), \
             patch.object(fusion, "start", side_effect=AssertionError("unexpected dispatch")):
            response = self.client.post("/v1/fusion/connection-probes")
            self.assertEqual(response.status_code, 201, response.text)
            run = self.client.get("/v1/evaluations/" + response.json()["id"]).json()
        self.assertEqual(run["kind"], "connection_probe")
        self.assertEqual(run["requested_model"], "requested")
        self.assertEqual(run["last_completed_stage"], "configuration")
        self.assertEqual(run["state"], "unknown")
        self.assertFalse(run["model_called"])
        self.assertFalse(run["invocations"])
        self.assertIn("finished", run)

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

    def test_cli_export_freezes_pdf_and_png_without_mixing_gt_into_public_files(self):
        pdf_dir, png_dir = self.root / "approved-pdf", self.root / "approved-png"

        pdf_result = packs.export_approved(self.lib, pdf_dir, [self.revs["Q01-r03"].sha], "pdf")
        png_result = packs.export_approved(self.lib, png_dir, [self.revs["Q01-r03"].sha], "png")

        pdf_snapshot = read(Path(pdf_result["dataset"]))
        png_snapshot = read(Path(png_result["dataset"]))
        self.assertEqual(pdf_snapshot["settings"]["format"], "pdf")
        self.assertEqual(png_snapshot["settings"]["format"], "png")
        for snapshot, expected_suffix in ((pdf_snapshot, ".pdf"), (png_snapshot, ".png")):
            public = snapshot["id"]
            folder = self.lib.home / "packs" / public / "public" / "Q001"
            manifest = read(folder / "inputs.json")
            names = [row["path"] for row in manifest["files"]]
            self.assertTrue(all(name.lower().endswith(expected_suffix) for name in names if name != "TASK.md"))
            self.assertFalse(any(name.lower().endswith((".step", ".stp")) for name in names))
            self.assertTrue((self.lib.home / "packs" / public / "gt" / "Q001" / "gt.step").is_file())

    def test_jobs_link_each_result_and_distinguish_duplicates_from_conversions(self):
        rev = self.revs["Q01-r03"]
        report = dict(started="2026-12-11T00:00:00Z", finished="2026-12-11T00:01:00Z",
                      fetch_limit=2, convert_limit=1, new_models=1, converted=1, remaining={}, errors=[],
                      fetch=[dict(status="fetched", sha=rev.sha, path="first.step"),
                             dict(status="duplicate", sha=rev.sha, path="alias.step")],
                      convert=[dict(status="converted", sha=rev.sha)],
                      reviews=[dict(state="returned", sha=rev.sha, revision=rev.id, reason="孔深缺失")])
        atomic_json(self.lib.work / "runs" / "example.json", report)
        job, = self.client.get("/v1/jobs").json()
        self.assertEqual(job["progress"]["fetch"], {"fetched": 1, "duplicate": 1})
        self.assertEqual(job["progress"]["review"], {"returned": 1})
        self.assertEqual([(r["sha"], r["revision"], r["state"]) for r in job["outputs"]],
                         [(rev.sha, rev.id, "returned")])

    def test_reconstruction_scores_do_not_override_the_drawing_readback(self):
        source = next(r for r in self.revs.values() if r.benchmark and r.name == "盲孔板 01")
        url = f"/v1/drawings/{source.id}/reviews"
        self.lib.save("evaluation", "sample", dict(id="sample", revision=source.id, score=12, state="completed"))
        decision = dict(action="approved", author="sampling", note="核对原始 STEP", page=1)
        self.client.post(url, json=dict(decision, binding=inspect(source)["binding"])).raise_for_status()
        self.lib.save("evaluation", "sample", dict(id="sample", revision=source.id, score=100, state="completed"),
                      replace=True)
        folder = self.root / "depth-omitted"
        shutil.copytree(source.dxf.parent, folder)
        rev = replace(source, dxf=folder/"drawing.dxf", facts=folder/"model.json",
                      pdf=folder/"drawing.pdf", pages=[folder/p.name for p in source.pages], manifest=folder/"manifest.json")
        native = ezdxf.readfile(rev.dxf)
        depth = next(e for e in native.modelspace().query("TEXT") if e.dxf.text.startswith("DEPTH"))
        depth.dxf.text = "?"
        native.saveas(rev.dxf)
        manifest = read(rev.manifest)
        manifest["files"]["drawing.dxf"] = dict(sha256=digest(rev.dxf), bytes=rev.dxf.stat().st_size)
        atomic_json(rev.manifest, manifest)
        with patch.object(self.lib, "revisions", return_value={rev.id: rev}):
            answer = self.client.post(url, json=dict(decision, binding=inspect(rev)["binding"]))
        self.assertEqual(answer.status_code, 409, answer.text)

    def test_assembly_pack_keeps_drawings_and_reviewed_page_order_in_both_media(self):
        import hashlib
        import pymupdf

        rev = next(r for r in self.revs.values() if r.name == "双销定位装配" and r.benchmark)
        self.client.post("/v1/settings/admission", json={"minimum": 1}).raise_for_status()
        for medium in ("pdf", "png"):
            plan = packs.preview(self.lib, Build(dataset="assembly", revisions=[rev.id], format=medium).model_dump())
            snap = packs.freeze(self.lib, "assembly", SimpleNamespace(plan_id=plan["plan_id"],
                                plan_digest=plan["plan_digest"], version=medium))
            member, = snap["members"]
            archive = "/v1/releases/" + snap["id"] + "/"
            with ZipFile(BytesIO(self.client.get(archive + "public.zip").content)) as public, \
                 ZipFile(BytesIO(self.client.get(archive + "paired.zip").content)) as paired:
                self.assertEqual(set(paired.namelist()) - set(public.namelist()), {"gt/Q001/gt.step"})
                self.assertEqual(hashlib.sha256(paired.read("gt/Q001/gt.step")).hexdigest(), rev.sha)
                self.assertEqual(member["inputs"]["document_pages"],
                                 [dict(number="A001", first=1, last=2), dict(number="P001", first=3, last=3),
                                  dict(number="P002", first=4, last=4)])
                files = [f for f in member["inputs"]["files"] if f["path"] != "TASK.md"]
                for item in files:
                    name = "public/Q001/" + item["path"]
                    self.assertEqual(public.read(name), paired.read(name))
                    self.assertEqual(hashlib.sha256(public.read(name)).hexdigest(), item["sha256"])
                if medium == "pdf":
                    self.assertEqual([f["path"] for f in files], ["DRAWINGS.pdf"])
                    with pymupdf.open(stream=public.read("public/Q001/DRAWINGS.pdf"), filetype="pdf") as pdf:
                        self.assertEqual([hashlib.sha256(page.get_pixmap(dpi=160, alpha=False).tobytes("png")).hexdigest()
                                          for page in pdf], [digest(p) for p in rev.pages])
                else:
                    self.assertEqual([f["sha256"] for f in files], [digest(p) for p in rev.pages])

    def test_repair_requests_share_a_task_bound_to_the_returned_revision(self):
        rev = self.revs["Q01-r03"]
        binding = inspect(rev)["binding"]
        queued = []
        self.app.state.repair_queue = SimpleNamespace(submit=lambda *args: queued.append(args))
        self.client.post(
            f"/v1/drawings/{rev.id}/reviews",
            json=dict(action="returned", author="reviewer", note="孔位文字拥挤", page=1, binding=binding),
        ).raise_for_status()

        self.assertEqual(len(queued), 1, "A spot-check return must immediately enqueue repair")
        first = self.client.post(f"/v1/drawings/{rev.id}/repair-tasks", json={})
        second = self.client.post(f"/v1/drawings/{rev.id}/repair-tasks", json={})

        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(second.status_code, 202, second.text)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(len(queued), 1)
        task = self.client.get(f"/v1/repair-tasks/{first.json()['id']}").json()
        self.assertEqual(task["parent_revision"], rev.id)
        self.assertEqual(task["drawing_binding"], binding)
        self.assertIn("孔位文字拥挤", task["issues"])
        self.client.post(
            f"/v1/drawings/{rev.id}/reviews",
            json=dict(action="approved", author="reviewer", note="图框清楚", page=1, binding=binding),
        ).raise_for_status()
        self.assertEqual(self.client.get(f"/v1/drawings/{rev.id}/review").json()["status"], "returned")

    def test_successful_repair_saves_an_approved_child_bound_to_its_parent(self):
        rev = self.revs["Q01-r03"]
        binding = inspect(rev)["binding"]
        jobs = []
        self.app.state.repair_queue = SimpleNamespace(submit=lambda *args: jobs.append(args))
        self.client.post(
            f"/v1/drawings/{rev.id}/reviews",
            json=dict(action="returned", author="reviewer", note="布局需调整", page=1, binding=binding),
        ).raise_for_status()
        task = self.client.post(f"/v1/drawings/{rev.id}/repair-tasks", json={}).json()
        original_sha = digest(rev.dxf)
        def answer(prompt, schema, images, **context):
            if "action" in schema["properties"]:
                self.assertEqual(digest(context["step"]), rev.sha)
                self.assertEqual(digest(context["workspace"] / "parent/drawing.dxf"), original_sha)
                self.assertEqual([digest(p) for p in images], [digest(p) for p in rev.pages])
                self.assertIn("布局需调整", prompt)
                return {"action": "spread", "reason": "分开引线文字",
                        "issues": ["移开拥挤文字", "用最终图页核对文字和引线位置"]}
            return {"decision": "approved", "repair": "none", "reason": "",
                    "pages": [{"page": i, "observed": "测试审查图页", "issues": []}
                              for i in range(1, len(images) + 1)]}

        with patch("cad_pipeline.visual_review.codex_json", side_effect=answer):
            jobs[0][0](*jobs[0][1:])

        completed = self.client.get(f"/v1/repair-tasks/{task['id']}").json()
        child = self.lib.resolve(completed["revision"])
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(child.parent, rev.id)
        self.assertTrue(child.benchmark)
        self.assertEqual(digest(rev.dxf), original_sha)
        self.assertEqual(inspect(child)["covered"], inspect(child)["total"])
        self.assertEqual(completed["agent"]["response"]["action"], "spread")
        self.assertEqual(len(self.lib.record("ai-review", child.id)["pages"]), 2)
        again = self.client.post(f"/v1/drawings/{rev.id}/repair-tasks", json={}).json()
        self.assertEqual(again["id"], task["id"])
        self.assertEqual(len(jobs), 1)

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
