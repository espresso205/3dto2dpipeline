"""Match NX single-incidence edges to periodic seams proved on the source STEP.

This works on a planning copy only. Both NX and the offline verifier retain
the original B-rep. All remaining edges must have two distinct incident faces.
"""

from collections import defaultdict
from math import dist, isclose, tau

EPS = 1e-6
INCIDENCE = "unproven_closed_manifold_incidence"


def require(condition):
    if not condition:
        raise ValueError(INCIDENCE)


def same_pair(a, b):
    return len(a) == len(b) == 2 and any(
        dist(a[0], b[i]) <= EPS and dist(a[1], b[1 - i]) <= EPS for i in (0, 1)
    )


def cylinder_for(edge, face, rims, walls):
    require(
        edge["kind"] == "Linear" and face["kind"] == 16 and face["sense"] in (-1, 1)
    )
    require(
        len(rims) == 2
        and all(
            e["kind"] == "circle"
            and e.get("full") is True
            and abs(abs(e["sweep_rad"]) - tau) < EPS
            and abs(e["radius"] - face["radius"]) < EPS
            and dist(e["start"], e["end"]) < EPS
            for e in rims
        )
    )
    ends = [edge["start"], edge["end"]]
    require(dist(*ends) > EPS and same_pair(ends, [r["start"] for r in rims]))
    candidates = [
        i
        for i, c in enumerate(walls)
        if c.get("seam_mm")
        and c["inward"] == (face["sense"] == -1)
        and abs(c["diameter_mm"] / 2 - face["radius"]) < EPS
        and same_pair(ends, c["seam_mm"])
        and same_pair([r["center"] for r in rims], c["rim_centers_mm"])
        and min(
            dist(c["axis"], [sign * x for x in face["direction"]]) for sign in (-1, 1)
        )
        < EPS
    ]
    require(len(candidates) == 1)
    return candidates[0]


def planning_brep(brep, step):
    """Identify both uses of each seam before removing it from the boundary graph."""
    require(step["closed_solid"] is True and step["solids"] == 1)
    require(
        brep["volume_mm3"] > 0
        and isclose(
            step["volume_sum_mm3"], brep["volume_mm3"], rel_tol=1e-8, abs_tol=1e-5
        )
    )
    edges, faces = brep["edges"], brep["faces"]
    incident = defaultdict(set)
    for f, face in enumerate(faces):
        ids = face["edges"]
        require(ids and len(ids) == len(set(ids)))
        for i in ids:
            require(type(i) is int and 0 <= i < len(edges))
            incident[i].add(f)
    matches, kept, used = [], {}, set()
    for i, edge in enumerate(edges):
        if len(incident[i]) == 2:
            kept[i] = len(kept)
            continue
        require(len(incident[i]) == 1)
        (f,) = incident[i]
        face = faces[f]
        rims = [edges[j] for j in face["edges"] if j != i]
        wall = cylinder_for(edge, face, rims, step["cylinders"])
        require(wall not in used)
        used.add(wall)
        matches.append({"nx_edge": i, "nx_face": f, "step_cylinder": wall})
    require(matches)
    result = dict(
        brep,
        edges=[edges[i] for i in kept],
        faces=[
            dict(f, edges=[kept[i] for i in f["edges"] if i in kept]) for f in faces
        ],
    )
    # UF_MODL_ask_face_data already returns the outward plane direction.
    # For a plain cylinder, encode its underlying normal separately from
    # the sense expected by GB. Verify both ends against the STEP first.
    if "round_stock" in step:
        require(len(faces) == 3 and len(kept) == 2 and len(matches) == 1)
        ends = step["cylinders"][0]["rim_centers_mm"]
        caps = [f for f in result["faces"] if f["kind"] == 22]
        require(len(caps) == 2)
        for cap in caps:
            require(len(cap["edges"]) == 1 and cap["sense"] in (-1, 1))
            center = result["edges"][cap["edges"][0]]["center"]
            require(
                any(
                    dist(center, point) < EPS and dist(cap["direction"], normal) < EPS
                    for point, normal in zip(
                        ends, step["round_stock"]["normals"], strict=True
                    )
                )
            )
            cap["direction"] = [cap["sense"] * x for x in cap["direction"]]
    return result, matches
