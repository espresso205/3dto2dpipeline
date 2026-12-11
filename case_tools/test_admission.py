"""End-to-end admission boundaries, targeted imports, geometric aliases and agent credential routing."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, MagicMock
import io
import json
import os
import unittest

from simplecadapi._cpp._native import _occt as occ
from fastapi.testclient import TestClient
from cad_pipeline import agent_settings, visual_review
from cad_pipeline.discovery import by_keyword
from cad_pipeline.sources import Candidate
from cad_pipeline.storage import digest
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.library import read
from cad_pipeline.difficulty import measure
from pipeline import main


class Admission(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "work"

    def test_server_floor_and_plan_binding(self):
        client = TestClient(create_app(self.work))
        rows = client.get("/v1/library").json()["parts"]
        low = next(p for p in rows if p["name"] == "盲孔板 01")
        self.assertFalse(low["eligible"])
        url = "/v1/dataset-builds/preview"
        rejected = client.post(url, json={"revisions": [low["current"]["id"]]}).json()
        self.assertTrue(rejected["excluded"])
        accepted = client.post(url, json={"revisions": ["Q01-r03"]}).json()
        self.assertGreaterEqual(accepted["members"][0]["assessment"]["score"], 45)
        client.post("/v1/settings/admission", json={"minimum": 90}).raise_for_status()
        req = {k: accepted[k] for k in ("plan_digest", "plan_id")}
        self.assertEqual(
            client.post("/v1/datasets/mechanical/releases", json=dict(**req, version="test")).status_code,
            409,
        )
        client.close()

    def test_duplicate_and_target(self):
        from contextlib import redirect_stdout, redirect_stderr

        def save(name, shape):
            path = self.root / name
            w = occ.STEPControl_Writer()
            w.Transfer(shape, occ.STEPControl_AsIs)
            w.Write(str(path))
            return path

        def cli(*args):
            s = io.StringIO()
            with redirect_stdout(s), redirect_stderr(io.StringIO()):
                code = main([args[0], "--work-dir", str(self.work), *map(str, args[1:])])
            self.assertEqual(code, 0, s.getvalue())
            return json.loads(s.getvalue())

        first = save("first.step", occ.BRepPrimAPI_MakeBox(12, 15, 9).Shape())
        moved = save("moved.stp", occ.BRepPrimAPI_MakeBox(occ.gp_Pnt(24, -25, 10), 12, 15, 9).Shape())
        other = save("other.step", occ.BRepPrimAPI_MakeCylinder(7, 22).Shape())
        self.assertEqual(measure(first)["score"], 0)
        self.assertLess(measure(other)["score"], 45)
        cli("fetch", "--local-file", first)
        reused = cli("fetch", "--local-file", moved)
        self.assertEqual(reused["model_sha256"], digest(first))
        self.assertEqual(reused["fetch"], {"duplicate": 1})
        with patch("cad_pipeline.auto_review.review_batch", return_value=[]):
            result = cli("run", "--local-file", other)
        report = read(Path(result["report"]))
        self.assertEqual([r["sha"] for r in report["convert"]], [digest(other)])

    def test_keywords(self):
        names = ["spring1.step", "spring2.step", "flange.step", "spur_gear.step", "SpringRC/horn.step"]
        rows = [Candidate("repo", "ref", p, 100) for p in names]
        found = list(by_keyword(rows, ["弹簧", "法兰", "齿轮"], {}))
        self.assertEqual(
            [r.path for _, r in found], ["spring1.step", "flange.step", "spur_gear.step", "spring2.step"]
        )

    @unittest.skipUnless(os.name == "nt", "Windows user vault")
    def test_agent_configuration(self):
        client = TestClient(create_app(self.work))
        self.addCleanup(lambda: agent_settings.configure(self.work, "local", "", ""))
        self.assertEqual(client.get("/v1/settings/agent").json()["mode"], "local")
        request = dict(mode="custom", model="test-vision", api_key="test-credential")
        row = client.post("/v1/settings/agent", json=request)
        self.assertTrue(row.json()["configured"])
        self.assertNotIn("test-credential", row.text)
        image = self.root / "page.png"
        image.write_bytes(b"test-image")
        response = io.BytesIO(b'{"choices":[{"message":{"content":"{}"}}]}')
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(agent_settings, "build_opener", return_value=opener):
            self.assertEqual(visual_review.codex_json("inspect", {}, [image], work=self.work), {})
        sent = opener.open.call_args.args[0]
        self.assertEqual(sent.get_header("Authorization"), "Bearer test-credential")
        self.assertIn(b"data:image/png;base64,", sent.data)
        client.post("/v1/settings/agent", json=dict(mode="local")).raise_for_status()
        self.assertIsNone(agent_settings.credential(self.work))
        client.close()
