"""Batch CLI regression checks for independent quotas, retry, geometry and export."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from simplecadapi._cpp._native import _occt as occ

from cad_pipeline import batch
from cad_pipeline.drafting import RejectedModel, length_scale
from cad_pipeline.sources import Candidate, GitHub, RateLimited
from cad_pipeline.storage import connect, digest, drawing_path, model_path
from pipeline import main


class BatchPipeline(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "work"
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        offline=patch("cad_pipeline.visual_review.codex_json",side_effect=ValueError("offline test"))
        offline.start()
        self.addCleanup(offline.stop)

    def cli(self, command, *args, expected=0):
        output, progress = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(progress):
            code = main([command, "--work-dir", str(self.work), *map(str, args)])
        self.assertEqual(code, expected, progress.getvalue() + output.getvalue())
        return json.loads(output.getvalue())

    def box(self,name,length):
        writer=occ.STEPControl_Writer()
        writer.Transfer(occ.BRepPrimAPI_MakeBox(length,13,9).Shape(),occ.STEPControl_AsIs)
        writer.Write(str(self.inputs/name))

    def test_unreliable_assembly_mass_is_not_a_duplicate_signature(self):
        from cad_pipeline.identity import identify
        from case_tools.compare_step import solid_properties

        shape = occ.TopoDS_Compound()
        builder = occ.BRep_Builder()
        builder.MakeCompound(shape)
        for length in (12, 23):
            builder.Add(shape, occ.BRepPrimAPI_MakeBox(length, 13, 9).Shape())
        path = self.inputs / "assembly.step"
        writer = occ.STEPControl_Writer()
        writer.Transfer(shape, occ.STEPControl_AsIs)
        writer.Write(str(path))
        self.work.mkdir()
        connect(self.work).close()
        # Reproduce the integration error reported for a trimmed T5 component.
        # OCCT still computes mass and checks the actual B-rep of each body.
        original = occ.BRepGProp.VolumeProperties_s
        def uncertain(solid, props, *_):
            original(solid, props, 1e-10, True)
            return 7.88e-5

        with patch.object(occ.BRepGProp, "VolumeProperties_s", uncertain), patch.object(
            occ.BRepGProp, "VolumePropertiesGK_s", uncertain
        ):
            with self.assertRaisesRegex(ValueError, "unreliable solid volume"):
                solid_properties(shape, "comparison")
            self.assertEqual(identify(self.work, path, digest(path)), {})
            self.assertFalse((self.work / "geometry-index.sqlite").exists())
            self.box("single.step", 12)
            with self.assertRaisesRegex(ValueError, "unreliable solid volume"):
                identify(self.work, self.inputs / "single.step", "single")

    def test_exact_attempt_budgets_duplicates_and_resume(self):
        self.box("a.stp",19)
        shutil.copyfile(self.inputs/"a.stp",self.inputs/"b.STEP")
        self.box("c.step",23)
        first = self.cli("run", "--local-dir", self.inputs, "--fetch-count", 2, "--convert-count", 0)
        self.assertEqual(first["fetch"], {"fetched": 1, "reused": 1})
        self.assertEqual(first["new_models"], 1)
        with patch.object(GitHub, "files", side_effect=AssertionError("unexpected discovery")):
            self.cli("run", "--fetch-count", 0, "--convert-count", 0)
        other = self.cli("fetch", "--local-dir", self.inputs, "--fetch-count", 1)
        self.assertEqual(other["new_models"], 1)
        self.assertEqual(self.cli("fetch", "--local-dir", self.inputs)["fetch"], {})
        self.assertEqual(self.cli("status")["models"], {"pending": 2})

    def test_import_of_bundled_step_generates_current_recipe_once(self):
        source = Path(__file__).resolve().parents[1] / "data/calibration-v1"
        row = next(m for m in json.loads((source / "dataset.json").read_bytes())["members"]
                   if m["name"] == "通孔板 01")
        first = self.cli("run", "--local-file", source / row["step"])
        self.assertEqual(first["fetch"], {"reused": 1})
        self.assertEqual(first["convert"], {"converted": 1})
        again = self.cli("run", "--local-file", source / row["step"])
        self.assertEqual(again["convert"], {})
        self.assertEqual(again["model_sha256"], row["sha256"])

    def test_imported_assembly_keeps_catalogue_name_for_later_repair(self):
        from cad_pipeline.workbench.library import Library, read

        source = Path(__file__).resolve().parents[1] / "data/benchmark-v1/b6bcab46c8e0/source.step"
        result = self.cli("run", "--local-file", source)
        revision = Library(self.work).resolve(read(Path(result["report"]))["reviews"][0]["revision"])
        self.assertEqual(revision.name, "双销定位装配")
        self.assertEqual(read(revision.facts)["documents"][0]["part_name"], revision.name)

    def test_fill_successful_drawings_and_detect_tampering(self):
        if batch.RECIPE != "interx-step-915595c":
            # The byte-for-byte expectations below belong to the legacy engine.
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "unittest",
                 "case_tools.test_batch_pipeline.BatchPipeline.test_fill_successful_drawings_and_detect_tampering"],
                cwd=batch.ROOT, env=dict(os.environ,CAD_DRAWING_ENGINE="interx"),
                capture_output=True, timeout=300, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
            return
        self.assertEqual(batch.RECIPE, "interx-step-915595c")
        (self.inputs/"a.step").write_bytes(b"ISO-10303-21;\ninvalid geometry")
        # Thin enough for the stock rulepack to select its second, hole-detail sheet.
        blank = occ.BRepPrimAPI_MakeBox(occ.gp_Pnt(-30, 25, 4), 35, 18, 4).Shape()
        axis = occ.gp_Ax2(occ.gp_Pnt(-20, 32, 6), occ.gp_Dir(0, 0, 1))
        drill = occ.BRepPrimAPI_MakeCylinder(axis, 2, 6).Shape()
        writer = occ.STEPControl_Writer()
        self.assertEqual(writer.Transfer(occ.BRepAlgoAPI_Cut(blank, drill).Shape(), occ.STEPControl_AsIs),
                         occ.IFSelect_RetDone)
        self.assertEqual(writer.Write(str(self.inputs/"b.step")), occ.IFSelect_RetDone)
        shutil.copyfile(self.inputs/"b.step", self.inputs/"c.step")
        (self.inputs/"d.step").write_bytes(b"ISO-10303-21;\nother candidate")
        report = self.cli("run", "--local-dir", self.inputs, "--fetch-count", 3, "--convert-count", 1,
                          "--fill", "--workers", 3)
        self.assertEqual(report["fetch"], {"fetched": 1, "reused": 1, "skipped":2})
        self.assertEqual(report["convert"], {"converted": 1})
        self.assertEqual(self.cli("status")["models"], {"converted": 1})
        sha = digest(self.inputs / "b.step")
        source = self.work / model_path(sha)
        drawing = self.work / drawing_path(sha)
        raw = drawing / "draw"
        upstream = batch.ROOT / "cad-drafting-3d-2-2d"
        manifest = json.loads((drawing / "manifest.json").read_bytes())
        self.assertEqual(manifest["upstream"]["commit"], "915595c066fd4f9577935c52396adb8a498f2dfa")
        self.assertEqual(manifest["upstream"]["repository"], "https://git.hitices.com/interx1/cad-drafting-3d-2-2d.git")
        original = Path(manifest["upstream_job"])
        self.assertEqual(original.parent, self.work / "upstream-jobs")
        proposed = drawing / "inspect/proposed_plan.json"
        self.assertEqual(json.loads(proposed.read_bytes())["rulepack"],
                         str(upstream / "plugin/autocad_step/knowledge/rules.json"))
        self.assertEqual(proposed.read_bytes(), (raw / "plan.json").read_bytes())
        for stage in ("inspect", "draw"):
            job = original / stage
            published = drawing / stage
            self.assertEqual((published / "receipt.json").read_bytes(), (job / "receipt.json").read_bytes())
            for name, mode in (("manufacturing_interaction", "proceed_without_release"),
                               ("design_intent_interaction", "proceed_geometry_review")):
                self.assertEqual(json.loads((published / (name + ".json")).read_bytes()),
                                 {"mode": mode, "user_interaction": False})
            receipt = json.loads((published / "receipt.json").read_bytes())
            self.assertEqual(receipt["source"], {"path": str(source), "sha256": sha})
            self.assertEqual(receipt["release_gate"], json.loads((published / "release_gate.json").read_bytes()))
            for artifact in receipt["artifacts"]:
                path = Path(artifact["path"])
                self.assertEqual(digest(path), artifact["sha256"])
                self.assertEqual(digest(published / path.relative_to(job)), artifact["sha256"])
        gate = json.loads((raw / "release_gate.json").read_bytes())
        self.assertEqual(gate["status"], "blocked")
        self.assertFalse(gate["manufacturing_release"])

        self.assertEqual(manifest["template"], "interx-step")
        saved = json.loads((drawing / "upstream-review.json").read_bytes())
        with patch.object(sys, "path", [str(upstream), *sys.path]):
            from cad_drafting.drawing_review import review_job
            self.assertEqual(saved, review_job(original / "draw", source_path=source, expected_source_sha256=sha))
        self.assertEqual(manifest["review"], saved["status"])
        self.assertEqual(saved["status"], "needs_revision")
        self.assertNotIn("artifact_path_invalid", {i["code"] for i in saved["issues"]})

        documents = json.loads((drawing / "model.json").read_bytes())["documents"]
        self.assertEqual(len(documents), 2)
        self.assertEqual(digest(drawing / "drawing.pdf"), digest(raw / "drawing_set.pdf"))
        self.assertEqual(digest(drawing / "drawing.dxf"), digest(raw / "drawing.dxf"))
        for i, (doc, sheet) in enumerate(zip(documents, receipt["sheets"], strict=True), 1):
            for ext in ("pdf", "dxf"):
                self.assertEqual(doc[ext], Path(sheet[ext]).relative_to(original).as_posix())
                self.assertEqual(digest(drawing / doc[ext]), digest(Path(sheet[ext])))
            self.assertEqual(doc["pages"], [f"sheet-{i}.png"])
            self.assertEqual(digest(drawing / doc["pages"][0]), digest(Path(sheet["preview"])))

        dest = self.root/"snapshot"
        self.cli("archive", "--out", dest)
        self.assertEqual(self.cli("verify", "--dataset", dest)["issues"], [])
        (dest / sha / "drawing" / documents[-1]["dxf"]).write_bytes(b"corrupted")
        self.assertEqual(len(self.cli("verify", "--dataset", dest, expected=1)["issues"]), 1)
        self.assertFalse(self.cli("verify")["issues"])

    def test_retry_after_rate_limit_and_truncated_tree(self):
        self.box("valid.step",23)
        raw=(self.inputs/"valid.step").read_bytes()
        blob = hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()
        item = Candidate("https://github.com/test/repo", "1"*40, "part.stp", len(raw), blob)
        with patch.object(GitHub, "files", return_value=[item]), patch.object(
                GitHub, "download", side_effect=[RateLimited("back off"), raw]):
            self.assertEqual(self.cli("fetch", "--repo", "test/repo", expected=1)["fetch"], {"deferred": 1})
            self.assertEqual(self.cli("fetch", "--repo", "test/repo")["new_models"], 1)
        client = GitHub("test/repo")
        responses = [
            {"truncated": True, "tree": []},
            {"truncated": False, "tree": [{"type": "tree", "path": "parts", "sha": "2"*40}]},
            {"truncated": False, "tree": [{"type": "blob", "mode": "100644", "path": "a.STEP",
                                          "sha": blob, "size": len(raw)}]},
        ]
        with patch.object(client, "get", side_effect=[json.dumps(r).encode() for r in responses]) as get:
            for _ in range(2):
                self.assertEqual([x.path for x in client.files("1"*40, "parts", self.root/"trees")],
                                 ["parts/a.STEP"])
            self.assertEqual(get.call_count, 3)

    def test_unit_context_and_download_identity(self):
        path = self.inputs/"part.step"
        context = b"#4=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT((#3)));"
        path.write_bytes(b"#1=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));"
                         b"#2=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#1);"
                         b"#3=(CONVERSION_BASED_UNIT('INCH',#2) LENGTH_UNIT() NAMED_UNIT(#8));" + context)
        self.assertAlmostEqual(length_scale(path), 25.4)
        path.write_bytes(path.read_bytes() + context.replace(b"#3", b"#1"))
        with self.assertRaises(RejectedModel):
            length_scale(path)
        item = Candidate("test", "1"*40, "x.step", 6, "2"*40)
        self.work.mkdir()
        db = connect(self.work)
        self.addCleanup(db.close)
        with self.assertRaisesRegex(ValueError, "Git tree blob"):
            batch.acquire(db, self.work, item, lambda *_: b"abcdef", 10)
        self.assertFalse((self.work/"models").exists())
