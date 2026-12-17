"""Turned stock with equal end chamfers and a countersink or a drill point."""

from math import dist, isfinite, pi, radians, sumprod, tan

from . import block
from .turning import cross, offset

KIND = "nx75-axial-section"


def scale(v):
    return next(
        (
            d
            for d in (0.1, 0.2, 0.5, 1, 2, 5, 10)
            if 12 <= v["OUTER_D"] / d <= 132
            and 12 <= v["LENGTH"] / d <= 172
            and v["BORE_D"] / d >= 4
        ),
        None,
    )


def recognize(step):
    if step.get("measurement_version") != 6 or not step.get("closed_solid"):
        return
    faces = step["topology"]["faces"]
    ends = [f for f in faces if f["kind"] == "plane"]
    if len(ends) != 2 or any(
        f["kind"] not in ("plane", "cone", "cylinder") for f in faces
    ):
        return
    # Identify the entrance by the larger rim of the single internal cone.
    inside = [f for f in faces if f["kind"] == "cone" and f["inward"]]
    if not inside:
        return
    first = inside[0]
    r, s = first["end_radii_mm"]
    n = [x if s > r else -x for x in first["axis"]]
    start = first["rim_centers_mm"][0]
    ends.sort(key=lambda e: sumprod(n, e["location_mm"]))
    if any(
        abs(sumprod(n, e["normal"]) - sign) > 1e-7
        for e, sign in zip(ends, (-1, 1), strict=True)
    ):
        return
    lo, hi = [sumprod(n, e["location_mm"]) for e in ends]
    origin = offset(start, n, lo - sumprod(n, start))
    length = round(hi - lo, 6)
    profiles = {}
    for f in faces:
        if f["kind"] == "plane":
            continue
        i, j = f["rim_centers_mm"]
        a, b = [sumprod(n, p) - lo for p in (i, j)]
        if any(dist(p, offset(origin, n, v)) > 1e-6 for p, v in ((i, a), (j, b))):
            return
        c, d = f["end_radii_mm"] if f["kind"] == "cone" else [f["radius_mm"]] * 2
        if a > b:
            a, b, c, d = b, a, d, c
        key = (f["inward"], f["kind"], *(round(v, 7) for v in (a, b, c, d)))
        profiles.setdefault(key, []).append(f)
    if len(profiles) != 5:
        return
    for (_, _, a, b, c, d), patches in profiles.items():
        if (
            abs(sum(p["span_rad"] for p in patches) - 2 * pi) > 1e-6
            or abs(
                sum(p["area_mm2"] for p in patches)
                - pi * (c + d) * dist((a, c), (b, d))
            )
            > 1e-4
        ):
            return
    outer = sorted(k[2:] for k in profiles if not k[0])
    inner = sorted(k[2:] for k in profiles if k[0])
    if len(outer) != 3 or len(inner) != 2:
        return
    _, ch, _, radius = outer[0]
    far = round(length - ch, 7)
    small = round(radius - ch, 7)
    if not (0 < ch < min(radius, length / 2)) or outer != [
        (0, ch, small, radius),
        (ch, far, radius, radius),
        (far, length, radius, small),
    ]:
        return
    (a, b, c, d), (e, g, h, i) = inner
    angle = round(2 * first["semi_angle_deg"], 6)
    if not (
        0 < angle < 180 and b == e and g == length and d == h and d > 0 and i < small
    ):
        return
    v = {"LENGTH": length, "OUTER_D": 2 * radius, "CHAMFER": ch, "BORE_D": 2 * d}
    if c == 0 and a > 0 and i == d:
        v["DEPTH"] = round(length - b, 6)
    elif a == 0 and c == d and i > d:
        v["MOUTH_D"] = i * 2
    else:
        return
    if not scale(v) or any(abs(x - round(x, 3)) > 1e-7 for x in [angle, *v.values()]):
        return
    return {"origin": origin, "axis": n, "angle": angle, "values": v}


def angle_text(spec):
    msg = (
        "锥形沉孔，通孔，锥角"
        if "MOUTH_D" in spec["values"]
        else "孔深按圆柱段计，孔底钻尖角"
    )
    return msg + f" {spec['angle']:g} 度。两端外圆倒角相同，均为 45 度。"


def decode(spec, dimensions, notes):
    values = {d["id"]: round(d["actual_mm"], d["decimal_places"]) for d in dimensions}
    if (
        len(values) != len(dimensions)
        or values.keys() != spec["values"].keys()
        or any(not isfinite(x) or x <= 0 for x in values.values())
        or [n["text"] for n in notes if n["id"] == "R02_ANGLE"] != [[angle_text(spec)]]
    ):
        raise ValueError("Incomplete axial dimensions or angle instruction")
    return dict(spec, values=values)


