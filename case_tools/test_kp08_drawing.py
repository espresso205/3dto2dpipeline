"""Regressions for native drawing table readback and geometric leader placement."""
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from simplecadapi._cpp._native import _occt as occ

from cad_pipeline.drawing_checks import check_documents
from cad_pipeline.engineering import feature_notes
from cad_pipeline.sheets import Drawing, FRAMES
from cad_pipeline import trimmed_faces
from case_tools.compare_step import describe
from case_tools.test_socket_faces import native, prism


class Kp08Drawing(unittest.TestCase):
    def test_split_cylinder_has_both_spherical_trims(self):
        from cad_pipeline.components import components
        from case_tools.compare_step import read_step

        source = next((Path(__file__).resolve().parents[1] / ".pipeline/platform-demo/models/36").glob("36db*.step"), None)
        if not source:
            self.skipTest("KP08 source STEP is not installed")
        definitions, _, shapes = components(source, describe(read_step(source), "KP08"))
        for idx in (1, 2):
            rows = feature_notes(shapes[idx], definitions[idx]["facts"])["right"]
            arc = next(r for r in rows if r["kind"] == "radius" and r["radius"] == 6.5)
            self.assertEqual(sorted(arc["faces"]), [6, 7, 8])
            self.assertTrue(all(f"F{i}" in " ".join(arc["lines"]) for i in (3, 5)))
            self.assertIn("中截", " ".join(arc["lines"]))

    def test_lip_section_indexes_and_housing_trim_definitions(self):
        from cad_pipeline.components import components
        from cad_pipeline.engineering import assembly_document, part_document
        from case_tools.compare_step import read_step

        source = next((Path(__file__).resolve().parents[1] / ".pipeline/platform-demo/models/36").glob("36db*.step"), None)
        if not source:
            self.skipTest("KP08 source STEP is not installed")
        shape = read_step(source)
        facts = describe(shape, "KP08")
        definitions, instances, shapes = components(source, facts)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            ring = part_document(shapes[4], definitions[4]["facts"], "P005", folder, "lip")
            self.assertEqual({r["faces"][0] for r in ring["annotations"] if r["kind"] == "meridian_index"}, {2, 6})
            housing = part_document(shapes[8], definitions[8]["facts"], "P009", folder, "housing")
            rows = [r for r in housing["annotations"] if r["kind"] == "trim_profile"]
            self.assertEqual({r["faces"][0] for r in rows if "R" in r["display"]}, {15, 19, 48, 59})
            self.assertTrue(all("14" in next(r["display"] for r in rows if r["faces"] == [j]) for j in (25, 50)))
            self.assertLessEqual(len(housing["sheets"]), 7)
            assembly = assembly_document(shape, facts, definitions, instances, folder)
            self.assertLessEqual(len(assembly["sheets"]), 2)

    def test_inclined_plane_row_matches_saved_column_headings_and_individual_trims(self):
        import ezdxf
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            shape = native(prism([(0, 0, 0), (6, 0, 0), (0, 3, 0)], (0, 0, 4)), temp)
            facts = describe(shape, "wedge")
            drawing = Drawing("P001", "试件")
            groups = trimmed_faces.inclined_planes(shape, [0., 0., 0.])
            trimmed_faces.slope_sheets(drawing, shape, [0., 0., 0.], groups)
            doc = drawing.save(folder, "part")
            doc["pages"] = ["page.png"]
            facts.update(documents=[doc], inclined_planes=groups, bore_walls=[], feature_schedule=[])
            def slope_issues():
                result = check_documents(folder, facts)
                return next(r for r in result["rows"] if r["kind"] == "inclined_plane")["issues"]
            self.assertEqual(slope_issues(), [])
            original = (folder / "part.dxf").read_bytes()
            for old, new in (("A XYZ", "B XYZ"), ("内法向 XYZ", "外法向 XYZ"),
                             ("F2 XYZ", "F8 XYZ"), ("6/3/4", "6/3.05/4")):
                with self.subTest(old=old):
                    path = folder / "part.dxf"
                    path.write_bytes(original)
                    model = ezdxf.readfile(path)
                    cells = [e for e in model.modelspace().query("TEXT") if old in e.dxf.text]
                    self.assertTrue(cells, old)
                    for cell in cells:
                        cell.dxf.text = cell.dxf.text.replace(old, new)
                    model.saveas(path)
                    self.assertTrue(slope_issues(), old)

    def test_offset_sphere_leader_lands_on_projected_silhouette(self):
        center = (13., -8., 21.)
        shape = occ.BRepPrimAPI_MakeSphere(occ.gp_Pnt(*center), 2).Shape()
        notes = feature_notes(shape, describe(shape, "translated sphere"))
        slot, row = next((v, r) for v, items in notes.items() for r in items if r["kind"] == "sphere")
        projected_center = np.array(center)[list(FRAMES[slot][2])]
        self.assertAlmostEqual(math.dist(row["point"], projected_center), 2, places=5)

    def test_spherical_caps_do_not_land_on_their_flat_shoulder(self):
        from cad_pipeline.components import components
        from case_tools.compare_step import read_step

        source = (Path(__file__).resolve().parents[1] / ".pipeline/platform-demo/models/36"
                  / "36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26.step")
        if not source.is_file():
            self.skipTest("KP08 source STEP is not installed")
        definitions, _, shapes = components(source, describe(read_step(source), "KP08"))
        detail = feature_notes(shapes[3], definitions[3]["facts"])
        caps = sorted((r["point"][0] for r in detail["front"] if r["kind"] == "sphere"))
        np.testing.assert_allclose(caps, [-.21097722, .21097722], atol=0.002)

    def test_spline_face_has_printed_equivalent_meridian_trim_and_source_error(self):
        from cad_pipeline.components import components
        from cad_pipeline.engineering import part_document
        from cad_pipeline.drawing_checks import verify_title_blocks
        from case_tools.compare_step import read_step
        import ezdxf

        source = (Path(__file__).resolve().parents[1] / ".pipeline/platform-demo/models/36"
                  / "36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26.step")
        if not source.is_file():
            self.skipTest("KP08 source STEP is not installed")
        root = read_step(source)
        definitions, _, shapes = components(source, describe(root, "KP08"))
        with TemporaryDirectory() as temp:
            doc = part_document(shapes[6], definitions[6]["facts"], "P007", Path(temp), "ring", source=source)
            model = ezdxf.readfile(Path(temp)/"ring.dxf")
        self.assertEqual(len(doc["sheets"]), 1)
        self.assertEqual(verify_title_blocks(model, doc, 1), [])
        row = next(r for r in doc["annotations"] if r["kind"] == "meridian" and r["faces"] == [2])
        text = " ".join(model.entitydb[h].dxf.text for h in row["handles"] if model.entitydb[h].dxftype() == "TEXT")
        self.assertIn("F2", text)
        self.assertIn("样条", text)
        self.assertIn("#14015", text)
        self.assertIn("4.769", text)
        self.assertIn("4.896", text)
        from cad_pipeline.feature_readback import numbers
        cells = row["display"].split(" | ")
        origin = numbers(cells[3])
        radius = float(cells[4])
        self.assertLessEqual(max(abs(math.dist(numbers(cell), origin) - radius) for cell in cells[1:3]),
                             numbers(cells[5])[0])
        notes = " ".join(e.dxf.text for e in model.modelspace().query("TEXT"))
        self.assertIn("全周", notes)
        self.assertIn("上界", notes)


if __name__ == "__main__":
    unittest.main()
