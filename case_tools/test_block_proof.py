"""Offline OCCT checks for the R4 plate generator and dimensional proof."""

import json
import unittest
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Shell, TopoDS_Solid

from case_tools.nx75_demo import block_proof

PROOF = Path(__file__).resolve().parents[1] / ".pipeline/nx-r4/proof"
# The four stepped holes have 10 mm of narrow wall and 6 mm of wide wall.
FLANGE_VOLUME = (
    160 * 100 * 16
    - 4 * pi * (4**2 * 10 + 7.5**2 * 6)
    - pi * (15**2 * 16 + 5**2 * 9)
    - (18 * 12 + pi * 6**2) * 16
)


class BlockProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        PROOF.mkdir(parents=True, exist_ok=True)
        cls.folder = Path(cls.enterClassContext(TemporaryDirectory(dir=PROOF)))
        cls.source = cls.folder / "flange.step"
        block_proof.fixture(cls.source)

    def read_solid(self, path):
        reader = STEPControl_Reader()
        self.assertEqual(reader.ReadFile(str(path)), IFSelect_RetDone)
        self.assertEqual(reader.TransferRoots(), 1)
        solid = reader.OneShape()
        self.assertEqual(solid.ShapeType(), TopAbs_SOLID)
        self.assertTrue(BRepCheck_Analyzer(solid).IsValid())
        return solid

    def write_source(self, name, *shapes):
        path = self.folder / name
        writer = STEPControl_Writer()
        for shape in shapes:
            self.assertEqual(writer.Transfer(shape, STEPControl_AsIs), IFSelect_RetDone)
        self.assertEqual(writer.Write(str(path)), IFSelect_RetDone)
        return path

    def assert_bounds(self, solid, bounds):
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(solid, box, False, False)
        for value, expected in zip(box.Get(), bounds, strict=True):
            self.assertAlmostEqual(value, expected, places=6)

    def test_fixture_dimensions_and_material(self):
        solid = self.read_solid(self.source)
        self.assert_bounds(solid, (0, 0, 0, 160, 100, 16))
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, props, 1e-9)
        self.assertAlmostEqual(props.Mass(), FLANGE_VOLUME, places=6)

        probe = BRepClass3d_SolidClassifier(solid)

        def check(x, y, z, state):
            probe.Perform(gp_Pnt(x, y, z), 1e-7)
            self.assertEqual(probe.State(), state, (x, y, z))

        for x, y in ((20, 18), (140, 18), (20, 82), (140, 82)):
            check(x + 3.9, y, 1, TopAbs_OUT)
            check(x + 4.1, y, 9.9, TopAbs_IN)
            check(x + 7.4, y, 10.1, TopAbs_OUT)
            check(x + 7.6, y, 15, TopAbs_IN)
        check(80, 64.9, 1, TopAbs_OUT)
        check(44, 50, 6.9, TopAbs_IN)
        check(48.9, 50, 7.1, TopAbs_OUT)
        for x, y in ((104.1, 50), (119, 55.9), (133.9, 50)):
            check(x, y, 1, TopAbs_OUT)
            check(x, y, 15, TopAbs_OUT)
        check(105, 55, 8, TopAbs_IN)

    def assert_match(self, report, volume):
        data = json.loads(json.dumps(report, allow_nan=False))
        self.assertAlmostEqual(data["symmetric_difference_mm3"], 0, places=7)
        self.assertAlmostEqual(data["source_volume_mm3"], volume, places=6)
        self.assertAlmostEqual(data["rebuilt_volume_mm3"], volume, places=6)

    def test_rebuild_from_displayed_dimensions(self):
        spec = block_proof.fixture_spec()
        spec["holes"].reverse()
        self.assert_match(block_proof.verify(self.source, spec), FLANGE_VOLUME)

    def test_bad_displayed_dimensions_cannot_be_recovered_from_source(self):
        for dimension in ("size", "depth", "cbore", "slot"):
            with self.subTest(dimension=dimension):
                spec = block_proof.fixture_spec()
                if dimension == "size":
                    spec["size"][0] += 1
                elif dimension == "depth":
                    spec["holes"][5]["depth"] -= 0.01
                elif dimension == "cbore":
                    spec["holes"][2]["cbore"]["diameter"] += 0.01
                else:
                    spec["slots"][0]["width"] += 0.01
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec)

    def test_translated_bottom_counterbore_and_vertical_slot(self):
        # Independent tools in absolute coordinates, including the slot as
        # two round holes joined by a rectangular cut.
        stock = BRepPrimAPI_MakeBox(gp_Pnt(-23.5, 16, 7.25), 50, 38, 10).Shape()
        for x, y, z, radius, height in (
            (-13.5, 26, 6.25, 3, 8.5),
            (-13.5, 26, 6.25, 5.5, 3.25),
            (-13.5, 44, 13.75, 2, 5),
            (11.5, 27, 5, 4, 14),
            (11.5, 43, 5, 4, 14),
        ):
            axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1))
            tool = BRepPrimAPI_MakeCylinder(axis, radius, height).Shape()
            stock = BRepAlgoAPI_Cut(stock, tool).Shape()
        bridge = BRepPrimAPI_MakeBox(gp_Pnt(7.5, 27, 5), 8, 16, 14).Shape()
        source = self.write_source(
            "shifted.step", BRepAlgoAPI_Cut(stock, bridge).Shape()
        )
        spec = {
            "size": [50, 38, 10],
            "holes": [
                {
                    "x": 10,
                    "y": 10,
                    "side": "bottom",
                    "diameter": 6,
                    "depth": 7.5,
                    "cbore": {"diameter": 11, "depth": 2.25},
                },
                {
                    "x": 10,
                    "y": 28,
                    "side": "top",
                    "diameter": 4,
                    "depth": 3.5,
                    "cbore": None,
                },
            ],
            "slots": [{"a": [35, 27], "b": [35, 11], "width": 8}],
        }
        expected = (
            50 * 38 * 10
            - pi * (3**2 * 5.25 + 5.5**2 * 2.25 + 2**2 * 3.5)
            - (8 * 16 + pi * 4**2) * 10
        )
        output = self.folder / "rebuilt.step"
        self.assert_match(block_proof.verify(source, spec, output), expected)
        self.assert_bounds(self.read_solid(output), (-23.5, 16, 7.25, 26.5, 54, 17.25))
        self.assert_match(block_proof.verify(output, spec), expected)

    def test_missing_features_are_rejected_before_export(self):
        output = self.folder / "mismatch.step"
        for feature in ("through", "blind", "counterbore", "slot"):
            with self.subTest(feature=feature):
                spec = block_proof.fixture_spec()
                if feature == "through":
                    del spec["holes"][4]
                elif feature == "blind":
                    del spec["holes"][5]
                elif feature == "counterbore":
                    spec["holes"][1]["cbore"] = None
                else:
                    spec["slots"].clear()
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec, output)
                self.assertFalse(output.exists())

    def test_equal_volume_does_not_hide_misplaced_features(self):
        for feature in ("through", "blind", "counterbore", "slot"):
            with self.subTest(feature=feature):
                spec = block_proof.fixture_spec()
                if feature == "through":
                    spec["holes"][4]["x"] += 0.1
                elif feature == "blind":
                    spec["holes"][5]["side"] = "bottom"
                elif feature == "counterbore":
                    spec["holes"][2]["side"] = "bottom"
                else:
                    spec["slots"][0].update(a=[110, 49], b=[128, 49])
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec)

    def test_rejects_unmachinable_or_silent_hole_changes(self):
        for changes in (
            {"side": "other"},
            {"depth": 17},
            {"depth": 0},
            {"depth": float("inf")},
            {"x": float("nan")},
            {"diameter": -30},
            {"cbore": {"diameter": 25, "depth": 2}},
            {"cbore": {"diameter": 32, "depth": 16}},
            {"cbore": {}},
        ):
            with self.subTest(changes=changes):
                spec = block_proof.fixture_spec()
                spec["holes"][4].update(changes)
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec)
        for x in (80, 200):
            with self.subTest(extra_hole_x=x):
                spec = block_proof.fixture_spec()
                spec["holes"].append(dict(spec["holes"][4], x=x))
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec)

    def test_rejects_missing_dimensions_and_degenerate_slots(self):
        for key in ("size", "holes", "slots"):
            with self.subTest(missing=key):
                spec = block_proof.fixture_spec()
                del spec[key]
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec)
        for changes in ({"b": [110, 50]}, {"width": 0}, {"a": [50]}, {"b": None}):
            with self.subTest(changes=changes):
                spec = block_proof.fixture_spec()
                spec["slots"][0].update(changes)
                with self.assertRaises(ValueError):
                    block_proof.verify(self.source, spec)

    def test_output_cannot_replace_source(self):
        original = self.source.read_bytes()
        with self.assertRaises(ValueError):
            block_proof.verify(self.source, block_proof.fixture_spec(), self.source)
        self.assertEqual(self.source.read_bytes(), original)

    def test_rejects_flange_missing_one_face(self):
        builder = BRep_Builder()
        shell = TopoDS_Shell()
        builder.MakeShell(shell)
        faces = TopExp_Explorer(self.read_solid(self.source), TopAbs_FACE)
        faces.Next()
        while faces.More():
            builder.Add(shell, faces.Current())
            faces.Next()
        broken = TopoDS_Solid()
        builder.MakeSolid(broken)
        builder.Add(broken, shell)
        path = self.write_source("open.step", broken)
        with self.assertRaises(ValueError):
            block_proof.verify(path, block_proof.fixture_spec())

    def test_rejects_unreadable_incomplete_and_multiple_bodies(self):
        damaged = self.folder / "damaged.step"
        damaged.write_bytes(self.source.read_bytes()[:1200])
        flange = self.read_solid(self.source)
        extra = BRepPrimAPI_MakeBox(gp_Pnt(200, 0, 0), 3, 4, 5)
        for path in (
            damaged,
            self.write_source("sheet.step", extra.TopFace()),
            self.write_source("loose.step", flange, extra.TopFace()),
            self.write_source("multiple.step", flange, extra.Shape()),
            self.write_source("blank.step", BRepPrimAPI_MakeBox(160, 100, 16).Shape()),
        ):
            with self.subTest(path=path.name), self.assertRaises(ValueError):
                block_proof.verify(path, block_proof.fixture_spec())
