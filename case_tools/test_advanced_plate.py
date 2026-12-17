"""Offline reconstruction and associative drawing tests for the two-sided plate."""

import json
import math
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Line
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

from case_tools.nx75_demo import block, block_proof, measure

DIRECT = Path(__file__).resolve().parents[1] / "cases/nx75-direct"
SOURCE = DIRECT / "advanced.step"


def recognition():
    """Quiddity 0.3.12 facts for advanced.step, including narrow segment depths."""
    holes = []
    for x, y, z, sign, diameter, depth, bottom, recess in (
        (24, 24, 0, 1, 10, 13, "through", True),
        (216, 24, 20, -1, 12, 11, "flat", False),
        (120, 80, 20, -1, 24, 20, "through", False),
        (24, 136, 20, -1, 10, 13, "through", True),
        (216, 136, 0, 1, 12, 11, "flat", False),
    ):
        holes.append(
            {
                "location": [x, y, z],
                "axis": [0, 0, sign],
                "diameter": diameter,
                "depth": depth,
                "bottom": bottom,
                "cbore": {"diameter": 18, "depth": 7} if recess else None,
                "spotface": None,
                "csink": None,
            }
        )
    return {"solids": [{"holes": holes, "errors": [], "chamfers": []}]}


def scan(shape):
    """Express real OCCT edges in the NX scan schema. No CAD host required."""
    unique = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, unique)
    edges = []
    for i in range(unique.Extent()):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(unique.FindKey(i + 1)))
        a, b = curve.FirstParameter(), curve.LastParameter()
        edge = {
            "index": i,
            "journal_id": f"OCCT_{i}",
            "a": list(curve.Value(a).Coord()),
            "b": list(curve.Value(b).Coord()),
        }
        if curve.GetType() == GeomAbs_Line:
            edge.update(kind="Linear")
        elif curve.GetType() == GeomAbs_Circle:
            circle = curve.Circle()
            edge.update(
                kind="Circular",
                center_mm=list(circle.Location().Coord()),
                radius_mm=circle.Radius(),
                full_circle=curve.IsClosed(),
            )
        else:
            raise AssertionError("Unexpected plate edge")
        edges.append(edge)
    return [{"body_index": 0, "edges": edges}]


