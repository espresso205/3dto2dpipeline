"""Find prismatic stock in model coordinates and pair slot caps by adjacency."""

from itertools import pairwise
from math import dist, hypot, pi, sumprod


def local(frame, point):
    return [sumprod(a, point) - sumprod(a, frame["origin"]) for a in frame["axes"]]


def world(frame, x, y, z):
    return [
        v + sumprod(axis, (x, y, z))
        for v, axis in zip(frame["origin"], zip(*frame["axes"]), strict=True)
    ]


def _positive(axis):
    sign = 1 if axis[max(range(3), key=lambda i: abs(axis[i]))] > 0 else -1
    return [sign * x for x in axis]


def stock(faces, normal):
    """Recover congruent exterior wires normal to the hole axes."""
    from .turning import cross

    n = _positive(normal)
    ends = [
        f
        for f in faces
        if f["kind"] == "plane"
        and f["outer_linear"]
        and 3 <= len(f["outer_points_mm"]) <= 64
        and abs(sumprod(n, f["normal"])) > 1 - 1e-9
    ]
    if len(ends) != 2 or sumprod(*(f["normal"] for f in ends)) > -1 + 1e-9:
        return
    pts = ends[0]["outer_points_mm"]
    if len(pts) != len(ends[1]["outer_points_mm"]):
        return
    if len(pts) != 4:
        # Minimise stock area, then prefer the wider view and a horizontal baseline.
        candidates = []
        for p, q in pairwise(pts + [pts[0]]):
            if dist(p, q) < 1e-6:
                return
            u = _positive([(b - a) / dist(p, q) for a, b in zip(p, q, strict=True)])
            v = cross(n, u)
            axes = [u, v, n]
            limits = [
                [sumprod(axis, r) for f in ends for r in f["outer_points_mm"]]
                for axis in axes
            ]
            size = [round(max(v) - min(v), 6) for v in limits]
            origin = [sumprod(a, [min(v) for v in limits]) for a in zip(*axes)]
            frame = {"axes": axes, "origin": origin}
            loops = [
                [
                    [round(t, 6) for t in local(frame, p)[:2]]
                    for p in f["outer_points_mm"]
                ]
                for f in ends
            ]
            if min(size) <= 0 or sorted(loops[0]) != sorted(loops[1]):
                continue
            frame["loop"] = loops[0]
            candidates.append(
                ((round(size[0] * size[1], 4), -size[0], -abs(u[0])), frame, size)
            )
        if candidates:
            _, frame, size = min(candidates, key=lambda row: row[0])
            return frame, size
        return
    b = max((pts[1], pts[-1]), key=lambda p: dist(p, pts[0]))
    x = [v - u for u, v in zip(pts[0], b, strict=True)]
    if hypot(*x) < 1e-6:
        return
    y = cross(n, _positive(x))
    axes = [cross(y, n), y, n]
    points = [p for f in ends for p in f["outer_points_mm"]]
    limits = [[sumprod(axis, p) for p in points] for axis in axes]
    lo = [min(v) for v in limits]
    size = [round(max(v) - min(v), 6) for v in limits]
    if min(size) <= 0:
        return
    frame = {"axes": axes, "origin": [sumprod(a, lo) for a in zip(*axes)]}
    corners = [
        world(frame, x, y, z)
        for x in (0, size[0])
        for y in (0, size[1])
        for z in (0, size[2])
    ]
    if any(min(dist(c, p) for p in points) > 1e-5 for c in corners):
        return
    return frame, size


