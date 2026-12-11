"""Shape and material constraints that a bounding box alone cannot recover."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
from OCP.gp import gp_Pnt, gp_Vec

from cad_pipeline.engineering import feature_notes
from cad_pipeline import trimmed_faces
from case_tools.compare_step import describe, read_step


def prism(points, direction):
    polygon = BRepBuilderAPI_MakePolygon()
    for p in points:
        polygon.Add(gp_Pnt(*p))
    polygon.Close()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(polygon.Wire()).Face(), gp_Vec(*direction)).Shape()


def native(shape, folder):
    path = Path(folder) / "fixture.step"
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(str(path))
    return read_step(path)


class SocketFacesTest(unittest.TestCase):
    def test_socket_note_sizes_locates_and_orients_a_verified_regular_hexagon(self):
        for eccentric in (0., 0.25):
            with self.subTest(eccentric=eccentric), TemporaryDirectory() as folder:
                polygon = [(eccentric + np.cos(t), np.sin(t), 2) for t in np.arange(6)*np.pi/3]
                shape = native(BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(2, 3).Shape(),
                                               prism(polygon, (0, 0, 2))).Shape(), folder)
                notes = feature_notes(shape, describe(shape, "socket"))
                matches = [r for r in notes["top"] if r["kind"] == "hex_socket"]
                self.assertEqual(len(matches), 1)
                row = matches[0]
                self.assertIn("正六角盲孔", row["lines"][0])
                self.assertEqual("同轴" in " ".join(row["lines"]), eccentric == 0)
                np.testing.assert_allclose(row["values_mm"], [np.sqrt(3), 1, 2+eccentric, 2,
                                                                 3+eccentric, 2, 2, 3], atol=.00001)

    def test_edge_on_face_has_actual_vertices_and_correct_material_halfspace(self):
        with TemporaryDirectory() as folder:
            shape = native(prism([(0, 0, 0), (6, 0, 0), (0, 3, 0)], (0, 0, 4)), folder)
            groups = trimmed_faces.inclined_planes(shape, [0, 0, 0])
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["view"], "top")
        tri = np.array(group["vertices"])
        endpoints = {(6., 0., 0.), (6., 0., 4.), (0., 3., 0.), (0., 3., 4.)}
        self.assertTrue(all(tuple(p.round(6)) in endpoints for p in tri))
        outward = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        self.assertLess(np.dot(outward, [1, 1, 2] - tri[0]), -1)
        self.assertEqual(group["material"], "−Y")


if __name__ == "__main__":
    unittest.main()
