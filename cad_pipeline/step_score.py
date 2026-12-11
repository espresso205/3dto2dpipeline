"""Geometry, quantity and relative placement of STEP solids under a common proper rigid transform."""

from itertools import product

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree
from simplecadapi._cpp._native import _occt as occ

from case_tools.compare_step import describe, read_step, subshapes
from .storage import digest


def rigid(shape, rotation, translation):
    transform = occ.gp_Trsf()
    transform.SetValues(*np.column_stack((rotation, translation)).ravel().tolist())
    return shape.Moved(occ.TopLoc_Location(transform))


def mass(shape):
    props = occ.GProp_GProps()
    occ.BRepGProp.VolumeProperties_s(shape, props)
    return props


def frame(shape):
    props = mass(shape)
    center = np.array(props.CentreOfMass().Coord())

    def moment(direction):
        return props.MomentOfInertia(occ.gp_Ax1(occ.gp_Pnt(*center), occ.gp_Dir(*direction)))

    axes = np.eye(3)
    diag = np.array([moment(a) for a in axes])
    matrix = np.diag(diag)
    for i, j in ((0, 1), (0, 2), (1, 2)):
        matrix[i, j] = matrix[j, i] = moment(axes[i] + axes[j]) - (diag[i] + diag[j]) / 2
    _, basis = np.linalg.eigh(matrix)
    points = [
        occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(v)).Coord() for v in subshapes(shape, occ.TopAbs_VERTEX)
    ]
    for e in subshapes(shape, occ.TopAbs_EDGE):
        c = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(e))
        points.append(c.Value((c.LastParameter() + c.FirstParameter()) / 2).Coord())
    pts = np.array(points) if points else center.reshape(1, 3)
    return dict(shape=shape, center=center, volume=props.Mass(), basis=basis, points=pts)


def frames(part):
    yield part["basis"]
    # Resolve ambiguous inertia axes (round and square profiles) using real boundary landmarks.
    vectors = part["points"] - part["center"]
    lengths = np.linalg.norm(vectors, axis=1)
    order = np.argsort(-lengths)
    distinct = []
    for i in order:
        if lengths[i] < 1e-8:
            break
        x = vectors[i] / lengths[i]
        if any(abs(x @ old) > 0.999999 for old in distinct):
            continue
        distinct.append(x)
        for a in [*part["basis"].T, *[vectors[j] for j in order[:8]]]:
            z = np.cross(x, a)
            if np.linalg.norm(z) > 1e-6 * max(1.0, np.linalg.norm(a)):
                z /= np.linalg.norm(z)
                yield np.column_stack((x, np.cross(z, x), z))
                break
        if len(distinct) >= 5:
            break


def alignments(reference, candidate):
    rotations = [np.eye(3)]
    for a in frames(reference):
        for b in frames(candidate):
            for signs in product((1, -1), repeat=3):
                rot = (a * signs) @ b.T
                if np.linalg.det(rot) > 0.99999:
                    rotations.append(rot)
    unique = {tuple(r.round(7).ravel()): r for r in rotations}
    tree = cKDTree(reference["points"] - reference["center"])
    centered = candidate["points"] - candidate["center"]
    ranked = sorted(unique.values(), key=lambda r: np.mean(tree.query(centered @ r.T)[0]))
    for r in ranked:
        yield r, reference["center"] - r @ candidate["center"]


def intersect(a, b):
    op = occ.BRepAlgoAPI_Common(a, b)
    if not op.IsDone():
        raise ValueError("STEP 实体相交运算失败")
    return max(0.0, mass(op.Shape()).Mass())


def match_shape(ref, cand):
    best = (-1, None, None)
    for i, (r, t) in enumerate(alignments(ref, cand)):
        if i >= 8:
            break
        common = min(ref["volume"], cand["volume"], intersect(ref["shape"], rigid(cand["shape"], r, t)))
        iou = common / (ref["volume"] + cand["volume"] - common)
        if iou > best[0]:
            best = (iou, r, t)
        if iou >= 0.999999:
            break
    return best


def score(reference, candidate):
    from .drafting import length_scale

    length_scale(reference)
    length_scale(candidate)
    a, b = read_step(reference), read_step(candidate)
    describe(a, "gt")
    describe(b, "candidate")
    refs = [frame(s) for s in subshapes(a, occ.TopAbs_SOLID)]
    cands = [frame(s) for s in subshapes(b, occ.TopAbs_SOLID)]
    if digest(reference) == digest(candidate):
        return dict(
            protocol="step-reconstruction/1",
            score=100.0,
            geometry_iou=1.0,
            quantity=1.0,
            placement_iou=1.0,
            reference_count=len(refs),
            candidate_count=len(cands),
            matches=[
                dict(reference=i + 1, candidate=i + 1, shape_iou=1.0, placed_iou=1.0)
                for i in range(len(refs))
            ],
            candidate_to_gt=np.eye(4)[:3].tolist(),
            gt_sha256=digest(reference),
            candidate_sha256=digest(candidate),
        )
    size = max(len(refs), len(cands))
    raw = np.zeros((len(refs), len(cands)))
    poses = {}
    for i, ref in enumerate(refs):
        for j, cand in enumerate(cands):
            bound = min(ref["volume"], cand["volume"]) / max(ref["volume"], cand["volume"])
            if bound < 0.04:
                continue
            geom, r, t = match_shape(ref, cand)
            raw[i, j] = geom
            poses[i, j] = (r, t)
    ii, jj = linear_sum_assignment(-raw)
    geometry = float(sum(raw[ii, jj]) / size)
    allref, allcand = frame(a), frame(b)
    proposals = list(alignments(allref, allcand))[:8] + [
        poses[i, j] for i, j in zip(ii, jj) if (i, j) in poses
    ]
    ac = np.array([s["center"] for s in refs])
    bc = np.array([s["center"] for s in cands])
    scale = np.array([s["volume"] ** (1 / 3) for s in refs])

    def pairing(r, t):
        dist = np.linalg.norm(ac[:, None, :] - (bc @ r.T + t)[None, :, :], axis=2)
        affinity = raw * np.exp(-dist / scale[:, None])
        i, j = linear_sum_assignment(-affinity)
        return float(affinity[i, j].sum()), list(zip(i.tolist(), j.tolist()))

    ranked = sorted(proposals, key=lambda pose: -pairing(*pose)[0])
    best, pairs, transform = -1, [], None
    for r, t in ranked[:8]:
        _, candidates = pairing(r, t)
        matched = []
        for i, j in candidates:
            ref, cand = refs[i], cands[j]
            shared = min(ref["volume"], cand["volume"], intersect(ref["shape"], rigid(cand["shape"], r, t)))
            placed = shared / (ref["volume"] + cand["volume"] - shared)
            matched.append(
                dict(reference=i + 1, candidate=j + 1, shape_iou=float(raw[i, j]), placed_iou=placed)
            )
        result = sum(m["placed_iou"] for m in matched) / size
        if result > best:
            best, pairs, transform = result, matched, np.column_stack((r, t)).tolist()
        if best >= geometry - 0.000001:
            break
    quantity = min(len(refs), len(cands)) / size
    value = geometry if size == 1 else 0.45 * geometry + 0.15 * quantity + 0.4 * best
    return dict(
        protocol="step-reconstruction/1",
        score=round(100 * value, 4),
        geometry_iou=geometry,
        quantity=quantity,
        placement_iou=best,
        reference_count=len(refs),
        candidate_count=len(cands),
        matches=pairs,
        candidate_to_gt=transform,
        gt_sha256=digest(reference),
        candidate_sha256=digest(candidate),
    )
