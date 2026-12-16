"""Recover a polygonal extrusion in its own drawing frame. No world-axis assumptions."""

from itertools import pairwise
from math import dist, pi, sumprod

from . import block
from .turning import cross, offset

KIND = "nx75-polygon-prism"


def world(spec, x, y, z):
    p = spec["origin"]
    for a, n in zip(spec["axes"], (x, y, z), strict=True):
        p = offset(p, a, n)
    return p


def recognize(step):
    if not step.get("closed_solid") or not step.get("support_vertices_mm"):
        return
    faces = step["topology"]["faces"]
    caps = sorted(
        [
            f
            for f in faces
            if f["kind"] == "plane"
            and f["outer_linear"]
            and len(f["outer_points_mm"]) >= 3
        ],
        key=lambda f: -f["area_mm2"],
    )
    walls = step.get("cylinders", [])
    for front in caps:
        pts = front["outer_points_mm"]
        if len(pts) <= 4 and len(walls) < 3:
            continue
        n = front["normal"]
        if len(faces) != len(pts) + 2 + len(walls) or any(
            not w["inward"]
            or not w["seam_mm"]
            or abs(sumprod(w["axis"], n)) < 0.9999999
            for w in walls
        ):
            continue
        cap = sumprod(pts[0], n)
        bottom = min(sumprod(n, p) for p in step["support_vertices_mm"])
        t = round(cap - bottom, 6)
        if t <= 0 or any(abs(dist(*w["rim_centers_mm"]) - t) > 1e-5 for w in walls):
            continue
        if not any(
            sumprod(c["normal"], n) < -0.9999999
            and abs(sumprod(c["location_mm"], n) - bottom) < 1e-5
            and abs(c["area_mm2"] - front["area_mm2"]) < 1e-4
            for c in caps
        ):
            continue
        a, b = max(pairwise(pts + [pts[0]]), key=lambda edge: dist(*edge))
        u = [(y - x) / dist(a, b) for x, y in zip(a, b, strict=True)]
        v = cross(n, u)
        axes = [u, v, n]
        org = [min(sumprod(e, p) for p in pts) for e in axes[:2]] + [bottom]
        origin = [sumprod(org, c) for c in zip(*axes, strict=True)]

        def xy(p, axes=axes, org=org):
            return [
                round(sumprod(p, axis) - o, 6)
                for axis, o in zip(axes[:2], org[:2], strict=True)
            ]

        loop = list(map(xy, pts))
        bores = sorted([*xy(w["center"]), round(w["diameter_mm"], 6)] for w in walls)
        area = (
            abs(sum(x * b - y * a for (x, y), (a, b) in pairwise(loop + [loop[0]]))) / 2
        )
        volume = t * (area - pi / 4 * sum(b[2] ** 2 for b in bores))
        spec = {
            "origin": origin,
            "axes": axes,
            "loop": loop,
            "thickness": t,
            "bores": bores,
        }
        if abs(volume - step["volume_sum_mm3"]) < 1e-4 and scale(spec):
            return spec


def coords(spec):
    return [sorted({p[i] for p in spec["loop"] + spec["bores"]}) for i in range(2)]


def values(spec):
    vals = {"THICKNESS": spec["thickness"]}
    for axis, arr in zip("UV", coords(spec), strict=True):
        vals.update({f"{axis}_{i}": b - a for i, (a, b) in enumerate(pairwise(arr), 1)})
    vals.update({f"P{i}_D": b[2] for i, b in enumerate(spec["bores"], 1)})
    return vals


def scale(spec):
    x, y = coords(spec)
    vals = values(spec)
    if any(abs(d - round(d, 3)) > 1e-7 for d in vals.values()):
        return
    return next(
        (
            den
            for den in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50)
            if x[-1] / den <= 270
            and (y[-1] + spec["thickness"]) / den <= 127
            and min(v / den for k, v in vals.items() if k[0] in "UV") >= 13
            and min(vals.values()) / den >= 3
        ),
        None,
    )


def decode(spec, readback):
    d = {r["id"]: round(r["actual_mm"], r["decimal_places"]) for r in readback}
    if d.keys() != values(spec).keys() or len(d) != len(readback):
        raise ValueError("Missing profile measurement")
    mapping = []
    for axis, arr in zip("UV", coords(spec), strict=True):
        row = {arr[0]: 0}
        for i, (a, b) in enumerate(pairwise(arr), 1):
            row[b] = row[a] + d[f"{axis}_{i}"]
        mapping.append(row)

    def xy(p):
        return [mapping[i][p[i]] for i in range(2)]

    return {
        "origin": spec["origin"],
        "axes": spec["axes"],
        "thickness": d["THICKNESS"],
        "loop": list(map(xy, spec["loop"])),
        "bores": [[*xy(p), d[f"P{i}_D"]] for i, p in enumerate(spec["bores"], 1)],
    }


