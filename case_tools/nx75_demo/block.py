"""Recognise, dimension and decode rectangular stock with stepped bores and slots."""

from itertools import combinations
from math import dist, isclose

KIND = "nx75-machined-plate"


def near(a, b):
    return isclose(a, b, abs_tol=1e-5, rel_tol=0)


def feature_spec(step, q):
    """Match each cylinder to a coaxial segment or one end of a through slot."""
    if (
        not step.get("closed_solid")
        or len(q["solids"]) != 1
        or q["solids"][0]["errors"]
    ):
        return
    box = step["bbox_mm"]
    size = [round(b - a, 6) for a, b in zip(box[:3], box[3:], strict=True)]
    t = size[2]
    holes, slots = [], []
    walls = list(step["cylinders"])
    if not walls or any(
        not w["inward"] or not near(abs(w["axis"][2]), 1) for w in walls
    ):
        return
    for h in q["solids"][0]["holes"]:
        if (
            h["spotface"]
            or h["csink"]
            or h["bottom"] not in ("flat", "through")
            or not near(h["axis"][2], -1)
        ):
            return
        x, y, z = h["location"]
        if not near(z, box[5]):
            return
        cbore = h["cbore"]
        for seg in [cbore, h] if cbore else [h]:
            hits = [
                w
                for w in walls
                if w["seam_mm"]
                and near(w["diameter_mm"], seg["diameter"])
                and dist(w["center"][:2], [x, y]) < 1e-5
                and near(w["bounds_mm"][5], z)
                and near(w["bounds_mm"][2], z - seg["depth"])
            ]
            if len(hits) != 1:
                return
            walls.remove(hits[0])
            z -= seg["depth"]
        if (h["bottom"] == "through") != near(z, box[2]):
            return
        hole = {
            "x": round(x - box[0], 6),
            "y": round(y - box[1], 6),
            "diameter": round(h["diameter"], 6),
            "depth": round(box[5] - z, 6),
            "side": "top",
        }
        if cbore:
            hole["cbore"] = {k: round(cbore[k], 6) for k in ("diameter", "depth")}
        holes.append(hole)
    for a, b in combinations(walls, 2):
        if a["seam_mm"] or b["seam_mm"]:
            continue
        if not near(a["diameter_mm"], b["diameter_mm"]):
            continue
        if not all(near(e["bounds_mm"][i], box[i]) for e in [a, b] for i in (2, 5)):
            continue
        left, right = sorted([w["center"][:2] for w in (a, b)])
        if not near(left[1], right[1]) or near(left[0], right[0]):
            continue
        ends = [
            [round(v - origin, 6) for v, origin in zip(p, box[:2], strict=True)]
            for p in (left, right)
        ]
        slots.append({"a": ends[0], "b": ends[1], "width": round(a["diameter_mm"], 6)})
    if len(walls) != 2 * len(slots) or len(slots) > 1 or not holes:
        return
    holes.sort(key=lambda h: (h["y"], h["x"]))
    if (
        not slots
        and not any(h.get("cbore") for h in holes)
        and sum(h["depth"] < t for h in holes) < 2
    ):
        return
    # Stock volume is a quick rejection screen. The final Boolean proof also
    # rules out other cutouts, bosses, intersections and unrecognised edge relief.
    from math import pi

    v = size[0] * size[1] * size[2]
    for hole in holes:
        v -= pi / 4 * hole["diameter"] ** 2 * hole["depth"]
        if cb := hole.get("cbore"):
            v -= pi / 4 * (cb["diameter"] ** 2 - hole["diameter"] ** 2) * cb["depth"]
    for slot in slots:
        v -= t * (
            slot["width"] * dist(slot["a"], slot["b"]) + pi / 4 * slot["width"] ** 2
        )
    if abs(v - step["volume_sum_mm3"]) > 1e-4:
        return
    return {"size": size, "holes": holes, "slots": slots}


