"""NX receipt contract against checked-in, real drawings. No NX installation required."""

import shutil
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from fastapi.testclient import TestClient

from cad_pipeline import NX_R2, NX_R3, batch
from cad_pipeline.auto_review import revision_id
from cad_pipeline.nx_audit import KP08_KEYS, layout, read, reconcile
from cad_pipeline.storage import (
    atomic_json,
    check_drawing,
    connect,
    digest,
    model_path,
    writer,
)
from cad_pipeline.workbench.api import create_app
from cad_pipeline.workbench.maintenance import checkpoint

CASES = Path(__file__).resolve().parents[1] / "cases"
ASSEMBLY = CASES / "kp08-nx75-r2/drawing"
PART = CASES / "nx75-plate-demo/drawing"
STEP = CASES / "kp08-interx-demo/KP08.step"
PLATE = PART.parent / "plate-nx.step"
OCCT = CASES / "nx75-occt-plate"


class NX75Drawing(unittest.TestCase):
    def test_tall_assembly_enlarged_with_isometric_and_three_dimensions(self):
        from case_tools.nx75_demo import envelope

        step = dict(solids=2, bbox_mm=[0, 0, 0, 78, 158, 383], source_sha256="a" * 64)
        bodies = [
            dict(body_index=i, exact_bbox_mm=[0, 0, lo, 78, 158, hi],
                 edges=[dict(kind="Linear", index=0, journal_id=str(i),
                             a=[0, 0, lo], b=[78, 158, hi])])
            for i, (lo, hi) in enumerate(((0, 90), (90, 383)))
        ]
        sheet = envelope.plan(step, bodies)
        self.assertEqual(sheet["scale_denominator"], 2)
        self.assertEqual([v["id"] for v in sheet["views"]], ["FRONT", "TOP", "LEFT", "ISO"])
        self.assertEqual([d["expected_mm"] for d in sheet["dimensions"]], [78, 158, 383])
        self.assertEqual(sheet["height_mm"], 420)

    def test_assembly_planner_keeps_feature_recognition_for_certified_routes(self):
        from cad_pipeline import nx75

        self.assertTrue(nx75.overview_only(dict(solids=25)))
        for s in (dict(solids=1), dict(solids=2, clamp={}), None):
            self.assertFalse(nx75.overview_only(s))

    def test_cylindrical_segments_require_matching_direction_and_depth(self):
        from case_tools.nx75_demo.envelope import bore_schedule

        folder = CASES / "nx75-single-sheet/plate"
        step, q = [read(folder / (k + ".json")) for k in ("step", "quiddity")]
        rows = bore_schedule(step, q)
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(r["depth"] for r in rows), [5, 8])
        q["solids"][0]["holes"][0]["depth"] += 1
        self.assertEqual(len(bore_schedule(step, q)), 1)
        q["solids"][0]["holes"][1]["axis"] = [0, 1, 0]
        self.assertFalse(bore_schedule(step, q))

    def test_portable_pdf_includes_exact_profile_without_altering_the_plot(self):
        import pymupdf

        from cad_pipeline.nx75 import attach_profile

        folder = CASES / "nx75-direct/flange"
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "with-profile.pdf"
            attach_profile(folder / "drawing.pdf", folder / "sheet-1.dxf", output)
            with (
                pymupdf.open(output) as doc,
                pymupdf.open(folder / "drawing.pdf") as original,
            ):
                self.assertEqual(len(doc), 1)
                self.assertEqual(doc.embfile_names(), ["profile.dxf"])
                self.assertEqual(
                    doc.embfile_get("profile.dxf"),
                    (folder / "sheet-1.dxf").read_bytes(),
                )
                self.assertEqual(
                    doc[0].get_pixmap().digest, original[0].get_pixmap().digest
                )

    def test_single_sheet_proof_retains_blind_depth(self):
        for name in ("plate", "reverse", "rotated"):
            with self.subTest(name=name):
                folder = CASES / "nx75-single-sheet" / name
                source = (
                    OCCT / "plate-occt.step"
                    if name == "plate"
                    else OCCT / name / (name + ".step")
                )
                check_drawing(folder, digest(source), NX_R3)
                graph = read(folder / "feature-graph.json")
                self.assertEqual(graph["layout"]["pages"], 1)
                self.assertEqual(len(graph["dimensions"]), 10)
                self.assertTrue(
                    all(d["status"] == "matched" for d in graph["dimensions"])
                )
                (depth,) = [
                    d for d in graph["dimensions"] if d["id"].endswith("_DEPTH")
                ]
                self.assertAlmostEqual(depth["actual_mm"], 5)
                self.assertEqual(
                    depth["views"], ["IX75_SEC_" + depth["id"].split("_")[0]]
                )

    def test_clamp_array_coverage_and_reconstruction_evidence(self):
        from case_tools.nx75_demo.clamp_sheet import SOURCE
        from case_tools.test_nx75_direct import sample_step

        step = sample_step()
        q = {"source_sha256": SOURCE, "solids": [{}, {}]}
        native = {
            "source_sha256": SOURCE,
            "certificate_kind": "spline-clamp",
            "views": [{}] * 5,
            "sheets": [{}],
            "native_volume_mm3": 500000,
            "notes": [
                {"id": f"R02_P{i}_{j}", "text": [f"{v:.3f}"]}
                for i, row in enumerate(step["clamp"]["stations"], 1)
                for j, v in enumerate(row, 1)
            ],
        }
        self.assertEqual(step["clamp"]["control_points"], [349, 350, 350, 349])
        self.assertEqual(len(native["sheets"]), 1)
        self.assertEqual(len(native["views"]), 5)
        note = next(n for n in native["notes"] if n["id"] == "R02_P10_2")
        note["text"] = ["0"]
        with self.assertRaisesRegex(ValueError, "station"):
            reconcile(step, q, native)

    def test_clamp_family_is_identified_by_geometry_and_rejects_unequal_strips(self):
        from case_tools.nx75_demo import clamp_sheet
        from case_tools.test_nx75_direct import sample_step

        step = sample_step()
        step["source_sha256"] = "f" * 64
        self.assertTrue(clamp_sheet.candidate(step))
        step["body_bounds_mm"][1][4] -= 2
        self.assertFalse(clamp_sheet.candidate(step))
        profile = step["clamp"]
        self.assertTrue(clamp_sheet.fits(profile))
        profile["stations"][1][0] = profile["first"] + 1
        self.assertFalse(clamp_sheet.fits(profile))

    def test_rotated_duplicate_keeps_original_part_name(self):
        with TemporaryDirectory() as tmp, closing(connect(Path(tmp))) as db, db:
            sha = digest(PLATE)
            db.execute("INSERT INTO models VALUES (?,?,?)", (sha, 100, "2026-12-16"))
            for stem, status in (("plate", "fetched"), ("rotated", "duplicate")):
                db.execute(
                    "INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        "local",
                        "v1",
                        stem + ".step",
                        100,
                        "",
                        sha,
                        status,
                        "",
                        "2026-12-16",
                    ),
                )
            self.assertEqual(batch.part_names(db)[sha], "plate")

    def test_occt_examples_recompute_all_independent_dimensions(self):
        for name, count in (
            ("plate-occt", 10),
            ("reverse", 10),
            ("rotated", 10),
            ("shaft", 2),
        ):
            with self.subTest(sample=name):
                root = OCCT if name == "plate-occt" else OCCT / name
                folder = root / "drawing"
                check_drawing(folder, digest(root / (name + ".step")), NX_R2)
                graph = read(folder / "feature-graph.json")
                self.assertEqual(
                    len(graph["periodic_seams"]), 1 if name == "shaft" else 2
                )
                self.assertEqual(len(graph["dimensions"]), count)
                self.assertTrue(
                    all(d["status"] == "matched" for d in graph["dimensions"])
                )
                self.assertFalse(
                    read(folder / "upstream-review.json")["manufacturing_release"]
                )

    def test_false_seams_fail_offline_verification(self):
        for defect in ("gap", "missing", "volume", "double", "wall", "open", "partial"):
            with self.subTest(defect=defect):
                step, q, native = [
                    read(OCCT / "drawing" / (stem + ".json"))
                    for stem in ("step", "quiddity", "nx-check")
                ]
                proof = native["seam_proof"]
                raw = proof["raw_brep"]
                match = proof["matches"][0]
                if defect == "gap":
                    raw["edges"][match["nx_edge"]]["end"][2] += 0.1
                elif defect == "missing":
                    raw["faces"][0]["edges"].pop()
                elif defect == "volume":
                    raw["volume_mm3"] += 1
                elif defect == "double":
                    raw["faces"][match["nx_face"]]["edges"].append(match["nx_edge"])
                elif defect == "wall":
                    step["cylinders"][match["step_cylinder"]]["seam_mm"] = None
                elif defect == "open":
                    step["closed_solid"] = False
                else:
                    next(e for e in raw["edges"] if e.get("full"))["sweep_rad"] = 3.14
                with self.assertRaisesRegex(ValueError, "incidence|open STEP"):
                    reconcile(step, q, native)

    def test_wrong_rotated_depth_is_rejected(self):
        step, q, native = [
            read(OCCT / "rotated/drawing" / (stem + ".json"))
            for stem in ("step", "quiddity", "nx-check")
        ]
        depth = next(d for d in native["dimensions"] if d["id"].endswith("_DEPTH"))
        depth["actual_mm"] = 3
        with self.assertRaisesRegex(ValueError, "disagrees"):
            reconcile(step, q, native)

    def test_session_writer_waits_while_catalogue_writer_fails_fast(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ready, acquired = Event(), Event()

            def queued():
                ready.set()
                with writer(root, wait_seconds=2):
                    acquired.set()

            with writer(root):
                with (
                    self.assertRaisesRegex(ValueError, "Another pipeline"),
                    writer(root),
                ):
                    self.fail("overlapping writers")
                thread = Thread(target=queued)
                thread.start()
                self.assertTrue(ready.wait(1))
                self.assertFalse(acquired.wait(0.1))
            thread.join(3)
            self.assertTrue(acquired.is_set())

    def test_recompute_coverage(self):
        for source, folder, count in ((STEP, ASSEMBLY, 27), (PLATE, PART, 10)):
            with self.subTest(path=source):
                manifest = check_drawing(folder, digest(source), NX_R2)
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
                check_drawing(folder, digest(STEP), NX_R2)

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

    def test_blind_depth_requires_rims_at_the_correct_centre(self):
        step, q, native = [
            read(PART / (stem + ".json")) for stem in ("step", "quiddity", "nx-check")
        ]
        depth = next(d for d in native["dimensions"] if d["id"].endswith("_DEPTH"))
        depth["association_witnesses"][0]["pick_mm"][0] += 1
        with self.assertRaisesRegex(ValueError, "depth"):
            reconcile(step, q, native)

    def test_blind_hole_direction_must_point_into_material(self):
        step, q, native = [
            read(PART / (stem + ".json")) for stem in ("step", "quiddity", "nx-check")
        ]
        blind = next(h for h in q["solids"][0]["holes"] if h["bottom"] == "flat")
        blind["axis"][2] = 1
        with self.assertRaisesRegex(ValueError, "direction"):
            reconcile(step, q, native)

    def test_changed_sheet_bytes(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "tamper"
            shutil.copytree(PART, folder)
            (folder / "sheet-2.svg").write_bytes(b"not a drawing")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                check_drawing(folder, digest(PLATE), NX_R2)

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
                    (sha, NX_R2, "converted", "", "2026-12-15"),
                )
            folder = root / "drawings" / NX_R2 / sha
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
                check_drawing(restored / folder.relative_to(root), sha, NX_R2)


if __name__ == "__main__":
    unittest.main()
