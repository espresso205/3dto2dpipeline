"""Offline OCCT face graphs for the drawing planner."""

import json
import unittest
from collections import Counter
from math import dist, isclose, pi, tau
from pathlib import Path
from tempfile import TemporaryDirectory

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert, BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape, TopoDS_Shell

from case_tools.nx75_demo.measure import measure
from case_tools.nx75_demo.plate import plate, write_step
from case_tools.nx75_demo.topology import explore, extract_topology

ROOT = Path(__file__).resolve().parents[1]
NEMA = ROOT / "docs/sample/nema17.step"
PLATE = ROOT / "cases/nx75-occt-plate/plate-occt.step"


class StepTopology(unittest.TestCase):
    def check_graph(self, graph):
        self.assertEqual(json.loads(json.dumps(graph, allow_nan=False)), graph)
        by_id = {f["id"]: f for f in graph["faces"]}
        self.assertEqual(len(by_id), graph["face_count"])
        counts = Counter()
        for face in graph["faces"]:
            body = face["body"]
            counts[body] += 1
            self.assertEqual(face["id"], f"B{body}.F{counts[body]}")
            self.assertGreater(face["area_mm2"], 0)
            box = face["bounds_mm"]
            self.assertEqual(len(box), 6)
            self.assertEqual(len(face["centroid_mm"]), 3)
            for i, x in enumerate(face["centroid_mm"]):
                self.assertLessEqual(box[i] - 1e-6, x)
                self.assertLessEqual(x, box[i + 3] + 1e-6)
            neighbors = face["neighbors"]
            self.assertNotIn(face["id"], neighbors)
            self.assertEqual(len(set(neighbors)), len(neighbors))
            for other in neighbors:
                self.assertEqual(by_id[other]["body"], body)
                self.assertIn(face["id"], by_id[other]["neighbors"])
        self.assertEqual(list(counts), list(range(1, graph["body_count"] + 1)))
        return by_id

    def test_nema_full_bores_slot_ends_and_partial_bends(self):
        step = measure(NEMA)
        self.assertIn("topology", step)
        graph = step["topology"]
        self.assertEqual(graph, measure(NEMA)["topology"])
        faces = self.check_graph(graph).values()
        self.assertEqual(graph["body_count"], 1)
        self.assertEqual(
            Counter(f["kind"] for f in faces), {"plane": 20, "cylinder": 23}
        )
        walls = [f for f in faces if f["kind"] == "cylinder"]
        bores = [w for w in walls if w["inward"] and isclose(w["span_rad"], tau)]
        self.assertEqual(sorted(w["diameter_mm"] for w in bores), [4] * 4 + [22.5])
        for bore in bores:
            self.assertEqual(len(bore["neighbors"]), 2)
            self.assertAlmostEqual(abs(bore["axis"][0]), 1)
            self.assertAlmostEqual(bore["axial_length_mm"], 3)
        ends = [w for w in walls if w["inward"] and isclose(w["span_rad"], pi)]
        self.assertEqual([w["radius_mm"] for w in ends], [2] * 4)
        self.assertTrue(all(len(w["neighbors"]) == 4 for w in ends))
        # Each slot has its own pair of flanks and shares both cap planes.
        groups = Counter(tuple(w["neighbors"]) for w in ends)
        self.assertEqual(sorted(groups.values()), [2, 2])
        self.assertEqual(len(set.intersection(*map(set, groups))), 2)
        bends = [w for w in walls if isclose(w["span_rad"], pi / 2)]
        self.assertCountEqual(
            [(w["inward"], w["radius_mm"]) for w in bends], [(False, 3), (True, 0.5)]
        )

    def test_plate_rims_link_to_the_actual_top_bottom_and_blind_floor(self):
        step = measure(PLATE)
        self.assertTrue(step["closed_solid"])
        self.assertEqual(len(step["cylinders"]), 2)
        self.assertIn([44, 26, 8], step["support_vertices_mm"])
        self.assertIn("topology", step)
        by_id = self.check_graph(step["topology"])
        self.assertEqual(len(by_id), 9)
        blind, through = sorted(
            (f for f in by_id.values() if f["kind"] == "cylinder"),
            key=lambda w: w["diameter_mm"],
        )
        self.assertEqual(through["location_mm"], [10, 8, -1])
        self.assertEqual(through["axial_range_mm"], [1, 9])
        self.assertEqual(through["rim_centers_mm"], [[10, 8, 0], [10, 8, 8]])
        self.assertAlmostEqual(through["area_mm2"], 40 * pi)
        self.assertEqual(blind["rim_centers_mm"], [[32, 18, 3], [32, 18, 8]])
        self.assertEqual(blind["axial_length_mm"], 5)
        self.assertTrue(through["inward"] and blind["inward"])
        bottom, top = sorted(
            (by_id[n] for n in through["neighbors"]), key=lambda f: f["bounds_mm"][2]
        )
        self.assertEqual(bottom["normal"], [0, 0, -1])
        self.assertEqual(top["normal"], [0, 0, 1])
        self.assertEqual(top["location_mm"][2], 8)
        self.assertEqual(top["inner_wire_count"], 2)
        self.assertTrue(top["outer_linear"])
        points = top["outer_points_mm"]
        self.assertCountEqual(points, [[0, 0, 8], [44, 0, 8], [44, 26, 8], [0, 26, 8]])
        self.assertEqual(sum(map(dist, points, points[1:] + points[:1])), 140)
        self.assertIn(top["id"], blind["neighbors"])
        (floor,) = [by_id[n] for n in blind["neighbors"] if n != top["id"]]
        self.assertEqual(floor["bounds_mm"], [30, 16, 3, 34, 20, 3])
        self.assertFalse(floor["outer_linear"])
        self.assertEqual(floor["neighbors"], [blind["id"]])
        self.assertEqual(len(floor["outer_points_mm"]), 4)
        for p in floor["outer_points_mm"]:
            self.assertAlmostEqual(dist(p, [32, 18, 3]), 2)

    def test_counterbore_shoulder_links_both_coaxial_cylinders(self):
        faces = self.check_graph(extract_topology(plate(counterbore=True)))
        (shoulder,) = [
            f
            for f in faces.values()
            if f["kind"] == "plane" and f["bounds_mm"][2] == f["bounds_mm"][5] == 6
        ]
        self.assertEqual(shoulder["inner_wire_count"], 1)
        self.assertAlmostEqual(shoulder["area_mm2"], 14 * pi)
        self.assertCountEqual(
            [faces[n]["diameter_mm"] for n in shoulder["neighbors"]], [5, 9]
        )

    def test_mirrored_surface_frames_still_have_outward_normals(self):
        mirror = gp_Trsf()
        mirror.SetMirror(gp_Ax2(gp_Pnt(0, 0, 10), gp_Dir(0, 0, 1)))
        stock = BRepPrimAPI_MakeCylinder(2, 5).Shape()
        solid = BRepBuilderAPI_Transform(stock, mirror, True).Shape()
        faces = self.check_graph(extract_topology(solid)).values()
        (wall,) = [f for f in faces if f["kind"] == "cylinder"]
        self.assertFalse(wall["inward"])
        self.assertEqual(wall["rim_centers_mm"], [[0, 0, 20], [0, 0, 15]])
        normals = {
            f["location_mm"][2]: f["normal"] for f in faces if f["kind"] == "plane"
        }
        self.assertEqual(normals, {15: [0, 0, -1], 20: [0, 0, 1]})

    def test_tilted_sector_uses_the_cylinder_axis_for_length(self):
        frame = gp_Ax2(gp_Pnt(10, 20, 30), gp_Dir(0, 3, 4))
        solid = BRepPrimAPI_MakeCylinder(frame, 2, 5, pi / 2).Shape()
        faces = self.check_graph(extract_topology(solid)).values()
        (wall,) = [f for f in faces if f["kind"] == "cylinder"]
        self.assertFalse(wall["inward"])
        self.assertAlmostEqual(dist(wall["axis"], [0, 0.6, 0.8]), 0)
        self.assertAlmostEqual(wall["span_rad"], pi / 2)
        self.assertAlmostEqual(wall["axial_length_mm"], 5)
        self.assertAlmostEqual(wall["area_mm2"], 5 * pi)
        self.assertEqual(wall["rim_centers_mm"], [[10, 20, 30], [10, 23, 34]])

    def test_cone_orientation_end_radii_and_axial_depth_exclude_slant_length(self):
        outer = BRepPrimAPI_MakeCone(6, 2, 4).Shape()
        frame = gp_Ax2(gp_Pnt(10, 10, 2), gp_Dir(0, 0, 1))
        tool = BRepPrimAPI_MakeCone(frame, 1, 6, 5).Shape()
        cut = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(20, 20, 6).Shape(), tool).Shape()
        for solid, inward, radii, apex in (
            (outer, False, [6, 2], [0, 0, 6]),
            (cut, True, [1, 5], [10, 10, 1]),
        ):
            with self.subTest(inward=inward):
                faces = self.check_graph(extract_topology(solid)).values()
                cones = [f for f in faces if f["kind"] == "cone"]
                self.assertEqual(len(cones), 1)
                cone = cones[0]
                self.assertEqual(cone["inward"], inward)
                self.assertAlmostEqual(cone["semi_angle_deg"], 45)
                self.assertAlmostEqual(dist(cone["apex_mm"], apex), 0)
                self.assertAlmostEqual(dist(cone["end_radii_mm"], radii), 0)
                self.assertAlmostEqual(cone["axial_length_mm"], 4)
                self.assertAlmostEqual(cone["span_rad"], tau)

    def test_partial_torus_distinguishes_major_and_minor_sweeps(self):
        solid = BRepPrimAPI_MakeTorus(8, 2, 0, pi / 2, pi).Shape()
        faces = self.check_graph(extract_topology(solid)).values()
        tori = [f for f in faces if f["kind"] == "torus"]
        self.assertEqual(len(tori), 1)
        torus = tori[0]
        self.assertEqual(torus["major_radius_mm"], 8)
        self.assertEqual(torus["minor_radius_mm"], 2)
        self.assertAlmostEqual(torus["span_rad"], pi)
        self.assertAlmostEqual(dist(torus["v_range_rad"], [0, pi / 2]), 0)
        self.assertEqual(len(torus["neighbors"]), 4)

    def test_spherical_cavity_has_no_neighbors_across_seams_or_poles(self):
        center = gp_Pnt(5, 5, 5)
        cavity = BRepPrimAPI_MakeSphere(center, 3).Shape()
        cut = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(10, 10, 10).Shape(), cavity).Shape()
        faces = self.check_graph(extract_topology(cut)).values()
        spheres = [f for f in faces if f["kind"] == "sphere"]
        self.assertEqual(len(spheres), 1)
        sphere = spheres[0]
        self.assertTrue(sphere["inward"])
        self.assertEqual(sphere["location_mm"], [5, 5, 5])
        self.assertEqual(sphere["radius_mm"], 3)
        self.assertAlmostEqual(sphere["area_mm2"], 36 * pi)
        self.assertEqual(sphere["neighbors"], [])

    def test_splines_keep_their_actual_representation_and_connectivity(self):
        solid = BRepBuilderAPI_NurbsConvert(
            BRepPrimAPI_MakeBox(10, 8, 5).Shape()
        ).Shape()
        faces = self.check_graph(extract_topology(solid)).values()
        self.assertEqual(len(faces), 6)
        for face in faces:
            self.assertEqual(face["kind"], "bspline")
            self.assertEqual([face["u_degree"], face["v_degree"]], [1, 1])
            self.assertFalse(face["u_rational"] or face["v_rational"])
            self.assertEqual(len(face["neighbors"]), 4)

    def test_assembly_includes_revolution_and_legacy_measurements(self):
        step = measure()
        self.assertIn("expected_mm", step)
        self.assertEqual(step["interference"]["pairs"], 595)
        graph = step["topology"]
        faces = self.check_graph(graph).values()
        self.assertEqual(graph["body_count"], 35)
        self.assertEqual(len(faces), 332)
        turned = [f for f in faces if f["kind"] == "revolution"]
        self.assertEqual(len(turned), 2)
        for face in turned:
            self.assertAlmostEqual(abs(face["axis"][0]), 1)
            self.assertAlmostEqual(face["span_rad"], tau)

    def test_empty_sheet_and_mixed_inputs_only_number_solid_occurrences(self):
        builder = BRep_Builder()
        group = TopoDS_Compound()
        builder.MakeCompound(group)
        box = BRepPrimAPI_MakeBox(2, 3, 4).Shape()
        face = next(explore(box, TopAbs_FACE))
        shell = next(explore(box, TopAbs_SHELL))
        for root in (None, TopoDS_Shape(), group, face, shell):
            self.assertEqual(
                extract_topology(root), {"body_count": 0, "face_count": 0, "faces": []}
            )
        builder.Add(group, face)
        builder.Add(group, box)
        builder.Add(group, box)
        graph = extract_topology(group)
        self.assertEqual(graph["body_count"], 2)
        self.assertEqual(len(self.check_graph(graph)), 12)

    def test_open_step_sheets_never_contribute_faces_or_solid_volume(self):
        box = BRepPrimAPI_MakeBox(10, 8, 6).Shape()
        other = BRepPrimAPI_MakeBox(gp_Pnt(100, 100, 100), 10, 8, 6).Shape()
        builder = BRep_Builder()
        sheet = TopoDS_Shell()
        builder.MakeShell(sheet)
        for face in list(explore(other, TopAbs_FACE))[1:]:
            builder.Add(sheet, face)
        with TemporaryDirectory() as tmp:
            for count, shapes in enumerate(((sheet,), (box, sheet))):
                with self.subTest(solids=count):
                    path = Path(tmp) / f"sheet-{count}.step"
                    write_step(path, *shapes)
                    step = measure(path)
                    self.assertFalse(step["closed_solid"])
                    self.assertEqual(step["solids"], count)
                    self.assertEqual(step["topology"]["body_count"], count)
                    self.assertEqual(step["topology"]["face_count"], count * 6)
                    self.assertAlmostEqual(step["volume_sum_mm3"], count * 480)
