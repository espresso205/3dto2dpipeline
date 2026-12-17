"""Limited one-sheet review when an exact part certificate is unavailable."""

from math import dist, sqrt

from . import block
from .generic import Rejected

KIND = "nx75-envelope-review"


def values(step):
    box = step["bbox_mm"]
    return {"SIZE_" + axis: box[i + 3] - box[i] for i, axis in enumerate("XYZ")}


def bore_schedule(step, q):
    """Match full circular walls, including the two distinct segments of a counterbore."""
    if not step["closed_solid"] or len(q["solids"]) != 1 or q["solids"][0]["errors"]:
        return []
    origin = step["bbox_mm"][:3]
    rows = []
    for hole in q["solids"][0]["holes"]:
        axis, entry = hole["axis"], hole["location"]
        j = max(range(3), key=lambda k: abs(axis[k]))
        if abs(axis[j]) < 1 - 1e-10 or hole["spotface"] or hole["csink"]:
            continue
        direction = ("+" if axis[j] > 0 else "-") + "XYZ"[j]
        segments = [hole["cbore"], hole] if hole["cbore"] else [hole]
        group = []
        for seg in segments:
            end = [a + b * seg["depth"] for a, b in zip(entry, axis, strict=True)]
            matches = [
                w
                for w in step["cylinders"]
                if w["inward"]
                and w.get("seam_mm")
                and abs(w["diameter_mm"] - seg["diameter"]) < 0.001
                and any(
                    dist(a, entry) < 0.001 and dist(b, end) < 0.001
                    for a, b in (w["rim_centers_mm"], w["rim_centers_mm"][::-1])
                )
            ]
            if len(matches) != 1:
                break
            wall = matches[0]
            group.append(
                {
                    "start": [
                        round(a - b, 3) for a, b in zip(entry, origin, strict=True)
                    ],
                    "axis": direction,
                    "diameter": round(wall["diameter_mm"], 3),
                    "depth": round(dist(*wall["rim_centers_mm"]), 3),
                }
            )
            entry = end
        else:
            rows.extend(group)
    # Do not truncate a compound feature at the edge of the schedule.
    return rows if len(rows) <= 5 else []


def cells(row):
    numbers = [*row["start"], row["diameter"], row["depth"]]
    return [row["axis"], *(f"{v:.3f}".rstrip("0").rstrip(".") for v in numbers)]


def projected_centres(segments):
    """Side-face pattern with first-angle X projection, measured from the lower left."""
    holes = [row for row in segments if row["axis"] == "-X"]
    if not holes or len({r["start"][0] for r in holes}) != 1:
        return {}
    result = {}
    for axis, idx in (("U", 1), ("V", 2)):
        points = {}
        for hole in holes:
            coord = hole["start"][idx]
            points.setdefault(coord, []).append(hole)
        reverse = idx == 1
        for i, coord in enumerate(sorted(points, reverse=reverse), 1):
            # Use the topmost or rightmost centre, avoiding extension through a bore.
            result[f"FACE_{axis}{i}"] = max(
                points[coord],
                key=lambda r: r["start"][2] if reverse else -r["start"][1],
            )
    return result


def face_values(step, segments):
    prev = {"U": values(step)["SIZE_Y"], "V": 0}
    spans = {}
    for key, row in projected_centres(segments).items():
        axis = key[5]
        pos = row["start"][1 if axis == "U" else 2]
        spans[key] = abs(pos - prev[axis])
        prev[axis] = pos
    return spans


def coil_text(c):
    return [
        f"螺旋线拟合    {c['hand']}    总圈数 {c['turns']:g}",
        f"中径 {c['diameter']:g}    线径 {c['wire']:g}    螺距 {c['pitch']:.6f}",
        "截面取轴向平面，端部及样条曲面待复核。",
    ]


