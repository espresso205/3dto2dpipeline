"""Web batches must own their inputs and retain the source of every downloaded STEP."""

import hashlib
import json
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from zipfile import ZipFile

from cad_pipeline import repository_source
from cad_pipeline.sources import Candidate
from cad_pipeline.storage import connect, digest
from cad_pipeline.workbench.schedules import job_results
from pipeline import main

ROOT = Path(__file__).resolve().parents[1]
STEP = ROOT / "docs/sample/nema17.step"


class WebSources(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.routes = {}
        routes = self.routes

        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                status, headers, body = routes.get(self.path, (404, {}, b""))
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        self.site = f"http://127.0.0.1:{server.server_port}"

    def cli(self, *args):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            code = main([args[0], "--work-dir", str(self.work), *map(str, args[1:])])
        return code, json.loads(out.getvalue())

    def test_empty_page_with_pending_inventory_never_converts_or_reviews_it(self):
        self.routes["/project"] = (
            200,
            {"Content-Type": "text/html"},
            b"<h1>Project documentation</h1>",
        )
        self.assertEqual(self.cli("fetch", "--local-file", STEP)[0], 0)
        with (
            patch("cad_pipeline.batch.convert_one", return_value=("converted", None)),
            patch("cad_pipeline.auto_review.review_batch", return_value=[]),
        ):
            code, result = self.cli(
                "run", "--browser-url", self.site + "/project", "--links-only"
            )
        report = json.loads(Path(result["report"]).read_bytes())
        self.assertEqual(report["convert"], [])
        self.assertEqual(report["reviews"], [])
        self.assertEqual(code, 0)
        self.assertEqual(result["web_source"]["state"], "no_step")
        with closing(connect(self.work)) as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM drawings").fetchone()[0], 0
            )

    def test_old_web_report_excludes_unrelated_conversion_and_review_from_all_counts(
        self,
    ):
        job = {
            "source": "browser",
            "request": {},
            "result": {"converted": 1, "reviews": {"approved": 1}},
        }
        job_results(
            job,
            {
                "fetch": [],
                "convert": [{"sha": "other", "status": "converted"}],
                "reviews": [
                    {"sha": "other", "state": "approved", "revision": "other-r01"}
                ],
                "convert_limit": 1,
                "counting": "attempt",
            },
        )
        self.assertEqual(job["outputs"], [])
        self.assertEqual(job["progress"]["convert"], {})
        self.assertEqual(job["progress"]["review"], {})
        self.assertEqual(job["result"]["converted"], 0)
        self.assertEqual(job["result"]["reviews"], {})

    def test_generic_page_follows_named_download_redirect_and_retains_step_filename(
        self,
    ):
        self.routes["/cases"] = (
            200,
            {"Content-Type": "text/html"},
            b'<a href="/download?id=4">Download STEP file</a>',
        )
        self.routes["/download?id=4"] = (302, {"Location": "/asset/4"}, b"")
        self.routes["/asset/4"] = (
            200,
            {
                "Content-Type": "application/octet-stream",
                "Content-Disposition": 'attachment; filename="bracket.step"',
            },
            STEP.read_bytes(),
        )
        code, result = self.cli(
            "fetch",
            "--browser-url",
            self.site + "/cases",
            "--links-only",
            "--fetch-count",
            1,
        )
        self.assertEqual(code, 0)
        report = json.loads(Path(result["report"]).read_bytes())
        self.assertEqual([r["sha"] for r in report["fetch"]], [digest(STEP)])
        (row,) = report["fetch"]
        self.assertEqual(row["filename"], "bracket.step")
        self.assertEqual(row["source_page"], self.site + "/cases")
        self.assertEqual(row["download_url"], self.site + "/asset/4")
        self.assertEqual(row["source_sha256"], digest(STEP))

    def test_download_archive_resumes_between_members_and_preserves_exact_source(self):
        payload = STEP.read_bytes()
        zipped = BytesIO()
        with ZipFile(zipped, "w") as archive:
            archive.writestr("docs/notes.txt", "See models")
            archive.writestr("cad/a.step", payload)
            archive.writestr("cad/b.stp", payload)
        self.routes["/dataset"] = (
            200,
            {"Content-Type": "text/html"},
            b'<a href="/document/models">STEP AP242 files</a>',
        )
        self.routes["/document/models"] = (302, {"Location": "/files/models.zip"}, b"")
        self.routes["/files/models.zip"] = (
            200,
            {"Content-Type": "application/zip"},
            zipped.getvalue(),
        )
        for member in ("cad/a.step", "cad/b.stp"):
            code, result = self.cli(
                "fetch",
                "--browser-url",
                self.site + "/dataset",
                "--links-only",
                "--fetch-count",
                1,
            )
            self.assertEqual(code, 0)
            report = json.loads(Path(result["report"]).read_bytes())
            self.assertEqual(
                [r.get("archive_member") for r in report["fetch"]], [member]
            )
            self.assertEqual(
                report["fetch"][0]["download_url"], self.site + "/files/models.zip"
            )
            self.assertEqual(report["fetch"][0]["sha"], digest(STEP))

    def test_login_redirect_reports_access_failure(self):
        self.routes["/research"] = (302, {"Location": "/login"}, b"")
        self.routes["/login"] = (
            200,
            {"Content-Type": "text/html"},
            b'<title>Log in</title><form><input type="password"></form>',
        )
        code, result = self.cli(
            "run",
            "--browser-url",
            self.site + "/research",
            "--links-only",
            "--convert-count",
            0,
        )
        self.assertEqual(code, 1)
        self.assertEqual(result["web_source"]["state"], "access_denied")
        self.assertEqual(result["web_source"]["url"], self.site + "/research")
        self.assertEqual(result["fetch"], {})

    def test_authenticated_repository_rejection_retains_access_denied_state(self):
        from cad_pipeline.repository_source import WebSourceError

        with patch(
            "cad_pipeline.browser_source.gitlab_models",
            side_effect=WebSourceError(
                "access_denied",
                "GitLab 项目不可读取，请核对项目地址和本机 Git 账号权限",
            ),
        ):
            code, result = self.cli(
                "run",
                "--browser-url",
                self.site + "/acme/benchmark/-/tree/main/datasets",
                "--links-only",
                "--convert-count",
                0,
            )
        self.assertEqual(code, 1)
        self.assertEqual(result["web_source"]["state"], "access_denied")
        self.assertIn("GitLab 项目不可读取", result["web_source"]["detail"])

    def test_download_page_within_benchmark_leads_to_model_without_consuming_quota(
        self,
    ):
        self.routes["/benchmark"] = (
            200,
            {"Content-Type": "text/html"},
            b'<a href="/documents">Download STEP files and test results</a>',
        )
        self.routes["/documents"] = (
            200,
            {"Content-Type": "text/html"},
            b'<a href="/cad.step">CAD</a>',
        )
        self.routes["/cad.step"] = (
            200,
            {"Content-Type": "application/step"},
            STEP.read_bytes(),
        )
        code, result = self.cli(
            "fetch",
            "--browser-url",
            self.site + "/benchmark",
            "--links-only",
            "--fetch-count",
            1,
        )
        self.assertEqual(code, 0)
        report = json.loads(Path(result["report"]).read_bytes())
        self.assertEqual([r["sha"] for r in report["fetch"]], [digest(STEP)])
        self.assertEqual(report["fetch"][0]["source_page"], self.site + "/documents")

    def test_dataset_file_is_bound_to_revision_and_lfs_digest(self):
        repo = "/datasets/team/benchmark"
        rev = "c" * 40
        raw = STEP.read_bytes()
        sha = digest(STEP)
        tree = f"/api{repo}/tree/{rev}/203?recursive=true&limit=1000"
        download = f"{repo}/resolve/{rev}/203/input.step"
        self.routes[tree] = (
            200,
            {"Content-Type": "application/json"},
            json.dumps(
                [
                    {
                        "type": "file",
                        "path": "203/input.step",
                        "size": len(raw),
                        "oid": "b" * 40,
                        "lfs": {"oid": sha, "size": len(raw)},
                    }
                ]
            ).encode(),
        )
        self.routes[download] = (200, {"Content-Type": "application/octet-stream"}, raw)
        url = self.site + f"{repo}/tree/{rev}/203"
        models = getattr(repository_source, "dataset_models", None)
        self.assertTrue(
            callable(models), "dataset page did not resolve to the model manifest"
        )
        (row,) = models(url, self.work, 32 * 1024**2, {}, set())
        self.assertEqual(row[0].revision, rev)
        self.assertEqual(hashlib.sha256(row[1]).hexdigest(), sha)
        self.assertEqual(row[0].download_url, self.site + download)
        self.routes[download] = (
            200,
            {"Content-Type": "application/octet-stream"},
            raw[:-1] + b"!",
        )
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            list(models(url, self.work, 32 * 1024**2, {}, set()))

    def test_pending_file_from_repository_remains_available_in_a_later_source_batch(
        self,
    ):
        rev = "a" * 40
        url = "https://github.com/example/benchmark/tree/" + rev + "/cad"
        raw = STEP.read_bytes()
        item = Candidate(
            "https://github.com/example/benchmark",
            rev,
            "cad/part.step",
            len(raw),
            hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest(),
        )
        with (
            patch.object(repository_source.GitHub, "files", return_value=[item]),
            patch.object(
                repository_source.GitHub,
                "download_with_url",
                return_value=(raw, url + "/raw"),
            ),
            patch("cad_pipeline.batch.convert_one", return_value=("converted", None)),
            patch("cad_pipeline.auto_review.review_batch", return_value=[]),
        ):
            code, _ = self.cli("fetch", "--browser-url", url, "--fetch-count", 1)
            self.assertEqual(code, 0)
            code, result = self.cli(
                "run", "--browser-url", url, "--fetch-count", 1, "--convert-count", 1
            )
        self.assertEqual(code, 0)
        self.assertEqual(result["convert"], {"converted": 1})
        self.assertEqual(result["fetch"], {"reused": 1})
