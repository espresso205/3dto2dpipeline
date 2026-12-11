"""Check the six Q01 evaluation planes against the filled material in each STEP."""
import argparse
import hashlib
import json
from pathlib import Path

from compare_step import occ, read_step, subshapes


def checked_step(path, expected_hash):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
        raise ValueError(f"STEP differs from scored input: {path}")
    return read_step(path)


def checked_shape(op):
    if not op.IsDone() or op.Shape().IsNull() or not occ.BRepCheck_Analyzer(op.Shape()).IsValid():
        raise ValueError("Planar Boolean did not return valid geometry")
    return op.Shape()


def area(shape):
    props = occ.GProp_GProps()
    occ.BRepGProp.SurfaceProperties_s(shape, props, 1e-10)
    return props.Mass()


def section(solid, plane):
    material = checked_shape(occ.BRepAlgoAPI_Common(solid, plane))
    loops = len(subshapes(material, occ.TopAbs_WIRE))
    if loops == 0:
        raise ValueError("Empty section on a Q01 material plane")
    props = occ.GProp_GProps()
    occ.BRepGProp.LinearProperties_s(material, props)
    return material, dict(area_mm2=area(material), perimeter_mm=props.Mass(), loops=loops)


def recheck(folder):
    job = folder / "evaluation/Q01"
    official = json.loads((job / "results/section.json").read_text(encoding="utf-8"))
    hashes = official["input_hashes"]
    aligned_hash = official["evaluation_input_hashes"]["candidate"]
    reference = checked_step(job / "inputs/gt.step", hashes["gt"])
    native = checked_step(folder / "reopened.step", hashes["candidate"])
    aligned = checked_step(job / "derived/candidate_aligned.step", aligned_hash)
    comparison = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
    shift = comparison["candidate_translation_mm"]
    transform = occ.gp_Trsf()
    transform.SetTranslation(occ.gp_Vec(*shift))
    native = native.Moved(occ.TopLoc_Location(transform))
    bounds = occ.Bnd_Box()
    for shape in (reference, native, aligned):
        occ.BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    # Finite cutters extend well beyond the solids in either in-plane direction.
    half_width = 2 * max(abs(x) for x in bounds.Get()) + 1
    rows = []
    for cut in official["raw"]["sections"]:
        axis = "xyz".index(cut["axis"])
        normal = [float(i == axis) for i in range(3)]
        for side in cut["sides"]:
            pos = side["position_mm"]
            point = occ.gp_Pnt(*(pos * n for n in normal))
            surface = occ.gp_Pln(point, occ.gp_Dir(*normal))
            plane = occ.BRepBuilderAPI_MakeFace(surface, -half_width, half_width, -half_width, half_width).Face()
            ref_face, ref_stats = section(reference, plane)
            native_face, native_stats = section(native, plane)
            _, aligned_stats = section(aligned, plane)
            missing = area(checked_shape(occ.BRepAlgoAPI_Cut(ref_face, native_face)))
            extra = area(checked_shape(occ.BRepAlgoAPI_Cut(native_face, ref_face)))
            same = (max(abs(missing), abs(extra), abs(ref_stats["area_mm2"] - native_stats["area_mm2"])) <= 1e-5
                    and abs(ref_stats["perimeter_mm"] - native_stats["perimeter_mm"]) <= 1e-5
                    and ref_stats["loops"] == native_stats["loops"])
            rows.append(dict(id=cut["id"], axis=cut["axis"], position_mm=pos, reference=ref_stats,
                             native_at_drawing_datum=native_stats, reference_only_mm2=missing,
                             native_only_mm2=extra, fixed_datum_match=same,
                             evaluator_aligned_step=aligned_stats,
                             evaluator_reported_aligned_area_mm2=side["candidate"]["area_mm2"]))
    if len(rows) != 6:
        raise ValueError("Expected two sides of each of the three Q01 section planes")
    return dict(method="solid intersect bounded plane face; integrate filled OCCT faces including holes",
                cutter_half_width_mm=half_width,
                occt_version=occ.OCC_VERSION_COMPLETE, candidate_translation_mm=shift,
                input_hashes=hashes, evaluator_aligned_step_sha256=aligned_hash, area_tolerance_mm2=1e-5,
                perimeter_tolerance_mm=1e-5, plugin_section_score=official["score"], sections=rows,
                fixed_datum_match=all(r["fixed_datum_match"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roundtrip", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New report file")
    args = parser.parse_args()
    result = recheck(args.roundtrip)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")
    print(f"{sum(r['fixed_datum_match'] for r in result['sections'])}/6 fixed-datum sections match")
    raise SystemExit(0 if result["fixed_datum_match"] else 1)
