"""Coaxial full-rim stock. All lengths are measured along the cylinder axis."""

from itertools import accumulate, pairwise
from math import dist, hypot, pi, sumprod

from . import block

KIND = "nx75-stepped-shaft"


def offset(p, direction, distance):
    return [x + y * distance for x, y in zip(p, direction, strict=True)]


def recognize(step):
    walls = step.get("cylinders", [])
    if (
        not step.get("closed_solid")
        or len(walls) < 2
        or not all(w["seam_mm"] for w in walls)
    ):
        return
    axis = walls[0]["axis"]
    if axis[max(range(3), key=lambda i: abs(axis[i]))] < 0:
        axis = [-v for v in axis]
    origin = min(
        (p for w in walls for p in w["rim_centers_mm"]), key=lambda p: sumprod(p, axis)
    )
    inside, outside = [], []
    for w in walls:
        span = []
        for p in w["rim_centers_mm"]:
            s = sumprod(p, axis) - sumprod(origin, axis)
            if dist(offset(origin, axis, s), p) > 1e-6:
                return
            span.append(round(s, 6))
        (inside if w["inward"] else outside).append(
            (*sorted(span), round(w["diameter_mm"], 6))
        )
    outside.sort()
    if not outside or outside[0][0] or len(inside) > 1:
        return
    if any(a[1] != b[0] or a[2] == b[2] for a, b in pairwise(outside)):
        return
    lengths = [round(b - a, 6) for a, b, _ in outside]
    dias = [d for _, _, d in outside]
    bore = 0
    if inside:
        a, b, bore = inside[0]
        if a or b != outside[-1][1] or bore >= min(dias):
            return
    # Each shoulder must be visible on at least one end projection.
    if any(
        d <= max(dias[:i], default=0) and d <= max(dias[i + 1 :], default=0)
        for i, d in enumerate(dias)
    ):
        return
    volume = (
        pi
        / 4
        * sum((d * d - bore * bore) * l for l, d in zip(lengths, dias, strict=True))
    )
    if abs(step["volume_sum_mm3"] - volume) > 1e-4:
        return
    spec = {
        "origin": origin,
        "axis": axis,
        "lengths": lengths,
        "diameters": dias,
        "bore": bore,
    }
    if any(v <= 0 or not block.near(round(v, 3), v) for v in values(spec).values()):
        return
    peak = dias.index(max(dias))
    if scale(spec) and peak + 1 + bool(bore) <= 5 and len(dias) - peak - 1 <= 5:
        return spec


def values(spec):
    vals = {f"J{i}_L": v for i, v in enumerate(spec["lengths"], 1)}
    vals.update({f"J{i}_D": v for i, v in enumerate(spec["diameters"], 1)})
    if spec["bore"]:
        vals["AXIAL_BORE"] = spec["bore"]
    return vals


def decode(spec, dims):
    """Reuse only the rigid placement and number of axial stations."""
    d = {r["id"]: round(r["actual_mm"], r["decimal_places"]) for r in dims}
    if d.keys() != values(spec).keys() or len(d) != len(dims):
        raise ValueError("Incomplete journal dimensions")
    inds = range(1, len(spec["lengths"]) + 1)
    return {
        "axis": spec["axis"],
        "origin": spec["origin"],
        "lengths": [d[f"J{i}_L"] for i in inds],
        "diameters": [d[f"J{i}_D"] for i in inds],
        "bore": d.get("AXIAL_BORE", 0),
    }


def scale(spec):
    d = max(spec["diameters"])
    dims = spec["diameters"] + ([spec["bore"]] if spec["bore"] else [])
    return next(
        (
            n
            for n in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100)
            if (sum(spec["lengths"]) + 2 * d) / n <= 274
            and d / n <= 92
            and min(spec["lengths"]) / n >= 14
            and min(dims) / n >= 6
            and len(dims) <= 9
        ),
        None,
    )


def cross(a, b):
    c = [a[i - 2] * b[i - 1] - a[i - 1] * b[i - 2] for i in range(3)]
    return [v / hypot(*c) for v in c]