def features(step, solid):
    """Reduce only complete circular walls and paired semicircles to local evidence."""
    faces = step["topology"]["faces"]
    cylinders = [f for f in faces if f["kind"] == "cylinder"]
    if not cylinders or any(
        f["kind"] not in ("cylinder", "plane", "cone") for f in faces
    ):
        return
    result = stock(faces, cylinders[0]["axis"])
    if not result:
        return
    frame, size = result
    n = frame["axes"][2]
    planes = {
        f["id"]: f
        for f in faces
        if f["kind"] == "plane" and abs(sumprod(n, f["normal"])) < 1e-7
    }
    groups = {}
    for f in cylinders:
        if not f["inward"] or abs(sumprod(n, f["axis"])) < 1 - 1e-9:
            return
        a, b = [local(frame, p) for p in f["rim_centers_mm"]]
        key = tuple(
            round(v, 6) for v in (*a[:2], f["diameter_mm"], *sorted((a[2], b[2])))
        )
        groups.setdefault(key, []).append(f)
    walls, ends = [], {}
    for (x, y, d, lo, hi), patches in groups.items():
        angle = sum(f["span_rad"] for f in patches)
        area = sum(f["area_mm2"] for f in patches)
        if abs(area - angle * d / 2 * (hi - lo)) > 1e-4:
            return
        if abs(angle - 2 * pi) < 1e-6:
            walls.append(
                {
                    "center": [x, y, lo],
                    "diameter_mm": d,
                    "bounds_mm": [x - d / 2, y - d / 2, lo, x + d / 2, y + d / 2, hi],
                    "full": True,
                }
            )
        elif abs(angle - pi) < 1e-6 and lo == 0 and hi == size[2]:
            sides = tuple(
                sorted({k for f in patches for k in f["neighbors"] if k in planes})
            )
            if len(sides) != 2:
                return
            ends.setdefault(sides, []).append(([x, y], d, [f["id"] for f in patches]))
        else:
            return
    slots = []
    for sides, pair in ends.items():
        if len(pair) != 2:
            return
        (a, width, ids), (b, d, other) = sorted(pair)
        if d != width or dist(a, b) < 1e-5:
            return
        p, q = (planes[k] for k in sides)
        if sumprod(p["normal"], q["normal"]) > -1 + 1e-9:
            return
        for f in (p, q):
            for x, y in (a, b):
                offset = sumprod(f["normal"], world(frame, x, y, 0)) - sumprod(
                    f["normal"], f["location_mm"]
                )
                if abs(offset - width / 2) > 1e-5:
                    return
        slots.append(
            {"a": a, "b": b, "width": width, "faces": sorted([*sides, *ids, *other])}
        )
    holes = [
        dict(
            h,
            cbore=dict(h["cbore"]) if h.get("cbore") else None,
            location=local(frame, h["location"]),
            axis=[sumprod(v, h["axis"]) for v in frame["axes"]],
        )
        for h in solid["holes"]
    ]
    if not mouth_chamfers(faces, frame, size[2], holes, walls):
        return
    return (
        frame,
        size,
        walls,
        holes,
        sorted(slots, key=lambda s: (s["a"][1], s["a"][0])),
    )


def mouth_chamfers(faces, frame, t, holes, walls):
    """Match complete 45 degree entry cones to their adjoining cylinders.

    Quiddity starts each hole at the cylindrical rim. Extend its virtual
    stock cut to the face, retaining the measured cone legs separately.
    """
    cones = {}
    for f in faces:
        if f["kind"] != "cone":
            continue
        if (
            not f["inward"]
            or abs(f["semi_angle_deg"] - 45) > 1e-6
            or abs(sumprod(f["axis"], frame["axes"][2])) < 1 - 1e-9
        ):
            return False
        (r, a), (s, b) = sorted(
            zip(f["end_radii_mm"], f["rim_centers_mm"], strict=True)
        )
        x, y, z = local(frame, a)
        end = round(local(frame, b)[2], 6)
        if end not in (0, t) or r <= 0 or abs(abs(z - end) - (s - r)) > 1e-6:
            return False
        key = tuple(round(v, 6) for v in (x, y, 2 * r, z, end))
        cones[key] = cones.get(key, 0) + f["span_rad"]
    for (x, y, d, z, end), angle in cones.items():
        if abs(angle - 2 * pi) > 1e-6:
            return False
        candidates = [h for h in holes if dist(h["location"][:2], [x, y]) < 1e-5]
        if len(candidates) != 1:
            return False
        h = candidates[0]
        if (
            h["axis"][2] > 0
            or h["bottom"] != "through"
            or h["spotface"]
            or (not end and h["cbore"])
        ):
            return False
        segment = h["cbore"] or h
        leg = round(abs(end - z), 6)
        if abs(d - segment["diameter"]) > 1e-5 or leg <= 0 or leg != round(leg, 3):
            return False
        idx = 5 if end else 2
        targets = [
            w
            for w in walls
            if dist(w["center"][:2], [x, y]) < 1e-5
            and w["diameter_mm"] == d
            and w["bounds_mm"][idx] == z
        ]
        if len(targets) != 1 or (end and abs(h["location"][2] - z) > 1e-5):
            return False
        targets[0]["bounds_mm"][idx] = end
        segment["depth"] += leg
        if end:
            h["location"][2] = end
        h.setdefault("bevel", {})["top" if end else "bottom"] = leg
    return True
