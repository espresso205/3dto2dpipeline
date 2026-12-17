"""Compare STEP solids in millimetres with the OCCT bundled in SimpleCADAPI.

python compare_step.py reference.step candidate.step --output report.json
Add --translate-candidate -47 0 0 only for drawing X = reference X + 47.
Exit codes: 0 match, 1 geometric mismatch, 2 comparison could not be verified.
"""

import argparse
from importlib.metadata import version
import json
import math
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from simplecadapi._cpp._native import _occt as occ


LENGTH_TOL_MM = 1e-4
INTEGRATION_EPS = 1e-10


class UncertainVolume(ValueError):
    """All bodies passed topology checks, but mass is unsuitable for matching."""


def subshapes(shape, kind):
    indexed = occ.TopTools_IndexedMapOfShape()
    occ.TopExp.MapShapes_s(shape, kind, indexed)
    return [indexed.FindKey(i) for i in range(1, indexed.Extent() + 1)]


def read_step(path):
    reader = occ.STEPControl_Reader()
    if reader.ReadFile(str(path)) != occ.IFSelect_RetDone:
        raise ValueError(f"Could not read STEP: {path}")
    roots = reader.NbRootsForTransfer()
    if roots == 0 or reader.TransferRoots() != roots:
        raise ValueError(f"Incomplete STEP transfer: {path}")
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError(f"STEP transfer produced a null shape: {path}")
    return shape


def solid_properties(shape, label, allow_empty=False):
    if shape.IsNull() or not occ.BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"{label}: null or invalid B-rep")
    # A free face, edge or other non-solid entity must not silently disappear
    # from volume accounting. An empty compound is the valid empty Boolean.
    for kind in (occ.TopAbs_SHELL, occ.TopAbs_FACE, occ.TopAbs_WIRE,
                 occ.TopAbs_EDGE, occ.TopAbs_VERTEX):
        if occ.TopExp_Explorer(shape, kind, occ.TopAbs_SOLID).More():
            raise ValueError(f"{label}: free {kind.name} outside a solid")
    solids = subshapes(shape, occ.TopAbs_SOLID)
    if not solids and not (allow_empty and shape.ShapeType() == occ.TopAbs_COMPOUND):
        raise ValueError(f"{label}: expected a solid")
    properties = []
    uncertain = None
    for solid in solids:
        shells = subshapes(solid, occ.TopAbs_SHELL)
        if not shells or not all(occ.BRep_Tool.IsClosed_s(s) for s in shells):
            raise ValueError(f"{label}: solid with open or missing shell")
        props = occ.GProp_GProps()
        error = occ.BRepGProp.VolumeProperties_s(solid, props, INTEGRATION_EPS, True)
        if error > 1e-7:
            # Trimmed spline faces can converge poorly around a point. Integrate
            # flux through a plane instead, retaining the same acceptance bound.
            bounds = occ.Bnd_Box()
            occ.BRepBndLib.AddOptimal_s(solid, bounds, False, False)
            extents = bounds.Get()
            center = occ.gp_Pnt(*[(extents[i] + extents[i + 3]) / 2 for i in range(3)])
            for direction in ((0, 1, 0), (0, 0, 1), (1, 0, 0)):
                props = occ.GProp_GProps()
                error = occ.BRepGProp.VolumePropertiesGK_s(
                    solid, props, occ.gp_Pln(center, occ.gp_Dir(*direction)),
                    INTEGRATION_EPS, True, True, True, True,
                )
                if 0 <= error <= 1e-7:
                    break
        if not (math.isfinite(error) and error >= 0 and math.isfinite(props.Mass()) and props.Mass() > 0):
            raise ValueError(f"{label}: unreliable solid volume {props.Mass()} (error {error})")
        if error > 1e-7:
            if len(solids) == 1 and not any(
                occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(face)).GetType() == occ.GeomAbs_BSplineSurface
                for face in subshapes(solid, occ.TopAbs_FACE)
            ):
                raise ValueError(f"{label}: unreliable solid volume {props.Mass()} (error {error})")
            # Finish validation of every shell, including those after this body.
            uncertain = UncertainVolume(
                f"{label}: unreliable solid volume {props.Mass()} (error {error})"
            )
        properties.append(props)
    if uncertain:
        raise uncertain
    return properties


