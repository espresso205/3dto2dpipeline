"""Drill-point sections measure the finite cone at the bottom of its actual bore."""

import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from cad_pipeline import drill_points
from cad_pipeline.drawing_checks import check_documents
from cad_pipeline.engineering import feature_notes
from cad_pipeline.sheets import Drawing
from cad_pipeline.visual_review import render_pages
from case_tools.compare_step import describe
from case_tools.test_chamfered_plate import exchanged


class DrillPoints(unittest.TestCase):
    def test_blind_hole_is_measured_to_the_tip_along_its_own_axis(self):
        apex = gp_Ax2(gp_Pnt(6, 8, 3), gp_Dir(0, 0, 1))
        wall = gp_Ax2(gp_Pnt(6, 8, 5), gp_Dir(0, 0, 1))
        cone = BRepPrimAPI_MakeCone(apex, 0, 2, 2).Shape()
        cylinder = BRepPrimAPI_MakeCylinder(wall, 2, 12).Shape()
        plate = BRepPrimAPI_MakeBox(20, 18, 12).Shape()
        cutter = BRepAlgoAPI_Fuse(cone, cylinder).Shape()
        shape = exchanged(BRepAlgoAPI_Cut(plate, cutter).Shape())
        facts = describe(shape, "drilled plate")
        feature_notes(shape, facts)
        points = drill_points.measure(shape, facts["bounds_mm"])
        self.assertEqual(len(points), 1)
        p = points[0]
        self.assertEqual(p["axis"], "Z")
        self.assertEqual(p["center"], [6, 8])
        self.assertEqual((p["diameter"], p["angle"]), (4, 90))
        self.assertEqual((p["rim"], p["apex"], p["opening"]), (5, 3, 12))

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            drawing = Drawing("P001", "盲孔剖面", "测试板")
            drill_points.sheets(drawing, shape, facts["bounds_mm"], points)
            doc = drawing.save(folder, "drill")
            facts["documents"] = [doc]
            render_pages(folder, [doc])
            rows = check_documents(folder, facts)["rows"]
            self.assertEqual(
                drill_points.verify(points, rows, doc, facts["bounds_mm"]), []
            )
            row = next(r for r in rows if r["kind"] == "drill-point")
            self.assertIn("90°", row["display"])
            self.assertIn("锥尖 Z 3", row["display"])
            view = next(v for v in doc["views"] if v["page"] == row["page"])
            self.assertAlmostEqual(view["section"][1], 8)
            ox, oy = view["offset_mm"]
            self.assertLess(
                math.dist(
                    row["actual_points"][0],
                    [ox + view["scale"] * 6, oy + view["scale"] * 3],
                ),
                0.001,
            )
            native = ezdxf.readfile(folder / doc["dxf"])
            label = next(
                native.entitydb[h]
                for h in row["handles"]
                if native.entitydb[h].dxftype() == "TEXT"
                and "锥尖" in native.entitydb[h].dxf.text
            )
            label.dxf.text = label.dxf.text.replace("Z 3", "Z 4")
            spec = next(a for a in doc["annotations"] if a["kind"] == "drill-point")
            spec["display"] = spec["display"].replace("Z 3", "Z 4")
            native.saveas(folder / doc["dxf"])
            edited = check_documents(folder, facts)["rows"]
            self.assertTrue(
                drill_points.verify(points, edited, doc, facts["bounds_mm"])
            )

    def test_external_cone_countersink_and_flat_bottom_drill_are_excluded(self):
        base = BRepPrimAPI_MakeBox(20, 18, 12).Shape()
        axis = gp_Ax2(gp_Pnt(6, 8, 5), gp_Dir(0, 0, 1))
        flat = BRepAlgoAPI_Cut(
            base, BRepPrimAPI_MakeCylinder(axis, 2, 9).Shape()
        ).Shape()
        rim = gp_Ax2(gp_Pnt(6, 8, 11), gp_Dir(0, 0, 1))
        countersunk = BRepAlgoAPI_Cut(
            flat, BRepPrimAPI_MakeCone(rim, 2, 3, 1).Shape()
        ).Shape()
        for solid in (BRepPrimAPI_MakeCone(4, 0, 8).Shape(), flat, countersunk):
            shape = exchanged(solid)
            self.assertEqual(
                drill_points.measure(shape, describe(shape, "other")["bounds_mm"]), []
            )
