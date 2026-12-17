"""Place dimensions on first-angle views, preserving source-to-NX associations."""

import re
from collections import defaultdict
from math import atan, degrees, dist, hypot, isfinite

from . import block, contour, plate_frame, reflow
from .contour import LayoutUnavailable, num

PLANE = {"XY": ("TOP", 0, 1), "XZ": ("FRONT", 0, 2), "YZ": ("LEFT", 1, 2)}
NORMAL = ("YZ", "XZ", "XY")


def arc_center(p, q):
    x, y, m, n, r = p
    u, v = q[:2]
    a, b = m - x, n - y
    c, d = u - x, v - y
    det = 2 * (a * d - b * c)
    if abs(det) < 1e-10:
        return None
    cx = x + ((a * a + b * b) * d - (c * c + d * d) * b) / det
    cy = y + ((c * c + d * d) * a - (a * a + b * b) * c) / det
    if abs(hypot(cx - x, cy - y) - r) > 0.00001:
        return None
    return [round(cx, 6), round(cy, 6)]


def slot(path):
    centers = []
    radii = set()
    lines = []
    for p, q in zip(path, path[1:] + path[:1], strict=True):
        if len(p) == 2:
            lines.append([p, q[:2]])
            continue
        pt = arc_center(p, q)
        if pt is None:
            return None
        if pt not in centers:
            centers.append(pt)
        radii.add(p[4])
    if len(centers) != 2 or len(radii) != 1 or len(lines) != 2:
        return None
    a, b = sorted(centers)
    r = radii.pop()
    length = dist(a, b)
    normal = [(b[1] - a[1]) / length, (a[0] - b[0]) / length]
    # Each straight side must be one of the two common external tangents.
    for sign in (-1, 1):
        expected = [
            [v + sign * r * n for v, n in zip(pt, normal, strict=True)] for pt in (a, b)
        ]
        if not any(
            all(dist(p, q) < 1e-6 for p, q in zip(expected, candidate, strict=True))
            for line in lines
            for candidate in (line, line[::-1])
        ):
            return None
    return [a, b], r


def oblique_chamfers(loop):
    """Trim a sloping edge at 45 degrees relative to its true direction.

    Recover the theoretical intersection with a vertical datum and the
    distance along the long edge. Only use it if both vertices are reproduced.
    """
    for i, vertex in enumerate(loop):
        for direction in (-1, 1):
            j = (i + direction) % len(loop)
            end, start, after = (
                loop[j],
                loop[(i - direction) % len(loop)],
                loop[(j + direction) % len(loop)],
            )
            if any(len(p) != 2 for p in (vertex, end, start, after)):
                continue
            if (
                end[0] != 0
                or after[0] != 0
                or start[1] != 0
                or not 0 < vertex[0] < start[0]
            ):
                continue
            height = vertex[1] * start[0] / (start[0] - vertex[0])
            length = hypot(vertex[0], height - vertex[1])
            height, length = round(height, 3), round(length, 3)
            if not 0 < height < start[0] or length <= 0:
                continue
            x = start[0] * length / hypot(start[0], height)
            y = height - height * x / start[0]
            tip = y + x * (start[0] + height) / (start[0] - height)
            if dist(vertex, [x, y]) < 1e-8 and abs(end[1] - tip) < 1e-8:
                yield i, j, height, length