def describe(shape, label):
    props = solid_properties(shape, label)
    volume = sum(p.Mass() for p in props)
    area = occ.GProp_GProps()
    occ.BRepGProp.SurfaceProperties_s(shape, area, INTEGRATION_EPS)
    box = occ.Bnd_Box()
    occ.BRepBndLib.AddOptimal_s(shape, box, False, False)
    return {
        "solids": len(props), "shells_closed": True,
        "faces": len(subshapes(shape, occ.TopAbs_FACE)),
        "volume_mm3": volume, "solid_volumes_mm3": sorted(p.Mass() for p in props),
        "area_mm2": area.Mass(), "bounds_mm": list(box.Get()),
        "centroid_mm": [sum(p.CentreOfMass().Coord()[i] * p.Mass() for p in props) / volume
                        for i in range(3)],
    }


def boolean_volume(operation, left, right, label):
    arguments = occ.TopTools_ListOfShape()
    arguments.Append(left)
    tools = occ.TopTools_ListOfShape()
    tools.Append(right)
    op = operation()
    op.SetArguments(arguments)
    op.SetTools(tools)
    op.SetRunParallel(False)
    op.SetNonDestructive(True)
    op.Build()
    if not op.IsDone():
        raise ValueError(f"{label}: Boolean did not complete")
    props = solid_properties(op.Shape(), label, allow_empty=True)
    return sum(p.Mass() for p in props)


def compare_volumes(reference, candidate, ref_volume, cand_volume, tol):
    missing = boolean_volume(occ.BRepAlgoAPI_Cut, reference, candidate, "reference minus candidate")
    extra = boolean_volume(occ.BRepAlgoAPI_Cut, candidate, reference, "candidate minus reference")
    common = boolean_volume(occ.BRepAlgoAPI_Common, reference, candidate, "intersection")
    ref_error = common + missing - ref_volume
    cand_error = common + extra - cand_volume
    if max(abs(ref_error), abs(cand_error)) > tol:
        raise ValueError(f"Boolean partition disagrees with input volumes by "
                         f"{ref_error:g}, {cand_error:g} mm^3")
    union = common + extra + missing
    if union <= 0:
        raise ValueError("Boolean partition has zero material")
    return {
        "reference_only_mm3": missing, "candidate_only_mm3": extra,
        "intersection_mm3": common, "union_mm3": union, "iou": common / union,
        "reference_partition_error_mm3": ref_error, "candidate_partition_error_mm3": cand_error,
    }


def surface_points(shape):
    for vertex in subshapes(shape, occ.TopAbs_VERTEX):
        yield occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(vertex))
    for raw in subshapes(shape, occ.TopAbs_EDGE):
        edge = occ.TopoDS.Edge_s(raw)
        if not occ.BRep_Tool.Degenerated_s(edge):
            curve = occ.BRepAdaptor_Curve(edge)
            yield curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
    for raw in subshapes(shape, occ.TopAbs_FACE):
        face = occ.TopoDS.Face_s(raw)
        surface = occ.BRepAdaptor_Surface(face)
        u0, u1, v0, v1 = occ.BRepTools.UVBounds_s(face)
        # Use a finer grid only if a narrow trimmed face misses all cell centres.
        for count in (3, 9, 27, 81):
            found = False
            for i in range(count):
                u = u0 + (i + 0.5) * (u1 - u0) / count
                for j in range(count):
                    v = v0 + (j + 0.5) * (v1 - v0) / count
                    uv = occ.gp_Pnt2d(u, v)
                    if occ.BRepClass_FaceClassifier(face, uv, 1e-9).State() == occ.TopAbs_IN:
                        found = True
                        yield surface.Value(u, v)
            if found:
                break
        else:
            raise ValueError("Could not sample the interior of a trimmed face")


