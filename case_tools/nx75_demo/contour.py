"""NX principal views with on-sheet coordinate dimensioning and closed wire definitions."""

from math import dist, sqrt, sumprod

from . import block, plate_frame

KIND = "nx75-coordinate-part"
AXES = "XYZ"
KEYS = ["SIZE_" + c for c in AXES]


class LayoutUnavailable(ValueError):
    """A checked elevation plan cannot fit this model or bind its extrema."""


def num(x):
    return f"{x:.9f}".rstrip("0").rstrip(".") if x else "0"


def rows(spec):
    """All lengths in the geometry definition come from printed cells or dimensions."""
    table = []
    for plane, loop in spec["loops"].items():
        for i, p in enumerate(loop, 1):
            table.append([plane + str(i), *map(num, p)])
    for j, w in enumerate(spec["windows"], 1):
        table.append(["W" + str(j), w["plane"], num(w["start"]), num(w["end"])])
        for i, p in enumerate(w["path"], 1):
            table.append([f"W{j}.{i}", *map(num, p)])
    for i, h in enumerate(spec["holes"], 1):
        kind = h["bottom"]
        tip = {"through": "通", "flat": "平"}.get(kind)
        if not tip:
            tip = num(kind)
        table.append(
            [
                f"H{i}",
                h["axis"],
                *map(num, h["start"]),
                tip,
                *[num(x) for stage in h["stages"] for x in stage],
            ]
        )
    for i, r in enumerate(spec.get("rounds", []), 1):
        table.append(
            [
                f"T{i}",
                "+" + r["axis"],
                *map(num, r["start"]),
                "凸台" if r["operation"] == "add" else "切除",
                num(r["d1"]),
                num(r["length"]),
                num(r["d2"]),
            ]
        )
    for i, r in enumerate(spec.get("fillets", []), 1):
        table.append(
            [
                f"F{i}",
                "+" + r["axis"],
                *map(num, r["center"]),
                "圆角",
                num(r["diameter"]),
                "R" + num(r["radius"]),
            ]
        )
    return table


def decode(table, size):
    result = {"size": size, "loops": {}, "holes": [], "windows": []}
    for row in table:
        key, *cols = row
        if key.startswith("F") and len(cols) == 7:
            direction, x, y, z, mode, dia, r = cols
            result.setdefault("fillets", []).append(
                {
                    "axis": direction[1],
                    "center": list(map(float, (x, y, z))),
                    "diameter": float(dia),
                    "radius": float(r[1:]),
                }
            )
        elif key.startswith("T") and len(cols) == 8:
            direction, x, y, z, mode, d1, length, d2 = cols
            result.setdefault("rounds", []).append(
                {
                    "operation": {"凸台": "add", "切除": "cut"}[mode],
                    "axis": direction[1],
                    "start": list(map(float, (x, y, z))),
                    "d1": float(d1),
                    "length": float(length),
                    "d2": float(d2),
                }
            )
        elif key.startswith("H") and len(cols) in (7, 9):
            direction, x, y, z, tip, *dims = cols
            if direction not in ("+X", "-X", "+Y", "-Y", "+Z", "-Z"):
                raise ValueError("Invalid bore direction")
            bottom = {"通": "through", "平": "flat"}.get(tip)
            result["holes"].append(
                {
                    "axis": direction,
                    "start": list(map(float, (x, y, z))),
                    "bottom": bottom or float(tip),
                    "stages": [
                        [float(a), float(b)]
                        for a, b in zip(dims[::2], dims[1::2], strict=True)
                    ],
                }
            )
        elif key.startswith("W") and "." not in key and len(cols) == 3:
            result["windows"].append(
                {
                    "plane": cols[0],
                    "start": float(cols[1]),
                    "end": float(cols[2]),
                    "path": [],
                }
            )
        elif key.startswith("W") and len(cols) in (2, 5) and result["windows"]:
            result["windows"][-1]["path"].append(list(map(float, cols)))
        elif key[:2] in ("XY", "YZ", "XZ") and len(cols) == 2:
            result["loops"].setdefault(key[:2], []).append(list(map(float, cols)))
        else:
            raise ValueError("Invalid coordinate row")
    if table != rows(result):
        raise ValueError("Missing or out-of-order coordinate data")
    return result