def requirements(spec, *, revision=3):
    """Register only independent stations. Derive bevel legs, equal patterns and cap points."""
    positions = defaultdict(dict)
    groups = defaultdict(list)
    calls = []
    seen = set()
    size = spec["size"]

    def station(plane, kind, j, value, anchor=None):
        if value in (0, size[j]):
            return
        key = (plane, kind, j)
        if (plane, j, value) in seen and value not in positions[key]:
            return
        seen.add((plane, j, value))
        positions[key].setdefault(value, []).extend([anchor] if anchor else [])

    def point(plane, kind, xy, anchor=None):
        for j, value in zip(PLANE[plane][1:], xy, strict=True):
            station(plane, kind, j, value, anchor)

    def call(plane, pt, text, kind, sources):
        calls.append(
            {
                "id": "TIP_" + str(len(calls) + 1),
                "plane": plane,
                "target": pt,
                "text": text,
                "kind": kind,
                "sources": sources,
            }
        )

    def outline(plane, loop):
        # Identify repeated 90-degree V grooves and ordinary 45-degree edge breaks.
        omit = set()
        if revision >= 3 and plane != "YZ":
            for i, j, height, length in oblique_chamfers(loop):
                omit.update((i, j))
                a, b = loop[i], loop[j]
                call(
                    plane,
                    [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2],
                    (
                        f"斜边与左端交点距底{num(height)} 沿斜边退{num(length)}×45度"
                        if revision >= 4
                        else f"斜边延长至左端  交点距底{num(height)}  沿斜边退{num(length)}  倒角45度"
                    ),
                    "斜边倒角",
                    [{"lines": [[a, b]]}],
                )
        grooves = []
        for i, p in enumerate(loop):
            a, b = loop[i - 1], loop[(i + 1) % len(loop)]
            if len(p) != 2 or len(a) != 2 or len(b) != 2:
                continue
            if (
                a[1] == b[1]
                and 2 * p[0] == a[0] + b[0]
                and 0 < abs(a[1] - p[1]) == abs(a[0] - p[0])
                and a[1] == size[PLANE[plane][2]]
            ):
                grooves.append((i, p, abs(a[0] - p[0])))
        if len(grooves) > 1:
            pitch = grooves[1][1][0] - grooves[0][1][0]
            if all(
                p[0] == grooves[0][1][0] + k * pitch and r == grooves[0][2]
                for k, (_, p, r) in enumerate(grooves)
            ):
                for i, _, _ in grooves:
                    omit.update(((i - 1) % len(loop), i, (i + 1) % len(loop)))
                call(
                    plane,
                    grooves[0][1],
                    f"{len(grooves)}X V形槽  90度  深{num(grooves[0][2])}  节距{num(abs(pitch))}",
                    "等距槽",
                    [
                        {"lines": [[loop[i - 1], p], [p, loop[(i + 1) % len(loop)]]]}
                        for i, p, _ in grooves
                    ],
                )
                station(plane, "EDGE", PLANE[plane][1], grooves[0][1][0])
        bevels = defaultdict(list)
        for i, a in enumerate(loop):
            k = (i + 1) % len(loop)
            b = loop[k]
            if i in omit or k in omit:
                continue
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            if not dx or not dy:
                continue
            pre, post = loop[i - 1], loop[(i + 2) % len(loop)]
            if not (
                (pre[0] == a[0] and post[1] == b[1])
                or (pre[1] == a[1] and post[0] == b[0])
            ):
                continue
            if dx == dy:
                bevels["C" + num(dx)].append([a, b])
            elif abs(degrees(atan(dy / dx)) - round(degrees(atan(dy / dx)))) < 1e-7:
                bevels[
                    f"水平长{num(dx)}  斜角{round(degrees(atan(dy / dx)))}度"
                ].append([a, b])
            else:
                continue
            omit.update((i, k))
            # Each replaced corner is fixed by its two adjacent straight supports.
            point(plane, "EDGE", [a[0], b[1]] if pre[0] == a[0] else [b[0], a[1]])
        for label, pts in bevels.items():
            call(
                plane,
                [(a + b) / 2 for a, b in zip(*pts[0], strict=True)],
                (str(len(pts)) + "X " if len(pts) > 1 else "") + label,
                "倒角",
                [{"lines": [line]} for line in pts],
            )
        for i, p in enumerate(loop):
            if i not in omit:
                point(plane, "EDGE", p)

    for plane, path in spec["loops"].items():
        outline(plane, path)
    for window in spec["windows"]:
        plane = window["plane"]
        j = NORMAL.index(plane)
        path = window["path"]
        extent = window["end"] - window["start"]
        suffix = (
            "  贯通"
            if extent == size[j]
            else f"  {'XYZ'[j]}向 {num(window['start'])}~{num(window['end'])}"
        )
        caps = slot(path)
        if caps:
            centers, r = caps
            for p in centers:
                center = p.copy()
                center.insert(j, window["start"])
                point(plane, "SLOT", p, {"center": center, "r": r})
            groups[plane, "槽宽 " + num(2 * r) + "  两端R" + num(r) + suffix].append(
                (path[0][:2], window)
            )
        elif (
            len(path) == 3
            and all(len(p) == 2 for p in path)
            and len({p[0] for p in path}) == len({p[1] for p in path}) == 2
            and max(p[0] for p in path) - min(p[0] for p in path)
            == max(p[1] for p in path) - min(p[1] for p in path)
        ):
            r = max(p[0] for p in path) - min(p[0] for p in path)
            groups[plane, "C" + num(r) + suffix].append(
                (
                    [
                        (min(p[k] for p in path) + max(p[k] for p in path)) / 2
                        for k in range(2)
                    ],
                    window,
                )
            )
        else:
            arcs = defaultdict(list)
            for i, p in enumerate(path):
                if len(p) == 2:
                    if len(path[i - 1]) == 2:
                        point(plane, "EDGE", p)
                else:
                    center = arc_center(p, path[(i + 1) % len(path)])
                    if not center:
                        raise LayoutUnavailable("Unresolved arc")
                    c = center.copy()
                    c.insert(j, window["start"])
                    point(plane, "SLOT", center, {"center": c, "r": p[4]})
                    arcs[p[4]].append((p[2:4], c))
            for radius, points in arcs.items():
                call(
                    plane,
                    points[0][0],
                    f"{len(points)}X R{num(radius)}" + suffix,
                    "窗口圆弧",
                    [
                        {"center": c, "radius": radius, "end": window["end"]}
                        for _, c in points
                    ],
                )
            if not arcs and extent != size[j]:
                call(plane, path[0][:2], "切除" + suffix, "局部切除", [window])
    for (plane, label), pts in groups.items():
        call(
            plane,
            pts[0][0],
            (str(len(pts)) + "X " if len(pts) > 1 else "") + label,
            "槽与局部轮廓",
            [window for _, window in pts],
        )

    holes = defaultdict(list)
    for i, h in enumerate(spec["holes"]):
        j = "XYZ".index(h["axis"][1])
        plane = NORMAL[j]
        xy = [v for k, v in enumerate(h["start"]) if k != j]
        point(plane, "HOLE", xy, {"center": h["start"], "r": h["stages"][0][0] / 2})
        key = (h["axis"], h["start"][j], tuple(map(tuple, h["stages"])), h["bottom"])
        holes[key].append(i)
    bores = []
    for (axis, start, stages, bottom), members in holes.items():
        j = "XYZ".index(axis[1])
        back = axis in ("+Z", "-Y", "-X")
        suffix = " REV" if back and (bottom != "through" or len(stages) > 1) else ""
        if len(stages) > 1:
            suffix += f" DP{num(stages[0][1])}  <O>{num(stages[1][0])}"
        if bottom == "through":
            suffix += " THRU"
        elif bottom == "wall":
            suffix += " L" + num(stages[-1][1])
        else:
            suffix += " DP" + num(sum(d[1] for d in stages))
            suffix += " FLAT" if bottom == "flat" else " " + num(bottom) + " DEG"
        bores.append(
            {
                "id": f"DIA_{len(bores) + 1}",
                "plane": NORMAL[j],
                "members": members,
                "diameter": stages[0][0],
                "suffix": suffix,
                "prefix": f"{len(members)}X " if len(members) > 1 else "",
            }
        )
    sinks = defaultdict(list)
    for r in spec.get("rounds", []):
        j = "XYZ".index(r["axis"])
        plane = NORMAL[j]
        xy = [v for k, v in enumerate(r["start"]) if k != j]
        d1, d2 = r["d1"], r["d2"]
        point(plane, "HOLE", xy, {"center": r["start"], "r": d1 / 2})
        # Point to the rim in the longitudinal projection.
        profile = "XZ" if j != 1 else "XY"
        u, v = PLANE[profile][1:]
        pos = [r["start"][u], r["start"][v]]
        pos[int(j == u)] += (d1 + d2) / 4
        pos[int(j != u)] += r["length"] / 2
        text = (
            ("凸台" if r["operation"] == "add" else "锥孔")
            + f" 直径{num(d1)}"
            + (f"至{num(d2)}" if d1 != d2 else "")
            + f" 长{num(r['length'])}"
        )
        if r["operation"] == "cut":
            radius = max(d1, d2) / 2
            pos = [xy[0] + radius, xy[1]]
            profile = plane
            if revision >= 2:
                # The larger rim is the entry. Keep opposite sides and
                # identical tapers at different axial stations distinct.
                back = (d1 > d2) == (j == 2)
                angle = degrees(atan(abs(d1 - d2) / (2 * r["length"]))) * 2
                label = ("反面" if back else "") + "锥孔  大端直径" + num(max(d1, d2))
                label += "  小端直径" + num(min(d1, d2))
                label += (
                    f"  {round(angle)}度"
                    if angle > 0 and abs(angle - round(angle)) < 1e-7
                    else "  深" + num(r["length"])
                )
                u, v = PLANE[plane][1:]
                # Aim inside a clipped rim, on the quadrant facing the stock.
                pos = [
                    xy[k] + (1 if xy[k] < size[axis] / 2 else -1) * radius / 2**0.5
                    for k, axis in enumerate((u, v))
                ]
                sinks[plane, r["start"][j], d1, d2, r["length"], label].append((pos, r))
                continue
        call(profile, pos, text, "回转段", [r])
    for (plane, *_, label), points in sinks.items():
        prefix = f"{len(points)}X " if len(points) > 1 else ""
        call(plane, points[0][0], prefix + label, "回转段", [r for _, r in points])
    for f in spec.get("fillets", []):
        j = "XYZ".index(f["axis"])
        plane = "XZ" if j != 1 else "XY"
        xy = [f["center"][k] for k in PLANE[plane][1:]]
        xy[int(j == PLANE[plane][1])] += f["diameter"] / 2
        call(plane, xy, "R" + num(f["radius"]), "圆角", [f])

    spans = []
    # For a partially recognised part, locate planar shoulders from the
    # actual faces even when the cut that formed them could not be inferred.
    for axis, coordinates in enumerate(spec.get("shoulders", [])):
        for coordinate in coordinates:
            station(("XY", "XY", "YZ")[axis], "EDGE", axis, coordinate)
    edge_chains = set()
    for (plane, kind, j), coords in positions.items():
        if revision >= 2 and kind == "EDGE":
            chain = (j, tuple(sorted(coords)))
            if chain in edge_chains:
                continue
            edge_chains.add(chain)
        prev = 0
        for v in sorted(coords):
            key = f"{kind}_{plane}_{'XYZ'[j]}_{len(spans) + 1}"
            spans.append(
                {
                    "id": key,
                    "plane": plane,
                    "axis": j,
                    "kind": kind,
                    "a": prev,
                    "b": v,
                    "anchors": [coords.get(prev, []), coords[v]],
                }
            )
            prev = v
    for edge in spec.get("edge_calls", []):
        call(edge["plane"], edge["target"], edge["text"], edge["kind"], edge["sources"])
    return {"spans": spans, "bores": bores, "calls": calls}


