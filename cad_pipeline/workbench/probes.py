"""Build nominal probes in the coordinator and validate them inside the portable evaluator."""

import json
import sys
from collections import Counter
from pathlib import Path


def native_annotations(rev, facts):
    from simplecadapi._cpp._native import _occt as occ

    from case_tools.compare_step import read_step
    from case_tools.model import indexed

    from .library import NEMA

    shape = read_step(rev.step)
    planes = {axis: [] for axis in "xyz"}
    diameters = Counter()
    for face in indexed(shape, occ.TopAbs_FACE):
        surface = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(face))
        if surface.GetType() == occ.GeomAbs_Cylinder:
            diameters[round(2 * surface.Cylinder().Radius(), 6)] += 1
        if surface.GetType() == occ.GeomAbs_Plane:
            plane = surface.Plane()
            for i, (axis, component) in enumerate(zip("xyz", plane.Axis().Direction().Coord())):
                if abs(component) > 1 - 1e-8:
                    planes[axis].append(plane.Location().Coord()[i])
    if rev.sha == NEMA:
        ranges = [
            (field, axis, facts[field])
            for field, axis in (
                ("depth", "x"),
                ("width", "y"),
                ("height", "z"),
                ("plate_t", "x"),
                ("web_t", "y"),
                ("base_t", "z"),
            )
        ]
        sections = [
            ("upright", "x", facts["x0"] + facts["depth"] - facts["plate_t"] / 2),
            ("base", "z", facts["z0"] + facts["base_t"] / 2),
            ("bolt_row", "y", facts["y0"] + min(p[0] for p in facts["bolt_centers"])),
        ]
        probes = [
            ("bore", facts["bore_d"]),
            ("bolt_and_slot_ends", facts["bolt_d"]),
            ("inner_root", 2 * facts["inner_r"]),
            ("outer_root", 2 * facts["outer_r"]),
            ("web_and_corner_blends", 2 * facts["web_r"]),
        ]
    else:
        b = facts["bounds_mm"]
        ranges = [("extent_" + a, a, b[i + 3] - b[i]) for i, a in enumerate("xyz")]
        sections = [("mid_" + a, a, (b[i + 3] + b[i]) / 2) for i, a in enumerate("xyz")]
        probes = [("diameter_" + str(i), d) for i, d in enumerate(sorted(diameters), 1)]
    items = [
        dict(id=k, type="plane_pair", axis=a, nominal=n, tol=0.05)
        for k, a, n in ranges
        if any(abs(abs(x - y) - n) < 0.05 for x in planes[a] for y in planes[a])
    ]
    for key, d in probes:
        count = sum(count for value, count in diameters.items() if abs(value - d) <= 0.05)
        if count:
            items.append(dict(id=key, type="cylinder", nominal=d, count=count, tol=0.05))
    if not items:
        raise ValueError("标准件没有通过自检的尺寸探针")
    return dict(gt_sha256=rev.sha, items=items, sections=[dict(id=k, axis=a, offset=v) for k, a, v in sections])


if __name__ == "__main__":
    # Executed by file path since embedded Windows Python ignores PYTHONPATH.
    package, private, public = map(Path, sys.argv[1:])
    sys.path.insert(0, str(package))
    from fusion_pipeline.input_assets import load_manifest, verify_manifest
    from src import dimension_probes
    from src.io_utils import sha

    ann = json.loads((private / "annotations.json").read_bytes())
    gt = private / "gt.step"
    if sha(gt) != ann["gt_sha256"]:
        raise ValueError("GT digest mismatch")
    faces = dimension_probes.load_faces(gt)
    checks = [dimension_probes.CHECKS[row["type"]](row, faces) for row in ann["items"]]
    if not all(c["pass"] for c in checks):
        raise ValueError("GT probe failure: " + str([c["id"] for c in checks if not c["pass"]]))
    verify_manifest(load_manifest(public / "inputs.json", public.name), public)
    (private / "gt-checks.json").write_text(json.dumps(checks, ensure_ascii=False), encoding="utf-8")
