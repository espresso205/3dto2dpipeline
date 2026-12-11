"""Through-hole chamfers must remain measurable from the original solid and the delivered DXF."""

import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

from cad_pipeline.drawing_checks import check_documents
from cad_pipeline.engineering import feature_notes, part_document
from cad_pipeline.storage import digest
from cad_pipeline.visual_review import render_pages
from cad_pipeline.workbench.contours import benchmark_contours
from case_tools.compare_step import describe, read_step

STEP = (
    Path(__file__).resolve().parents[1]
    / "data/examples-v1/2af625067f0dfa31d1b251fdf9546af8e92db33947dd4a911f231ff0bcc7fae1/source.step"
)


def exchanged(shape):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.step"
        writer = STEPControl_Writer()
        writer.Transfer(shape, STEPControl_AsIs)
        writer.Write(str(path))
        return read_step(path)


class ChamferedPlate(unittest.TestCase):
    def test_section_dimensions_locate_both_mouths_and_throats_on_the_actual_step(self):
        shape = read_step(STEP)
        facts = dict(describe(shape, "plate"), source_sha256=digest(STEP))
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            doc = part_document(shape, facts, "P001", folder, "drawing", repair=2)
            facts["documents"] = [doc]
            render_pages(folder, [doc])
            checked = check_documents(folder, facts, source=STEP)
            self.assertEqual(checked["issues"], [])
            detail = next(v for v in doc["views"] if v.get("plate_detail_box"))
            rows = {r["label"]: r for r in checked["rows"] if r["page"] == 2}
            native = ezdxf.readfile(folder / doc["dxf"])
            scale = detail["scale"]
            ox, oy = detail["offset_mm"]

            def paper(y, z):
                return (ox + scale * y, oy + scale * z)

            # H1 runs along Y at Z=10. The STEP faces are at Y=-4 and Y=0.
            lengths = {
                "第一端倒角轴向深度": (0.5, [(-4, 6.75), (-3.5, 7.25)]),
                "直孔段轴向长度": (3, [(-3.5, 7.25), (-0.5, 7.25)]),
                "第二端倒角轴向深度": (0.5, [(-0.5, 7.25), (0, 6.75)]),
            }
            for label, (length, anchors) in lengths.items():
                self.assertIn(label, rows)
                row = rows[label]
                self.assertEqual(row["display"], f"({length})" if label == "直孔段轴向长度" else str(length))
                self.assertAlmostEqual(row["measured"], length)
                dim = native.entitydb[row["handles"][0]]
                self.assertEqual(dim.dxftype(), "DIMENSION")
                mid_station = (anchors[0][0] + anchors[1][0]) / 2
                self.assertAlmostEqual(
                    dim.dxf.text_midpoint.x, paper(mid_station, 10)[0]
                )
                for actual, expected in zip(row["actual_points"], anchors, strict=True):
                    self.assertLess(math.dist(actual, paper(*expected)), 0.001)

            diameters = {
                "第一端孔口直径": (-4, 6.5),
                "直孔直径": (-2, 5.5),
                "第二端孔口直径": (0, 6.5),
            }
            for label, (station, diameter) in diameters.items():
                self.assertIn(label, rows)
                row = rows[label]
                self.assertEqual(row["display"], f"Ø{diameter}")
                self.assertAlmostEqual(row["measured"], diameter)
                p, q = row["actual_points"]
                self.assertAlmostEqual(p[0], q[0])
                self.assertAlmostEqual(p[1], paper(station, 10 - diameter / 2)[1])
                self.assertAlmostEqual(q[1], paper(station, 10 + diameter / 2)[1])
                mouth_x = paper(station, 10)[0]
                if station == -4:
                    self.assertLess(p[0], mouth_x)
                elif station == 0:
                    self.assertGreater(p[0], mouth_x)
                else:
                    self.assertAlmostEqual(p[0], mouth_x)

            axis = rows["H1 孔轴中心线"]
            centerline = native.entitydb[axis["handles"][0]]
            self.assertEqual(centerline.dxf.linetype, "CENTER")
            start, end = axis["actual_points"]
            self.assertLess(start[0], paper(-4, 10)[0])
            self.assertGreater(end[0], paper(0, 10)[0])
            self.assertAlmostEqual(start[1], paper(-4, 10)[1])
            self.assertAlmostEqual(end[1], paper(0, 10)[1])

            angle = rows["孔口倒角参考角"]
            self.assertEqual(angle["display"], "(45°)")
            self.assertAlmostEqual(angle["measured"], 45)
            dimension = native.entitydb[angle["handles"][0]]
            self.assertEqual(dimension.dimtype, 5)
            for actual, model in zip(angle["actual_points"], [(-3, 12.25), (-3, 12.75), (-3.5, 12.75)], strict=True):
                self.assertLess(math.dist(actual, paper(*model)), 0.001)

            # Swapping the two equal-valued depth dimensions must still fail the STEP audit.
            near, far = [
                next(a for a in doc["annotations"] if a["label"] == label)
                for label in ("第一端倒角轴向深度", "第二端倒角轴向深度")
            ]
            for key in ("points", "handles"):
                near[key], far[key] = far[key], near[key]
            centerline.dxf.linetype = "CONTINUOUS"
            reference = native.entitydb[rows["直孔段轴向长度"]["handles"][0]]
            reference.get_geometry_block().query("MTEXT")[0].text = "3"
            dimension.get_geometry_block().query("MTEXT")[0].text = "(30°)"
            native.saveas(folder / doc["dxf"])
            edited = check_documents(folder, facts, source=STEP)
            for label in ("第一端倒角轴向深度", "第二端倒角轴向深度", "H1 孔轴中心线", "直孔段轴向长度", "孔口倒角参考角"):
                self.assertTrue(
                    next(r for r in edited["rows"] if r["label"] == label)["issues"]
                )

    def test_actual_plate_profile_holes_and_chamfers_survive_independent_readback(self):
        shape = read_step(STEP)
        facts = dict(
            describe(shape, "plate"), source_sha256=digest(STEP), drawing_revision="05"
        )
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            doc = part_document(shape, facts, "P001", folder, "drawing", repair=2)
            self.assertTrue(doc.get("chamfered_plate"))
            profile = facts["chamfered_plate"]
            self.assertEqual(profile["axis"], "Y")
            self.assertEqual(
                profile["outline"],
                [[0, 0], [55, 0], [55, 20], [37.5, 60], [17.5, 60], [0, 20]],
            )
            self.assertEqual(
                [h["center"] for h in profile["holes"]],
                [[7.5, 10], [27.5, 10], [27.5, 30], [27.5, 50], [47.5, 10]],
            )
            self.assertEqual(
                [
                    profile[k]
                    for k in (
                        "diameter",
                        "mouth",
                        "depth",
                        "angle",
                        "straight",
                        "thickness",
                    )
                ],
                [5.5, 6.5, 0.5, 45, 3, 4],
            )
            self.assertEqual(len({f for h in profile["holes"] for f in h["faces"]}), 15)
            facts["documents"] = [doc]
            render_pages(folder, [doc])
            self.assertEqual(len(doc["pages"]), 2)
            checked = check_documents(folder, facts, source=STEP)
            self.assertEqual(checked["issues"], [])
            self.assertEqual(checked["covered"], checked["total"])
            contours = benchmark_contours(STEP, folder, facts)
            self.assertTrue(contours["passed"], contours["issues"])
            native = ezdxf.readfile(folder / "drawing.dxf")
            front = next(view for view in doc["views"] if view["name"] == "front")
            for tag_prefix, coords in (("V", profile["outline"]), ("H", [h["center"] for h in profile["holes"]])):
                for index, (x, z) in enumerate(coords, 1):
                    tag = f"{tag_prefix}{index}"
                    marker = next((r for r in checked["rows"] if r["label"] == tag), None)
                    self.assertIsNotNone(marker, tag)
                    x0, z0 = front["offset_mm"]
                    expected = (x0 + front["scale"]*(x - 27.5), z0 + front["scale"]*z)
                    radius = 0 if tag_prefix == "V" else 3.25*front["scale"]
                    self.assertAlmostEqual(math.dist(marker["actual_points"][0], expected), radius, places=3)
                    text = native.entitydb[marker["handles"][-1]]
                    self.assertTrue(text.dxf.text.startswith(tag))
                    self.assertLess(math.dist(tuple(text.dxf.insert)[:2], marker["actual_points"][0]), 10)
            spec = next(a for a in doc["annotations"] if a["label"] == "双面孔口倒角")
            angle = next(
                native.entitydb[h]
                for h in spec["handles"]
                if native.entitydb[h].dxftype() == "TEXT"
                and "45°" in native.entitydb[h].dxf.text
            )
            angle.dxf.text = angle.dxf.text.replace("45°", "30°")
            native.saveas(folder / "drawing.dxf")
            edited = check_documents(folder, facts, source=STEP)
            self.assertTrue(
                next(r for r in edited["rows"] if r["label"] == "双面孔口倒角")[
                    "issues"
                ]
            )

    def test_non_plate_cone_remains_unsupported(self):
        from cad_pipeline import chamfered_plate

        cone = exchanged(BRepPrimAPI_MakeCone(8, 3, 9).Shape())
        facts = describe(cone, "outer cone")
        self.assertIsNone(chamfered_plate.measure(cone, facts))
        feature_notes(cone, facts)
        self.assertIn("GeomAbs_Cone", facts["unbound_surfaces"])

    def test_single_mouth_and_blind_cylinders_are_not_double_chamfers(self):
        from cad_pipeline import chamfered_plate

        for blind in (False, True):
            with self.subTest(blind=blind):
                base = BRepPrimAPI_MakeBox(30, 20, 6).Shape()
                start = 2 if blind else -0.1
                axis = gp_Ax2(gp_Pnt(14, 9, start), gp_Dir(0, 0, 1))
                drill = BRepPrimAPI_MakeCylinder(axis, 2, 6.1 - start).Shape()
                top = gp_Ax2(gp_Pnt(14, 9, 5), gp_Dir(0, 0, 1))
                cutter = BRepPrimAPI_MakeCone(
                    top, 2, 2 + math.tan(math.radians(30)), 1
                ).Shape()
                shape = exchanged(
                    BRepAlgoAPI_Cut(
                        BRepAlgoAPI_Cut(base, drill).Shape(), cutter
                    ).Shape()
                )
                self.assertIsNone(
                    chamfered_plate.measure(shape, describe(shape, "single end"))
                )