def review_table(step, q):
    from .bore_schedule import schedule

    rows = schedule(step, q)
    if not 1 <= len(rows) <= 25:
        return []
    result = []
    for row in rows:
        line = [row["axis"], *(str(float(x)).removesuffix(".0") for x in row["start"])]
        line.extend(
            f"{float(x):.3f}".rstrip("0").rstrip(".")
            for pair in row["stages"]
            for x in pair
        )
        if any(len(s) > 7 for s in line):
            return []
        result.append(line)
    return result


def append_table(sheet, table):
    """Extend A3 to A2. Retain all original view/dimension paper positions."""
    if sheet["width_mm"] != 420:
        raise ValueError("Expected review sheet on A3")
    sheet.update(width_mm=594, height_mm=420, show_hidden=True)
    for view in sheet["views"]:
        view["y_mm"] += 70
    for group in ("dimensions", "notes"):
        for entry in sheet[group]:
            if entry["y_mm"] > 67:
                entry["y_mm"] += 70
    for note in sheet["notes"]:
        if note["id"] == "R02_SCALE":
            note["text"][0] = note["text"][0].replace("A3", "A2")
        if note["id"] in ("R02_SCALE", "R02_TITLE"):
            note["x_mm"] += 174
    lines = sheet["frame"]["lines_mm"]
    for line in lines:
        for xy in line:
            if xy[0] in (245, 415):
                xy[0] += 174
            if xy[1] == 292:
                xy[1] = 415
    sheet["frame"]["titleblock_mm"] = [419, 5, 589, 67]
    lines.append([[373, 67], [373, 415]])

    def add(key, text, x, y):
        sheet["notes"].append(
            {"id": "R02_" + key, "text": [text], "x_mm": x, "y_mm": y, "height_mm": 3.5}
        )

    add("WALL_TITLE", "已核对的圆柱孔段    单位 mm", 382, 400)
    add("WALL_ORIGIN", "坐标以外形最小角为原点，指向为从入口至孔底。", 382, 387)
    add(
        "WALL_SCOPE", "各段深度分别计算，未含锥面及钻尖。仅列核对一致的孔段。", 382, 376
    )
    for i, row in enumerate(
        [["方向", "X", "Y", "Z", "直径", "深度", "次径", "次深"], *table]
    ):
        for j, txt in enumerate(row):
            add(
                f"WALL_{i}_{j}",
                txt,
                382 + [0, 17, 44, 71, 98, 124, 150, 176][j],
                358 - i * 11,
            )
        lines.append([[381, 351 - i * 11], [581, 351 - i * 11]])


