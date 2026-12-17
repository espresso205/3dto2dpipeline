"""Independent OCCT reconstruction of machined plates in mm."""

from itertools import combinations
from math import dist, hypot, isfinite, pi
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_COMMON, BOPAlgo_CUT
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
)
from OCP.GC import GC_MakeArcOfCircle
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Iterator

VOLUME_TOL_MM3 = 1e-4


def fixture_spec() -> dict:
    """Return a fresh set of displayed flange dimensions."""
    holes = [
        {
            "x": x,
            "y": y,
            "diameter": 8,
            "depth": 16,
            "side": "top",
            "cbore": {"diameter": 15, "depth": 6},
        }
        for x, y in ((20, 18), (140, 18), (20, 82), (140, 82))
    ]
    holes.extend(
        [
            {"x": 80, "y": 50, "diameter": 30, "depth": 16, "side": "top"},
            {"x": 44, "y": 50, "diameter": 10, "depth": 9, "side": "top"},
        ]
    )
    return {
        "size": [160, 100, 16],
        "holes": holes,
        "slots": [{"a": [110, 50], "b": [128, 50], "width": 12}],
    }


def advanced_spec() -> dict:
    """Two opposed pairs of equal profiles, with four equal-width slots."""
    holes = []
    for y, recess_side, blind_side in ((24, "bottom", "top"), (136, "top", "bottom")):
        holes.extend(
            [
                {
                    "x": 24,
                    "y": y,
                    "diameter": 10,
                    "depth": 20,
                    "side": recess_side,
                    "cbore": {"diameter": 18, "depth": 7},
                },
                {"x": 216, "y": y, "diameter": 12, "depth": 11, "side": blind_side},
            ]
        )
    holes.insert(2, {"x": 120, "y": 80, "diameter": 24, "depth": 20, "side": "top"})
    return {
        "size": [240, 160, 20],
        "holes": holes,
        "slots": [
            {"a": [24, 60], "b": [24, 100], "width": 12},
            {"a": [216, 60], "b": [216, 100], "width": 12},
            {"a": [64, 80], "b": [96, 80], "width": 12},
            {"a": [144, 80], "b": [176, 80], "width": 12},
        ],
    }


def _solids(shape):
    """Unwrap compounds without silently dropping loose sheets or edges."""
    if shape.IsNull():
        raise ValueError("Null OCCT shape")
    children = TopoDS_Iterator(shape)
    if shape.ShapeType() == TopAbs_COMPOUND:
        while children.More():
            yield from _solids(children.Value())
            children.Next()
        return
    if shape.ShapeType() != TopAbs_SOLID or not children.More():
        raise ValueError("Expected solid material")
    while children.More():
        shell = children.Value()
        if shell.ShapeType() != TopAbs_SHELL or not BRep_Tool.IsClosed_s(shell):
            raise ValueError("Open or invalid solid shell")
        children.Next()
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("Invalid OCCT solid")
    yield shape


def _single_solid(shape):
    solids = list(_solids(shape))
    if len(solids) != 1:
        raise ValueError(f"Expected one plate solid, found {len(solids)}")
    return solids[0]


def _volume(solid):
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(solid, props, 1e-10, True)
    volume = props.Mass()
    if not (0 <= error <= 1e-7 and isfinite(volume) and volume > 0):
        raise ValueError(f"Unreliable volume {volume} mm³ (error {error})")
    return volume


def _boolean(operation, left, right):
    op = BOPAlgo_BOP()
    op.SetOperation(operation)
    op.SetNonDestructive(True)
    op.AddArgument(left)
    op.AddTool(right)
    op.Perform()
    if op.HasErrors() or op.HasWarnings():
        raise ValueError(f"OCCT Boolean {operation.name} failed")
    return op.Shape()


def _cut(body, tool):
    result = _single_solid(_boolean(BOPAlgo_CUT, body, tool))
    if _volume(body) - _volume(result) <= VOLUME_TOL_MM3:
        raise ValueError("Feature removes no measurable material")
    return result


def _dimensions(values, count, label):
    if (
        not isinstance(values, (list, tuple))
        or len(values) != count
        or not all(type(v) in (int, float) and isfinite(v) and v > 0 for v in values)
    ):
        raise ValueError(f"Expected {count} positive mm dimensions for {label}")
    return values


