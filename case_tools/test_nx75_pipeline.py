"""NX receipt contract against checked-in, real drawings. No NX installation required."""

import shutil
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from cad_pipeline import NX_RECIPE
from cad_pipeline.auto_review import revision_id
from cad_pipeline.nx_audit import KP08_KEYS, layout, read, reconcile
from cad_pipeline.storage import atomic_json, check_drawing, connect, digest, model_path
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.maintenance import checkpoint

CASES = Path(__file__).resolve().parents[1] / "cases"
ASSEMBLY = CASES / "kp08-nx75-r2/drawing"
PART = CASES / "nx75-plate-demo/drawing"
STEP = CASES / "kp08-interx-demo/KP08.step"
PLATE = PART.parent / "plate-nx.step"


class NX75Drawing(unittest.TestCase):
    def test_recompute_coverage(self):
        for source, folder, count in ((STEP, ASSEMBLY, 27), (PLATE, PART, 10)):
            with self.subTest(path=source):
                manifest = check_drawing(folder, digest(source), NX_RECIPE)
                graph = read(folder / "feature-graph.json")
                self.assertEqual(len(graph["dimensions"]), count)
                self.assertTrue(
                    all(r["status"] == "matched" for r in graph["dimensions"])
                )
                self.assertEqual(manifest["review"], "needs_input")
                self.assertEqual(
                    digest(folder / "drawing.dxf"), digest(folder / "sheet-1.dxf")
                )
                self.assertIn(
                    'pt"', (folder / "sheet-2.svg").read_text(encoding="utf-8")[:320]
                )

    def test_assembly_requires_composite_bore(self):
        graph = read(ASSEMBLY / "feature-graph.json")
        self.assertSetEqual({d["id"] for d in graph["dimensions"]}, KP08_KEYS)
        replacements = [x for x in graph["proposal_checks"] if x["status"] == "replace"]
        self.assertEqual(len(replacements), 2)
        self.assertTrue(all("RECESS_DEPTH" in item["require"] for item in replacements))
        self.assertEqual(len(graph["interference"]["overlaps"]), 2)
        self.assertEqual(len(graph["view_checks"]), 25)

    def test_missing_dimension_is_blocked_even_if_receipt_is_rehashed(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "tamper"
            shutil.copytree(ASSEMBLY, folder)
            native = folder / "nx-check.json"
            check = read(native)
            check["dimensions"] = [
                d for d in check["dimensions"] if d["id"] != "SIDE_SLOT_END_MARGIN"
            ]
            atomic_json(native, check)
            data = read(folder / "manifest.json")
            data["files"][native.name] = {
                "sha256": digest(native),
                "bytes": native.stat().st_size,
            }
            atomic_json(folder / "manifest.json", data)
            with self.assertRaisesRegex(ValueError, "missing NX dimension"):
                check_drawing(folder, digest(STEP), NX_RECIPE)

    def test_detached_or_wrong_dimension(self):
        step, q, native = [
            read(ASSEMBLY / (stem + ".json"))
            for stem in ("step", "quiddity", "nx-check")
        ]
        dim = native["dimensions"][0]
        dim["actual_mm"] += 0.1
        with self.assertRaisesRegex(ValueError, "disagrees"):
            reconcile(step, q, native)
        dim["associations"] = []
        with self.assertRaisesRegex(ValueError, "Detached"):
            reconcile(step, q, native)

    def test_hole_type_disagreement(self):
        step, q, native = [
            read(PART / (stem + ".json")) for stem in ("step", "quiddity", "nx-check")
        ]
        blind = next(h for h in q["solids"][0]["holes"] if h["bottom"] == "flat")
        blind["bottom"] = "through"
        with self.assertRaisesRegex(ValueError, "blind hole depth"):
            reconcile(step, q, native)

    def test_overlapping_views(self):
        sheets = read(ASSEMBLY / "nx-check.json")["sheets"]
        views = sheets[0]["views"]
        views[1]["bounds_mm"] = views[0]["bounds_mm"]
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            layout(sheets)

    def test_changed_sheet_bytes(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "tamper"
            shutil.copytree(PART, folder)
            (folder / "sheet-2.svg").write_bytes(b"not a drawing")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                check_drawing(folder, digest(PLATE), NX_RECIPE)

    def test_workbench_presents_assets_without_releasing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sha = digest(STEP)
            source = root / model_path(sha)
            source.parent.mkdir(parents=True)
            shutil.copyfile(STEP, source)
            size = source.stat().st_size
            with closing(connect(root)) as db, db:
                db.execute(
                    "INSERT INTO models VALUES (?,?,?)", (sha, size, "2026-12-15")
                )
                db.execute(
                    "INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        "local",
                        "v1",
                        "KP08.step",
                        size,
                        "",
                        sha,
                        "fetched",
                        "",
                        "2026-12-15",
                    ),
                )
                db.execute(
                    "INSERT INTO drawings VALUES (?,?,?,?,?)",
                    (sha, NX_RECIPE, "converted", "", "2026-12-15"),
                )
            folder = root / "drawings" / NX_RECIPE / sha
            shutil.copytree(ASSEMBLY, folder)
            key = revision_id(folder)
            url = "/v1/drawings/" + key
            with TestClient(create_app(root)) as client:
                response = client.get(url + "/review")
                self.assertEqual(response.status_code, 200)
                facts = response.json()
                self.assertFalse(facts["upstream_review"]["manufacturing_release"])
                self.assertEqual(facts["upstream_review"]["dimensions_verified"], 27)
                for filename in (
                    "sheet-1.dxf",
                    "sheet-2.svg",
                    "drawing-prt.zip",
                    "feature-graph.json",
                ):
                    response = client.get(url + "/assets/" + filename)
                    self.assertEqual(response.content, (folder / filename).read_bytes())
                approved = client.get("/v1/library?scope=approved").json()["parts"]
                self.assertNotIn(
                    key, [v["id"] for p in approved for v in p["versions"]]
                )
            with TemporaryDirectory() as backup_root:
                backup = Path(backup_root) / "backup"
                restored = Path(backup_root) / "restored"
                checkpoint(root, backup)
                checkpoint(backup, restored, restore=True)
                check_drawing(restored / folder.relative_to(root), sha, NX_RECIPE)


if __name__ == "__main__":
    unittest.main()
