"""Missing hole depth, misplaced instances, global rotation and per-drawing PDF contracts."""

from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import unittest
import json

import ezdxf
from ezdxf import bbox
import numpy as np
import pymupdf
from simplecadapi._cpp._native import _occt as occ

from cad_pipeline.workbench.library import Library, read
from cad_pipeline.drawing_checks import check_documents
from cad_pipeline.drafting import generate
from cad_pipeline.storage import digest
from cad_pipeline.step_score import score, rigid
from case_tools.twin_pin import assembly

ROOT = Path(__file__).resolve().parents[1]


class Reconstruction(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.revisions = [r for r in Library(self.work).revisions().values() if r.benchmark]

    def test_depth_and_instance_errors(self):
        for name, keyword in (("盲孔板 01", "DEPTH"), ("双销定位装配", "O   ")):
            rev = next(r for r in self.revisions if r.name == name)
            folder = self.work / rev.sha
            shutil.copytree(rev.dxf.parent, folder)
            facts = read(folder / "model.json")
            dxf = folder / "drawing.dxf"
            d = ezdxf.readfile(dxf)
            text = next(e for e in d.modelspace().query("TEXT") if e.dxf.text.startswith(keyword))
            text.dxf.text = "?"
            d.saveas(dxf)
            audit = check_documents(folder, facts)
            self.assertLess(audit["covered"], audit["total"])
            if name.startswith("盲孔"):
                facts["documents"][0]["annotations"] = [
                    a for a in facts["documents"][0]["annotations"] if a["label"] != "bore"
                ]
                self.assertTrue(any("深度未覆盖" in s for s in check_documents(folder, facts)["issues"]))

    def test_assembly_pose_and_exchangeable_parts(self):
        rev = next(r for r in self.revisions if r.name == "双销定位装配")
        a = 0.67
        rot = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
        for x, expected in ((33, 100), (29, 99)):
            candidate = self.work / f"pin-{x}.step"
            writer = occ.STEPControl_Writer()
            writer.Transfer(
                rigid(assembly(x, reverse=True), rot, np.array([120.0, 22.0, 37.0])), occ.STEPControl_AsIs
            )
            writer.Write(str(candidate))
            result = score(rev.step, candidate)
            if expected == 100:
                self.assertGreater(result["score"], 99.99)
            else:
                self.assertLess(result["score"], 99)
                self.assertGreater(result["geometry_iou"], 0.999)

    def test_document_boundaries_and_reviews(self):
        for r in self.revisions:
            facts = read(r.facts)
            pages = []
            for d in facts["documents"]:
                with pymupdf.open(r.dxf.parent / d["pdf"]) as pdf:
                    self.assertEqual(len(pdf), len(d["pages"]))
                pages.extend(d["pages"])
            self.assertEqual(pages, [p.name for p in r.pages])
        fixture = next(r for r in self.revisions if r.name == "双销定位装配")
        docs = read(fixture.facts)["documents"]
        self.assertEqual(
            [(d["number"], len(d["pages"])) for d in docs], [("A001", 2), ("P001", 1), ("P002", 1)]
        )

    def test_through_hole_plate_uses_parameterized_chinese_title_grid(self):
        dataset = json.loads((ROOT / "data/calibration-v1/dataset.json").read_text(encoding="utf-8"))
        member = next(row for row in dataset["members"] if row["name"] == "通孔板 01")
        source = ROOT / "data/calibration-v1" / member["step"]
        titled_source = self.work / "通孔板 01.step"
        shutil.copyfile(source, titled_source)
        output = self.work / "through-hole-drawing"
        output.mkdir()

        generate(titled_source, output, digest(source))

        drawing = ezdxf.readfile(output / "drawing.dxf")
        title_blocks = list(drawing.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'))
        self.assertEqual(len(title_blocks), 1)
        fields = {attrib.dxf.tag: attrib.dxf.text for attrib in title_blocks[0].attribs}
        self.assertEqual(fields["PART"], "通孔板 01")
        self.assertEqual(fields["NUMBER"], "P001")
        self.assertEqual(fields["PROJECTION"], "第三角法")
        self.assertEqual(fields["MATERIAL"], "未指定")
        self.assertEqual(fields["SHEET"], "1 / 1")
        with pymupdf.open(output / "drawing.pdf") as pdf:
            self.assertEqual(len(pdf), 1)
        self.assertTrue((output / "sheet-1.png").is_file())
        report = json.loads((output / "numeric-review.json").read_text(encoding="utf-8"))
        self.assertEqual(report["covered"], report["total"])
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["source_sha256"], member["sha256"])
        for hole in (r for r in report["rows"] if r["label"] == "bore"):
            self.assertEqual(hole["view"], "top")
            self.assertEqual(hole["readback"]["termination"], "through")
            self.assertAlmostEqual(hole["readback"]["diameter_mm"], 4)
            self.assertLess(hole["attachment_error_mm"], 0.001)

    def test_hole_group_with_correct_pitch_and_translated_leaders_is_returned(self):
        rev = next(r for r in self.revisions if r.name == "通孔板 01")
        folder = self.work / "shift"
        shutil.copytree(rev.dxf.parent, folder)
        facts = read(folder / "model.json")
        doc = ezdxf.readfile(folder / "drawing.dxf")
        holes = [r for r in facts["documents"][0]["annotations"] if r["label"] == "bore"]
        for row in holes:
            line = doc.entitydb[row["handles"][0]]
            line.dxf.start += (3, 0, 0)
            row["points"][0][0] += 3
        doc.saveas(folder / "drawing.dxf")
        audit = check_documents(folder, facts)
        self.assertTrue(all(any("落点" in s for s in r["issues"]) for r in audit["rows"] if r["label"] == "bore"))

    def test_bilingual_notes_match_visible_numeric_roles_and_require_blind_depth(self):
        rev = next(r for r in self.revisions if r.name == "盲孔板 01")
        folder = self.work / "depth"
        shutil.copytree(rev.dxf.parent, folder)
        f = read(folder / "model.json")
        doc = ezdxf.readfile(folder / "drawing.dxf")
        note = next(r for r in f["documents"][0]["annotations"] if r["label"] == "bore")
        location, end = [doc.entitydb[h] for h in note["handles"][-2:]]
        location.dxf.text = "中心   X 8.00   Y 9.0"
        end.dxf.text = "深度 3.000   Z 向范围 5 至 8"
        doc.saveas(folder / "drawing.dxf")
        good = check_documents(folder, f)
        self.assertFalse(good["issues"])
        self.assertEqual(good["covered"], good["total"])
        for bad in ("贯通", "Z 向范围 5 至 8", "深度 5   Z 向范围 3 至 8"):
            with self.subTest(bad=bad):
                end.dxf.text = bad
                note["display"] = " | ".join(doc.entitydb[h].dxf.text for h in note["handles"]
                                             if doc.entitydb[h].dxftype() == "TEXT")
                doc.saveas(folder / "drawing.dxf")
                audit = check_documents(folder, f)
                self.assertTrue(any("深度" in issue for issue in audit["issues"]))

    def test_section_depth_dimension_must_reach_its_step_bore(self):
        rev = next(r for r in self.revisions if r.name == "盲孔板 01")
        folder = self.work / "detached-section"
        shutil.copytree(rev.dxf.parent, folder)
        facts = read(folder / "model.json")
        row = next(r for r in facts["documents"][0]["annotations"] if r["label"] == "Bore depth")
        drawing = ezdxf.readfile(folder / "drawing.dxf")
        dim = drawing.entitydb[row["handles"][0]]
        for attribute, point in zip(("defpoint2", "defpoint3"), row["points"]):
            setattr(dim.dxf, attribute, getattr(dim.dxf, attribute) + (10, 0, 0))
            point[0] += 10
        drawing.saveas(folder / "drawing.dxf")
        audit = check_documents(folder, facts, source=rev.step)
        self.assertTrue(any("剖面" in issue for issue in audit["issues"]))

    def test_small_blind_plate_fits_its_cut_and_section_on_one_sheet(self):
        rev = next(r for r in self.revisions if r.name == "盲孔板 01")
        folder = self.work / "combined-section"
        folder.mkdir()
        generate(rev.step, folder, rev.sha, part_name=rev.name)
        f, audit = read(folder / "model.json"), read(folder / "numeric-review.json")
        self.assertEqual(len(f["documents"][0]["pages"]), 1)
        self.assertFalse(audit["issues"])
        row = next(r for r in audit["rows"] if r["label"] == "Bore depth")
        self.assertAlmostEqual(row["measured"], 3)
        self.assertLess(row["attachment_error_mm"], 0.001)

    def test_missing_assembly_instance_agreeing_with_changed_bom_is_returned(self):
        rev = next(r for r in self.revisions if r.name == "双销定位装配")
        folder = self.work / "omitted-pin"
        shutil.copytree(rev.dxf.parent, folder)
        f = read(folder / "model.json")
        d = ezdxf.readfile(folder / "drawing.dxf")
        omitted = f["assembly"]["instances"].pop()
        f["assembly"]["definitions"][1]["quantity"] = 1
        rows = f["documents"][0]["annotations"]
        pin = next(r for r in rows if r["label"] == "Instance " + str(omitted["item"]))
        for h in pin["handles"]:
            d.modelspace().delete_entity(d.entitydb[h])
        rows.remove(pin)
        bom = next(r for r in rows if r["label"] == "BOM P002")
        d.entitydb[bom["handles"][-1]].dxf.text = "1"
        bom.update(expected=1, display="P002 | 1")
        d.saveas(folder / "drawing.dxf")
        audit = check_documents(folder, f, source=rev.step)
        self.assertTrue(any("装配实例" in issue for issue in audit["issues"]))

    def test_sprocket_and_assembly_documents_keep_expected_page_and_instance_coverage(self):
        sprocket = next(rev for rev in self.revisions if "z08" in rev.name and "1¾x1¼" in rev.name)
        assembly_rev = next(rev for rev in self.revisions if rev.name == "双销定位装配")

        for rev, expected in ((sprocket, {"P001": 3}), (assembly_rev, {"A001": 1, "P001": 1, "P002": 1})):
            output = self.work / ("new-" + rev.id.replace("/", "-"))
            output.mkdir()
            template, _ = generate(rev.step, output, rev.sha, part_name=rev.name)
            facts = read(output / "model.json")

            self.assertEqual(template, "benchmark-a4")
            self.assertEqual({doc["number"]: len(doc["pages"]) for doc in facts["documents"]}, expected)
            self.assertTrue(all(page.is_file() for doc in facts["documents"] for page in (output / name for name in doc["pages"])))
            audit = read(output / "numeric-review.json")
            self.assertEqual(audit["covered"], audit["total"])
            self.assertEqual(audit["issues"], [])
            if rev == sprocket:
                native = ezdxf.readfile(output / "drawing.dxf")
                for grid in native.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'):
                    part_name = grid.get_attrib("PART")
                    self.assertLess(bbox.extents([part_name]).extmax.x, grid.dxf.insert.x + 110)
                pitch = next(row for row in audit["rows"] if row["kind"] == "chain_pitch")
                self.assertAlmostEqual(pitch["readback"]["pitch_mm"], 44.45, places=3)
                self.assertEqual(pitch["readback"]["count"], 8)
                leader = native.entitydb[pitch["handles"][0]].dxf
                chord = next(line.dxf for line in native.modelspace().query('LINE[layer=="CENTRE"]')
                             if line.dxf.start.lerp(line.dxf.end).isclose(leader.start))
                top_notes = [r for r in audit["rows"] if r.get("view") == "top" and r["page"] == 1]
                for note in top_notes:
                    segment = native.entitydb[note["handles"][0]].dxf
                    for seat in (chord.start, chord.end):
                        self.assertGreater(ezdxf.math.distance_point_line_3d(seat, segment.start, segment.end),
                                           1.05, f'{note["label"]} leader crosses a roller-seat centre mark')
                self.assertEqual(len([r for r in audit["rows"] if r.get("kind") == "tooth_edge"]), 11)
                self.assertEqual(len([r for r in audit["rows"] if r.get("kind") == "crown"]), 2)
            else:
                native = ezdxf.readfile(output / "drawing.dxf")
                labels = list(native.modelspace().query("TEXT"))
                note = next(t for t in labels if t.dxf.text.startswith("Z ="))
                item = next(t for t in labels if t.dxf.text.startswith("装配实例"))
                note.set_placement(item.dxf.insert)
                native.saveas(output / "drawing.dxf")
                audit = check_documents(output, facts, source=rev.step)
                self.assertTrue(any("文字重叠" in issue for issue in audit["issues"]))