def plan(step, spec, bodies):
    den = scale(spec)
    x, y = coords(spec)
    w, h, t = x[-1], y[-1], spec["thickness"]
    u, v, n = spec["axes"]
    cx = 220
    base = 181 + (t / den + 38) / 2
    low = base - (h + t) / (2 * den) - 38
    left = cx - w / (2 * den)
    bottom = base - h / (2 * den)
    views = []
    for key, cy, matrix in (
        ("FRONT", base, [*u, *v, *n]),
        ("TOP", low, [*u, *[-a for a in n], *v]),
    ):
        views.append(
            {
                "id": key,
                "kind": "base",
                "matrix": matrix,
                "calibration_model_mm": world(spec, w / 2, h / 2, t / 2),
                "x_mm": cx,
                "y_mm": cy,
                "scale_denominator": den,
            }
        )
    dims = []
    anchors = {
        (a, b): block.bind(bodies, world(spec, a, b, t)) for a, b in spec["loop"]
    }
    marks = []
    for i, (a, b, d) in enumerate(spec["bores"], 1):
        center = world(spec, a, b, t)
        anchor = block.bind(bodies, center, d / 2)
        anchors[a, b] = anchor
        marks.append(
            {
                "id": f"C{i}",
                "view_id": "FRONT",
                "center_model_mm": center,
                "half_length_mm": d / (2 * den) + 2,
            }
        )
        dims.append(
            block.dimension(
                f"P{i}_D",
                "FRONT",
                "diameter",
                d,
                anchor,
                left + a / den + (-15 if a < w / 2 else 15),
                bottom + b / den + (-21 if b < h / 2 else 16),
                target_model_mm=offset(center, u, d / 2),
                single_leader=True,
            )
        )
    axes = []
    for j, (axis, arr) in enumerate(zip("UV", (x, y), strict=True)):
        # Carry a common centre line to every co-ordinate shared with a
        # contour vertex, so one dimension locates every aligned hole.
        for z in arr:
            centers = [p for p in spec["bores"] if p[j] == z]
            shared = [p[1 - j] for p in anchors if p[j] == z]
            if not centers or len(shared) < 2:
                continue
            lo, hi = min(shared), max(shared)
            axes.append(
                [
                    [left + a / den, bottom + b / den]
                    for a, b in ([(lo, z), (hi, z)] if j else [(z, lo), (z, hi)])
                ]
            )

        def pick(z, j=j):
            candidates = [p for p in anchors if p[j] == z]
            return anchors[min(candidates) if j else max(candidates)]

        for i, (a, b) in enumerate(pairwise(arr), 1):
            px, py = (
                (left - 16, bottom + (a + b) / (2 * den))
                if j
                else (left + (a + b) / (2 * den), bottom + h / den + 16)
            )
            dims.append(
                block.dimension(
                    f"{axis}_{i}",
                    "FRONT",
                    "vertical" if j else "horizontal",
                    b - a,
                    pick(a),
                    px,
                    py,
                    pick(b),
                )
            )
    a, b = max(spec["loop"])
    dims.append(
        block.dimension(
            "THICKNESS",
            "TOP",
            "vertical",
            t,
            anchors[a, b],
            left + w / den + 16,
            low,
            block.bind(bodies, world(spec, a, b, 0)),
        )
    )
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"
    notes = []
    for key, text, px, py in (
        ("TITLE", "异形板    零件图", 258, 53),
        ("ID", step["source_sha256"][:12], 258, 37),
        ("SCALE", "A3    比例 " + ratio + "    共 1 张", 258, 20),
        (
            "RULE",
            "板厚均匀，轮廓各侧面与板面垂直。" + ("圆孔均贯通。" if marks else ""),
            35,
            53,
        ),
        ("CHECK", "材料、公差及表面要求待确认。未放行制造。", 35, 37),
        ("UNIT", "第一角法    单位 mm", 35, 20),
    ):
        notes.append(
            {
                "id": "R02_" + key,
                "text": [text],
                "x_mm": px,
                "y_mm": py,
                "height_mm": 3.5,
            }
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
        "name": "PROFILE",
        "width_mm": 420,
        "height_mm": 297,
        "scale_denominator": den,
        "projection": "first",
        "line_group_mm": [0.5, 0.25],
        "views": views,
        "dimensions": dims,
        "center_marks": marks,
        "center_lines_mm": axes,
        "notes": notes,
        "frame": {
            "lines_mm": frame,
            "notes": [],
            "margins_mm": {"left": 25, "right": 5, "bottom": 5, "top": 5},
            "titleblock_mm": [248, 5, 415, 67],
        },
    }