def keys(data):
    return [*contour.KEYS, *(e["id"] for entries in data.values() for e in entries)]


def format_for(spec):
    x, y, z = spec["size"]
    for den in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200):
        for page, w, h in [("A2", 594, 420), ("A1", 841, 594), ("A0", 1189, 841)]:
            if (x + y) / den + 330 > w or (z + y + max(y, z)) / den + 305 > h:
                continue
            if min(x, y, z) / den < 5:
                continue
            return page, w, h, 0, den
    raise LayoutUnavailable("No clear view scale")


def project_point(plane, coords, centre, size, den):
    _, u, v = PLANE[plane]
    return [
        centre[0] + (coords[0] - size[u] / 2) / den * (-1 if plane == "YZ" else 1),
        centre[1] + (coords[1] - size[v] / 2) / den,
    ]


def plan(step, spec, bodies):
    data = requirements(spec, revision=step.get("view_annotations", 1))
    sheet = contour.plan(step, spec, bodies, view_format=format_for(spec))
    sheet["name"] = "PART"
    ref = contour.reference(step, spec)
    den = sheet["scale_denominator"]
    width, height = sheet["width_mm"], sheet["height_mm"]
    views = {v["id"]: v for v in sheet["views"]}
    dims = sheet["dimensions"]
    notes = sheet["notes"]
    size = spec["size"]
    for d in dims:
        if d["id"] == "SIZE_X":
            d["y_mm"] += 24
        else:
            d["x_mm"] -= 25
    if data["bores"]:
        notes.append(
            {
                "id": "R02_LEGEND",
                "text": [
                    "THRU  通孔      DP  自孔口至圆柱段末端深度      REV  反面孔口      FLAT  平底      DEG  锥底顶角（度）"
                ],
                "x_mm": 36,
                "y_mm": 42,
                "height_mm": 3.5,
            }
        )
        if step.get("partial_bores"):
            notes[-1]["text"] = [
                "局部审阅    DP 圆柱段深度    DEG 锥底顶角    THRU 通孔    FLAT 平底    L 仅孔壁长    REV 反面。未标结构待核对。"
                if step.get("view_annotations", 1) >= 6
                else "局部审阅    L 表示圆柱段长度，REV 表示反面。孔底、相交孔及其余未标结构待核对。"
            ]
    for note in notes:
        if note["id"] in ("R02_FRONT", "R02_TOP", "R02_LEFT"):
            note["y_mm"] -= 28

    def project(plane, coords):
        p = views[PLANE[plane][0]]
        return project_point(plane, coords, [p["x_mm"], p["y_mm"]], size, den)

    def box(plane):
        _, u, v = PLANE[plane]
        l, b = project(plane, [0, 0])
        r, t = project(plane, [size[u], size[v]])
        return min(l, r), b, max(l, r), t

    edges = [
        (plate_frame.local(ref, e[k]), e[k])
        for b in bodies
        for e in b["edges"]
        if e["kind"] == "Linear"
        for k in ("a", "b")
    ]

    def pick(candidates, j, value, other, maximum):
        for item in sorted(
            candidates, key=lambda i: i["center"][other], reverse=maximum
        ):
            try:
                return block.bind(
                    bodies, plate_frame.world(ref, *item["center"]), item["r"]
                )
            except ValueError:
                continue
        valid = [e for e in edges if abs(e[0][j] - value) < 0.00001]
        if not valid:
            raise LayoutUnavailable(f"No endpoint on station {j} {value}")
        p = (max if maximum else min)(valid, key=lambda p: p[0][other])
        return block.bind(bodies, p[1])

    occupied = []
    for s in data["spans"]:
        plane = s["plane"]
        view, u, v = PLANE[plane]
        j = s["axis"]
        mid = (s["a"] + s["b"]) / 2
        value = s["b"] - s["a"]
        l, b, r, t = box(plane)
        h = j == u
        outside = s["kind"] == "HOLE"
        margin = {"EDGE": 18, "SLOT": 32, "HOLE": 22}[s["kind"]]
        if h:
            px = project(plane, [mid, 0])[0]
            py = t + margin if outside else b - margin
        else:
            px = l - margin if outside else r + margin
            py = project(plane, [0, mid])[1]
        maximum = outside if h else ((not outside) != (plane == "YZ"))
        first, second = [
            pick(anchors, j, s[key], v if h else u, maximum)
            for anchors, key in zip(s["anchors"], "ab", strict=True)
        ]
        if value / den < max(11, 4 + len(num(value)) * 3.5):
            delta = (value / den / 2 + 6 + len(num(value)) * 1.5) * (
                -1 if mid < size[j] / 2 else 1
            )
            if h:
                px += -delta if plane == "YZ" else delta
            else:
                py += delta
        d = block.dimension(
            s["id"],
            view,
            "horizontal" if h else "vertical",
            round(value, 3),
            first,
            px,
            py,
            second,
        )
        d["expected_mm"] = round(value, 6)
        d["decimal_places"] = min(6, len(num(round(value, 6)).partition(".")[2]))
        dims.append(d)
    for d in dims:
        px, py = d["x_mm"], d["y_mm"]
        a = 2 + len(num(d["expected_mm"])) * 1.9
        w, h = (a, 3) if d["kind"] == "horizontal" else (3, a)
        occupied.append([px - w, py - h, px + w, py + h])
    leaders = []

    def position(plane, choices, length, angular=False):
        l, _b, r, _t = box(plane)
        opts = []
        for index, (p, q) in enumerate(choices):
            for side in (-1, 1):
                for shift in (13, -13, 25, -25, 38, -38, 51, -51, 65, -65):
                    outside = (
                        56
                        if side < 0
                        else (90 if plane == "XY" and width > 900 else 43)
                    )
                    if angular and side < 0 and l - outside - length < 29:
                        # A long note may fit in the gap outside the leftmost
                        # size line. Avoid drawing all the way across the part.
                        outside = max(35, l - length - 30)
                    a = (l if side < 0 else r) + side * (outside + length / 2)
                    c = q + shift
                    if angular:
                        # Notes sit on a horizontal shelf at the end of the leader.
                        elbow = [a - side * length / 2, c - 3]
                    else:
                        elbow = [a, c]
                    rect = [a - length / 2, c - 4, a + length / 2, c + 4]
                    if (
                        rect[0] < 29
                        or rect[2] > width - 9
                        or rect[1] < 72
                        or rect[3] > height - 10
                    ):
                        continue
                    cost = dist([p, q], elbow) * 2 + abs(shift) / 4
                    # Text must stay legible even if a longer leader is needed.
                    if any(reflow.gap(o, rect) < 1.5 for o in occupied):
                        continue
                    cost += 1000 * sum(reflow.gap(o, rect) < 3 for o in occupied)
                    cost += 1000 * sum(reflow.gap(rect, box(k)) < 6 for k in PLANE)
                    cost += 1500 * sum(
                        reflow.crosses([p, q], elbow, x1, x2) for x1, x2 in leaders
                    )
                    for X, Y, U, V in occupied:
                        if reflow.crosses(
                            [p, q], elbow, [X, Y], [U, V]
                        ) or reflow.crosses([p, q], elbow, [X, V], [U, Y]):
                            cost += 80
                    opts.append((cost, index, a, c, side, elbow, rect))
        if not opts:
            raise LayoutUnavailable("Cannot place label")
        _, index, a, c, side, elbow, rect = min(opts)
        occupied.append(rect)
        leaders.append((choices[index], elbow))
        return index, a, c, side, elbow

    for bore in data["bores"]:
        plane = bore["plane"]
        view, u, v = PLANE[plane]
        radius = bore["diameter"] / 2
        choices = []
        anchors = []
        for i in bore["members"]:
            item = spec["holes"][i]
            p = item["start"]
            try:
                anchor = block.bind(bodies, plate_frame.world(ref, *p), radius)
            except ValueError:
                continue
            choices.append(project(plane, [p[u], p[v]]))
            anchors.append((p, anchor))
        if not anchors:
            raise LayoutUnavailable("No NX circular rim")
        length = 4 * (len(bore["prefix"] + bore["suffix"]) + len(num(2 * radius)) + 1)
        k, px, py, side, _ = position(plane, choices, length)
        p, anchor = anchors[k]
        target = p.copy()
        target[u] += radius * side * (-1 if plane == "YZ" else 1)
        kwargs = {
            "after_text": bore["suffix"],
            "horizontal_text": side > 0,
            "radial_aligned": side < 0,
        }
        if bore["prefix"]:
            kwargs["before_text"] = bore["prefix"]
        dims.append(
            block.dimension(
                bore["id"],
                view,
                "diameter",
                radius * 2,
                anchor,
                px,
                py,
                target_model_mm=plate_frame.world(ref, *target),
                single_leader=side > 0,
                **kwargs,
            )
        )
    for call in data["calls"]:
        plane = call["plane"]
        target = project(plane, call["target"])
        length = len(call["text"]) * 3.8 + 2
        _, px, py, side, elbow = position(plane, [target], length, True)
        notes.append(
            {
                "id": "R02_" + call["id"],
                "text": [call["text"]],
                "x_mm": px - length / 2 + 1,
                "y_mm": py + 2,
                "height_mm": 3.5,
                "leader_paper_mm": [target, elbow],
            }
        )
        dx, dy = [
            (a - b) / dist(target, elbow) for a, b in zip(elbow, target, strict=True)
        ]
        sheet["frame"]["lines_mm"].append([elbow, [elbow[0] + side * length, elbow[1]]])
        for t in (-0.46, 0, 0.46):
            sheet["frame"]["lines_mm"].append(
                [target, [target[0] + 3.2 * dx - t * dy, target[1] + 3.2 * dy + t * dx]]
            )
    return sheet


