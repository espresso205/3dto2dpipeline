"""Permanent deletion is scoped to one inventory, including after restart."""

import json
import shutil
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from cad_pipeline.storage import atomic_json, connect, digest, model_path
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.library import ROOT


class PermanentDelete(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.restart()

    def restart(self):
        app = create_app(self.root)
        self.lib = app.state.library
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def purge(self, section, key, status=200):
        response = self.client.delete(f"/v1/{section}/{key}/permanent")
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_completed_and_recycled_runs_collect_only_unshared_objects(self):
        shared = "a" * 64
        path = self.lib.home / "objects" / "aa" / shared
        path.parent.mkdir(parents=True)
        path.write_bytes(b"evidence")
        for key in ("eval-a", "eval-b"):
            self.lib.save(
                "evaluation",
                key,
                {"id": key, "state": "completed", "artifacts": {"model": shared}},
            )
            (self.lib.home / "evaluations" / key).mkdir(parents=True)
        self.client.delete("/v1/evaluations/eval-a").raise_for_status()
        self.purge("evaluations", "eval-a")
        self.assertTrue(path.exists())
        self.assertFalse((self.lib.home / "evaluations/eval-a").exists())
        self.assertFalse(self.client.get("/v1/trash/evaluations").json())
        self.assertEqual(
            self.client.post("/v1/trash/evaluations/eval-a/restore").status_code, 404
        )
        self.purge("evaluations", "eval-b")
        self.assertFalse(path.exists())
        self.purge("evaluations", "eval-b", 404)

    def test_sample_release_and_history_stay_removed_without_touching_shared_files(
        self,
    ):
        snap = self.client.get("/v1/releases").json()[0]
        key = snap["id"]
        self.lib.save(
            "evaluation", "ref", {"id": "ref", "state": "completed", "release": key}
        )
        self.client.delete("/v1/evaluations/ref").raise_for_status()
        self.purge("releases", key, 409)
        self.purge("evaluations", "ref")
        self.client.delete("/v1/releases/" + key).raise_for_status()
        self.purge("releases", key)
        self.purge("evaluations", "r02-probe")
        self.restart()
        self.assertEqual(self.client.get("/v1/releases/" + key).status_code, 404)
        for kind in ("releases", "packs"):
            self.assertFalse((self.lib.home / kind / key).exists())
        self.assertEqual(
            self.client.get("/v1/evaluations/r02-probe/files/probe.json").status_code,
            404,
        )
        self.assertFalse(
            any(
                r["id"] == "r02-probe"
                for r in self.client.get("/v1/evaluations").json()
            )
        )

    def test_jobs_remove_report_log_and_upload_but_not_source(self):
        outside = self.root / "source.step"
        outside.write_bytes(b"source")
        for prefix in ("upload-", "cli-"):
            key = prefix + "1"
            report = self.root / "runs" / (key + ".json")
            atomic_json(
                report,
                {
                    "started": "2026",
                    "fetch_limit": 1,
                    "convert_limit": 0,
                    "new_models": 0,
                    "converted": 0,
                    "remaining": {},
                    "errors": [],
                    "fetch": [],
                    "convert": [],
                },
            )
            if prefix == "upload-":
                self.lib.save(
                    "job",
                    key,
                    {
                        "id": key,
                        "created": "2026",
                        "state": "completed",
                        "source": "upload",
                        "result": {"report": str(report)},
                        "request": {"upload_id": key},
                    },
                )
                log = self.lib.home / "jobs" / (key + ".log")
                log.parent.mkdir(exist_ok=True)
                log.write_text("log")
                (self.root / "uploads" / key).mkdir(parents=True)
                self.client.delete("/v1/jobs/" + key).raise_for_status()
            self.purge("jobs", key)
            self.assertFalse(report.exists())
            self.assertFalse((self.root / "uploads" / key).exists())
        self.assertFalse(log.exists())
        self.assertTrue(outside.exists())
        self.assertFalse(self.client.get("/v1/jobs").json())

    def test_shared_example_and_unrelated_blind_sheets_survive_in_other_contexts(self):
        rev = self.lib.resolve("Q01-r02")
        for kind in ("pack", "release"):
            for snap in self.lib.records(kind):
                if any(m["sha"] == rev.sha for m in snap["members"]):
                    self.purge("releases", snap["id"])
        for row in self.client.get("/v1/evaluations").json():
            if row.get("revision") in {"Q01-r02", "Q01-r03"}:
                self.purge("evaluations", row["id"])
        other = next(r for r in self.lib.revisions().values() if r.sha != rev.sha)
        sheets = [
            {"sheet": "S1", "revision": rev.id},
            {"sheet": "S2", "revision": other.id},
        ]
        self.lib.save("sample", "mixed", {"id": "mixed", "sheets": sheets})
        self.lib.save(
            "observations",
            "both",
            {
                "id": "both",
                "pack": "mixed",
                "observations": [{"sheet": "S1"}, {"sheet": "S2"}],
            },
        )
        self.purge("parts", rev.sha)
        self.restart()
        self.assertNotIn(rev.id, self.lib.revisions())
        self.assertTrue(rev.step.exists())
        self.assertEqual(self.lib.resolve(other.id).sha, other.sha)
        sample = self.client.get("/v1/blind-reviews").json()[0]
        self.assertEqual(sample["sheets"], sheets[1:])
        self.assertEqual(sample["reports"][0]["observations"], [{"sheet": "S2"}])
        self.assertEqual(self.client.get("/v1/metrics/weekly").status_code, 200)
        self.assertEqual(
            self.client.get("/v1/drawings/Q01-r02/assets/source.step").status_code, 404
        )

    def test_running_and_unsafe_entries_are_never_removed(self):
        self.lib.save("job", "busy", {"id": "busy", "state": "running"})
        self.purge("jobs", "busy", 409)
        self.lib.save("evaluation", "busy", {"id": "busy", "state": "scoring"})
        self.purge("evaluations", "busy", 409)
        self.lib.save(
            "evaluation",
            "unsafe",
            {"id": "unsafe", "state": "completed", "plugin_job_id": "../releases"},
        )
        self.purge("evaluations", "unsafe", 409)
        self.assertTrue((self.lib.home / "releases").exists())
        self.assertTrue(self.lib.record("evaluation", "unsafe"))

    def test_part_deletes_all_versions_and_cached_files_with_rollback(self):
        source = ROOT / "cases/nx75-plate-demo/plate-nx.step"
        sha = digest(source)
        target = self.root / model_path(sha)
        target.parent.mkdir(parents=True)
        shutil.copyfile(source, target)
        with closing(connect(self.root)) as db, db:
            db.execute("INSERT INTO models VALUES (?,1,'now')", (sha,))
            db.execute(
                "INSERT INTO sources VALUES ('local','1','plate.step',1,'',?,'fetched',NULL,'now')",
                (sha,),
            )
            db.execute(
                "INSERT INTO drawings VALUES (?,'test','failed',NULL,'now')", (sha,)
            )
        folder = self.root / "drawings/test" / sha
        shutil.copytree(source.parent / "drawing", folder)
        rev = next(r for r in self.lib.revisions().values() if r.sha == sha)
        mesh = self.lib.home / "meshes" / (sha + ".json")
        atomic_json(mesh, {})
        self.lib.save(
            "pack",
            "used",
            {"id": "used", "members": [{"revision": rev.id, "sha": sha}]},
        )
        self.purge("parts", sha, 409)
        with self.lib.db() as db:
            db.execute("DELETE FROM records WHERE kind='pack' AND id='used'")
        original = Path.rename

        def busy(path, dest):
            if path == folder:
                raise PermissionError("busy")
            return original(path, dest)

        with patch.object(Path, "rename", busy):
            self.purge("parts", sha, 409)
        self.assertTrue(target.exists())
        self.assertEqual(len(self.lib.inventory()["models"]), 1)
        self.purge("parts", sha)
        self.assertFalse(target.exists() or folder.exists() or mesh.exists())
        self.assertFalse(
            self.lib.inventory()["models"] or self.lib.inventory()["sources"]
        )
        self.assertEqual(
            json.loads((self.root / "catalog.json").read_bytes())["models"], []
        )
        self.assertTrue(source.exists())
        self.assertEqual(
            self.client.get(f"/v1/drawings/{rev.id}/assets/source.step").status_code,
            404,
        )
        self.purge("parts", sha, 404)