def layout(spec):
    """Dimensions are shared only on common axes and identical hole profiles."""
    w, h, t = spec["size"]
    groups = {}
    coords = [set(), set()]
    sections = {}
    for hole in spec["holes"]:
        cb = hole.get("cbore", {})
        key = (hole["diameter"], hole["depth"], cb.get("diameter"), cb.get("depth"))
        groups.setdefault(key, []).append((hole["x"], hole["y"]))
        for i, k in enumerate(("x", "y")):
            coords[i].add(hole[k])
    for slot in spec["slots"]:
        for k in ("a", "b"):
            for i in (0, 1):
                coords[i].add(slot[k][i])
    coords = [sorted(c) for c in coords]
    for i, ((dia, depth, bore, step), positions) in enumerate(groups.items(), 1):
        if bore or not near(depth, t):
            sections.setdefault(positions[0][1], []).append(i)
    vals = {"LENGTH": w, "WIDTH": h, "THICKNESS": t}
    for axis, arr in zip("XY", coords, strict=True):
        prev = 0
        for i, v in enumerate(arr, 1):
            vals[f"{axis}_{i}"] = v - prev
            prev = v
    for i, (dia, depth, bore, step) in enumerate(groups, 1):
        vals[f"H{i}_D"] = dia
        if bore:
            vals[f"H{i}_CB"] = bore
            vals[f"H{i}_STEP"] = step
        if not near(depth, t):
            vals[f"H{i}_DEPTH"] = depth
    for i, slot in enumerate(spec["slots"], 1):
        vals[f"S{i}_WIDTH"] = slot["width"]
    return vals, coords, groups, sections


def decode(spec, readback):
    """Use topology only to index the labelled axes, not to supply any lengths."""
    _, coords, groups, _ = layout(spec)
    measures = {d["id"]: round(d["actual_mm"], d["decimal_places"]) for d in readback}
    size = [measures[k] for k in ("LENGTH", "WIDTH", "THICKNESS")]
    xy = []
    for axis, arr in zip("XY", coords, strict=True):
        prev = 0
        axis_values = {}
        for i, v in enumerate(arr, 1):
            prev += measures[f"{axis}_{i}"]
            axis_values[v] = prev
        xy.append(axis_values)
    holes, slots = [], []
    for i, positions in enumerate(groups.values(), 1):
        for x, y in positions:
            hole = {
                "x": xy[0][x],
                "y": xy[1][y],
                "diameter": measures[f"H{i}_D"],
                "depth": measures.get(f"H{i}_DEPTH", size[2]),
                "side": "top",
            }
            if f"H{i}_CB" in measures:
                hole["cbore"] = {
                    "diameter": measures[f"H{i}_CB"],
                    "depth": measures[f"H{i}_STEP"],
                }
            holes.append(hole)
    for i, slot in enumerate(spec["slots"], 1):

        def point(p):
            return [xy[0][p[0]], xy[1][p[1]]]

        slots.append(
            {
                "a": point(slot["a"]),
                "b": point(slot["b"]),
                "width": measures[f"S{i}_WIDTH"],
            }
        )
    return {"size": size, "holes": holes, "slots": slots}


def scale(spec):
    vals, _, groups, cuts = layout(spec)
    w, h, t = spec["size"]
    if (
        not 1 <= len(cuts) <= 2
        or len(groups) > 5
        or any(abs(x - round(x, 3)) > 1e-7 for x in vals.values())
    ):
        return
    for indices in cuts.values():
        if len(indices) > 1 or any(
            near(k[1], spec["size"][2]) is False and k[2] for k in groups
        ):
            return
    for den in (0.2, 0.5, 1, 2, 5, 10):
        if (
            w / den <= 320
            and h / den <= 201
            and t / den <= 46
            and min(v / den for k, v in vals.items() if k.startswith(("X_", "Y_")))
            >= 17
            and min(k[0] for k in groups) / den >= 6
        ):
            return den


def bind(bodies, point, radius=None):
    for b in bodies:
        for e in b["edges"]:
            if radius is None:
                if (
                    e["kind"] != "Linear"
                    or min(dist(e[k], point) for k in ("a", "b")) > 0.001
                ):
                    continue
            elif (
                e["kind"] != "Circular"
                or not near(radius, e["radius_mm"])
                or dist(e["center_mm"], point) > 0.001
            ):
                continue
            return {
                "body_index": b["body_index"],
                "edge_index": e["index"],
                "edge_journal_id": e["journal_id"],
                "model_point": point,
                "association": "center" if radius is not None else "endpoint",
            }
    raise ValueError(f"Missing NX edge at {point}, radius {radius}")


