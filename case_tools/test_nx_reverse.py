"""Regression against unchanged NX readbacks, including deliberate loss of evidence."""

import json
import unittest
from copy import deepcopy
from zipfile import ZipFile

from cad_pipeline import nx_reverse
from case_tools.test_nx_links import BASE


def load_parts(revision="r9"):
    with ZipFile(BASE.parent / revision / f"nx75-{revision}.zip") as z:
        for entry in json.loads(z.read("verification.json")):
            n = entry["part"]
            name = "part_" + n if n != "assembly" else "BenchCAD-T5-cutting-assembly"
            prefix = entry["category"] + "/" + name + "/"
            yield (
                n,
                tuple(
                    json.loads(z.read(prefix + key + ".json"))
                    for key in (
                        "step",
                        "quiddity",
                        "intent",
                        "nx-check",
                        "feature-graph",
                        "upstream-review",
                    )
                ),
            )


def audit(data):
    step, q, intent, native, graph, _ = data
    return nx_reverse.build(step, q, intent, native, graph["annotation_links"])


class Reverse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parts = dict(load_parts())

    def test_coverage(self):
        for name, data in self.parts.items():
            with self.subTest(part=name):
                result = audit(data)
                faces = data[0]["topology"]["faces"]
                self.assertEqual(
                    [x["id"] for x in result["faces"]], [x["id"] for x in faces]
                )
                if data[-1]["mechanical_checks_passed"]:
                    self.assertFalse(result["issues"])
                    self.assertTrue(all(f["annotations"] for f in result["faces"]))
                if name in ("09", "07", "assembly"):
                    self.assertTrue(result["issues"])
        result = audit(self.parts["16"])
        self.assertEqual(result["counts"]["derived"], 7)
        self.assertEqual(len(result["holes"]), 12)
        self.assertTrue(all(h["status"] == "checked" for h in result["holes"]))
        shoulder = next(x for x in result["faces"] if x["id"] == "B1.F31")
        self.assertEqual(shoulder["reason"], "沉孔肩面")
        self.assertIn("DIA_3", shoulder["annotations"])

    def test_published_r10_and_tampering(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from cad_pipeline import NX_RECIPE
        from cad_pipeline.storage import check_drawing

        root = BASE.parent / "r10"
        entries = json.loads((root / "verification.json").read_bytes())
        self.assertEqual(len(entries), 22)
        with ZipFile(root / "nx75-r10.zip") as archive, TemporaryDirectory() as tmp:
            self.assertIsNone(archive.testzip())
            self.assertEqual(json.loads(archive.read("verification.json")), entries)
            for entry in entries:
                n = entry["part"]
                name = (
                    "part_" + n if n != "assembly" else "BenchCAD-T5-cutting-assembly"
                )
                prefix = entry["category"] + "/" + name + "/"
                folder = Path(tmp) / n
                folder.mkdir()
                for path in archive.namelist():
                    if path.startswith(prefix):
                        (folder / Path(path).name).write_bytes(archive.read(path))
                check_drawing(folder, entry["source_sha256"], NX_RECIPE)
        parts = dict(load_parts("r10"))
        for name, data in parts.items():
            with self.subTest(part=name):
                step, q, intent, native, graph, report = data
                self.assertEqual(audit(data), graph["reverse"])
                self.assertEqual(report["layout_check"]["remaining"], 0)
                self.assertEqual(
                    report["mechanical_checks_passed"],
                    name not in {"assembly", "01", "02", "07", "09", "14", "17"},
                )
                if name == "09":
                    self.assertEqual(len(graph["reverse"]["holes"]), 14)
                    self.assertFalse(graph["reverse"]["issues"])
                    self.assertTrue(report["issues"])
                if name == "assembly":
                    screen = step["interference"]
                    self.assertEqual(
                        (
                            screen["pairs"],
                            screen["boolean_checks"],
                            len(screen["overlaps"]),
                        ),
                        (300, 50, 2),
                    )
                    screen["results"].pop()
                    with self.assertRaises(ValueError):
                        nx_reverse.validate_screen(step)
                graph["reverse"]["faces"][0]["annotations"].append("wrong")
                with self.assertRaises(ValueError):
                    nx_reverse.validate(step, q, intent, native, graph, report)

    def test_diameter_position_depth_and_side(self):
        for key in ("DIA_3", "HOLE_XY_Y_15", "HOLE_XZ_Z_10"):
            data = deepcopy(self.parts["16"])
            data[3]["dimensions"] = [d for d in data[3]["dimensions"] if d["id"] != key]
            self.assertTrue(
                any(h["status"] == "review" for h in audit(data)["holes"]), key
            )
        for attr in ("depth", "diameter", "bottom", "axis", "location", "cbore"):
            data = deepcopy(self.parts["16"])
            hole = data[1]["solids"][0]["holes"][7]
            if attr in ("axis", "location"):
                hole[attr][2] += -2 if attr == "axis" else 1
            elif attr == "cbore":
                hole[attr]["depth"] += 1
            elif attr == "bottom":
                hole[attr] = "flat"
            else:
                hole[attr] += 1
            self.assertTrue(audit(data)["issues"], attr)

    def test_no_credit_from_another_position(self):
        data = deepcopy(self.parts["16"])
        row = next(x for x in data[4]["annotation_links"]["rows"] if x["id"] == "DIA_3")
        row["targets"][0] = row["targets"][1]
        self.assertTrue(audit(data)["issues"])

    def test_readback_conflict(self):
        for field, text in (("before_text", "3X "), ("after_text", " DP5 THRU")):
            data = deepcopy(self.parts["16"])
            next(d for d in data[3]["dimensions"] if d["id"] == "DIA_3")[field] = [text]
            self.assertTrue(audit(data)["issues"])

    def test_trimmed_hole_needs_independent_area_and_cone(self):
        from case_tools.nx75_demo.on_view import local_bores

        original, q, *_ = self.parts["09"]
        step = deepcopy(original)
        step.update(view_annotations=6, clipped_drills=True, local_edges=True)
        spec = local_bores(step, q)
        self.assertEqual(len(spec["holes"]), 14)
        self.assertEqual(sum(len(c["sources"]) for c in spec["edge_calls"]), 14)
        for key, field in (("B1.F17", "area_mm2"), ("B1.F60", "semi_angle_deg")):
            broken = deepcopy(step)
            next(f for f in broken["topology"]["faces"] if f["id"] == key)[field] += 0.5
            self.assertEqual(len(local_bores(broken, q)["holes"]), 13)

    def test_design_note_is_revision_bound(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from cad_pipeline import NX_R9
        from cad_pipeline.workbench.api import create_app
        from cad_pipeline.workbench.library import fingerprint

        with TemporaryDirectory() as root:
            folder = Path(root)
            step, q, intent, native, graph, report = self.parts["16"]
            for name, value in zip(
                ("step", "quiddity", "intent", "nx-check", "feature-graph"),
                (step, q, intent, native, graph),
                strict=True,
            ):
                (folder / (name + ".json")).write_text(
                    json.dumps(value), encoding="utf8"
                )
            manifest = {
                "recipe": NX_R9,
                "template": native["certificate_kind"],
                "files": {"drawing.dxf": {"sha256": "a" * 64}},
            }
            rev = SimpleNamespace(
                id="p1",
                sha=step["source_sha256"],
                upstream_manifest=manifest,
                upstream_asset=lambda name: folder / name,
                upstream_report=lambda: report,
                model_facts=dict,
            )
            app = create_app(folder)
            lib = app.state.library
            with (
                TestClient(app) as client,
                patch.object(lib, "revisions", return_value={rev.id: rev}),
            ):
                route = "/v1/drawings/p1/geometry-review"
                payload = {
                    "binding": fingerprint(manifest),
                    "feature": "B1.F31",
                    "action": "geometry_change",
                    "author": "test",
                    "note": "review shoulder",
                }
                self.assertEqual(
                    client.post(route, json=dict(payload, binding="stale")).status_code,
                    409,
                )
                self.assertGreaterEqual(
                    client.post(route, json=dict(payload, feature="B4.F1")).status_code,
                    400,
                )
                self.assertEqual(client.post(route, json=payload).status_code, 201)
                self.assertEqual(len(lib.decisions("p1")), 1)
                self.assertEqual(lib.decisions("p1")[0]["feature"], "B1.F31")
                self.assertEqual(report["status"], "mechanical_checks_passed")
