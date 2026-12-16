"""Single A2 sheet for the measured mirror-symmetric two-strip spline clamp."""

from itertools import pairwise
from math import dist

SOURCE = "851e647fc4f888a5aba0f242a07c3a9f0366c590f53ff3f9819d84c671d29fe3"


def candidate(step):
    """Cheap prefilter for two equal-width strips mirrored across the XY plane."""
    boxes = step.get("body_bounds_mm", [])
    if len(boxes) != 2:
        return False
    a, b = sorted(boxes, key=lambda p: p[2])
    return (
        a[5] < 0 < b[2]
        and abs(a[1] + a[4]) < 0.001
        and dist(a, [b[0], b[1], -b[5], b[3], b[4], -b[2]]) < 0.001
        and a[3] - a[0] > 5 * (a[4] - a[1])
    )


def fits(p):
    """Limits imposed by the sheet, the 2:1 seat and the 10:1 end detail."""
    rows = p["stations"]
    return (
        2 <= len(rows) <= 10
        and 500 <= p["length"] <= 1760
        and 45 <= p["width"] <= 75
        and 40 <= p["height"] <= 60
        and 2 <= p["thickness"] <= 4.8
        and 0.08 <= p["gap"] <= 0.5
        and p["min_gap"] > 0
        and p["first"] >= 60
        and p["last"] >= 50
        and all(b[0] - a[0] >= 85 for a, b in pairwise(rows))
        and all(abs(x - u) < 3 and 17 <= z < v for x, z, u, v in rows)
        and all(abs(x - round(x, 3)) < 1e-7 for x in values(p).values())
    )


def values(p):
    return {key.upper(): p[key] for key in ("length", "width", "thickness", "gap")}


def direct_values(p):
    stations = p["stations"]
    result = values(p)
    result.update(
        FIRST=stations[0][0],
        INNER=2 * stations[0][1],
        HEIGHT=p["height"],
        MIN_CLEAR=p["min_gap"],
    )
    for i, (a, b) in enumerate(pairwise(stations), 1):
        result[f"PITCH_{i}"] = b[0] - a[0]
    return result