def decode_stages(hole, dim):
    """Read visible diameters and depths. The exit of a through hole is topological."""
    shown = dim["after_text"][0]
    diameters = [round(dim["actual_mm"], dim["decimal_places"])]
    diameters.extend(map(float, re.findall(r"<O>([0-9.]+)", shown)))
    depths = list(map(float, re.findall(r"DP([0-9.]+)", shown)))
    if shown.endswith(" THRU"):
        depths.append(sum(length for _, length in hole["stages"]))
    elif match := re.search(r" L([0-9.]+)$", shown):
        depths.append(sum(depths) + float(match[1]))
    if len(diameters) != len(hole["stages"]) or len(depths) != len(diameters):
        raise ValueError("Incomplete hole dimensions")
    stages = []
    previous = 0
    for d, depth in zip(diameters, depths, strict=True):
        if not d > 0 or not depth > previous:
            raise ValueError("Invalid hole stack")
        stages.append([d, round(depth - previous, 9)])
        previous = depth
    return stages


def readback(step, native):
    """Re-evaluate native witnesses against the dimension plan, including plane and drill side."""
    from copy import deepcopy

    spec = step["coordinate_spec"]
    data = requirements(spec, revision=step.get("view_annotations", 1))
    dims = {d["id"]: d for d in native["dimensions"]}
    notes = {n["id"]: n for n in native["notes"]}
    ref = contour.reference(step, spec)
    values = dict(zip(contour.KEYS, spec["size"], strict=True))
    if len(dims) != len(native["dimensions"]) or len(notes) != len(native["notes"]):
        raise ValueError("Duplicate NX annotation id")
    if any(not isfinite(d["actual_mm"]) for d in dims.values()):
        raise ValueError("Non-finite NX dimension")
    fmt = format_for(spec)
    centres = contour.view_origins(spec, fmt)
    # Topology and repeated-feature correspondence remain source-derived.
    result = deepcopy(spec)
    stations = {}
    for j, (key, size) in enumerate(values.items()):
        d = dims[key]
        stations[j, 0] = 0
        stations[j, size] = round(d["actual_mm"], d["decimal_places"])
    for span in data["spans"]:
        d = dims[span["id"]]
        view, u, _v = PLANE[span["plane"]]
        j = span["axis"]
        w = d["association_witnesses"]
        if len(w) != 2 or d["dimension_type"] != (
            "HorizontalDimension" if j == u else "VerticalDimension"
        ):
            raise ValueError("Wrong projection for span")
        for a, key in zip(w, "ab", strict=True):
            p = plate_frame.local(ref, a["pick_mm"])
            if a["view"] != "IX75_" + view or not abs(p[j] - span[key]) <= 0.0001:
                raise ValueError("Dimension associated to wrong station " + d["id"])
        values[span["id"]] = span["b"] - span["a"]
        endpoint = round(
            stations[j, span["a"]] + round(d["actual_mm"], d["decimal_places"]), 9
        )
        if abs(endpoint - span["b"]) > 1e-5:
            raise ValueError("Broken chain " + d["id"])
        stations[j, span["b"]] = endpoint

    def locate(j, original):
        shown = stations[j, original]
        # The original archived NX plans retained sub-micrometre input
        # precision at oblique stations. Never round a newly issued chain back.
        if step.get("view_annotations", 1) < 2 and original != round(original, 6):
            return original
        return shown

    for plane, loop in result["loops"].items():
        for p in loop:
            for k, j in enumerate(PLANE[plane][1:]):
                if (j, p[k]) in stations:
                    p[k] = locate(j, p[k])
    for bore in data["bores"]:
        d = dims[bore["id"]]
        w = d["association_witnesses"][0]
        p = plate_frame.local(ref, w["pick_mm"])
        if (
            d["dimension_type"] not in ("HoleDimension", "DiameterDimension")
            or w["view"] != "IX75_" + PLANE[bore["plane"]][0]
            or min(dist(p, spec["holes"][i]["start"]) for i in bore["members"]) > 0.001
            or d["after_text"] != [bore["suffix"]]
            or d["before_text"] != ([bore["prefix"]] if bore["prefix"] else [])
        ):
            raise ValueError(
                "Wrong diameter, depth, quantity, side or centre " + d["id"]
            )
        values[bore["id"]] = bore["diameter"]
        for i in bore["members"]:
            hole = result["holes"][i]
            hole["stages"] = decode_stages(spec["holes"][i], d)
            for j in PLANE[bore["plane"]][1:]:
                hole["start"][j] = locate(j, hole["start"][j])
    for label in data["calls"]:
        n = notes["R02_" + label["id"]]
        if n["text"] != [label["text"]] or len(n.get("leader_paper_mm", [])) != 2:
            raise ValueError("Missing feature leader")
        plane = label["plane"]
        target = project_point(
            plane, label["target"], centres[PLANE[plane][0]], spec["size"], fmt[-1]
        )
        a, b = n["leader_paper_mm"]
        width = len(label["text"]) * 3.8 + 2
        if not (
            dist(target, a) <= 0.02
            and abs(n["y_mm"] - 5 - b[1]) <= 0.02
            and min(abs(n["x_mm"] - 1 + offset - b[0]) for offset in (0, width)) <= 0.02
        ):
            raise ValueError("Leader does not connect feature to note " + n["id"])
    if set(dims) != set(values) or any(
        n.startswith(("R02_CELL", "R02_TABLE")) for n in notes
    ):
        raise ValueError("Unexpected coordinates or missing dimension")
    for key, value in values.items():
        d = dims[key]
        if abs(round(d["actual_mm"], d["decimal_places"]) - value) > 1e-5:
            raise ValueError("Lost display precision for " + key)
    result["size"] = [
        round(dims[k]["actual_mm"], dims[k]["decimal_places"]) for k in contour.KEYS
    ]
    if result["size"] != spec["size"] or any(
        a["stages"] != b["stages"]
        for a, b in zip(result["holes"], spec["holes"], strict=True)
    ):
        raise ValueError("Displayed stock or bore differs")
    return result, values


