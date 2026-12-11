"""Workbench evidence at the boundaries between configuration, delivery, and execution."""

import unittest
import json
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from cad_pipeline.storage import atomic_json, digest
from cad_pipeline.workbench import fusion
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.releases import Conflict


class FusionEvidence(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        app = create_app(self.base / "workspace")
        self.lib = app.state.library
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_connection_and_configuration_keep_model_and_lease_evidence_separate(self):
        config = self.base / "coordinator.json"
        atomic_json(
            config,
            dict(
                provider="claude",
                model="requested-model",
                execution_backend="unified_gateway",
                credential_settings={"secret": "private-value"},
            ),
        )

        def guarded_probe(argv, **kwargs):
            self.assertIn("cad-probe", argv)
            self.assertNotIn("--launch-cad", argv)
            out = Path(argv[argv.index("--output") + 1])
            atomic_json(
                out / "probe.json",
                dict(
                    status="failed",
                    error_type="FileExistsError",
                    error="File exists: fusion-benchmark-desktop.lock",
                    mcp_handshake=dict(status="not_tested", executed=False),
                    cad_connection=dict(status="not_tested", executed=False),
                    model_called=False,
                ),
            )
            return SimpleNamespace(returncode=2)

        with (
            patch.object(fusion, "installation", return_value=(self.base, Path("python"), config)),
            patch.object(fusion.subprocess, "run", side_effect=guarded_probe) as called,
        ):
            res = self.client.get("/v1/fusion/configuration")
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["requested_model"], "requested-model")
            self.assertNotIn("private-value", res.text)
            called.assert_not_called()
            check = self.client.post("/v1/fusion/connection-probes")
        self.assertEqual(check.status_code, 201, check.text)
        run = self.client.get("/v1/evaluations/" + check.json()["id"]).json()
        self.assertEqual(
            (run["state"], run["stage"], run["last_completed_stage"]),
            ("blocked", "desktop_lease", "configuration"),
        )
        self.assertEqual(run["invocations"], [])
        self.assertEqual(run["receipt"]["mcp_handshake"]["executed"], False)
        self.assertEqual(run["receipt"]["cad_connection"]["executed"], False)
        url = f"/v1/evaluations/{run['id']}/files/probe.json"
        self.assertEqual(self.client.get(url).json()["error_type"], "FileExistsError")
        path = self.lib.home / "connection-probes" / run["id"] / "probe.json"
        atomic_json(path, {"changed": True})
        self.assertEqual(self.client.get(url).status_code, 409)

    def test_historical_request_workspace_and_provider_receipts(self):
        run_id = "eval-test-trial"
        directory = self.lib.home / "fusion-runs" / "test-job"
        workspace = directory / "ledger" / "candidate" / "Q01"
        workspace.mkdir(parents=True)
        for name in ("TASK.md", "sheet-02.png", "drawing.dxf", "sheet-10.png"):
            (workspace / name).write_bytes(name.encode())

        def asset(name):
            return dict(path=name, sha256=digest(workspace / name))

        manifest = dict(
            task=asset("TASK.md"),
            attachments=[asset("sheet-10.png"), asset("drawing.dxf"), asset("sheet-02.png")],
        )
        run = dict(
            id=run_id,
            state="blocked",
            cases=["Q01"],
            formal=False,
            release="old-release",
            inputs=[dict(case="Q01", manifest=manifest)],
            plugin_job_id="test-job",
        )
        self.lib.save("evaluation", run_id, run)
        config = self.lib.home / "evaluations" / run_id / "config.json"
        atomic_json(config, dict(provider="claude", model="old-request"))
        progress = directory / "pipeline-status.json"
        row = dict(case_id="Q01", state="queued", workspace=str(workspace), input_manifest=manifest)

        def progress_file():
            atomic_json(
                progress,
                dict(
                    stage="cad_connection",
                    failure_stage="cad_connection",
                    error="MCP initialize unconfirmed",
                    cases=[row],
                ),
            )

        progress_file()

        def read_management(config_path, name, args):
            self.assertEqual(config_path, config)
            self.assertIn(name, {"status", "results"})
            return dict(state="blocked", model="configured-only", run_path=str(directory))

        with patch.object(fusion, "tool", side_effect=read_management):
            reply = self.client.get("/v1/evaluations/" + run_id)
        self.assertEqual(reply.status_code, 200, reply.text)
        result = reply.json()
        self.assertEqual((result["kind"], result["requested_model"]), ("same_account", "old-request"))
        self.assertIn("配置副本", result["config_source"])
        self.assertEqual(result["invocations"], [])
        self.assertEqual(result["stage"], "cad_connection")
        self.assertEqual(result["planned"]["Q01"]["file_count"], 4)
        actual = result["received"]["Q01"]
        self.assertEqual(
            (actual["source"], actual["pages"], actual["file_count"]), ("candidate_workspace", 2, 4)
        )
        self.assertEqual(
            [(a["path"], a["page"]) for a in actual["files"]],
            [("sheet-10.png", 1), ("drawing.dxf", None), ("sheet-02.png", 2)],
        )
        self.assertEqual(actual["task"]["sha256"], digest(workspace / "TASK.md"))
        self.assertEqual(self.lib.record("evaluation", run_id), run)
        row["execution"] = dict(
            session_verification=dict(
                session_id="session-1",
                verified=True,
                actual_model="reported-model",
                model_identity_source="provider_metadata",
            )
        )
        progress_file()
        fusion.capture_evidence(self.lib, result, dict(run_path=str(directory)))
        self.assertEqual(result["invocations"][0]["model"], "reported-model")
        self.assertEqual(result["invocations"][0]["source"], "provider_metadata")
        with patch.object(fusion, "tool", side_effect=read_management):
            self.assertEqual(self.client.get("/v1/evaluations/" + run_id).status_code, 200)
        self.assertEqual(self.lib.record("evaluation", run_id)["invocations"][0]["model"], "reported-model")
        row["execution"]["session_verification"] = dict(
            session_id="session-2",
            verified=True,
            model_identity_source="requested_only",
            requested_model="old-request",
        )
        progress_file()
        fusion.capture_evidence(self.lib, result, dict(run_path=str(directory)))
        self.assertEqual(result["invocations"][0]["session"], "session-2")
        self.assertIsNone(result["invocations"][0]["model"])
        smoke = directory / "smoke-result.json"
        atomic_json(
            smoke,
            dict(
                session_verification=dict(
                    session_id="check",
                    verified=True,
                    actual_model="smoke-model",
                    model_identity_source="provider_metadata",
                )
            ),
        )
        fusion.capture_evidence(self.lib, result, dict(run_path=str(directory)))
        self.assertEqual(
            [(r["scope"], r["model"]) for r in result["invocations"]],
            [("model_smoke", "smoke-model"), ("case", None)],
        )
        self.assertEqual(result["invocations"][0]["receipt_sha256"], digest(smoke))
        self.assertEqual(result["invocations"][1]["receipt_sha256"], digest(progress))
        (workspace / "sheet-02.png").write_bytes(b"edited")
        with self.assertRaises(Conflict):
            fusion.capture_evidence(self.lib, result, dict(run_path=str(directory)))

    def test_direct_step_detail_can_identify_truth_before_scoring_an_old_pack(self):
        inputs = dict(
            case="Q001",
            files=[dict(path="TASK.md", sha256="1" * 64), dict(path="body.pdf", sha256="2" * 64)],
        )
        self.lib.save(
            "pack",
            "paired",
            dict(
                id="paired",
                members=[
                    dict(case="Q001", name="测试件", revision="R01", sha="3" * 64, pages=2, inputs=inputs)
                ],
            ),
        )
        old = dict(
            id="eval-step",
            case="Q001",
            revision="R01",
            release="paired",
            state="failed",
            protocol="step-reconstruction/1",
            inputs=deepcopy(inputs),
            artifacts={"candidate.step": "4" * 64},
        )
        self.lib.save("evaluation", old["id"], old)
        res = self.client.get("/v1/evaluations/eval-step")
        self.assertEqual(res.status_code, 200, res.text)
        row = res.json()
        self.assertEqual(row["kind"], "step_submission")
        self.assertEqual(row["gt_sha256"], "3" * 64)
        self.assertEqual((row["planned"]["Q001"]["file_count"], row["planned"]["Q001"]["pages"]), (2, 2))
        self.assertNotIn("received", row)
        self.assertEqual(self.lib.record("evaluation", old["id"]), old)

    def test_switching_harness_freezes_only_its_cli_model_and_auth_reference(self):
        home = self.base / "codex"
        home.mkdir()
        (home / "config.toml").write_text(
            '[model_providers.local]\nname = "Local"\nbase_url = "https://example.test/v1"\n'
            'wire_api = "responses"\n[model_providers.local.auth]\ncommand = "powershell.exe"\n'
            '''args = ["-Command", "[Console]::Out.Write([Environment]::GetEnvironmentVariable('LOCAL_KEY','User'))"]\n''',
            encoding="utf8",
        )
        text = (home / "config.toml").read_text(encoding="utf8")
        (home / "config.toml").write_text('model_provider = "local"\n' + text, encoding="utf8")
        atomic_json(home / "models_cache.json", {"models": [
            {"slug": "gpt-6.1-sol", "visibility": "list", "input_modalities": ["text", "image"]},
            {"slug": "gpt-6.2-astra", "visibility": "list", "input_modalities": ["text", "image"]},
        ]})
        base = self.base / "original.json"
        selected_cli = self.base / "codex.exe"
        selected_cli.touch()
        base_config = dict(provider="claude", model="old", cli_executable="claude.exe",
                           models={"codex": "old-codex"}, credential_settings="claude.json",
                           strict_tool_isolation=True, codex=str(selected_cli))
        atomic_json(base, base_config)
        with patch.dict(os.environ, CODEX_HOME=str(home), LOCAL_KEY="private-value"), \
                patch.object(fusion, "installation", return_value=(self.base, Path("python"), base)):
            catalog = self.client.get("/v1/fusion/configuration").json()
            self.assertEqual(catalog["preferred_provider"], "codex")
            codex = next(h for h in catalog["harnesses"] if h["id"] == "codex")
            self.assertIn("gpt-6.1-sol", codex["models"])
            self.assertEqual(codex["default_model"], "gpt-6.1-sol")
            self.assertEqual(codex.get("reconstruction_model"), "gpt-6.2-astra")
            target = self.base / "trial" / "config.json"
            cfg = fusion.selected_configuration(base_config.copy(), "codex", "gpt-6.1-sol", target, formal=False)
            self.assertEqual(cfg["provider"], "codex")
            self.assertEqual(cfg["cli_executable"], str(selected_cli))
            self.assertEqual(cfg["models"]["codex"], cfg["model"])
            self.assertEqual(cfg["model"], "gpt-6.1-sol")
            self.assertIs(cfg["strict_tool_isolation"], False)
            compatible = Path(cfg["credential_settings"]).read_text(encoding="utf8")
            self.assertIn("LOCAL_KEY", compatible)
            self.assertNotIn("private-value", compatible)
            self.assertNotIn("powershell", compatible)
            self.assertEqual(json.loads(base.read_bytes()), base_config)
            self.assertEqual(self.client.post("/v1/fusion/model-probes",
                json={"provider": "any-cli", "model": "bad"}).status_code, 422)

    def test_model_probe_requires_matching_session_and_actual_desktop_read(self):
        from cad_pipeline.workbench.fusion_diagnostic import diagnostic_outcome

        execution = dict(returncode=0, timed_out=False, session_verification=dict(
            verified=True, session_id="confirmed-session", actual_model=None,
            requested_model="gpt-6.1-sol", model_identity_source="requested_only"))
        state, detail = diagnostic_outcome(execution, None)
        self.assertEqual(state, "blocked")
        self.assertTrue(detail)
        self.assertEqual(diagnostic_outcome(execution, {"status": "unknown"})[0], "unknown")
        self.assertEqual(diagnostic_outcome(execution, {"status": "passed"})[0], "completed")
        execution["read_calls"] = [{"status": "failed", "error": "Call interrupted"}]
        self.assertEqual(diagnostic_outcome(execution, {"status": "passed"})[0], "blocked")
        execution["read_calls"] = [{"status": "completed"}]
        execution["session_verification"]["verified"] = False
        self.assertEqual(diagnostic_outcome(execution, {"status": "passed"})[0], "blocked")

    def test_desktop_readback_accepts_an_idle_fusion_and_rejects_unrelated_replies(self):
        from cad_pipeline.workbench.fusion_diagnostic import active_command

        self.assertEqual(active_command({"content": [{"type": "text", "text": '{"activeCommand": null}'}]}),
                         {"activeCommand": None})
        self.assertEqual(active_command({"structuredContent": {"activeCommand": "SelectCommand"}}),
                         {"activeCommand": "SelectCommand"})
        for response in ({"structuredContent": {"success": True}},
                         {"isError": True, "structuredContent": {"activeCommand": None}},
                         {"structuredContent": {"success": False, "activeCommand": None}}):
            with self.assertRaises(ValueError):
                active_command(response)

    def test_unavailable_coordinator_preserves_requested_selection(self):
        with patch.object(fusion, "installation", side_effect=Conflict("offline")):
            res = self.client.post("/v1/evaluations", json={"release": "mechanical-v1", "split": "test",
                                   "formal": False, "provider": "codex", "model": "gpt-6.1-sol"})
        self.assertEqual(res.status_code, 202)
        saved = self.lib.record("evaluation", res.json()["id"])
        self.assertEqual((saved["state"], saved.get("provider"), saved.get("requested_model")),
                         ("blocked", "codex", "gpt-6.1-sol"))