def _validate_spec(spec):
    if not isinstance(spec, dict) or not {"size", "holes", "slots"} <= spec.keys():
        raise ValueError("Plate specification requires size, holes and slots")
    length, width, thickness = _dimensions(spec["size"], 3, "plate")
    for key in ("holes", "slots"):
        features = spec[key]
        if not isinstance(features, (list, tuple)) or not all(
            isinstance(f, dict) for f in features
        ):
            raise ValueError(f"Expected a list of {key}")

    def check_inside(x, y, diameter):
        if min(x, length - x, y, width - y) <= diameter / 2:
            raise ValueError("Feature must lie inside the plate")

    for hole in spec["holes"]:
        x, y, diameter, depth = _dimensions(
            [hole.get(k) for k in ("x", "y", "diameter", "depth")], 4, "hole"
        )
        if hole.get("side") not in ("top", "bottom") or depth > thickness:
            raise ValueError("Invalid hole side or total depth")
        cbore = hole.get("cbore")
        if cbore is not None:
            if not isinstance(cbore, dict):
                raise ValueError("Expected counterbore dimensions")
            outer, recess = _dimensions(
                [cbore.get("diameter"), cbore.get("depth")], 2, "counterbore"
            )
            if outer <= diameter or recess >= depth:
                raise ValueError(
                    "Counterbore must be wider and shallower than the hole"
                )
            diameter = outer
        check_inside(x, y, diameter)
    # Two facing flat bottoms that just meet lose their web with zero
    # volumetric overlap, so the removal-volume check alone cannot catch it.
    for a, b in combinations(spec["holes"], 2):
        if (
            a["side"] != b["side"]
            and a["depth"] + b["depth"] >= thickness
            and hypot(a["x"] - b["x"], a["y"] - b["y"])
            <= (a["diameter"] + b["diameter"]) / 2
        ):
            raise ValueError("Opposing holes meet or overlap")
    for slot in spec["slots"]:
        a = _dimensions(slot.get("a"), 2, "slot start")
        b = _dimensions(slot.get("b"), 2, "slot end")
        (span,) = _dimensions([slot.get("width")], 1, "slot width")
        if tuple(a) == tuple(b):
            raise ValueError("Slot centres must be distinct")
        check_inside(*a, span)
        check_inside(*b, span)