def plan(p, bodies):
    lines, notes, axes = [], [], []
    start, length = p["start_x"], p["length"]
    half, gap = p["width"] / 2, p["gap"] / 2
    outer = gap + p["thickness"]
    left = 245 - length / 10

    def line(x, y, u, v):
        lines.append([[x, y], [u, v]])

    def note(key, text, x, y, h=3.5):
        notes.append(
            {"id": "R02_" + key, "text": [text], "x_mm": x, "y_mm": y, "height_mm": h}
        )

    for a, b in zip(
        [(25, 5), (589, 5), (589, 415), (25, 415)],
        [(589, 5), (589, 415), (25, 415), (25, 5)],
        strict=True,
    ):
        line(*a, *b)

    def base(key, x, y, den, matrix):
        return {
            "id": key,
            "kind": "base",
            "matrix": matrix,
            "orientation": "front",
            "x_mm": x,
            "y_mm": y,
            "scale_denominator": den,
            "calibration_model_mm": [start + length / 2, 0, 0],
        }

    views = [
        base("FRONT", 245, 360, 5, [1, 0, 0, 0, 0, 1, 0, -1, 0]),
        base("TOP", 245, 307, 5, [1, 0, 0, 0, 1, 0, 0, 0, 1]),
        base("LEFT", 506, 338, 1, [0, -1, 0, 0, 0, 1, -1, 0, 0]),
        {
            "id": "SEAT",
            "kind": "detail",
            "parent": "FRONT",
            "center_model_mm": [start + p["first"], 0, 0],
            "boundary_model_mm": [start + p["first"] + 37, 0, 0],
            "x_mm": 138,
            "y_mm": 169,
            "scale_denominator": 0.5,
        },
        {
            "id": "END",
            "kind": "detail",
            "parent": "FRONT",
            "center_model_mm": [start, 0, 0],
            "boundary_model_mm": [start + 6, 0, 0],
            "x_mm": 337,
            "y_mm": 169,
            "scale_denominator": 0.1,
        },
        {
            "id": "CLEAR",
            "kind": "detail",
            "parent": "FRONT",
            "center_model_mm": [start + p["min_x"], 0, 0],
            "boundary_model_mm": [start + p["min_x"] + 1.2, 0, 0],
            "x_mm": 501,
            "y_mm": 169,
            "scale_denominator": 0.02,
        },
    ]

    def anchor(point):
        for body in bodies:
            for e in body["edges"]:
                if (
                    e["kind"] == "Linear"
                    and min(dist(e[k], point) for k in ("a", "b")) < 0.001
                ):
                    return {
                        "body_index": body["body_index"],
                        "edge_index": e["index"],
                        "edge_journal_id": e["journal_id"],
                        "model_point": point,
                    }
        raise ValueError(f"No native edge endpoint at {point}")

    dims = []

    def dim(key, view, kind, a, b, x, y, places=0):
        a, b = anchor(a), anchor(b)
        nominal = values(p)[key]
        places = next(
            n for n in range(places, 4) if abs(nominal - round(nominal, n)) < 1e-7
        )
        dims.append(
            {
                "id": key,
                "view_id": view,
                "kind": kind,
                "body_index": a["body_index"],
                "edge_index": a["edge_index"],
                "a": a,
                "b": b,
                "expected_mm": values(p)[key],
                "decimal_places": places,
                "arrow_mm": 3,
                "x_mm": x,
                "y_mm": y,
                "text_height_mm": 3.5,
            }
        )

    corner = [start, -half, outer]
    rim = [start, -half, gap]
    dim(
        "LENGTH",
        "FRONT",
        "horizontal",
        corner,
        [start + length, -half, outer],
        245,
        402,
    )
    dim("WIDTH", "TOP", "vertical", corner, [start, half, outer], left - 21, 307)
    dim("THICKNESS", "END", "vertical", rim, corner, 321, 190)
    dim("GAP", "END", "vertical", [start, -half, -gap], rim, 304, 149, 2)

    def on_spline(x, z, level):
        hits = [
            (b, e)
            for b in bodies
            for e in b["edges"]
            if e["kind"] == "Spline"
            and any(dist(e[k], [start, -half, level]) < 0.001 for k in ("a", "b"))
        ]
        ((body, edge),) = hits
        return {
            "body_index": body["body_index"],
            "edge_index": edge["index"],
            "edge_journal_id": edge["journal_id"],
            "model_point": [start + x, -half, z],
        }

    def span(key, view, a, b, x, y):
        dims.append(
            {
                "id": key,
                "view_id": view,
                "kind": "horizontal" if view == "FRONT" else "vertical",
                "body_index": a["body_index"],
                "edge_index": a["edge_index"],
                "a": a,
                "b": b,
                "expected_mm": direct_values(p)[key],
                "decimal_places": 3,
                "axial_extrema": True,
                "arrow_mm": 3,
                "x_mm": x,
                "y_mm": y,
                "text_height_mm": 3.5,
            }
        )

    prev = on_spline(0, outer, outer)
    previous_x = 0
    for i, (x, z, *_) in enumerate(p["stations"]):
        u = left + x / 5
        axes.append([[u, 349], [u, 370]])
        peak = on_spline(x, z, gap)
        span(
            "FIRST" if i == 0 else f"PITCH_{i}",
            "FRONT",
            prev,
            peak,
            left + (previous_x + x) / 10,
            382,
        )
        prev, previous_x = peak, x
    for key, view, (x, z), level, u, v in [
        ("INNER", "SEAT", p["stations"][0][:2], gap, 138, 169),
        (
            "HEIGHT",
            "LEFT",
            max((r[2:] for r in p["stations"]), key=lambda a: a[1]),
            outer,
            555,
            338,
        ),
        ("MIN_CLEAR", "CLEAR", (p["min_x"], p["min_gap"] / 2), gap, 501, 193),
    ]:
        span(key, view, on_spline(x, -z, -level), on_spline(x, z, level), u, v)
    axes.extend(
        [
            [[left - 18, 360], [490 - left + 10, 360]],
            [[76, 169], [125, 169]],
            [[151, 169], [200, 169]],
            [[461, 338], [544, 338]],
        ]
    )
    note("FRONT", "主视图     1:5", 220, 338, 4)
    note("TOP", "俯视图     1:5", 219, 292, 4)
    note("LEFT", "左视图     1:1", 478, 296, 4)
    note("SEAT", "首管位内峰间距", 115, 88, 4)
    note("END", "左端厚度与装配间隙", 301, 88, 4)
    note("CLEAR", "两片最小净距", 480, 88, 4)
    line(36, 278, 578, 278)
    line(36, 75, 578, 75)
    note("RULE", "成形与装配", 38, 66, 5)
    for i, text in enumerate(
        [
            "1. 上、下夹片各一件。管位按上片内轮廓的峰点定位，首管位以左端面为基准。",
            "2. 纵截面采用三次样条，见随图 profile.dxf 中的原大轮廓。内外曲线两端分别以直线封闭。",
            "3. 按俯视图所注全宽对称拉伸，两片关于装配中面镜像，端面齐平。",
            "4. 曲线形状以随图原大轮廓为准。材料、成形公差与表面要求待确认。",
        ]
    ):
        note(f"N{i}", text, 38, 54 - 11 * i)
    line(360, 5, 360, 64)
    for y in [64, 38, 22]:
        line(360, y, 589, y)
    note("TITLE", "管夹    装配与成形轮廓", 368, 56, 6)
    number = (
        "910506.1.2.3.0" if p["source_sha256"] == SOURCE else p["source_sha256"][:12]
    )
    note("NO", number, 496, 54, 4.5)
    note("SCALE", "第一角法     比例 1:5     单位 mm      A2", 369, 33, 4)
    note("REV", "几何审阅稿     未放行制造          共 1 张    第 1 张", 369, 17)
    return {
        "name": "CLAMP",
        "width_mm": 594,
        "height_mm": 420,
        "scale_denominator": 5,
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
            "titleblock_mm": [360, 5, 589, 64],
        },
    }
