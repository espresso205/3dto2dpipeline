"""Screen NX lettering extents and move only dimension origins in paper mm."""

from copy import deepcopy
from itertools import combinations
from math import atan2, cos, dist, isfinite, sin, sumprod


def strokes(pdf):
    """Long vector segments only. A short glyph stroke is not an obstruction."""
    import pymupdf

    def mm(p):
        return [round(p.x * 25.4 / 72, 3), round((height - p.y) * 25.4 / 72, 3)]

    with pymupdf.open(pdf) as doc:
        page = doc[0]
        height = page.rect.height
        return [
            [mm(item[1]), mm(item[2])]
            for path in page.get_drawings()
            for item in path["items"]
            if item[0] == "l" and dist(item[1], item[2]) > 12 * 72 / 25.4
        ]


def cuts_lettering(d, lines):
    x, y = d["x_mm"], d["y_mm"]
    a, b, w, h = d["text_box_mm"]
    t = atan2(y - b, x - a) + atan2(h, w)
    c, s = cos(t), sin(t)

    def local(p):
        return ((p[0] - x) * c + (p[1] - y) * s, (p[1] - y) * c - (p[0] - x) * s)

    for a, b in lines:
        if (
            max(a[0], b[0]) < x - w - h
            or min(a[0], b[0]) > x + w + h
            or max(a[1], b[1]) < y - w - h
            or min(a[1], b[1]) > y + w + h
        ):
            continue
        p, q = local(a), local(b)
        # The own dimension line below the characters lies outside this inset.
        lo, hi = 0.0, 1.0
        for v, z, r in zip(p, q, (w * 0.44, h * 0.39), strict=True):
            if abs(v - z) < 1e-6:
                if abs(v) > r:
                    lo = 2
            else:
                l, u = sorted(((-r - v) / (z - v), (r - v) / (z - v)))
                lo, hi = max(lo, l), min(hi, u)
        if hi > lo:
            return True
    return False


def constraints(sheet, rows):
    """Only straight radial leaders on calibrated base views are modelled."""
    views = {v["id"]: v for v in sheet["views"]}
    dims = {d["id"]: d for d in sheet["dimensions"]}
    leaders = {}
    for r in rows:
        d = dims[r["id"]]
        v = views[d["view_id"]]
        if not d.get("single_leader") or not v.get("calibration_model_mm"):
            continue
        center = r["association_witnesses"][0]["pick_mm"]
        rel = [a - b for a, b in zip(center, v["calibration_model_mm"], strict=True)]
        leaders[r["id"]] = [
            v[k] + sumprod(rel, v["matrix"][3 * i : 3 * i + 3]) / v["scale_denominator"]
            for i, k in enumerate(("x_mm", "y_mm"))
        ]
    frame = sheet["frame"]
    margins = frame["margins_mm"]
    bottom = frame["titleblock_mm"][3]
    notes = []
    for n in sheet["notes"]:
        if n["y_mm"] > bottom:
            h = n["height_mm"]
            notes.append(
                [
                    n["x_mm"],
                    n["y_mm"] - h,
                    n["x_mm"] + h * max(map(len, n["text"])),
                    n["y_mm"] + h,
                ]
            )
    return {
        "bounds": [
            margins["left"],
            bottom,
            sheet["width_mm"] - margins["right"],
            sheet["height_mm"] - margins["top"],
        ],
        "notes": notes,
        "leaders": leaders,
    }


def bounds(r):
    # The NX datum is the middle of the lettering. UF returns a rotated
    # upper left corner and lengths in that local frame.
    x, y = r["x_mm"], r["y_mm"]
    a, b, w, h = r["text_box_mm"]
    if not all(map(isfinite, (x, y, a, b, w, h))) or min(w, h) <= 0:
        raise ValueError("Invalid NX text box")
    t = atan2(y - b, x - a) + atan2(h, w)
    u = (abs(cos(t)) * w + abs(sin(t)) * h) / 2
    v = (abs(sin(t)) * w + abs(cos(t)) * h) / 2
    return [x - u, y - v, x + u, y + v]


def gap(a, b):
    return max(a[0] - b[2], a[1] - b[3], b[0] - a[2], b[1] - a[3])


