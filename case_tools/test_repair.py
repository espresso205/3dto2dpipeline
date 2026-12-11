"""Verify restart and idempotency at the HTTP/worker boundary of drawing repair."""

import base64
import shutil
import unittest
from contextlib import closing, redirect_stderr
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import ezdxf
from fastapi.testclient import TestClient

from cad_pipeline import RECIPE
from cad_pipeline.auto_review import audit_one, directory, review_batch, revision_id
from cad_pipeline.storage import atomic_json, connect, digest, model_path, now, writer
from cad_pipeline.workbench import edited, repair
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.inspection import inspect
from cad_pipeline.workbench.library import read


class Queue:
    def __init__(self):
        self.jobs = []

    def submit(self, func, *args):
        self.jobs.append((func, args))


class RepairLifecycle(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app(Path(directory.name))
        self.lib = self.app.state.library
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.queue = Queue()
        self.app.state.repair_queue = self.queue
        self.parent = self.lib.resolve("Q01-r02")
        self.endpoint = f"/v1/drawings/{self.parent.id}/repair-tasks"
        self.client.post(
            f"/v1/drawings/{self.parent.id}/reviews",
            json={
                "action": "returned",
                "author": "unit test",
                "page": 1,
                "binding": inspect(self.parent)["binding"],
                "note": "第 1 页图幅有误",
            },
        ).raise_for_status()

    def test_failed_attempt_is_reused_until_explicit_retry(self):
        first = self.client.post(self.endpoint, json={}).json()
        self.lib.save("repair", first["id"], dict(first, state="failed"), replace=True)
        again = self.client.post(self.endpoint, json={}).json()
        self.assertEqual(again["id"], first["id"])
        response = self.client.post(self.endpoint, json={"retry_of": first["id"]})
        self.assertEqual(response.status_code, 202, response.text)
        second = response.json()
        duplicate = self.client.post(self.endpoint, json={"retry_of": first["id"]}).json()
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(duplicate["id"], second["id"])
        self.assertEqual(second["retry_of"], first["id"])
        self.assertEqual(len(self.queue.jobs), 2)

    def test_retry_accepts_new_receipt_issues_on_the_same_returned_drawing(self):
        first = self.client.post(self.endpoint, json={}).json()
        self.lib.save("repair", first["id"], dict(first, state="failed", issues=["旧逐页回执给出的退回原因"]),
                      replace=True)
        response = self.client.post(self.endpoint, json={"retry_of": first["id"]})
        self.assertEqual(response.status_code, 202, response.text)
        second = response.json()
        self.assertEqual(second["state"], "queued")
        self.assertEqual(second["parent_revision"], self.parent.id)
        self.assertEqual(second["retry_of"], first["id"])
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(len(self.queue.jobs), 2)

    def test_retry_delivers_the_rejected_candidate_and_its_new_page_findings(self):
        first = self.client.post(self.endpoint, json={}).json()
        root = self.lib.home / "repair-attempts" / first["id"]
        drawing = root / "drawing"
        drawing.mkdir(parents=True)
        shutil.copyfile(self.parent.pages[0], drawing / "sheet-1.png")
        shutil.copyfile(self.parent.pdf, drawing / "drawing.pdf")
        shutil.copyfile(self.parent.dxf, drawing / "drawing.dxf")
        atomic_json(drawing / "model.json", {"documents": [{
            "number": "Q01", "pages": ["sheet-1.png"], "pdf": "drawing.pdf", "dxf": "drawing.dxf"}]})
        detail = "Q01 第 1 页　宽度数字横穿 A—A 剖切线"
        self.lib.save("repair", first["id"], dict(first, state="failed", unresolved=[detail],
                      attempt_files=repair._inventory(root)), replace=True)
        second = self.client.post(self.endpoint, json={"retry_of": first["id"]}).json()
        self.assertIn(detail, second["issues"])
        folder = self.lib.home / "repair-attempts" / second["id"] / "inputs"
        inputs, source = repair._stage_inputs(self.lib, self.parent, second, folder)
        self.assertEqual(digest(source), self.parent.sha)
        self.assertEqual(inputs["previous_attempt"], first["id"])
        self.assertEqual(inputs["pages"], ["previous/sheet-1.png"])
        self.assertEqual(inputs["files"]["previous/drawing.dxf"], digest(drawing / "drawing.dxf"))
        self.assertEqual(digest(folder / inputs["pages"][0]), digest(drawing / "sheet-1.png"))

    def test_layout_agent_can_reposition_the_displayed_dimension_without_moving_its_witnesses(self):
        from cad_pipeline.sheets import Drawing

        stage = self.lib.work / "layout-candidate"
        stage.mkdir()
        sheet = Drawing("P001", "尺寸标注", revision="02")
        sheet.sheet("俯视图")
        sheet.dim("台阶长度", (24, 100), (64, 100), (40, 110), 0, 1, 40)
        drawing = sheet.save(stage, "drawing")
        from cad_pipeline.visual_review import render_pages
        render_pages(stage, [drawing])
        facts = dict(documents=[drawing])
        witnesses = drawing["annotations"][0]["points"]
        before = digest(stage / "sheet-1.png")
        instruction = dict(document="P001", annotation=drawing["annotations"][0]["id"], x=48, y=123)
        with patch("cad_pipeline.visual_review.codex_json", return_value={"moves":[instruction]}):
            changed = repair.apply_layout_feedback(stage, facts, ["第 1 页长度尺寸文字与剖切线相交"], self.lib.work)
        self.assertTrue(changed)
        saved = ezdxf.readfile(stage / "drawing.dxf")
        dim, = saved.modelspace().query("DIMENSION")
        self.assertEqual([tuple(v)[:2] for v in (dim.dxf.defpoint2, dim.dxf.defpoint3)], witnesses)
        self.assertEqual(list(dim.get_geometry_block().query("MTEXT")[0].dxf.insert)[:2], [48, 123])
        self.assertAlmostEqual(dim.get_measurement(), 40)
        self.assertNotEqual(digest(stage / "sheet-1.png"), before)

    def test_batch_follows_the_returned_parent_task_when_geometry_cannot_be_repaired(self):
        parent = next(r for r in self.lib.revisions().values() if r.benchmark and r.name == "通孔板 01")
        source = self.lib.work / model_path(parent.sha)
        source.parent.mkdir(parents=True)
        shutil.copyfile(parent.step, source)
        folder = directory(self.lib.work, parent.sha, 0)
        shutil.copytree(parent.dxf.parent, folder)
        manifest = read(folder / "manifest.json")
        manifest.update(recipe=RECIPE)
        atomic_json(folder / "manifest.json", manifest)
        with closing(connect(self.lib.work)) as db, db:
            db.execute("INSERT INTO models VALUES(?,?,?)", (parent.sha, source.stat().st_size, now()))
            db.execute(
                "INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    "local-test",
                    "1",
                    "fixture.step",
                    source.stat().st_size,
                    "",
                    parent.sha,
                    "fetched",
                    None,
                    now(),
                ),
            )
            db.execute(
                "INSERT INTO drawings VALUES(?,?,?,?,?)", (parent.sha, RECIPE, "converted", None, now())
            )
        key = revision_id(folder)
        self.lib.save(
            "ai-review",
            key,
            {
                "revision": key,
                "sha": parent.sha,
                "state": "returned",
                "repair": "missing_geometry",
                "reason": "退回尺寸",
                "issues": ["定位尺寸缺失"],
            },
        )
        job = self.client.post(f"/v1/drawings/{key}/repair-tasks", json={}).json()
        self.lib.save("repair", job["id"], dict(job, state="failed", failure_reason="仍未核验"), replace=True)
        self.assertEqual(audit_one(self.lib.work, parent.sha).get("repair_task"), job["id"])
        progress = StringIO()
        with redirect_stderr(progress):
            results = review_batch(self.lib.work, [parent.sha], 1)
        self.assertEqual(results[0]["repair_task"], job["id"])
        self.assertIn(f"[review 1/1] returned  {key}", progress.getvalue())

    def test_recovery_reuses_task_and_respects_another_running_process(self):
        job = self.client.post(self.endpoint, json={}).json()
        self.lib.save("repair", job["id"], dict(job, state="verifying"), replace=True)
        recovered = Queue()
        with writer(self.lib.home / "repair-locks" / job["id"]):
            repair.recover(self.lib, recovered)
            self.assertEqual(len(recovered.jobs), 1)
            func, args = recovered.jobs[0]
            latest = func(*args)
            self.assertEqual((latest["id"], latest["state"]), (job["id"], "verifying"))
        with patch("cad_pipeline.visual_review.codex_json", side_effect=ValueError("test agent unavailable")):
            latest = func(*args)
        self.assertEqual(latest["state"], "failed")
        self.assertIn("第 1 页图幅有误", latest["unresolved"])
        self.assertEqual(latest["geometry"]["covered"], 29)
        for path in ("agent.json", "visual.json", "drawing/drawing.pdf", "drawing/sheet-1.png"):
            result = self.client.get(f"/v1/repair-tasks/{job['id']}/files/{path}")
            self.assertEqual(result.status_code, 200, result.text[:80] if result.status_code != 200 else "")

    def test_an_approval_without_page_receipts_cannot_publish(self):
        job = self.client.post(self.endpoint, json={}).json()
        with (
            patch(
                "cad_pipeline.visual_review.codex_json",
                return_value={
                    "action": "regenerate",
                    "issues": ["第 1 页图幅有误"],
                    "reason": "重生成 A4 版式",
                },
            ),
            patch("cad_pipeline.auto_review.review_revision", return_value={"state": "approved"}),
        ):
            result = repair.run(self.lib, job["id"])
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("revision", result)
        self.assertTrue(result["attempt_files"])

    def test_revision_without_dxf_rebuilds_a_legacy_assembly_and_edits_preserve_all_sheets(self):
        parent = next(r for r in self.lib.revisions().values() if r.benchmark and r.name == "双销定位装配")
        request = SimpleNamespace(binding=inspect(parent)["binding"], dxf=None, number=None, note="新模板")
        fresh = edited.derive(self.lib, parent, request, self.queue)
        child = self.lib.resolve(fresh["id"])
        facts = read(child.facts)
        self.assertEqual(facts.get("drawing_format"), "a4-title-grid-cn/1")
        self.assertEqual(facts["part_name"], parent.name)
        documents = facts["documents"]
        self.assertEqual([d["number"] for d in documents], ["A001", "P001", "P002"])
        last = documents[-1]
        edited_file = self.lib.work / "edited.dxf"
        native = ezdxf.readfile(child.dxf.parent / last["dxf"])
        native.modelspace().add_text("检验文字", dxfattribs={"height": 2.5, "insert": (12, 25)})
        native.saveas(edited_file)
        request = SimpleNamespace(
            binding=inspect(child)["binding"],
            dxf=base64.b64encode(edited_file.read_bytes()),
            number=last["number"],
            note="修改组件详图",
        )
        updated = edited.derive(self.lib, child, request, self.queue)
        final = self.lib.resolve(updated["id"])
        for doc in read(final.facts)["documents"]:
            native = ezdxf.readfile(final.dxf.parent / doc["dxf"])
            grids = list(native.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'))
            self.assertEqual(len(grids), len(doc["pages"]))
            for title in grids:
                self.assertEqual(title.get_attrib_text("REVISION"), final.version)
                self.assertEqual(title.get_attrib_text("DATE"), date.today().isoformat())
            self.assertNotEqual(digest(final.dxf.parent / doc["pdf"]), digest(child.dxf.parent / doc["pdf"]))
            if doc["number"] == last["number"]:
                self.assertIn("检验文字", [t.dxf.text for t in native.modelspace().query("TEXT")])

    def test_edited_nema_rows_are_read_from_the_saved_candidate(self):
        parent = next(r for r in self.lib.revisions().values() if r.benchmark and r.sha == self.parent.sha)
        doc = ezdxf.readfile(parent.dxf)
        bore = next(r for r in inspect(parent)["rows"] if r["id"] == "bore_d")
        dim = next(doc.entitydb[h] for h in bore["handles"] if doc.entitydb[h].dxftype() == "DIMENSION")
        dim.dxf.text = "999"
        edited_file = self.lib.work / "edited.dxf"
        doc.saveas(edited_file)
        request = SimpleNamespace(
            binding=inspect(parent)["binding"],
            dxf=base64.b64encode(edited_file.read_bytes()),
            number="Q01",
            note="验证错误孔径",
        )
        result = edited.derive(self.lib, parent, request, self.queue)
        audit = inspect(self.lib.resolve(result["id"]))
        readback = next(r for r in audit["rows"] if r["id"] == "bore_d")
        self.assertTrue(readback["issues"])
        self.assertLess(audit["covered"], audit["total"])
