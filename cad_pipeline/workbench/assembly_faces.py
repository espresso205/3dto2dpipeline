"""Translate detail-local face references into faces of the assembled STEP mesh."""

import numpy as np
from scipy.spatial import cKDTree
from simplecadapi._cpp._native import _occt as occ

from case_tools.model import indexed
from case_tools.compare_step import read_step
from ..components import components
from ..storage import atomic_json
from .library import read


def surfaces(shape):
    result = []
    for f in indexed(shape, occ.TopAbs_FACE):
        props = occ.GProp_GProps()
        occ.BRepGProp.SurfaceProperties_s(f, props, 1e-8)
        result.append((props.CentreOfMass().Coord(), props.Mass()))
    return result


def map_faces(lib, rev, facts, rows):
    cache = lib.home / "meshes" / (rev.id + "-assembly-faces.json")
    if cache.exists():
        mapping = read(cache)
    else:
        root = surfaces(read_step(rev.step))
        tree = cKDTree([p for p, _ in root])
        definitions, _, solids = components(rev.step, facts)
        local = {d["number"]: surfaces(s) for d, s in zip(definitions, solids)}
        bounds = {d["number"]: np.array(d["facts"]["bounds_mm"][:3]) for d in definitions}
        mapping = {}
        for instance in facts["assembly"]["instances"]:
            number = instance["number"]
            occurrence = f"Instance {instance['item']}"
            for i, (center, area) in enumerate(local[number], 1):
                world = (
                    instance["rotation"] @ (np.asarray(center) - bounds[number])
                    + np.asarray(instance["origin"])
                    + np.asarray(facts["bounds_mm"][:3])
                )
                matches = [
                    j + 1
                    for j in tree.query_ball_point(world, 0.001)
                    if np.isclose(area, root[j][1], rtol=1e-5, atol=1e-5)
                ]
                if len(matches) == 1:
                    for key in (occurrence, "BOM " + number, number + "-" + str(i)):
                        mapping.setdefault(key, []).extend(matches)
        atomic_json(cache, mapping)
    out = []
    for row in rows:
        number = row.get("document")
        if number == "A001":
            label = row["label"]
            if row.get("kind") == "instance":
                label = "Instance " + label.split()[-1]
            faces = mapping.get(label, [])
        else:
            faces = sorted({j for i in row["faces"] for j in mapping.get(f"{number}-{i}", [])})
        out.append(dict(row, faces=faces))
    return out