def readback(spec, dimensions, notes):
    if len(dimensions) != len(KEYS) or len(notes) != len({n["id"] for n in notes}):
        raise ValueError("Duplicate coordinate dimension or note")
    sizes = {d["id"]: round(d["actual_mm"], d["decimal_places"]) for d in dimensions}
    cells = {n["id"]: n["text"] for n in notes if n["id"].startswith("R02_CELL_")}
    table = []
    for i, row in enumerate(rows(spec)):
        entries = [cells.pop(f"R02_CELL_{i}_{j}", []) for j in range(len(row))]
        if not all(len(v) == 1 for v in entries):
            raise ValueError("Expected one line per coordinate cell")
        fields = [v[0] for v in entries]
        if row[0].startswith("W") and "." not in row[0]:
            if fields[2:] != ["起 " + row[2], "止 " + row[3]]:
                raise ValueError("Wrong cut span")
            fields[2:] = [v[2:] for v in fields[2:]]
        table.append(fields)
    if cells or table != rows(spec) or set(sizes) != set(KEYS):
        raise ValueError("Missing or modified NX coordinate cell")
    decoded = decode(table, [sizes[k] for k in KEYS])
    if "frame" in spec:
        decoded["frame"] = spec["frame"]
    if decoded != spec:
        raise ValueError("Printed definition differs from planned solid")
    return decoded


def format_for(spec):
    count = len(rows(spec))
    x, y, z = spec["size"]
    for page, width, height, right in (
        ("A2", 594, 420, 0),
        ("A1", 841, 594, 324),
        ("A0", 1189, 841, 302),
    ):
        if bool(count) != bool(right):
            continue
        if count > (height - 135) // 7:
            continue
        space = width - right - 25
        for den in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100):
            if (
                (x + y) / den + 117 <= space
                and (y + z + max(y, z)) / den + 245 < height
                and min(x, y, z) / den >= 6
            ):
                return page, width, height, right, den
    raise ValueError("No clear coordinate sheet scale")