def dimension(key, view, kind, nominal, a, x, y, b=None, **style):
    dim = dict(
        id=key,
        view_id=view,
        kind=kind,
        expected_mm=nominal,
        body_index=a["body_index"],
        edge_index=a["edge_index"],
        arrow_mm=3,
        text_height_mm=3.5,
        x_mm=x,
        y_mm=y,
        decimal_places=next(i for i in range(4) if near(round(nominal, i), nominal)),
        **style,
    )
    if b is not None:
        dim.update(a=a, b=b)
    return dim


def plan(step, spec, bodies):
    vals, coords, groups, cuts = layout(spec)
    den = scale(spec)
    w, h, t = spec["size"]
    ox, oy, oz = step["bbox_mm"][:3]
    cx, cy = 228, 416
    l, r = cx - w / (2 * den), cx + w / (2 * den)
    bottom, top = cy - h / (2 * den), cy + h / (2 * den)
    views = [
        {
            "id": "FRONT",
            "kind": "base",
            "matrix": [1, 0, 0, 0, 1, 0, 0, 0, 1],
            "x_mm": cx,
            "y_mm": cy,
            "scale_denominator": den,
            "calibration_model_mm": [ox + w / 2, oy + h / 2, oz + t / 2],
        }
    ]

    def edge(x, y, z=t, d=None):
        return bind(bodies, [ox + x, oy + y, oz + z], d / 2 if d else None)

    dims, axes = [], []
    centers, radii = {}, {}
    for (d, _, bore, _), positions in groups.items():
        for x, y in positions:
            centers[x, y] = edge(x, y, t, bore or d)
            radii[x, y] = (bore or d) / 2
    for slot in spec["slots"]:
        for k in ("a", "b"):
            x, y = slot[k]
            centers[x, y] = edge(x, y, t, slot["width"])
            radii[x, y] = slot["width"] / 2

    def linear(key, a, b, x, y, vertical=False, view="FRONT"):
        dims.append(
            dimension(
                key,
                view,
                "vertical" if vertical else "horizontal",
                vals[key],
                a,
                x,
                y,
                b,
            )
        )

    linear("LENGTH", edge(0, h), edge(w, h), cx, top + 40)
    linear("WIDTH", edge(0, 0), edge(0, h), l - 34, cy, True)
    for axis, arr in zip("XY", coords, strict=True):
        prev = 0
        start = edge(0, h if axis == "X" else 0)
        for i, v in enumerate(arr, 1):
            vertical = axis == "Y"
            keys = sorted([k for k in centers if k[int(vertical)] == v])
            end = centers[keys[0] if vertical else keys[-1]]
            mid = (v + prev) / (2 * den)
            x, y = (l - 20, bottom + mid) if vertical else (l + mid, top + 18)
            linear(f"{axis}_{i}", start, end, x, y, vertical)
            start, prev = end, v
            alt = 1 if axis == "X" else 0
            a, b = min(k[alt] for k in keys), max(k[alt] for k in keys)
            extent = max(radii[key] for key in keys)
            start_u, end_u = (a - extent) / den - 3, (b + extent) / den + 3
            axes.append(
                [[l + start_u, bottom + v / den], [l + end_u, bottom + v / den]]
                if vertical
                else [[l + v / den, bottom + start_u], [l + v / den, bottom + end_u]]
            )
    sections = {}
    for j, (v, indices) in enumerate(cuts.items()):
        name = chr(65 + j)
        y = 228 - j * 101 if len(cuts) == 2 else 185
        a = centers[list(groups.values())[indices[0] - 1][0]]
        views.append(
            dict(
                id=name,
                kind="section",
                parent="FRONT",
                cut_direction=[1, 0, 0],
                arrow_direction=[0, 1, 0],
                section_caption=True,
                x_mm=cx,
                y_mm=y,
                scale_denominator=den,
                **a,
            )
        )
        if not j:
            linear("THICKNESS", edge(w, 0, 0), edge(w, 0), r + 11, y, True, name)
        for i in indices:
            sections[i] = (name, y)
    for i, ((dia, depth, bore, cbdepth), positions) in enumerate(groups.items(), 1):
        x, y = positions[0]
        u, v = l + x / den, bottom + y / den
        prefix = {"before_text": f"{len(positions)}X "} if len(positions) > 1 else {}

        def diameter(suffix, d, z, sx, sy, u=u, v=v, x=x, y=y, i=i, prefix=prefix):
            a = edge(x, y, z, d)
            dims.append(
                dimension(
                    f"H{i}_{suffix}",
                    "FRONT",
                    "diameter",
                    d,
                    a,
                    u + sx,
                    v + sy,
                    target_model_mm=[ox + x + d / 2, oy + y, oz + z],
                    single_leader=True,
                    **prefix,
                )
            )

        diameter(
            "D",
            dia,
            t - (cbdepth or 0),
            24 if x < w / 2 else -24,
            -(dia / den / 2 + (9 if bore else 15)),
        )
        if bore:
            diameter("CB", bore, t, 31, bore / den / 2 + 13)
            section, sv = sections[i]
            linear(
                f"H{i}_STEP",
                edge(x, y, t - cbdepth, bore),
                edge(x, y, t, bore),
                l - 14 if x < w / 2 else r + 19,
                sv + (t - cbdepth) / (2 * den),
                True,
                section,
            )
        if not near(depth, t):
            section, sv = sections[i]
            linear(
                f"H{i}_DEPTH",
                edge(x, y, t - depth, dia),
                edge(x, y, t - (cbdepth or 0), dia)
                if not bore
                else edge(x, y, t, bore),
                l - 14 if x < w / 2 else r + 19,
                sv + (t - depth) / (2 * den),
                True,
                section,
            )
    for i, slot in enumerate(spec["slots"], 1):
        x, y = slot["b"]
        rad = slot["width"] / 2
        linear(
            f"S{i}_WIDTH",
            edge(x, y - rad),
            edge(x, y + rad),
            l + (x + rad) / den + 21,
            bottom + y / den,
            True,
        )
    notes = []

    def note(k, text, x, y, height=3.5):
        notes.append(
            {
                "id": "R02_" + k,
                "text": [text],
                "x_mm": x,
                "y_mm": y,
                "height_mm": height,
            }
        )

    note("TITLE", "安装板    零件图", 269, 58, 5)
    note("ID", step["source_sha256"][:12], 269, 38)
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"
    note("SCALE", "A2    比例 " + ratio + "   共 1 张", 269, 22)
    note("RULE", "技术要求", 35, 57, 4)
    note(
        "THRU",
        "1. 未注深度的圆孔及长圆槽均贯穿，长圆槽两端为半圆。"
        if spec["slots"]
        else "1. 未注深度的圆孔贯穿板厚。",
        35,
        43,
    )
    note("CONFIRM", "2. 材料、配合及公差待确认。几何审阅稿，未放行制造。", 35, 31)
    note("UNIT", "第一角法    单位 mm", 35, 18)
    frame = [
        [[25, 5], [415, 5]],
        [[415, 5], [415, 589]],
        [[415, 589], [25, 589]],
        [[25, 589], [25, 5]],
        [[25, 68], [415, 68]],
        [[258, 5], [258, 68]],
        [[258, 45], [415, 45]],
        [[258, 28], [415, 28]],
    ]
    return {
        "name": "PLATE",
        "width_mm": 420,
        "height_mm": 594,
        "scale_denominator": den,
        "projection": "first",
        "line_group_mm": [0.5, 0.25],
        "views": views,
        "dimensions": dims,
        "center_lines_mm": axes,
        "notes": notes,
        "frame": {
            "lines_mm": frame,
            "notes": [],
            "margins_mm": {"left": 25, "right": 5, "bottom": 5, "top": 5},
            "titleblock_mm": [258, 5, 415, 68],
        },
    }