def exchange(solid):
    stream = BytesIO()
    writer = STEPControl_Writer()
    assert writer.Transfer(solid, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.WriteStream(stream) == IFSelect_RetDone
    stream.seek(0)
    reader = STEPControl_Reader()
    assert reader.ReadStream("plate.step", stream) == IFSelect_RetDone
    assert reader.TransferRoots() == 1
    return block_proof._single_solid(reader.OneShape())


def facts(solid):
    """Measure the R4 subset directly on an in-memory STEP transfer."""
    walls = []
    for item in measure.explore(solid, TopAbs_FACE):
        face = TopoDS.Face_s(item)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Cylinder:
            c = surface.Cylinder()
            walls.append(
                {
                    "center": c.Location().Coord(),
                    "diameter_mm": 2 * c.Radius(),
                    "axis": c.Axis().Direction().Coord(),
                    "inward": face.Orientation() == TopAbs_REVERSED,
                    "seam_mm": measure.cylinder_seam(face, surface),
                    "bounds_mm": measure.bounds(face),
                }
            )
    return {
        "closed_solid": measure.closed_solid(solid),
        "source_sha256": "memory",
        "bbox_mm": measure.bounds(solid),
        "volume_sum_mm3": block_proof._volume(solid),
        "cylinders": walls,
    }


def read_dimensions(sheet, bodies):
    """Re-measure the frozen edges in their projected axes, without expected_mm."""
    rows = []
    for d in sheet["dimensions"]:
        if d["kind"] == "diameter":
            edge = bodies[d["body_index"]]["edges"][d["edge_index"]]
            assert edge["full_circle"]
            assert math.isclose(
                math.dist(d["target_model_mm"], edge["center_mm"]), edge["radius_mm"]
            )
            value = 2 * edge["radius_mm"]
        else:
            axis = (
                0
                if d["kind"] == "horizontal"
                else (1 if d["view_id"] == "FRONT" else 2)
            )
            points = []
            for a in (d["a"], d["b"]):
                edge = bodies[a["body_index"]]["edges"][a["edge_index"]]
                assert a["edge_journal_id"] == edge["journal_id"]
                if a["association"] == "center":
                    p = edge["center_mm"]
                else:
                    p = min(
                        (edge["a"], edge["b"]),
                        key=lambda pt: math.dist(pt, a["model_point"]),
                    )
                assert math.dist(p, a["model_point"]) < 1e-6
                points.append(p[axis])
            value = abs(points[1] - points[0])
        rows.append(
            {"id": d["id"], "actual_mm": value, "decimal_places": d["decimal_places"]}
        )
    return rows


class AdvancedPlate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.step = measure.measure(SOURCE)
        cls.bodies = scan(block_proof._read_step(SOURCE))

    def test_saved_plate_matches_dimensions_and_independent_volume(self):
        self.assertTrue(SOURCE.is_file())
        result = block_proof.verify(SOURCE, block_proof.advanced_spec())
        # Two stepped bores, two flat bottoms, a through bore and four slots.
        removed = math.pi * (2 * (25 * 20 + (81 - 25) * 7) + 2 * 36 * 11 + 144 * 20)
        removed += 20 * (12 * (2 * 32 + 2 * 40) + 4 * math.pi * 36)
        self.assertAlmostEqual(result["source_volume_mm3"], 240 * 160 * 20 - removed)
        self.assertEqual(result["symmetric_difference_mm3"], 0)

    def test_recognizes_opposite_entries_and_pairs_equal_slots_once(self):
        step, q = deepcopy(self.step), recognition()
        step["cylinders"].reverse()
        q["solids"][0]["holes"].reverse()
        self.assertEqual(block.feature_spec(step, q), block_proof.advanced_spec())

    def test_rejects_unmatched_or_inconsistent_evidence(self):
        for fault in ("entry", "short", "rim", "end", "extra", "volume"):
            with self.subTest(fault=fault):
                step, q = deepcopy(self.step), recognition()
                h = q["solids"][0]["holes"][0]
                caps = [c for c in step["cylinders"] if not c["seam_mm"]]
                if fault == "entry":
                    h["axis"][2] = -1
                elif fault == "short":
                    h["depth"] = 12
                elif fault == "rim":
                    caps[0]["bounds_mm"][2] += 1
                elif fault == "end":
                    # Keep the same centres and volume, reverse one end arc.
                    bounds = caps[0]["bounds_mm"]
                    for i in (0, 1):
                        if bounds[i + 3] - bounds[i] == 6:
                            mid = caps[0]["center"][i]
                            bounds[i], bounds[i + 3] = (
                                2 * mid - bounds[i + 3],
                                2 * mid - bounds[i],
                            )
                elif fault == "extra":
                    step["cylinders"].append(caps[0])
                else:
                    step["volume_sum_mm3"] += 1
                self.assertIsNone(block.feature_spec(step, q))

    def test_layout_distinguishes_equal_opposite_profiles_and_shares_cuts(self):
        spec = block_proof.advanced_spec()
        vals, coords, groups, cuts = block.layout(spec)
        self.assertEqual(len(groups), 5)
        self.assertEqual(cuts, {24: [1, 2], 136: [4, 5]})
        self.assertEqual(
            coords, [[24, 64, 96, 120, 144, 176, 216], [24, 60, 80, 100, 136]]
        )
        self.assertEqual(
            [vals[k] for k in ("H1_STEP", "H2_DEPTH", "H4_STEP", "H5_DEPTH")],
            [7, 11, 7, 11],
        )
        self.assertEqual(block.scale(spec), 1)

    def test_decode_uses_only_displayed_magnitudes_and_keeps_side(self):
        spec = block_proof.advanced_spec()
        vals, *_ = block.layout(spec)
        vals.update(H1_STEP=6.5, H5_DEPTH=9.25, X_3=30, S2_WIDTH=11.6)
        rows = [
            {"id": k, "actual_mm": v + 0.0001, "decimal_places": 2}
            for k, v in vals.items()
        ]
        decoded = block.decode(spec, rows)
        self.assertEqual(decoded["holes"][0]["side"], "bottom")
        self.assertEqual(decoded["holes"][0]["cbore"]["depth"], 6.5)
        self.assertEqual(decoded["holes"][-1]["depth"], 9.25)
        self.assertEqual(
            decoded["slots"][1], {"a": [214, 60], "b": [214, 100], "width": 11.6}
        )
        for bad in (rows + rows[:1], [d for d in rows if d["id"] != "H2_DEPTH"]):
            with self.assertRaises(ValueError):
                block.decode(spec, bad)

    def test_original_flange_layout_and_archived_readback(self):
        folder = DIRECT / "flange"
        step, q, native = [
            json.loads((folder / (key + ".json")).read_bytes())
            for key in ("step", "quiddity", "nx-check")
        ]
        spec = block.feature_spec(step, q)
        vals, coords, groups, cuts = block.layout(spec)
        self.assertEqual(len(vals), 19)
        self.assertEqual(coords[1], [18, 50, 82])
        self.assertEqual(
            groups[8, 16, 15, 6], [(20, 18), (140, 18), (20, 82), (140, 82)]
        )
        self.assertEqual(cuts, {18: [1], 50: [2]})
        self.assertEqual(block.scale(spec), 0.5)
        self.assertEqual(
            block.decode(spec, native["dimensions"]),
            native["reconstruction"]["displayed"],
        )

    def test_r4_counterbore_plan_preserves_the_right_depth_position(self):
        spec = {
            "size": [44, 26, 8],
            "holes": [
                {
                    "x": 10,
                    "y": 8,
                    "diameter": 5,
                    "depth": 8,
                    "side": "top",
                    "cbore": {"diameter": 9, "depth": 2},
                },
                {"x": 32, "y": 18, "diameter": 4, "depth": 5, "side": "top"},
            ],
            "slots": [],
        }
        solid = block_proof._rebuild(spec)
        sheet = block.plan(facts(solid), spec, scan(solid))
        depth = next(d for d in sheet["dimensions"] if d["id"] == "H2_DEPTH")
        self.assertEqual(
            (depth["view_id"], depth["x_mm"], depth["y_mm"]), ("B", 357, 134.5)
        )

    def test_shallow_recess_restores_three_decimal_wall_depths(self):
        # Quiddity 0.3.12 calls a cylindrical recess below 0.2D a spotface
        # and rounds both segment depths to two places.
        spec = {
            "size": [80, 50, 12],
            "holes": [
                {
                    "x": 20,
                    "y": 25,
                    "diameter": 8,
                    "depth": 9.246,
                    "side": "bottom",
                    "cbore": {"diameter": 16, "depth": 2.123},
                },
            ],
            "slots": [],
        }
        solid = exchange(block_proof._rebuild(spec))
        q = recognition()
        h = q["solids"][0]["holes"][0]
        h.update(
            location=[20, 25, 0],
            diameter=8,
            depth=7.12,
            bottom="flat",
            cbore=None,
            spotface={"diameter": 16, "depth": 2.12},
        )
        q["solids"][0]["holes"] = [h]
        step, bodies = facts(solid), scan(solid)
        self.assertEqual(block.feature_spec(step, q), spec)
        sheet = block.plan(step, spec, bodies)
        self.assertEqual(block.decode(spec, read_dimensions(sheet, bodies)), spec)
        h["depth"] = 7.13
        self.assertIsNone(block.feature_spec(step, q))

    def test_opposing_blind_cuts_cannot_silently_turn_into_one_through_hole(self):
        spec = {
            "size": [75, 60, 16],
            "holes": [
                {"x": 35, "y": 30, "diameter": 10, "depth": 9, "side": side}
                for side in ("top", "bottom")
            ],
            "slots": [],
        }
        for depth in (9, 7):
            spec["holes"][1]["depth"] = depth
            with self.subTest(depth=depth), self.assertRaises(ValueError):
                block_proof._rebuild(spec)
        spec["holes"][1]["depth"] = 6
        valid = block_proof._rebuild(spec)
        self.assertAlmostEqual(
            block_proof._volume(valid), 75 * 60 * 16 - math.pi * 25 * 15
        )

    def test_plan_binds_real_edges_and_round_trips_from_measurements(self):
        spec = block.feature_spec(self.step, recognition())
        sheet = block.plan(self.step, spec, self.bodies)
        rows = read_dimensions(sheet, self.bodies)
        self.assertEqual(len(rows), 30)
        decoded = block.decode(spec, rows)
        self.assertEqual(decoded, block_proof.advanced_spec())
        self.assertEqual(
            block_proof.verify(SOURCE, decoded)["symmetric_difference_mm3"], 0
        )
        original = block_proof._read_step(SOURCE)
        reimported = exchange(block_proof._rebuild(decoded))
        for left, right in ((original, reimported), (reimported, original)):
            self.assertEqual(block_proof._difference_volume(left, right), 0)

    def test_side_flip_not_masked_by_identical_volume(self):
        for index in (0, 4):
            with self.subTest(index=index):
                spec = block_proof.advanced_spec()
                spec["holes"][index]["side"] = "top"
                with self.assertRaisesRegex(ValueError, "mismatch"):
                    block_proof.verify(SOURCE, spec)

    def test_selects_shared_row_and_binds_representative_on_that_cut(self):
        spec = {
            "size": [180, 110, 16],
            "holes": [
                {"x": 25, "y": 20, "diameter": 10, "depth": 7, "side": "top"},
                {"x": 25, "y": 75, "diameter": 10, "depth": 7, "side": "top"},
                {"x": 150, "y": 75, "diameter": 8, "depth": 6, "side": "bottom"},
            ],
            "slots": [],
        }
        self.assertEqual(block.layout(spec)[3], {75: [1, 2]})
        solid = block_proof._rebuild(spec)
        sheet = block.plan(facts(solid), spec, scan(solid))
        dims = {d["id"]: d for d in sheet["dimensions"]}
        self.assertEqual(dims["H1_DEPTH"]["a"]["model_point"], [25, 75, 9])
        self.assertEqual(dims["H1_D"]["before_text"], "2X ")
        self.assertEqual(dims["H1_D"]["target_model_mm"], [30, 75, 16])

    def test_many_depths_on_one_side_stay_inside_frame(self):
        spec = {
            "size": [320, 125, 24],
            "holes": [
                {"x": x, "y": 40, "diameter": 12, "depth": d, "side": "top"}
                for x, d in ((195, 9), (230, 11), (265, 13), (300, 15))
            ],
            "slots": [],
        }
        solid = block_proof._rebuild(spec)
        sheet = block.plan(facts(solid), spec, scan(solid))
        positions = [d["x_mm"] for d in sheet["dimensions"] if d["view_id"] == "A"]
        self.assertEqual(len(set(positions)), 5)
        self.assertTrue(all(29 < x < 411 for x in positions), positions)

    def test_section_depths_start_at_the_entry_and_share_no_dimension_line(self):
        sheet = block.plan(self.step, block_proof.advanced_spec(), self.bodies)
        views = {v["id"]: v for v in sheet["views"]}
        dims = {d["id"]: d for d in sheet["dimensions"]}
        self.assertEqual(views["BACK"]["matrix"], [1, 0, 0, 0, -1, 0, 0, 0, -1])
        self.assertEqual(views["A"]["model_point"][1], 24)
        self.assertEqual(views["B"]["model_point"][1], 136)
        for key, view, z0, z1 in (
            ("H1_STEP", "A", 0, 7),
            ("H2_DEPTH", "A", 20, 9),
            ("H4_STEP", "B", 20, 13),
            ("H5_DEPTH", "B", 0, 11),
        ):
            d = dims[key]
            self.assertEqual(d["view_id"], view)
            self.assertEqual({d[k]["model_point"][2] for k in ("a", "b")}, {z0, z1})
            self.assertEqual(d["y_mm"], views[view]["y_mm"] + (z0 + z1 - 20) / 2)
        for view in ("A", "B"):
            lanes = [d["x_mm"] for d in dims.values() if d["view_id"] == view]
            self.assertEqual(len(lanes), len(set(lanes)))
        for key, view, z in (
            ("H1_D", "BACK", 7),
            ("H1_CB", "BACK", 0),
            ("H5_D", "BACK", 0),
            ("H4_D", "FRONT", 13),
        ):
            self.assertEqual(dims[key]["view_id"], view)
            self.assertEqual(dims[key]["target_model_mm"][2], z)
        self.assertEqual(
            [dims[f"S{i}_WIDTH"]["kind"] for i in range(1, 5)],
            ["horizontal", "horizontal", "vertical", "vertical"],
        )

    def test_split_cap_and_translated_blind_counterbore(self):
        # A rectangular bridge between drilled holes splits one cap at its seam.
        stock = BRepPrimAPI_MakeBox(gp_Pnt(-23.5, 16, 7.25), 50, 38, 10).Shape()
        for x, y, r, height in (
            (-13.5, 26, 3, 8.5),
            (-13.5, 26, 5.5, 3.25),
            (1.5, 26, 4, 12),
            (17.5, 26, 4, 12),
        ):
            axis = gp_Ax2(gp_Pnt(x, y, 6.25), gp_Dir(0, 0, 1))
            stock = BRepAlgoAPI_Cut(
                stock, BRepPrimAPI_MakeCylinder(axis, r, height).Shape()
            ).Shape()
        bridge = BRepPrimAPI_MakeBox(gp_Pnt(1.5, 22, 6.25), 16, 8, 12).Shape()
        source = exchange(BRepAlgoAPI_Cut(stock, bridge).Shape())
        q = recognition()
        h = q["solids"][0]["holes"][0]
        h.update(
            location=[-13.5, 26, 7.25],
            diameter=6,
            depth=5.25,
            bottom="flat",
            cbore={"diameter": 11, "depth": 2.25},
        )
        q["solids"][0]["holes"] = [h]
        step = facts(source)
        spec = block.feature_spec(step, q)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["slots"], [{"a": [25, 10], "b": [41, 10], "width": 8}])
        self.assertEqual(spec["holes"][0]["depth"], 7.5)
        bodies = scan(source)
        sheet = block.plan(step, spec, bodies)
        dims = {d["id"]: d for d in sheet["dimensions"]}
        self.assertEqual(dims["H1_D"]["target_model_mm"], [-10.5, 26, 9.5])
        self.assertEqual(dims["H1_STEP"]["decimal_places"], 2)
        self.assertEqual(dims["H1_DEPTH"]["decimal_places"], 1)
        self.assertNotEqual(dims["H1_STEP"]["x_mm"], dims["H1_DEPTH"]["x_mm"])
        self.assertEqual(block.decode(spec, read_dimensions(sheet, bodies)), spec)

    def test_through_slots_alone_have_a_real_thickness_cut(self):
        spec = block_proof.advanced_spec()
        spec["holes"].clear()
        solid = exchange(block_proof._rebuild(spec))
        bodies, step = scan(solid), facts(solid)
        self.assertEqual(
            block.feature_spec(step, {"solids": [{"errors": [], "holes": []}]}), spec
        )
        sheet = block.plan(step, spec, bodies)
        self.assertEqual(block.decode(spec, read_dimensions(sheet, bodies)), spec)
