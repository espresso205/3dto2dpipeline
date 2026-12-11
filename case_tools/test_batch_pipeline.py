"""Batch CLI regression checks for independent quotas, retry, geometry and export."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from simplecadapi._cpp._native import _occt as occ

from cad_pipeline import batch
from cad_pipeline.drafting import length_scale, RejectedModel
from cad_pipeline.sources import Candidate, GitHub, RateLimited
from cad_pipeline.storage import connect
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
        (self.inputs/"a.step").write_bytes(b"ISO-10303-21;\ninvalid geometry")
        # A non-origin plate with a blind cylindrical bore.
        blank = occ.BRepPrimAPI_MakeBox(occ.gp_Pnt(-30, 25, 4), 35, 18, 8).Shape()
        axis = occ.gp_Ax2(occ.gp_Pnt(-20, 32, 8), occ.gp_Dir(0, 0, 1))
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
        dest = self.root/"snapshot"
        self.cli("archive", "--out", dest)
        member, = json.loads((dest/"dataset.json").read_bytes())["members"]
        drawing = (dest / member["drawing"]).parent
        facts = json.loads((drawing/"model.json").read_bytes())
        self.assertTrue({"front", "right", "top"} <= {v["name"] for v in facts["views"]})
        sections = [v for v in facts["views"] if "section" in v]
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]["page"], 1)
        self.assertAlmostEqual(sections[0]["section"][1], 32)
        wall, = facts["bore_walls"]
        self.assertEqual(wall["axis"], "Z")
        self.assertAlmostEqual(wall["diameter_mm"], 4)
        self.assertEqual(wall["center_uv_mm"], [10, 7])
        self.assertEqual(wall["axial_interval_mm"], [4, 8])
        doc = ezdxf.readfile(drawing/"drawing.dxf")
        self.assertEqual(sorted(round(d.get_measurement()*d.override().get("dimlfac",1), 5)
                                for d in doc.modelspace().query("DIMENSION")), [4,8,18,35])
        self.assertEqual(report["reviews"],{"pending":1})
        self.assertEqual(facts["documents"][0]["pages"], ["sheet-1.png"])
        self.assertEqual([p.name for p in drawing.glob("sheet-*.png")], ["sheet-1.png"])
        self.assertEqual(self.cli("verify", "--dataset", dest)["issues"], [])
        (drawing/"sheet-1.png").write_bytes(b"corrupted")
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