def local_edges(step):
    """Recover only measurable straight 45-degree bevels and tangent quarter rounds."""
    from math import pi, sqrt

    faces = {f["id"]: f for f in step["topology"]["faces"]}
    origin = step["bbox_mm"][:3]
    groups = defaultdict(list)
    for f in faces.values():
        if f["kind"] not in ("plane", "cylinder"):
            continue
        adjacent = [faces[k] for k in f["neighbors"] if faces[k]["kind"] == "plane"]
        if f["kind"] == "plane":
            axes = [j for j, v in enumerate(f["normal"]) if abs(v) < 1e-9]
            if len(axes) != 1:
                continue
            j = axes[0]
            plane = NORMAL[j]
            _, u, v = PLANE[plane]
            coords = sorted(
                {
                    (round(p[u] - origin[u], 6), round(p[v] - origin[v], 6))
                    for p in f["outer_points_mm"]
                }
            )
            if len(coords) != 2 or not all(
                any(abs(a["normal"][k]) > 1 - 1e-10 for a in adjacent) for k in (u, v)
            ):
                continue
            a, b = coords
            leg = round(b[0] - a[0], 3)
            if (
                not 0 < leg <= 5
                or abs(abs(b[1] - a[1]) - leg) > 1e-6
                or abs(b[0] - a[0] - leg) > 1e-6
            ):
                continue
            if (
                abs(
                    f["area_mm2"]
                    - leg * sqrt(2) * (f["bounds_mm"][j + 3] - f["bounds_mm"][j])
                )
                > 1e-4
            ):
                continue
            target = [(x + y) / 2 for x, y in zip(a, b, strict=True)]
            label = "C" + num(leg)
        else:
            if not f["inward"] or abs(f["span_rad"] - pi / 2) > 1e-8:
                continue
            j = max(range(3), key=lambda i: abs(f["axis"][i]))
            plane = NORMAL[j]
            _, u, v = PLANE[plane]
            r = round(f["radius_mm"], 3)
            if (
                abs(f["axis"][j]) < 1 - 1e-10
                or abs(f["area_mm2"] - pi * r * f["axial_length_mm"] / 2) > 1e-5
            ):
                continue
            c = f["location_mm"]
            if not all(
                any(
                    abs(a["normal"][k]) > 1 - 1e-10
                    and abs(abs(a["location_mm"][k] - c[k]) - r) < 1e-5
                    for a in adjacent
                )
                for k in (u, v)
            ):
                continue
            target = [
                c[k]
                - origin[k]
                + (1 if f["centroid_mm"][k] > c[k] else -1) * r / sqrt(2)
                for k in (u, v)
            ]
            label = "R" + num(r)
        groups[plane, label].append((target, {"face": f["id"]}))
    return (
        [
            {
                "plane": plane,
                "target": entries[0][0],
                "text": (f"{len(entries)}X " if len(entries) > 1 else "") + label,
                "kind": "倒角" if label.startswith("C") else "圆角",
                "sources": [s for _, s in entries],
            }
            for (plane, label), entries in groups.items()
        ]
        if len(groups) <= 8
        else []
    )