def surface_deviation(source, target):
    # A vertex inside a solid has distance zero to the solid. Measure against
    # the compound of boundary faces so interior defects retain their distance.
    skin = occ.TopoDS_Compound()
    builder = occ.BRep_Builder()
    builder.MakeCompound(skin)
    for face in subshapes(target, occ.TopAbs_FACE):
        builder.Add(skin, face)
    maximum = -1
    worst = None
    samples = 0
    for point in surface_points(source):
        vertex = occ.BRepBuilderAPI_MakeVertex(point).Vertex()
        distance = occ.BRepExtrema_DistShapeShape(vertex, skin)
        if not distance.IsDone() or not distance.NbSolution():
            raise ValueError("Boundary distance computation failed")
        value = distance.Value()
        if not math.isfinite(value) or value < 0:
            raise ValueError("Invalid boundary distance")
        if value > maximum:
            maximum = value
            worst = point.Coord()
        samples += 1
    return {"samples": samples, "max_mm": maximum, "worst_source_point_mm": worst}


def compare(report, ref_path, cand_path, translation):
    reference = read_step(ref_path)
    ref = report["reference"] = describe(reference, "reference")
    candidate = read_step(cand_path)
    if any(translation):
        transform = occ.gp_Trsf()
        transform.SetTranslation(occ.gp_Vec(*translation))
        candidate = candidate.Moved(occ.TopLoc_Location(transform))
    cand = report["candidate"] = describe(candidate, "candidate")
    volume_tol = max(1e-6, ref["volume_mm3"] * 1e-8)
    report["tolerances"] = {"length_mm": LENGTH_TOL_MM, "volume_mm3": volume_tol}
    boolean = report["boolean"] = compare_volumes(
        reference, candidate, ref["volume_mm3"], cand["volume_mm3"], volume_tol,
    )
    surface = report["surface"] = {
        "reference_to_candidate": surface_deviation(reference, candidate),
        "candidate_to_reference": surface_deviation(candidate, reference),
    }
    report["checks"] = {
        "solid_count": ref["solids"] == cand["solids"],
        "volume": abs(ref["volume_mm3"] - cand["volume_mm3"]) <= volume_tol,
        "reference_only": boolean["reference_only_mm3"] <= volume_tol,
        "candidate_only": boolean["candidate_only_mm3"] <= volume_tol,
        "six_bounds": all(abs(a - b) <= LENGTH_TOL_MM for a, b in
                          zip(ref["bounds_mm"], cand["bounds_mm"])),
        "sampled_surface": all(d["max_mm"] <= LENGTH_TOL_MM for d in surface.values()),
    }
    report["status"] = "match" if all(report["checks"].values()) else "mismatch"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="JSON report path")
    parser.add_argument("--translate-candidate", type=float, nargs=3, metavar=("DX", "DY", "DZ"),
                        default=(0, 0, 0), help="documented candidate-to-reference offset in mm")
    args = parser.parse_args()
    if args.output.resolve() in (args.reference.resolve(), args.candidate.resolve()):
        parser.error("output would overwrite an input STEP")
    if not all(map(math.isfinite, args.translate_candidate)):
        parser.error("translation components must be finite")
    report = {
        "reference_path": str(args.reference.resolve()), "candidate_path": str(args.candidate.resolve()),
        "candidate_translation_mm": args.translate_candidate,
        "simplecadapi": version("simplecadapi"), "occt": occ.OCC_VERSION_COMPLETE,
    }
    try:
        compare(report, args.reference, args.candidate, args.translate_candidate)
        payload = json.dumps(report, indent=2, allow_nan=False)
    except Exception as exc:
        report.update(status="error", error=str(exc))
        # Preserve valid completed measurements, even if a later result was non-finite.
        try:
            payload = json.dumps(report, indent=2, allow_nan=False)
        except ValueError:
            payload = json.dumps({"status": "error", "error": str(exc)})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=args.output.parent, mode="w", encoding="utf-8", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(payload + "\n")
        temporary.replace(args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{report['status']}: {args.output}")
    return {"match": 0, "mismatch": 1, "error": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