def _slot_tool(a, b, width, thickness):
    """Extrude two tangents and two exact semicircles in one through cut."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    scale = width / (2 * hypot(dx, dy))
    u, v = dx * scale, dy * scale
    p = gp_Pnt(ax + v, ay - u, -1)
    q = gp_Pnt(bx + v, by - u, -1)
    r = gp_Pnt(bx - v, by + u, -1)
    s = gp_Pnt(ax - v, ay + u, -1)
    end_b = GC_MakeArcOfCircle(q, gp_Pnt(bx + u, by + v, -1), r).Value()
    end_a = GC_MakeArcOfCircle(s, gp_Pnt(ax - u, ay - v, -1), p).Value()
    wire = BRepBuilderAPI_MakeWire(
        BRepBuilderAPI_MakeEdge(p, q).Edge(),
        BRepBuilderAPI_MakeEdge(end_b).Edge(),
        BRepBuilderAPI_MakeEdge(r, s).Edge(),
        BRepBuilderAPI_MakeEdge(end_a).Edge(),
    ).Wire()
    face = BRepBuilderAPI_MakeFace(wire, True).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, thickness + 2)).Shape()


def _rebuild(spec):
    _validate_spec(spec)
    length, width, thickness = spec["size"]
    body = BRepPrimAPI_MakeBox(length, width, thickness).Shape()
    # A partially overlapping tool can still make a valid solid. Check the
    # full removal of every displayed feature, including the annular step.
    expected = length * width * thickness
    if "loop" in spec:
        from .block import outline_area

        wire = BRepBuilderAPI_MakePolygon()
        for x, y in spec["loop"]:
            wire.Add(gp_Pnt(x, y, 0))
        wire.Close()
        face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
        body = BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, thickness)).Shape()
        expected = outline_area(spec["loop"]) * thickness
    for hole in spec["holes"]:
        top = hole["side"] == "top"
        start = gp_Pnt(hole["x"], hole["y"], thickness + 1 if top else -1)
        axis = gp_Ax2(start, gp_Dir(0, 0, -1 if top else 1))
        # Both depths are measured from the same face. Only break through
        # the far face when the displayed depth equals the plate thickness.
        inner = 0
        for bore in (hole, hole.get("cbore")):
            if bore is not None:
                depth = bore["depth"]
                height = depth + (2 if depth == thickness else 1)
                radius = bore["diameter"] / 2
                tool = BRepPrimAPI_MakeCylinder(axis, radius, height)
                body = _cut(body, tool.Shape())
                expected -= pi * (radius**2 - inner**2) * depth
                inner = radius
        for side, c in hole.get("bevel", {}).items():
            z, sign = (thickness, -1) if side == "top" else (0, 1)
            axis = gp_Ax2(gp_Pnt(hole["x"], hole["y"], z), gp_Dir(0, 0, sign))
            tool = BRepPrimAPI_MakeCone(axis, inner + c, inner, c).Shape()
            body = _cut(body, tool)
            expected -= pi * c * c * (inner + c / 3)
    for slot in spec["slots"]:
        body = _cut(body, _slot_tool(slot["a"], slot["b"], slot["width"], thickness))
        span = slot["width"]
        expected -= thickness * (
            dist(slot["a"], slot["b"]) * span + pi * (span / 2) ** 2
        )
    if abs(_volume(body) - expected) > VOLUME_TOL_MM3:
        raise ValueError("Overlapping features or incomplete plate cuts")
    return body


def _write_step(target, solid):
    target.parent.mkdir(parents=True, exist_ok=True)
    writer = STEPControl_Writer()
    if (
        writer.Transfer(solid, STEPControl_AsIs) != IFSelect_RetDone
        or writer.Write(str(target)) != IFSelect_RetDone
    ):
        raise ValueError(f"Could not export STEP to {target}")


def fixture(target: Path) -> None:
    """Generate the main R4 test flange at the world origin."""
    _write_step(target, _rebuild(fixture_spec()))


def advanced_fixture(target: Path) -> None:
    """Export the two-sided regression plate without altering the R4 fixture."""
    _write_step(target, _rebuild(advanced_spec()))


def _read_step(source):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(source)) != IFSelect_RetDone:
        raise ValueError(f"Cannot read STEP {source}")
    roots = reader.NbRootsForTransfer()
    if not roots or reader.TransferRoots() != roots:
        raise ValueError(f"Incomplete STEP transfer for {source}")
    return _single_solid(reader.OneShape())


def _difference_volume(left, right):
    # Equal parts give an empty compound. Any actual remnants must be closed.
    remainder = _boolean(BOPAlgo_CUT, left, right)
    return sum((_volume(s) for s in _solids(remainder)), 0.0)


def verify(source: Path, spec: dict, output: Path | None = None) -> dict:
    """Rebuild from displayed mm dimensions and prove equality or raise ValueError.

    XY coordinates use the stock frame or, for legacy plates, the bounding
    box minimum. Both bore depths start at the nominated local Z face.
    On success, return volumes in mm³ and optionally write the aligned plate
    to the given STEP path (or rebuilt.step in an existing directory).
    """
    rebuilt = _rebuild(spec)
    original = _read_step(source)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(original, box, False, False)
    translation = gp_Trsf()
    if frame := spec.get("frame"):
        translation.SetValues(
            *(
                v
                for row in zip(*frame["axes"], frame["origin"], strict=True)
                for v in row
            )
        )
    else:
        translation.SetTranslation(gp_Vec(*box.Get()[:3]))
    rebuilt = rebuilt.Moved(TopLoc_Location(translation))
    if not all(BRepAlgoAPI_Check(s).IsValid() for s in (original, rebuilt)):
        raise ValueError("Invalid solid for Boolean comparison")

    source_volume = _volume(original)
    rebuilt_volume = _volume(rebuilt)
    missing = _difference_volume(original, rebuilt)
    extra = _difference_volume(rebuilt, original)
    difference = missing + extra
    # Cross-check both partitions independently. Two empty cuts alone cannot
    # establish that OCCT accounted for all of either operand.
    common = _volume(_single_solid(_boolean(BOPAlgo_COMMON, original, rebuilt)))
    if not (
        difference <= VOLUME_TOL_MM3
        and abs(source_volume - rebuilt_volume) <= VOLUME_TOL_MM3
        and abs(common + missing - source_volume) <= VOLUME_TOL_MM3
        and abs(common + extra - rebuilt_volume) <= VOLUME_TOL_MM3
    ):
        raise ValueError(
            f"Plate mismatch (symmetric difference {difference:g} mm³, "
            f"source {source_volume:g}, rebuilt {rebuilt_volume:g}, common {common:g})"
        )
    if output is not None:
        if output.is_dir():
            output = output / "rebuilt.step"
        if output.exists() and output.samefile(source):
            raise ValueError("Cannot overwrite the source STEP")
        _write_step(output, rebuilt)
    return {
        "symmetric_difference_mm3": difference,
        "source_volume_mm3": source_volume,
        "rebuilt_volume_mm3": rebuilt_volume,
    }


if __name__ == "__main__":
    import json
    import sys

    source, folder = map(Path, sys.argv[1:])
    spec = json.loads((folder / "displayed.json").read_bytes())
    result = verify(source, spec, folder / "rebuilt.step")
    (folder / "rebuild.json").write_text(
        json.dumps(result, allow_nan=False), encoding="utf8"
    )