def local_bores(step, q):
    """Directly dimension independently matched walls, never assume unseen bottom or tip."""
    from .bore_schedule import schedule

    size = [
        round(step["bbox_mm"][i + 3] - v, 6) for i, v in enumerate(step["bbox_mm"][:3])
    ]
    if any(v != round(v, 3) for v in size):
        return None
    holes = schedule(step, q)
    if not 1 <= len(holes) <= 35:
        return None
    for h in holes:
        h.setdefault("bottom", "wall")
    spec = {"holes": holes, "windows": [], "size": size, "loops": {}}
    if step.get("local_edges"):
        spec["edge_calls"] = local_edges(step)
    if step.get("view_annotations", 1) >= 5:
        shoulders = [set() for _ in size]
        for f in step["topology"]["faces"]:
            if f["kind"] != "plane":
                continue
            for j, component in enumerate(f["normal"]):
                if abs(component) < 1 - 1e-10:
                    continue
                position = f["bounds_mm"][j] - step["bbox_mm"][j]
                if (
                    abs(f["bounds_mm"][j + 3] - f["bounds_mm"][j]) < 1e-5
                    and abs(position - round(position, 3)) < 1e-5
                    and 0 < round(position, 3) < size[j]
                ):
                    shoulders[j].add(round(position, 3))
        if 0 < sum(map(len, shoulders)) <= 24:
            spec["shoulders"] = [sorted(v) for v in shoulders]
    return spec