def plan(step, spec, bodies):
    axis = spec["axis"]
    vec = [0, 0, 0]
    vec[min(range(3), key=lambda i: abs(axis[i]))] = 1
    normal = cross(axis, vec)
    up = cross(normal, axis)
    stations = list(accumulate(spec["lengths"], initial=0))
    points = [offset(spec["origin"], axis, s) for s in stations]
    mid = offset(points[0], axis, stations[-1] / 2)
    den = scale(spec)
    dias = spec["diameters"]
    length = stations[-1] / den
    rad = max(dias) / (2 * den)
    u, v = 220, 179
    delta = length / 2 + rad + 32
    views = []
    lines = [[[u - length / 2 - 5, v], [u + length / 2 + 5, v]]]
    for name, px, a, c in (
        ("FRONT", u, axis, normal),
        ("RIGHT", u - delta, [-x for x in normal], axis),
        ("LEFT", u + delta, normal, [-x for x in axis]),
    ):
        views.append(
            {
                "id": name,
                "kind": "base",
                "x_mm": px,
                "y_mm": v,
                "matrix": [*a, *up, *c],
                "calibration_model_mm": mid,
                "scale_denominator": den,
            }
        )
        if name != "FRONT":
            lines.extend(
                [
                    [[px - rad - 4, v], [px + rad + 4, v]],
                    [[px, v - rad - 4], [px, v + rad + 4]],
                ]
            )
    dims = []

    def edge(i, d):
        return block.bind(bodies, points[i], d / 2)

    for i, (l, d) in enumerate(zip(spec["lengths"], dias, strict=True)):
        dims.append(
            block.dimension(
                f"J{i + 1}_L",
                "FRONT",
                "horizontal",
                l,
                edge(i, d),
                u - length / 2 + (stations[i] + l / 2) / den,
                v + rad + 20,
                edge(i + 1, d),
            )
        )

    def diameter(key, i, d, sign, slot):
        p = points[i]
        # The two end views look in opposite directions, in first-angle order.
        dx, dy = [(1, 1), (-1, -1), (-1, 1), (1, -1), (0.5, 1)][slot]
        px = u + sign * delta
        dims.append(
            block.dimension(
                key,
                "LEFT" if sign > 0 else "RIGHT",
                "diameter",
                d,
                edge(i, d),
                px + dx * (rad + 12),
                v + dy * (rad + 18 + 12 * (slot == 4)),
                target_model_mm=offset(p, up, d / 2),
                single_leader=True,
                **({"nominal_extent": "through"} if key == "AXIAL_BORE" else {}),
            )
        )

    if spec["bore"]:
        diameter("AXIAL_BORE", 0, spec["bore"], 1, 0)
    count = {1: int(bool(spec["bore"])), -1: 0}
    for i, d in enumerate(dias):
        side = 1 if d > max(dias[:i], default=0) else -1
        diameter(f"J{i + 1}_D", i if side > 0 else i + 1, d, side, count[side])
        count[side] += 1
    notes = []
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"
    for key, text, x, y in (
        ("RULE", "各轴段同轴，台肩端面垂直于轴线。", 35, 54),
        ("CONFIRM", "材料、配合、公差及表面要求待确认。未放行制造。", 35, 38),
        ("UNIT", "第一角法    单位 mm", 35, 21),
        ("TITLE", "阶梯轴    零件图", 260, 54),
        ("ID", step["source_sha256"][:12], 260, 38),
        ("SCALE", "A3    比例 " + ratio + "    共 1 张", 260, 21),
    ):
        notes.append(
            {"id": "R02_" + key, "text": [text], "x_mm": x, "y_mm": y, "height_mm": 3.5}
        )
    frame = [
        [[25, 5], [415, 5]],
        [[415, 5], [415, 292]],
        [[415, 292], [25, 292]],
        [[25, 292], [25, 5]],
        [[25, 67], [415, 67]],
        [[248, 5], [248, 67]],
    ]
    return {
        "name": "SHAFT",
        "width_mm": 420,
        "height_mm": 297,
        "scale_denominator": den,
        "projection": "first",
        "line_group_mm": [0.5, 0.25],
        "views": views,
        "dimensions": dims,
        "center_lines_mm": lines,
        "notes": notes,
        "frame": {
            "lines_mm": frame,
            "notes": [],
            "margins_mm": {"left": 25, "right": 5, "bottom": 5, "top": 5},
            "titleblock_mm": [248, 5, 415, 67],
        },
    }