def anchors(spec):
    v = spec["values"]
    l, c, d, h = v["LENGTH"], v["CHAMFER"], v["OUTER_D"], v["BORE_D"]
    end = d - 2 * c
    result = {
        "LENGTH": [(0, end), (l, end)],
        "CHAMFER": [(l - c, d), (l, end)],
        "OUTER_D": [(l - c, d)],
    }
    if "DEPTH" in v:
        result.update(BORE_D=[(l, h)], DEPTH=[(l - v["DEPTH"], h), (l, h)])
    else:
        slope = tan(radians(spec["angle"] / 2))
        m = v["MOUTH_D"]
        result.update(BORE_D=[(l - (m - h) / (2 * slope), h)], MOUTH_D=[(l, m)])
    return result


def plan(step, spec, bodies):
    v = spec["values"]
    axis = spec["axis"]
    vec = [0, 0, 0]
    vec[min(range(3), key=lambda j: abs(axis[j]))] = 1
    y = cross(axis, vec)
    x = cross(y, axis)
    den = scale(v)
    l = v["LENGTH"]
    w = v["OUTER_D"] / den
    u, top, cut = 158, 329, 172
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"

    def center(z):
        return offset(spec["origin"], axis, z)

    def rim(z, d):
        return block.bind(bodies, center(z), d / 2)

    views = [
        {
            "id": "FRONT",
            "kind": "base",
            "matrix": x + y + axis,
            "x_mm": u,
            "y_mm": top,
            "scale_denominator": den,
            "calibration_model_mm": center(l / 2),
        },
        dict(
            id="A",
            kind="section",
            parent="FRONT",
            cut_direction=[1, 0, 0],
            arrow_direction=[0, 1, 0],
            section_caption=True,
            x_mm=u,
            y_mm=cut,
            scale_denominator=den,
            **rim(l, v["OUTER_D"] - 2 * v["CHAMFER"]),
        ),
    ]
    dims = []
    for k, points in anchors(spec).items():
        if len(points) == 1:
            z, d = points[0]
            sx, sy = {"OUTER_D": (-1, 1), "BORE_D": (1, -1), "MOUTH_D": (1, 1)}[k]
            dims.append(
                block.dimension(
                    k,
                    "FRONT",
                    "diameter",
                    d,
                    rim(z, d),
                    u + sx * (w / 2 + 21),
                    top + sy * (w / 2 + (48 if w < 36 else 11)),
                    single_leader=True,
                    target_model_mm=offset(center(z), y, d / 2),
                )
            )
        else:
            p, q = points
            sx = {
                "LENGTH": w / 2 + 39,
                "CHAMFER": -max(41, w / 2 + 19),
                "DEPTH": w / 2 + 18,
            }[k]
            sy = cut + (p[0] + q[0] - l) / (2 * den)
            if k == "CHAMFER":
                sy += 18
            dims.append(
                block.dimension(
                    k,
                    "A",
                    "vertical",
                    v[k],
                    rim(*p),
                    u + sx,
                    sy,
                    rim(*q),
                    **({"before_text": "2X C"} if k == "CHAMFER" else {}),
                )
            )
    notes = []
    for key, text, xx, yy in [
        ("ANGLE", angle_text(spec), 32, 55),
        ("CONFIRM", "内孔与外圆同轴。", 32, 37),
        ("UNIT", "第一角法    单位 mm", 32, 18),
        ("TITLE", "轴向孔回转件    零件图", 205, 55),
        ("ID", step["source_sha256"][:12], 205, 37),
        ("SCALE", "A3    比例 " + ratio + "    共 1 张", 205, 18),
    ]:
        notes.append(
            {
                "id": "R02_" + key,
                "text": [text],
                "x_mm": xx,
                "y_mm": yy,
                "height_mm": 3.5,
            }
        )
    lines = [
        [[25, 5], [292, 5]],
        [[292, 5], [292, 415]],
        [[292, 415], [25, 415]],
        [[25, 415], [25, 5]],
        [[25, 67], [292, 67]],
        [[196, 5], [196, 67]],
    ]
    axes = [
        [[u - w / 2 - 5, top], [u + w / 2 + 5, top]],
        [[u, top - w / 2 - 5], [u, top + w / 2 + 5]],
        [[u, cut - l / den / 2 - 5], [u, cut + l / den / 2 + 5]],
    ]
    return {
        "name": "AXIAL",
        "width_mm": 297,
        "height_mm": 420,
        "scale_denominator": den,
        "projection": "first",
        "line_group_mm": [0.5, 0.25],
        "views": views,
        "dimensions": dims,
        "center_lines_mm": axes,
        "notes": notes,
        "frame": {
            "lines_mm": lines,
            "notes": [],
            "margins_mm": {"left": 25, "right": 5, "bottom": 5, "top": 5},
            "titleblock_mm": [196, 5, 292, 67],
        },
    }