def plan(step, bodies, rows=()):
    """Fit three first-angle base views, with endpoint dimensions only at true extrema."""
    box = step["bbox_mm"]
    native_box = [
        op(b["exact_bbox_mm"][i] for b in bodies)
        for op, indices in ((min, range(3)), (max, range(3, 6)))
        for i in indices
    ]
    if dist(box, native_box) > 0.002:
        raise Rejected("NX/STEP envelope mismatch")
    sizes = values(step)
    dx, dy, dz = sizes.values()
    den = next(
        (
            n
            for n in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500)
            if (dx + dy) / n <= 298 and (dz + dy) / n <= 134
        ),
        None,
    )
    # A tall assembly can fit a larger common scale plus an isometric on A2.
    # Bound the isometric by projecting the entire source bounding box.
    assembly = len(bodies) > 1 and not rows
    larger = next(
        (
            n
            for n in (1, 2, 5, 10, 20, 50, 100, 200, 500)
            if assembly
            and (den is None or n < den)
            and (dx + dy) / n <= 182
            and (dz + dy) / n <= 271
            and (dx + dy + 2 * dz) / (n * sqrt(6)) < 274
        ),
        None,
    )
    if larger:
        den = larger
    if not den:
        raise Rejected("No supported common drawing scale")
    x, y, z = [s / den for s in sizes.values()]
    u = 217 - (y + 58) / 2
    v = 181 + (y + 52) / 2
    top = v - (z + y) / 2 - 52
    left = u + (x + y) / 2 + 58
    if larger:
        u = 175 - (y + 62) / 2
        v = 243 + (y + 32) / 2
        top = v - (z + y) / 2 - 32
        left = u + (x + y) / 2 + 62
    center = [(box[i] + box[i + 3]) / 2 for i in range(3)]

    def view(name, a, b, matrix):
        return {
            "kind": "base",
            "id": name,
            "x_mm": a,
            "y_mm": b,
            "scale_denominator": den,
            "matrix": matrix,
            "calibration_model_mm": center,
        }

    views = [
        view("FRONT", u, v, [1, 0, 0, 0, 0, 1, 0, -1, 0]),
        view("TOP", u, top, [1, 0, 0, 0, 1, 0, 0, 0, 1]),
        view("LEFT", left, v, [0, -1, 0, 0, 0, 1, -1, 0, 0]),
    ]
    if larger:
        a, b, c = 1 / sqrt(2), 1 / sqrt(6), 1 / sqrt(3)
        views.append(view("ISO", 442, 245, [a, a, 0, -b, b, 2 * b, c, -c, c]))
    anchors = []
    for b in bodies:
        for edge in b["edges"]:
            if edge["kind"] != "Linear" and not (
                step.get("geometry_only")
                and edge["kind"] in ("Circular", "Spline")
                and edge.get("a")
                and edge.get("b")
            ):
                continue
            for key in ("a", "b"):
                anchors.append(
                    {
                        "body_index": b["body_index"],
                        "edge_index": edge["index"],
                        "edge_journal_id": edge["journal_id"],
                        "model_point": edge[key],
                    }
                )
    dims = []
    for i, (key, span) in enumerate(sizes.items()):
        points = []
        for end in (box[i], box[i + 3]):
            candidates = [a for a in anchors if abs(a["model_point"][i] - end) < 0.0001]
            if candidates:
                points.append(
                    min(
                        candidates,
                        key=lambda a: (
                            a["model_point"][0] if i else -a["model_point"][2]
                        ),
                    )
                )
        if len(points) != 2 or span / den < 12:
            continue
        a, b = points
        dims.append(
            {
                "id": key,
                "view_id": "TOP" if i == 1 else "FRONT",
                "kind": "vertical" if i else "horizontal",
                "body_index": a["body_index"],
                "edge_index": a["edge_index"],
                "a": a,
                "b": b,
                "expected_mm": span,
                "decimal_places": 3,
                "arrow_mm": 3,
                "text_height_mm": 3.5,
                "x_mm": u - x / 2 - 12 if i else u,
                "y_mm": (v + z / 2 + 12, top, v)[i],
            }
        )
    if not dims:
        raise Rejected("No independently verified native dimension anchors")
    notes = []

    def label(key, text, a, b):
        notes.append(
            {"id": "R02_" + key, "text": [text], "x_mm": a, "y_mm": b, "height_mm": 3.5}
        )

    label("FRONT", "主视图", u - 6, v - z / 2 - 8)
    label("TOP", "俯视图", u - 6, top - y / 2 - 8)
    label("LEFT", "左视图", left - 6, v - z / 2 - 8)
    if (
        step.get("coil")
        and left - y / 2 > u + x / 2 + 24
        and top > 114
        and v - z / 2 > 170
    ):
        for i, text in enumerate(coil_text(step["coil"])):
            label(f"COIL{i}", text, left - 49, 143 - 13 * i)
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"
    marks = []
    # Place confirmed circular features on the projection normal to their axis.
    groups = {}
    for row in rows:
        if row["axis"] not in ("-X", "-Z", "+Y"):
            continue
        groups.setdefault((row["axis"], row["diameter"], row["depth"]), []).append(row)
    for index, ((direction, dia, _), group) in enumerate(groups.items(), 1):
        name, px, py, hx, hy, sign = {
            "-X": ("LEFT", left, v, 1, 2, -1),
            "-Z": ("TOP", u, top, 0, 1, 1),
            "+Y": ("FRONT", u, v, 0, 2, 1),
        }[direction]
        if dia / den < 3:
            continue
        loc = group[0]["start"]
        point = [a + b for a, b in zip(loc, box[:3], strict=True)]
        anchor = block.bind(bodies, point, dia / 2)
        ay = py + (loc[hy] - center[hy] + box[hy]) / den
        for j, row in enumerate(group):
            marks.append(
                {
                    "id": f"M{index}_{j}",
                    "view_id": name,
                    "center_model_mm": [
                        a + b for a, b in zip(row["start"], box[:3], strict=True)
                    ],
                    "half_length_mm": dia / den / 2 + 2,
                }
            )
        prefix = {"before_text": f"{len(group)}X "} if len(group) > 1 else {}
        pick = point[:]
        pick[hx] += dia / 2
        # A leader outside the part leaves the bore and its centre marks legible.
        tx = px + sign * (list(sizes.values())[hx] / den / 2 + 15)
        ty = ay + (10 if ay >= py else -10)
        if not (38 < tx < 396 and 86 < ty < 277):
            continue
        dims.append(
            block.dimension(
                f"BORE_{index}",
                name,
                "diameter",
                dia,
                anchor,
                tx,
                ty,
                target_model_mm=pick,
                single_leader=True,
                **prefix,
            )
        )
    spans = face_values(step, rows)
    if (
        spans
        and min(spans.values()) / den >= 8
        and left + y / 2 < 379
        and v + z / 2 < 265
    ):
        for axis in ("U", "V"):
            horiz = axis == "U"
            idx = 1 if horiz else 2
            candidates = [
                a
                for a in anchors
                if abs(a["model_point"][idx] - box[4 if horiz else 2]) < 0.0001
            ]
            if not candidates:
                continue
            a = max(
                candidates,
                key=lambda a: a["model_point"][2] if horiz else -a["model_point"][1],
            )
            pos = left - y / 2 if horiz else v - z / 2
            for key, row in projected_centres(rows).items():
                if key[5] != axis:
                    continue
                point = [a + b for a, b in zip(row["start"], box[:3], strict=True)]
                b = block.bind(bodies, point, row["diameter"] / 2)
                mid = pos + spans[key] / (2 * den)
                if key.endswith("1") and spans[key] / den < 15:
                    mid = pos - 13
                dims.append(
                    block.dimension(
                        key,
                        "LEFT",
                        "horizontal" if horiz else "vertical",
                        spans[key],
                        a,
                        mid if horiz else left + y / 2 + 14,
                        v + z / 2 + 14 if horiz else mid,
                        b,
                    )
                )
                pos += spans[key] / den
                if spans[key] / den < 18:
                    dims[-1]["text_height_mm"] = 2.5
                a = b
    label("SCOPE", "几何审阅    特征未完整标注，不能据此复建或制造", 34, 58)
    label("RULE", "尺寸按图示读取。未标注特征须对照模型复核。", 34, 44)
    label("COUNT", f"实体数 {len(bodies)}    单位 mm    第一角法", 34, 29)
    if larger:
        label("ISO", "轴测图", 436, 94)
    width, height, size = (594, 420, "A2") if larger else (420, 297, "A3")
    split = width - 175
    label(
        "TITLE",
        ("多实体外形审阅图" if assembly else "模型审阅图")
        + "    "
        + step["source_sha256"][:12],
        split + 10,
        50,
    )
    label("SCALE", size + "     比例 " + ratio + "     共 1 张", split + 10, 29)
    r, t = width - 5, height - 5
    lines = [
        [[25, 5], [r, 5]],
        [[r, 5], [r, t]],
        [[r, t], [25, t]],
        [[25, t], [25, 5]],
        [[25, 67], [r, 67]],
        [[split, 5], [split, 67]],
    ]
    return {
        "name": "REVIEW",
        "solid_references": assembly,
        "width_mm": width,
        "height_mm": height,
        "scale_denominator": den,
        "projection": "first",
        "line_group_mm": [0.5, 0.25],
        "views": views,
        "dimensions": dims,
        "notes": notes,
        "center_marks": marks,
        "frame": {
            "lines_mm": lines,
            "notes": [],
            "margins_mm": {"left": 25, "right": 5, "bottom": 5, "top": 5},
            "titleblock_mm": [25, 5, r, 67],
        },
    }
