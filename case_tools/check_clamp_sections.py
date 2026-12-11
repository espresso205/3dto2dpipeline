"""Compare a drawing-frame reconstruction against either documented clamp STEP, in mm.

Usage: python -m case_tools.check_clamp_sections reference.step reopened.step --output report.json
This is a sampled engineering check. It records sub-micron internal intersections as well
as the inner/outer surfaces of each strip. It does not infer whole-solid identity.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.gp import gp_Dir, gp_Lin, gp_Pln, gp_Pnt

from cad_pipeline import clamp, swept_clamp


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_strips(path, height_axis, volume_axis):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"Cannot transfer STEP: {path}")
    roots = reader.NbRootsForTransfer()
    if not roots or reader.TransferRoots() != roots:
        raise ValueError(f"Incomplete STEP transfer: {path}")
    shape = reader.OneShape()
    if not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"Invalid STEP shape: {path}")
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    strips = []
    while solids.More():
        body = solids.Current()
        shells = TopExp_Explorer(body, TopAbs_SHELL)
        if not shells.More():
            raise ValueError(f"Missing shell: {path}")
        while shells.More():
            if not BRep_Tool.IsClosed_s(shells.Current()):
                raise ValueError(f"Open shell: {path}")
            shells.Next()
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(body, bounds, False, False)
        limits = bounds.Get()
        mass = GProp_GProps()
        center = gp_Pnt(*[(limits[i] + limits[i + 3]) / 2 for i in range(3)])
        direction = gp_Dir(*(int(i == volume_axis) for i in range(3)))
        # Integrate only volume. The longitudinal thin strips have ill-conditioned
        # point-based flux integrals, even when their reported quadrature error is small.
        error = BRepGProp.VolumePropertiesGK_s(body, mass, gp_Pln(center, direction), 1e-10, True, True)
        if not 0 <= error <= 1e-7 or not (math.isfinite(mass.Mass()) and mass.Mass() > 0):
            raise ValueError(f"Unverified volume in {path}: estimated relative error {error:g}")
        intersector = IntCurvesFace_ShapeIntersector()
        intersector.Load(body, 1e-7)
        strips.append((limits[height_axis] + limits[height_axis + 3], intersector, mass.Mass(), error))
        solids.Next()
    if len(strips) != 2:
        raise ValueError(f"Expected exactly two strips in {path}")
    return sorted(strips, key=lambda strip: strip[0])


def samples(formed):
    positions = set()
    for s in np.linspace(0.173, 1719.813, 257):
        for x in (-29.17, -24.33, -21.67, -16.37, -9.3, -4.71, 0.31, 5.29, 10.3, 15.93, 19.67, 23.71, 26.4, 29.81):
            positions.add((float(s), x))
    # Check the lateral edges just inside and outside, including the cosine transition.
    for seat in range(180, 1621, 160):
        for u in (0.07, 14.97, 16.73, 30.11, 42.13, 45.03):
            change = 6 if u <= 15 else 3 * (1 + math.cos(math.pi * (u - 15) / 30)) if u < 45 else 0
            widths = (19 + change, 24 + change) if formed else (30,)
            for width in widths:
                for side in (-1, 1):
                    for epsilon in (-0.003, 0.003):
                        positions.add((seat + u, side * (width + epsilon)))
    if formed:
        # Repeat the locations with extra intersections in the first cross-sectional audit.
        for s in (361.307, 636.347, 842.627, 1117.667, 1598.987):
            for x in (-9.3, 10.3):
                positions.add((s, x))
    return sorted(positions)


def intersections(surface, base, direction):
    surface.Perform(gp_Lin(gp_Pnt(*base), gp_Dir(*direction)), 0, 80)
    if not surface.IsDone():
        raise ValueError(f"Intersection failed at {base}")
    return sorted(surface.WParameter(i) - 40 for i in range(1, surface.NbPnt() + 1))


def differing_material(a, b):
    """Length along this ray occupied by precisely one STEP solid, including tiny gaps."""
    events = sorted([(p, 0) for p in a] + [(p, 1) for p in b])
    inside = [False, False]
    previous, length = (events[0][0] if events else 0), 0.0
    for point, body in events:
        if inside[0] != inside[1]:
            length += point - previous
        inside[body] = not inside[body]
        previous = point
    if any(inside):
        raise ValueError("Odd number of surface crossings")
    return length


def measure(reference, candidate):
    sha = sha256(reference)
    if sha not in {clamp.SOURCE, swept_clamp.SOURCE}:
        raise ValueError("The reference must match a documented clamp drawing datum")
    formed = sha == clamp.SOURCE
    ref = read_strips(reference, 1 if formed else 2, 1)
    cand = read_strips(candidate, 2, 2 if formed else 1)
    stations = samples(formed)
    errors, differences, crossing_cases, unresolved = [], [], [], []
    for s, x in stations:
        source_point = (1450 + x, -40, 1620 - s) if formed else (s - 180, x, -40)
        candidate_point = (x, s, -40) if formed else (s, x, -40)
        for i, (before, after) in enumerate(zip(ref, cand, strict=True), 1):
            a = intersections(before[1], source_point, (0, 1, 0) if formed else (0, 0, 1))
            b = intersections(after[1], candidate_point, (0, 0, 1))
            if len(a) != len(b):
                crossing_cases.append(dict(s_mm=s, x_mm=x, strip=i, reference_crossings_mm=a, candidate_crossings_mm=b))
            if len(a) % 2 or len(b) % 2 or bool(a) != bool(b):
                unresolved.append(dict(s_mm=s, x_mm=x, strip=i, reference=a, candidate=b))
                continue
            if a:
                errors.extend((abs(a[0] - b[0]), abs(a[-1] - b[-1])))
            differences.append(differing_material(a, b))
    av, bv = (sum(strip[2] for strip in bodies) for bodies in (ref, cand))
    return dict(
        method="OCCT intersections along drawing height. Compare each strip separately after the published datum transformation. Surface offsets at nearest and farthest crossings, plus occupied-length symmetric difference on each ray.",
        source_sha256=sha, candidate_sha256=sha256(candidate), closed_valid_solids_each=2,
        source_frame="(1450+x, z, 1620-s)" if formed else "(s-180, x, z)",
        candidate_frame="(x, s, z)" if formed else "(s, x, z)",
        rays=len(stations), exterior_readings=len(errors), maximum_exterior_deviation_mm=max(errors),
        rms_exterior_deviation_mm=math.sqrt(sum(e * e for e in errors) / len(errors)),
        maximum_per_strip_differing_material_mm=max(differences),
        unequal_raw_crossings=crossing_cases, unresolved=unresolved,
        reference_volume_mm3=av, candidate_volume_mm3=bv, relative_volume_delta_percent=(bv - av) * 100 / av,
        volume_method="OCCT Gauss-Kronrod plane flux, closed solids, spline spans, epsilon 1e-10. Normal along drawing height for the formed strips and along width for the extruded strips.",
        volume_relative_error_estimates={"reference": [s[3] for s in ref], "candidate": [s[3] for s in cand]},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("reference", type=Path)
    cli.add_argument("candidate", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    result = measure(args.reference, args.candidate)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print({key: result[key] for key in ("rays", "exterior_readings", "maximum_exterior_deviation_mm",
                                        "maximum_per_strip_differing_material_mm", "relative_volume_delta_percent")})
    print("Unequal raw crossing counts:", len(result["unequal_raw_crossings"]), "Unresolved:", len(result["unresolved"]))
    raise SystemExit(bool(result["unresolved"]))
