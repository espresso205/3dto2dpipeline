"""Verify near-duplicate candidates with centroid/inertia registration and boundary distances."""

import re
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations, permutations, product

import numpy as np
from simplecadapi._cpp._native import _occt as occ

from case_tools.compare_step import read_step, surface_deviation
from case_tools.model import indexed

from .library import NEMA, fingerprint, read


def template(rev):
    if rev.sha == NEMA:
        return "nema17-mount"
    parent, _, name = rev.source_path.lower().replace("\\", "/").rpartition("/")
    if "joining_plate" in parent:
        return "freecad-joining-plate"
    return fingerprint([rev.origin, parent, re.sub(r"[\d.]+", "@", name)])[:20]


@lru_cache(maxsize=64)
def geometry(step, sha):
    shape = read_step(step)
    props = occ.GProp_GProps()
    occ.BRepGProp.VolumeProperties_s(shape, props)
    centre = props.CentreOfMass()
    axes = np.eye(3)

    def inertia(direction):
        return props.MomentOfInertia(occ.gp_Ax1(centre, occ.gp_Dir(*direction)))

    tensor = np.diag([inertia(a) for a in axes])
    for i, j in combinations(range(3), 2):
        tensor[i, j] = tensor[j, i] = inertia(axes[i] + axes[j]) - (tensor[i, i] + tensor[j, j]) / 2
    _, frame = np.linalg.eigh(tensor)
    types = Counter(
        occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f)).GetType().name for f in indexed(shape, occ.TopAbs_FACE)
    )
    vertices = np.array(
        [occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(v)).Coord() for v in indexed(shape, occ.TopAbs_VERTEX)]
    )
    return shape, np.array(centre.Coord()), frame, types, vertices


@lru_cache(maxsize=512)
def match(a_path, a_sha, b_path, b_sha):
    a, ac, af, types, av = geometry(a_path, a_sha)
    b, bc, bf, b_types, bv = geometry(b_path, b_sha)
    if types.keys() != b_types.keys():
        return None
    # Rank candidate rigid poses (including mirrored variants) using boundary vertices.
    # The final measurement samples the two B-rep skins in both directions.
    aa = (av - ac) @ af
    bb = (bv - bc) @ bf
    if len(aa) > 512:
        aa = aa[np.linspace(0, len(aa) - 1, 512, dtype=int)]
    if len(bb) > 512:
        bb = bb[np.linspace(0, len(bb) - 1, 512, dtype=int)]
    poses = []
    for order in permutations(range(3)):
        if not np.allclose(np.ptp(aa, axis=0), np.ptp(bb[:, order], axis=0), atol=0.25, rtol=0.01):
            continue
        for signs in product((-1, 1), repeat=3):
            dist = np.sum((aa[:, None, :] - bb[:, order][None, :, :] * signs) ** 2, axis=2)
            quality = np.mean(np.min(dist, axis=0)) + np.mean(np.min(dist, axis=1))
            poses.append((quality, order, signs))
    for _, order, signs in sorted(poses)[:4]:
        rotation = af @ np.diag(signs) @ bf[:, order].T
        translation = ac - rotation @ bc
        tr = occ.gp_Trsf()
        tr.SetValues(*np.column_stack([rotation, translation]).flatten())
        aligned = occ.BRepBuilderAPI_Transform(b, tr, True).Shape()
        left = surface_deviation(a, aligned)["max_mm"]
        if left <= 0.15:
            right = surface_deviation(aligned, a)["max_mm"]
            if right <= 0.15:
                return dict(max_mm=round(max(left, right), 6), mirrored=bool(np.linalg.det(rotation) < 0))
    return None


def groups(revisions, previous):
    by_sha = {r.sha: r for r in revisions}
    old = {m["sha"]: m["group"] for release in reversed(previous) for m in release["members"]}
    keys = {sha: old.get(sha, template(r)) for sha, r in by_sha.items()}
    parents = {key: key for key in keys.values()}

    def root(key):
        while parents[key] != key:
            key = parents[key]
        return key

    def join(one, two):
        left, right = sorted([root(keys[one]), root(keys[two])], key=lambda k: (k not in old.values(), k))
        parents[right] = left

    links = []
    volumes = {sha: read(r.facts)["volume_mm3"] for sha, r in by_sha.items()}
    for (a, one), (b, two) in combinations(sorted(by_sha.items()), 2):
        if template(one) == template(two):
            join(a, b)
            links.append(dict(left=a, right=b, method="source-template"))
        elif min(volumes[a], volumes[b]) >= 0.985 * max(volumes[a], volumes[b]):
            evidence = match(one.step, a, two.step, b)
            if evidence:
                join(a, b)
                links.append(dict(left=a, right=b, method="registered-surface", **evidence))
    merged = {sha: root(k) for sha, k in keys.items()}
    existing = defaultdict(set)
    for release in previous:
        for m in release["members"]:
            group = merged.get(m["sha"], m["group"])
            existing[group].add(m["split"])
    conflicts = sorted(k for k, v in existing.items() if len(v) > 1)
    return merged, links, {k: next(iter(v)) for k, v in existing.items()}, conflicts


def allocate(revisions, grouped, pinned, seed, ratios):
    """Keep groups intact and preserve prior assignments while balancing counts per family."""
    split_names = ("train", "validation", "test")
    members = defaultdict(list)
    for r in revisions:
        members[grouped[r.sha]].append(r.family)
    totals = Counter(f for fs in members.values() for f in fs)
    sizes = Counter()
    families = defaultdict(Counter)
    result = dict(pinned)

    def add(key, split):
        sizes[split] += len(members[key])
        families[split].update(members[key])

    for key in members.keys() & pinned.keys():
        add(key, pinned[key])
    keys = sorted(members.keys() - pinned.keys(), key=lambda k: (-len(members[k]), fingerprint([seed, k])))
    active = [(s, r / 100) for s, r in zip(split_names, ratios) if r]
    for index, key in enumerate(keys):
        empty = [p for p in active if not sizes[p[0]]]
        choices = empty if len(keys) - index <= len(empty) else active
        counts = Counter(members[key])

        def cost(pair):
            s, ratio = pair
            n = len(members[key])
            target = sum(totals.values()) * ratio
            delta = ((sizes[s] + n - target) ** 2 - (sizes[s] - target) ** 2) / max(target, 1)
            for f, m in counts.items():
                t = totals[f] * ratio
                delta += 0.25 * ((families[s][f] + m - t) ** 2 - (families[s][f] - t) ** 2) / max(t, 1)
            return delta, fingerprint([seed, key, s])

        split = min(choices, key=cost)[0]
        result[key] = split
        add(key, split)
    return result
