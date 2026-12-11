"""Versioned structural reconstruction cost computed on STEP solids in millimetres."""

from collections import Counter
from math import log2
from functools import lru_cache

import numpy as np
from simplecadapi._cpp._native import _occt as occ
from case_tools.compare_step import read_step, subshapes
from .storage import atomic_json
import json

VERSION = "brep-cost-1.1"
DEFAULT_FLOOR = 45


def policy(lib):
    try:
        minimum = lib.record("settings", "admission")["minimum"]
    except KeyError:
        minimum = DEFAULT_FLOOR
    return dict(version=VERSION, minimum=minimum)


def solid_cost(solid):
    radii = set()
    planes = []
    axes = []
    surface = Counter()
    loops = 0

    def direction(groups, vec):
        v = np.array(vec.Coord())
        if all(abs(old @ v) < 0.99999 for old in groups):
            groups.append(v)

    faces = subshapes(solid, occ.TopAbs_FACE)
    for face in faces:
        sf = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(face))
        kind = sf.GetType().name.removeprefix("GeomAbs_")
        surface[kind] += 1
        loops += max(0, len(subshapes(face, occ.TopAbs_WIRE)) - 1)
        if kind == "Plane":
            direction(planes, sf.Plane().Axis().Direction())
        if kind == "Cylinder":
            c = sf.Cylinder()
            direction(axes, c.Axis().Direction())
            radii.add(round(c.Radius(), 5))
        if kind == "Torus":
            radii.update(round(r, 5) for r in (sf.Torus().MajorRadius(), sf.Torus().MinorRadius()))
    curves = Counter()
    spatial_curve_degrees = 0
    for edge in subshapes(solid, occ.TopAbs_EDGE):
        c = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(edge))
        kind = c.GetType().name.removeprefix("GeomAbs_")
        curves[kind] += 1
        if kind in {"BSplineCurve", "BezierCurve"}:
            points = np.array(
                [c.Value(float(u)).Coord() for u in np.linspace(c.FirstParameter(), c.LastParameter(), 65)]
            )
            spread = np.linalg.svd(points - points.mean(axis=0), compute_uv=False)
            if spread[2] > 0.002 * spread[0]:
                segments = np.diff(points, axis=0)
                lengths = np.linalg.norm(segments, axis=1)
                tangents = segments[lengths > 1e-9] / lengths[lengths > 1e-9, None]
                angles = np.arccos(np.clip((tangents[:-1] * tangents[1:]).sum(axis=1), -1, 1))
                spatial_curve_degrees = max(spatial_curve_degrees, round(np.degrees(angles.sum())))
    # Cap repeated geometry. Doubling an array adds a bounded logarithmic increment.
    topology = min(27, round(8 * log2(max(1, len(faces) / 6))))
    surfaces = min(
        22,
        6 * (len(surface) - 1)
        + 8 * bool(surface.keys() - {"Plane", "Cylinder", "Cone"})
        + 3 * (len(curves) - 1),
    )
    dimensions = min(
        22,
        min(22, round(7 * log2(1 + spatial_curve_degrees / 90)))
        + 4 * len(radii)
        + 4 * max(0, len(planes) - 3)
        + 6 * max(0, len(axes) - 1),
    )
    connectivity = min(17, round(5 * log2(1 + loops)))
    parts = dict(topology=topology, surfaces=surfaces, dimensions=dimensions, connectivity=connectivity)
    return dict(
        parts=parts,
        spatial_curve_degrees=spatial_curve_degrees,
        faces=len(faces),
        inner_wires=loops,
        radii=len(radii),
        plane_directions=len(planes),
        cylinder_directions=len(axes),
        surface_types=dict(surface),
        curve_types=dict(curves),
    )


def measure(step):
    solids = subshapes(read_step(step), occ.TopAbs_SOLID)
    if not solids:
        raise ValueError("模型没有实体")
    metrics = [solid_cost(s) for s in solids]
    hardest = max(metrics, key=lambda m: sum(m["parts"].values()))
    parts = dict(hardest["parts"])
    # Volume and area distinguish differently sized instances without counting copies as new designs.
    types = set()
    for s, m in zip(solids, metrics):
        volume = occ.GProp_GProps()
        occ.BRepGProp.VolumeProperties_s(s, volume)
        area = occ.GProp_GProps()
        occ.BRepGProp.SurfaceProperties_s(s, area)
        types.add((m["faces"], round(volume.Mass(), 4), round(area.Mass(), 4)))
    parts["assembly"] = min(12, round(4 * log2(len(solids)) + 4 * log2(len(types))))
    return dict(
        version=VERSION,
        score=sum(parts.values()),
        points=parts,
        solid_count=len(solids),
        distinct_signatures=len(types),
        most_demanding={k: v for k, v in hardest.items() if k != "parts"},
    )


@lru_cache(maxsize=2048)
def cached(home, sha, step):
    cache = home / "difficulty" / VERSION / (sha + ".json")
    if cache.is_file():
        return json.loads(cache.read_bytes())
    result = measure(step)
    atomic_json(cache, result)
    return result


def grade(lib, rev):
    rule = policy(lib)
    result = cached(lib.home, rev.sha, rev.step)
    shape = result["most_demanding"]
    basic = result["solid_count"] == 1 and (
        (
            set(shape["surface_types"]) == {"Plane"}
            and shape["faces"] <= 6
            and shape["plane_directions"] <= 3
        )
        or (shape["surface_types"] == {"Cylinder": 1, "Plane": 2} and shape["inner_wires"] == 0)
        or shape["surface_types"] == {"Sphere": 1}
    )
    return dict(
        **result,
        minimum=rule["minimum"],
        basic_primitive=basic,
        admitted=not basic and result["score"] >= rule["minimum"],
    )