def crosses(a, b, c, d):
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (r[0] - p[0]) * (q[1] - p[1])

    return (
        orient(a, b, c) * orient(a, b, d) < -1e-6
        and orient(c, d, a) * orient(c, d, b) < -1e-6
    )


def inspect(rows, layout):
    problems = []
    for d in rows:
        if cuts_lettering(d, layout.get("strokes", ())):
            problems.append(["line_text", d["id"]])
    boxes = {d["id"]: bounds(d) for d in rows}
    centers = {d["id"]: [d["x_mm"], d["y_mm"]] for d in rows}
    l, b, r, t = layout["bounds"]
    for key, (x, y, X, Y) in boxes.items():
        if x < l + 1 or y < b + 1 or X > r - 1 or Y > t - 1:
            problems.append(["frame", key])
        if any(gap(boxes[key], note) < 1 for note in layout["notes"]):
            problems.append(["note", key])
    for a, c in combinations(boxes, 2):
        if gap(boxes[a], boxes[c]) < 1.5:
            problems.append(["lettering", a, c])
    leaders = layout["leaders"]
    for a, c in combinations(leaders, 2):
        if crosses(centers[a], leaders[a], centers[c], leaders[c]):
            problems.append(["leader_crossing", a, c])
    for key, p in leaders.items():
        for other, (x, y, X, Y) in boxes.items():
            if key == other:
                continue
            corners = [[x, y], [x, Y], [X, Y], [X, y]]
            if any(
                crosses(p, centers[key], a, b)
                for a, b in zip(corners, corners[1:] + corners[:1], strict=True)
            ):
                problems.append(["leader_text", key, other])
    return problems


def displaced(rows, moves):
    result = deepcopy(rows)
    for d in result:
        x, y = moves.get(d["id"], (0, 0))
        d["x_mm"] += x
        d["y_mm"] += y
        d["text_box_mm"][0] += x
        d["text_box_mm"][1] += y
    return result


def score(problems):
    return sum(
        {"frame": 100, "lettering": 20, "note": 20}.get(p[0], 5) for p in problems
    )


def solve(rows, layout, kinds):
    """Try adjacent lanes before widening the search. No font scaling."""
    moves = {}
    current = inspect(rows, layout)
    for k in sorted({i for p in current for i in p[1:]}):
        if not any(k in p[1:] for p in current):
            continue
        kind = kinds[k]
        options = [(0, 1), (0, -1), (1, 0), (-1, 0)]
        if kind in ("diameter", "radius"):
            options.extend([(1, 1), (-1, 1), (-1, -1), (1, -1)])
        elif kind == "vertical":
            options = options[2:]
        else:
            options = options[:2]
        best = score(current)
        for span in (
            (8, 16, 24, 32, 40, 48, 56, 64)
            if kind in ("diameter", "radius")
            else (8, 16, 24, 32)
        ):
            for dx, dy in options:
                delta = [dx * span, dy * span]
                trial = inspect(displaced(rows, {**moves, k: delta}), layout)
                if score(trial) < best:
                    moves[k] = delta
                    current = trial
                    best = score(trial)
            if not any(k in p[1:] for p in current):
                break
    return moves


def fit(sheet, render):
    """Render candidates from the same read-only input. Keep the best reopened result."""
    kinds = {d["id"]: d["kind"] for d in sheet["dimensions"]}
    trials = []
    best = None
    for iteration in range(3):
        job, receipt = render(sheet, iteration)
        rows = receipt["dimensions_reopen"]
        layout = constraints(sheet, rows)
        layout["strokes"] = strokes(job / "DRAWING.pdf")
        problems = inspect(rows, layout)
        record = {"conflicts": problems, "moves": {}}
        trials.append(record)
        if best is not None and score(problems) >= best[0]:
            break
        best = (
            score(problems),
            job,
            receipt,
            sheet,
            {"constraints": layout, "selected": iteration, "attempts": trials},
        )
        if not problems or iteration == 2:
            break
        moves = solve(rows, layout, kinds)
        if not moves:
            break
        record["moves"] = moves
        sheet = deepcopy(sheet)
        for d in sheet["dimensions"]:
            x, y = moves.get(d["id"], (0, 0))
            d["x_mm"] += x
            d["y_mm"] += y
    return best[1:]
