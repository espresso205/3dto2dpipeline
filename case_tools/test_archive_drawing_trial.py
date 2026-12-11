import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from cad_pipeline.storage import atomic_json, digest
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.releases import Conflict


class DrawingTrial(unittest.TestCase):
    def test_archives_only_bound_drawings_and_reopened_geometry(self):
        from case_tools.archive_drawing_trial import register

        with TemporaryDirectory() as temp:
            work = Path(temp)
            app = create_app(work)
            lib = app.state.library
            rev = next(r for r in lib.revisions().values() if r.benchmark and "z08" in r.name)
            trial, native, reopened = work / "trial", work / "model.f3d", work / "reopened.step"
            public = trial / "public"
            public.mkdir(parents=True)
            images = [f"sheet-{i}.png" for i in range(1, len(rev.pages) + 1)]
            names = [*images, "drawing.dxf"]
            for name in names:
                shutil.copyfile(rev.assets()[name], public / name)
            atomic_json(
                trial / "public-inputs.json",
                {
                    "revision": rev.id,
                    "provider": "codex",
                    "model": "requested",
                    "pdf_pages": len(images),
                    "drawings": {name: digest(public / name) for name in names},
                    "prompt": "coordinator-private",
                },
            )
            session = str(uuid4())
            atomic_json(
                trial / "session.json",
                {
                    "requested_model": "requested",
                    "returncode": 0,
                    "session": session,
                    "actual_model": None,
                    "tool_events": [],
                    "private": "coordinator-private",
                },
            )
            answer = {"model_script": "# fixture"}
            atomic_json(trial / "answer.json", answer)
            (trial / "model.py").write_text(answer["model_script"], encoding="utf8")
            events = [
                {"type": "thread.started", "thread_id": session},
                {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(answer)}},
                {"type": "turn.completed"},
            ]
            (trial / "events.jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf8")
            candidate = public / "candidate.step"
            candidate.write_bytes(b"submitted")
            native.write_bytes(b"native")
            reopened.write_bytes(b"reopened")
            fusion = {
                "status": "completed",
                "revision": rev.id,
                "submitted_sha256": digest(candidate),
                "f3d_sha256": digest(native),
                "export_sha256": digest(reopened),
                "fusion_version": "1",
                "imported_solids": [{}],
                "reopened_solids": [{}],
                "exported_solids": [{}],
                "stages": [
                    "candidate_step_imported_and_f3d_archived",
                    "f3d_reopened_and_step_written",
                    "step_reimported",
                ],
                "candidate_path": "coordinator-private",
            }
            atomic_json(native.parent / "receipt.json", fusion)
            comparison = trial / "strip-comparison.json"
            atomic_json(
                comparison,
                {
                    "method": "strip ray comparison",
                    "source_sha256": rev.sha,
                    "candidate_sha256": digest(reopened),
                    "closed_valid_solids_each": 1,
                    "rays": 20,
                    "exterior_readings": 40,
                    "maximum_exterior_deviation_mm": 0.02,
                    "rms_exterior_deviation_mm": 0.01,
                    "maximum_per_strip_differing_material_mm": 0.03,
                    "unequal_raw_crossings": [],
                    "unresolved": [],
                    "relative_volume_delta_percent": 0.001,
                },
            )

            def publish():
                return register(lib, trial, native, reopened, digest(comparison))

            for file, fields in (
                (trial / "session.json", {"session": str(uuid4())}),
                (native.parent / "receipt.json", {"revision": "other-revision"}),
                (comparison, {"candidate_sha256": digest(candidate)}),
            ):
                with self.subTest(fields=fields):
                    original = file.read_bytes()
                    atomic_json(file, {**json.loads(original), **fields})
                    with self.assertRaises(Conflict):
                        publish()
                    file.write_bytes(original)
            for file in (public / "drawing.dxf", native, reopened, candidate, trial / "model.py"):
                with self.subTest(file=file.name):
                    original = file.read_bytes()
                    file.write_bytes(original + b"changed")
                    with self.assertRaises(Conflict):
                        publish()
                    file.write_bytes(original)
            self.assertEqual(lib.records("evaluation"), [])
            key = publish()["id"]
            self.assertEqual(publish()["id"], key)
            self.assertEqual(len(lib.records("evaluation")), 1)
            with TestClient(app) as client:
                run = client.get("/v1/evaluations/" + key).json()
                self.assertEqual(
                    (run["kind"], run["score"], run["revision"]), ("drawing_trial", None, rev.id)
                )
                self.assertEqual(run["sampled_geometry"]["rays"], 20)
                self.assertIn(
                    key, [r["id"] for r in client.get(f"/v1/drawings/{rev.id}/review").json()["runs"]]
                )
                self.assertEqual(run["artifacts"]["strip-comparison.json"], digest(comparison))
                for name, expected in (("candidate.f3d", b"native"), ("reopened.step", b"reopened")):
                    self.assertEqual(client.get(f"/v1/evaluations/{key}/files/{name}").content, expected)
                receipt = client.get(f"/v1/evaluations/{key}/files/trial-receipt.json")
                self.assertNotIn("coordinator-private", receipt.text + json.dumps(run))
                self.assertEqual(receipt.json()["session"]["id"], session)