def reference(step, spec):
    return spec.get("frame") or {
        "origin": [round(a, 6) for a in step["bbox_mm"][:3]],
        "axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    }


def view_origins(spec, view_format):
    """Centres of the calibrated principal views, in paper millimetres."""
    _, width, height, _, den = view_format
    x, y, z = [s / den for s in spec["size"]]
    left = (width - x - y - 128) / 2 + 10
    cx = left + x / 2
    side = left + x + 128 + y / 2
    gap = max(0, (height - 305 - z - y - max(z, y)) / 4)
    top = height - 73 - gap - z / 2
    base = top - (z + y) / 2 - 99 - gap
    return {"FRONT": (cx, top), "TOP": (cx, base), "LEFT": (side, top)}


def plan(step, spec, bodies, *, view_format=None):
    page, width, height, right, den = view_format or format_for(spec)
    boundary = width - right
    x, y, z = [s / den for s in spec["size"]]
    left = 25 + (boundary - 25 - x - y - 57) / 2 + 7
    cx = left + x / 2
    side = left + x + 57 + y / 2
    ref = reference(step, spec)
    if dist(step["bbox_mm"], bodies[0]["exact_bbox_mm"]) > 0.002:
        raise ValueError("NX extent inconsistent with STEP")
    center = plate_frame.world(ref, *(length / 2 for length in spec["size"]))
    gap = max(0, (height - 245 - y - z - max(y, z)) / 4)
    top = height - 58 - z / 2 - gap
    base = top - (z + y) / 2 - 67 - gap
    bottom = base - y / 2
    if view_format:
        centres = view_origins(spec, view_format)
        cx, top = centres["FRONT"]
        left = cx - x / 2
        side = centres["LEFT"][0]
        base = centres["TOP"][1]
        bottom = base - y / 2
    views = []
    notes = []
    frame = [
        [[25, 5], [width - 5, 5]],
        [[width - 5, 5], [width - 5, height - 5]],
        [[width - 5, height - 5], [25, height - 5]],
        [[25, height - 5], [25, 5]],
        [[25, 66], [width - 5, 66]],
        [[width - 195, 5], [width - 195, 66]],
        [[width - 195, 43], [width - 5, 43]],
    ]

    def note(name, text, x, y, h=3.5):
        notes.append(
            {"id": "R02_" + name, "text": [text], "x_mm": x, "y_mm": y, "height_mm": h}
        )

    for name, px, py, matrix in (
        ("FRONT", cx, top, [1, 0, 0, 0, 0, 1, 0, -1, 0]),
        ("TOP", cx, base, [1, 0, 0, 0, 1, 0, 0, 0, 1]),
        ("LEFT", side, top, [0, -1, 0, 0, 0, 1, -1, 0, 0]),
    ):
        views.append(
            {
                "id": name,
                "kind": "base",
                "show_hidden": bool(view_format),
                "x_mm": px,
                "y_mm": py,
                "matrix": matrix,
                "scale_denominator": den,
                "calibration_model_mm": center,
            }
        )
    note("FRONT", "主视图   XZ", cx - 16, top - z / 2 - 12)
    note("TOP", "俯视图   XY", cx - 16, bottom - 12)
    note("LEFT", "左视图   YZ", side - 16, top - z / 2 - 12)
    points = [
        e[k]
        for b in bodies
        for e in b["edges"]
        if e["kind"] == "Linear"
        for k in ("a", "b")
    ]
    dimensions = []
    for j, (value, key) in enumerate(zip(spec["size"], KEYS, strict=True)):

        def pick(offset, j=j):
            pts = [
                p for p in points if abs(plate_frame.local(ref, p)[j] - offset) < 0.0001
            ]
            if not pts:
                for e in bodies[0]["edges"]:
                    if (
                        e["kind"] == "Circular"
                        and abs(plate_frame.local(ref, e["center_mm"])[j] - offset)
                        < 0.0001
                    ):
                        return block.bind(bodies, e["center_mm"], e["radius_mm"])
                raise LayoutUnavailable("Unconfirmed principal extent")
            return block.bind(
                bodies,
                min(
                    pts,
                    key=lambda p: (
                        plate_frame.local(ref, p)[0]
                        if j
                        else -plate_frame.local(ref, p)[2]
                    ),
                ),
            )

        dimensions.append(
            block.dimension(
                key,
                "TOP" if j == 1 else "FRONT",
                "vertical" if j else "horizontal",
                value,
                pick(0),
                left - 20 if j else cx,
                (top + z / 2 + 21, base, top)[j],
                pick(value),
            )
        )
    # Prefer a stepped bore or blind hole for an actual full section.
    marks = {}
    cut = None
    for i, h in enumerate(spec["holes"], 1):
        axis = h["axis"][1]
        v = {"X": views[2], "Y": views[0], "Z": views[1]}[axis]
        p = plate_frame.world(ref, *h["start"])
        d = h["stages"][0][0]
        plane = tuple(round(c, 5) for j, c in enumerate(h["start"]) if AXES[j] != axis)
        key = (axis, plane)
        mark = {
            "id": f"H{i}",
            "view_id": v["id"],
            "center_model_mm": p,
            "half_length_mm": d / den / 2 + 2,
        }
        if key not in marks or mark["half_length_mm"] > marks[key]["half_length_mm"]:
            marks[key] = mark
        rank = (axis != "X", len(h["stages"]), h["bottom"] != "through", axis == "Z", d)
        if cut and cut[0] >= rank:
            continue
        try:
            anchor = block.bind(bodies, p, d / 2)
        except ValueError:
            continue
        cut = (rank, v["id"], anchor)
    if cut:
        _, parent, anchor = cut
        views.append(
            {
                "id": "A",
                "kind": "section",
                "parent": parent,
                "cut_direction": [1, 0, 0],
                "arrow_direction": [0, 1, 0],
                "section_caption": True,
                "x_mm": (25 + boundary) / 2 if parent == "LEFT" else cx,
                "y_mm": (bottom + 55) / 2,
                "scale_denominator": den,
                **anchor,
            }
        )
    else:
        a, b, c = 1 / sqrt(2), 1 / sqrt(6), 1 / sqrt(3)
        factor = next(
            v
            for v in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500)
            if (x + y) * a * den / v < boundary - 100
            and (x + y + 2 * z) * b * den / v
            < (bottom - 119 if view_format else bottom - 140)
        )
        views.append(
            {
                "id": "ISO",
                "kind": "base",
                "x_mm": (25 + boundary) / 2,
                "y_mm": (bottom + 52) / 2,
                "scale_denominator": factor,
                "matrix": [a, a, 0, -b, b, 2 * b, c, -c, c],
                "calibration_model_mm": center,
            }
        )
        note("ISO", "轴测示意", (25 + boundary) / 2 - 9, 81)
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"
    title = (
        "几何待复核"
        if step.get("coordinate_pending")
        else "轮廓与孔位"
        if right
        else "外形尺寸"
    )
    if view_format and not step.get("coordinate_pending"):
        title = "基本几何"
    note("TITLE", "零件图    " + title, width - 185, 57, 5)
    note(
        "SCALE", page + "    比例 " + ratio + "    第一角法    单位 mm", width - 185, 33
    )
    note("ID", "图号    " + step["source_sha256"][:12], width - 185, 18)
    legend = [
        "坐标原点取外形包围盒的最小角。主视图向右为 X 正向，向上为 Z 正向，俯视图向上为 Y 正向。",
        "外形由总长、宽、高限定，再取各表列投影轮廓沿法向贯穿的公共部分。每组按序连接，末点与首点相连。",
        "窗口按表列平面切除，起止值为法向坐标。圆弧经过所列中间点并终止于下一点，未列圆弧的边均为直线。",
        "孔位为第一段入口中心，方向由入口指向孔底。各段深度分别计量，锥底角为顶角，圆柱段深度不含锥尖。",
    ]
    if right:
        frame.append([[boundary, 66], [boundary, height - 5]])
    if not view_format and spec.get("rounds"):
        note(
            "TURN",
            "T 段按起点、方向、起径、长度、终径定义圆柱或圆台。先并入凸台，再切除孔槽。",
            355,
            55,
        )
    if not view_format and spec.get("fillets"):
        note("FILLET", "F 为理论尖边的圆心及直径，按所列 R 值相切倒圆。", 355, 42)
    for k, line in enumerate(legend if right else []):
        note(f"LEGEND{k}", line, 35, 55 - 13 * k)
    table = [] if view_format else rows(spec)
    slots = len(table) + 4
    pitch = min(11, (height - 110) / slots)
    tx = boundary + 10
    tw = right - 25
    yline = height - 21

    def rule(at):
        frame.append([[tx, at], [tx + tw, at]])

    for i, row in enumerate(table):
        holes = row[0].startswith(("H", "T", "F"))
        if i == 0 or (holes and not table[i - 1][0].startswith(("H", "T", "F"))):
            if i:
                yline -= 10
            note(
                f"GROUP{i}",
                "孔位及回转段尺寸" if holes else "轮廓及窗口坐标",
                tx,
                yline,
                5,
            )
            yline -= 9
            rule(yline)
            captions = (
                [
                    "序号",
                    "方向",
                    "X",
                    "Y",
                    "Z",
                    "类型或角度",
                    "直径",
                    "深度",
                    "次径",
                    "次深",
                ]
                if holes
                else ["序号", "第一坐标", "第二坐标", "弧中点一", "弧中点二", "半径"]
            )
            offsets = (
                [0, 17, 34, 76, 124, 166, 201, 220, 239, 258]
                if holes
                else [0, 23, 76, 129, 182, 235]
            )
            offsets = [v * tw / 277 for v in offsets]
            for j, title in enumerate(captions):
                note(
                    f"COL{i}_{j}", title, tx + offsets[j] + 1, yline - (pitch - 3.5) / 2
                )
            yline -= pitch
            rule(yline)
        if row[0].startswith("W") and "." not in row[0]:
            fields = [row[0], row[1], "起 " + row[2], "止 " + row[3]]
        else:
            fields = row
        for j, text in enumerate(fields):
            cellwidth = (offsets + [tw])[j + 1] - offsets[j]
            if len(text) * 3.7 > cellwidth - 1:
                raise LayoutUnavailable(f"Column too narrow for {text}")
            note(f"CELL_{i}_{j}", text, tx + offsets[j] + 1, yline - (pitch - 3.5) / 2)
        yline -= pitch
        rule(yline)
    if yline < 73:
        raise LayoutUnavailable("Table exceeds NX frame")
    if "frame" in spec:
        for view in views:
            if "matrix" in view:
                m = view["matrix"]
                view["matrix"] = [
                    sumprod(m[i : i + 3], axis)
                    for i in (0, 3, 6)
                    for axis in zip(*ref["axes"], strict=True)
                ]
    return {
        "name": "COORDINATES",
        "show_hidden": True,
        "width_mm": width,
        "height_mm": height,
        "scale_denominator": den,
        "projection": "first",
        "line_group_mm": [0.5, 0.25],
        "views": views,
        "dimensions": dimensions,
        "center_marks": list(marks.values()),
        "notes": notes,
        "frame": {
            "lines_mm": frame,
            "notes": [],
            "margins_mm": {"left": 25, "right": 5, "bottom": 5, "top": 5},
            "titleblock_mm": [width - 195, 5, width - 5, 66],
        },
    }
