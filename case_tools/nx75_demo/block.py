"""Recognise, dimension and decode rectangular stock with stepped bores and slots."""

from itertools import pairwise
from math import dist, isclose, isfinite, pi

from . import plate_frame

KIND = "nx75-machined-plate"


def near(a, b):
    return isclose(a, b, abs_tol=1e-5, rel_tol=0)


def _cap(center, radius, parts):
    """Identify a semicircle, including two quadrants split at the seam."""
    for axis in (0, 1):
        cross = 1 - axis
        x, y = center[axis], center[cross]
        # Transverse intervals must cover the diameter exactly once.
        spans = sorted((b[cross], b[cross + 3]) for b in parts)
        if len(spans) == 2:
            if not (near(spans[0][1], y) and near(spans[1][0], y)):
                continue
        elif len(spans) != 1:
            return
        if not near(spans[0][0], y - radius) or not near(spans[-1][1], y + radius):
            continue
        for start, lo in ((True, x - radius), (False, x)):
            if all(near(b[axis], lo) and near(b[axis + 3], lo + radius) for b in parts):
                return axis, start


def _slots(walls, box):
    """Pair opposing half cylinders in order along each line of tangency."""
    caps = {}
    for wall in walls:
        bounds = wall["bounds_mm"]
        if wall["seam_mm"] or not all(near(bounds[i], box[i]) for i in (2, 5)):
            return
        center = tuple(round(v, 6) for v in wall["center"][:2])
        caps.setdefault((center, round(wall["diameter_mm"], 6)), []).append(bounds)

    rows = {}
    for (center, width), parts in caps.items():
        cap = _cap(center, width / 2, parts)
        if cap is None:
            return
        axis, start = cap
        p = [round(center[i] - box[i], 6) for i in (0, 1)]
        rows.setdefault((axis, p[1 - axis]), []).append((p[axis], start, width, p))

    slots = []
    for row in rows.values():
        if len(row) % 2:
            return
        row.sort()
        for i in range(0, len(row), 2):
            lo, start, width, a = row[i]
            hi, end, other, b = row[i + 1]
            if not start or end or width != other or near(lo, hi):
                return
            slots.append({"a": a, "b": b, "width": width})
    return sorted(slots, key=lambda s: (s["a"][1], s["a"][0]))


def _hole(h, box, walls):
    """Consume one complete stack from the entry face towards the far face."""
    if (
        h["csink"]
        or (h["spotface"] and h["cbore"])
        or h["bottom"] not in ("flat", "through")
        or not near(abs(h["axis"][2]), 1)
        or not all(near(c, 0) for c in h["axis"][:2])
    ):
        return
    x, y, z = h["location"]
    top = h["axis"][2] < 0
    start, end = (5, 2) if top else (2, 5)
    if not near(z, box[start]):
        return
    # A single cylindrical spotface and a counterbore have the same two
    # dimensions. Retain the existing spec for either verified geometry.
    recess = h["cbore"] or h["spotface"]
    if recess and recess["diameter"] <= h["diameter"]:
        return
    cbore = None
    for seg in (recess, h) if recess else (h,):
        hits = [
            w
            for w in walls
            if (w.get("full") or w.get("seam_mm"))
            and near(w["diameter_mm"], seg["diameter"])
            and dist(w["center"][:2], [x, y]) < 1e-5
            and near(w["bounds_mm"][start], z)
        ]
        if len(hits) != 1:
            return
        wall = hits[0]
        walls.remove(wall)
        bounds = wall["bounds_mm"]
        depth = round(bounds[5] - bounds[2], 6)
        # Quiddity 0.3.12 reports segment depths to 0.01 mm. Never sum
        # rounded depths or let the rounding move the next segment's datum.
        if not (depth > 0 and seg["depth"] > 0) or not (
            near(depth, seg["depth"]) or near(round(depth, 2), seg["depth"])
        ):
            return
        z = bounds[end]
        if seg is recess:
            cbore = {"diameter": round(wall["diameter_mm"], 6), "depth": depth}
    if not box[2] - 1e-5 <= z <= box[5] + 1e-5:
        return
    through = h["bottom"] == "through"
    if through != near(z, box[end]):
        return
    hole = {
        "x": round(x - box[0], 6),
        "y": round(y - box[1], 6),
        "diameter": round(wall["diameter_mm"], 6),
        "depth": round(abs((box[end] if through else z) - box[start]), 6),
        "side": "top" if top else "bottom",
    }
    if cbore:
        hole["cbore"] = cbore
    return hole


def feature_spec(step, q):
    """Match each cylinder to a coaxial segment or one end of a through slot."""
    if (
        not step.get("closed_solid")
        or len(q["solids"]) != 1
        or q["solids"][0]["errors"]
        or (q["solids"][0].get("chamfers") and step.get("measurement_version") != 6)
    ):
        return
    frame = None
    inputs = q["solids"][0]["holes"]
    if step.get("measurement_version") == 6:
        data = plate_frame.features(step, q["solids"][0])
        if not data:
            return
        frame, size, walls, inputs, slots = data
        box = [0, 0, 0, *size]
    else:
        box = step["bbox_mm"]
        size = [round(b - a, 6) for a, b in zip(box[:3], box[3:], strict=True)]
        walls = list(step["cylinders"])
    t = size[2]
    holes = []
    if not frame and (
        not walls
        or any(
            not w["inward"]
            or not near(abs(w["axis"][2]), 1)
            or not all(near(c, 0) for c in w["axis"][:2])
            or not w["diameter_mm"] > 0
            for w in walls
        )
    ):
        return
    for h in inputs:
        hole = _hole(h, box, walls)
        if hole is None:
            return
        if h.get("bevel"):
            hole["bevel"] = h["bevel"]
        holes.append(hole)
    if any(h.get("bevel") for h in holes) and (
        not uniform_bevels(holes) or len(bevel_text(holes)) > 54
    ):
        return
    if frame:
        if walls:
            return
    else:
        slots = _slots(walls, box)
    if slots is None:
        return
    holes.sort(key=lambda h: (h["y"], h["x"], h["side"] != "top"))
    if (
        not frame
        and not slots
        and not any(h.get("cbore") for h in holes)
        and not any(h["side"] == "bottom" and h["depth"] < t for h in holes)
        and sum(h["depth"] < t for h in holes) < 2
    ):
        return
    # Stock volume is a quick rejection screen. The final Boolean proof also
    # rules out other cutouts, bosses, intersections and unrecognised edge relief.
    v = size[0] * size[1] * size[2]
    loop = frame.pop("loop", None) if frame else None
    if loop:
        if not (slots or any(h.get("cbore") for h in holes)):
            return
        v = t * outline_area(loop)
    for hole in holes:
        v -= pi / 4 * hole["diameter"] ** 2 * hole["depth"]
        if cb := hole.get("cbore"):
            v -= pi / 4 * (cb["diameter"] ** 2 - hole["diameter"] ** 2) * cb["depth"]
        for c in hole.get("bevel", {}).values():
            r = hole.get("cbore", hole)["diameter"] / 2
            v -= pi * c * c * (r + c / 3)
    for slot in slots:
        v -= t * (
            slot["width"] * dist(slot["a"], slot["b"]) + pi / 4 * slot["width"] ** 2
        )
    if not abs(v - step["volume_sum_mm3"]) <= 1e-4:
        return
    return {
        "size": size,
        "holes": holes,
        "slots": slots,
        **({"frame": frame} if frame else {}),
        **({"loop": loop} if loop else {}),
    }


def uniform_bevels(holes):
    grouped = {}
    for h in holes:
        key = h.get("cbore", h)["diameter"]
        if grouped.setdefault(key, h.get("bevel")) != h.get("bevel"):
            return False
    return True


def bevel_text(holes):
    items = []
    for h in holes:
        d = h.get("cbore", h)["diameter"]
        ends = h.get("bevel", {})
        if not ends:
            continue
        label = ("沉孔" if "cbore" in h else "孔") + f"直径{d:g}"
        if len(ends) == 2 and ends["top"] == ends["bottom"]:
            items.append(label + f"两端 C{ends['top']:g}")
        else:
            for key, name in (("top", "正面"), ("bottom", "反面")):
                if key in ends:
                    items.append(label + name + f" C{ends[key]:g}")
    return "，".join(dict.fromkeys(items))


def outline_area(loop):
    return abs(sum(x * b - y * a for (x, y), (a, b) in pairwise(loop + [loop[0]]))) / 2


def outline_axes(spec):
    return [sorted({p[i] for p in spec["loop"]}) for i in (0, 1)]


def _section_rows(groups, thickness):
    """Share cuts across profiles when a repeated hole lies on another row."""
    rows, first = {}, {}
    for i, ((_, depth, bore, _), positions) in enumerate(groups.items(), 1):
        if bore or not near(abs(depth), thickness):
            first.setdefault(positions[0][1], []).append(i)
            for _, y in positions:
                rows.setdefault(y, set()).add(i)
    # Preserve the cut order for plates already handled by R4.
    if len(first) <= 2 and all(k[1] > 0 for k in groups):
        return first
    selected = {}
    while rows:
        y = max(rows, key=lambda key: len(rows[key]))
        covered = rows.pop(y)
        selected[y] = sorted(covered)
        rows = {k: v - covered for k, v in rows.items() if v - covered}
    return dict(sorted(selected.items(), key=lambda item: item[1][0]))


def layout(spec):
    """Return R4 values, coordinates, four-field profile groups and cuts.

    Only the group key signs the total depth (negative for bottom entry).
    The spec, display values and all decoded dimensions are positive lengths.
    """
    w, h, t = spec["size"]
    groups = {}
    coords = [set(), set()]
    for hole in spec["holes"]:
        cb = hole.get("cbore") or {}
        depth = hole["depth"] * (-1 if hole.get("side") == "bottom" else 1)
        key = (hole["diameter"], depth, cb.get("diameter"), cb.get("depth"))
        groups.setdefault(key, []).append((hole["x"], hole["y"]))
        for i, k in enumerate(("x", "y")):
            coords[i].add(hole[k])
    for slot in spec["slots"]:
        for k in ("a", "b"):
            for i in (0, 1):
                coords[i].add(slot[k][i])
    coords = [sorted(c) for c in coords]
    sections = _section_rows(groups, t)
    if not sections and spec["slots"]:
        # A through slot still needs a real section for the thickness dimension.
        sections[spec["slots"][0]["a"][1]] = []
    if not sections and groups:
        sections[next(iter(groups.values()))[0][1]] = [1]
    vals = {"LENGTH": w, "WIDTH": h, "THICKNESS": t}
    if "loop" in spec:
        for key, values in zip("UV", outline_axes(spec), strict=True):
            for i, (a, b) in enumerate(pairwise(values[:-1]), 1):
                vals[f"{key}_{i}"] = b - a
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
        if not near(abs(depth), t):
            vals[f"H{i}_DEPTH"] = abs(depth)
    for i, slot in enumerate(spec["slots"], 1):
        vals[f"S{i}_WIDTH"] = slot["width"]
    return vals, coords, groups, sections


def decode(spec, readback, notes=()):
    """Use topology only to index the labelled axes, not to supply any lengths."""
    vals, coords, groups, _ = layout(spec)
    measures = {}
    for d in readback:
        key = d["id"]
        value = round(d["actual_mm"], d["decimal_places"])
        if key in measures or not isfinite(value) or value <= 0:
            raise ValueError(f"Invalid or duplicate plate dimension {key}")
        measures[key] = value
    if measures.keys() != vals.keys():
        raise ValueError(
            f"Missing or unexpected dimensions: {measures.keys() ^ vals.keys()}"
        )
    size = [measures[k] for k in ("LENGTH", "WIDTH", "THICKNESS")]
    outline = {}
    if "loop" in spec:
        maps = []
        for key, values, lim in zip("UV", outline_axes(spec), size[:2], strict=True):
            chain = {0: 0, values[-1]: lim}
            for i, (a, b) in enumerate(pairwise(values[:-1]), 1):
                chain[b] = round(chain[a] + measures[f"{key}_{i}"], 6)
            maps.append(chain)
        outline["loop"] = [[maps[0][x], maps[1][y]] for x, y in spec["loop"]]
    xy = []
    for axis, arr in zip("XY", coords, strict=True):
        prev = 0
        axis_values = {}
        for i, v in enumerate(arr, 1):
            prev = round(prev + measures[f"{axis}_{i}"], 6)
            axis_values[v] = prev
        xy.append(axis_values)
    holes, slots = [], []
    for i, ((_, signed_depth, _, _), positions) in enumerate(groups.items(), 1):
        for x, y in positions:
            hole = {
                "x": xy[0][x],
                "y": xy[1][y],
                "diameter": measures[f"H{i}_D"],
                "depth": measures.get(f"H{i}_DEPTH", size[2]),
                "side": "top" if signed_depth > 0 else "bottom",
            }
            if f"H{i}_CB" in measures:
                hole["cbore"] = {
                    "diameter": measures[f"H{i}_CB"],
                    "depth": measures[f"H{i}_STEP"],
                }
            source = next(
                h
                for h in spec["holes"]
                if (h["x"], h["y"], h.get("side", "top")) == (x, y, hole["side"])
            )
            if "bevel" in source:
                hole["bevel"] = source["bevel"]
            holes.append(hole)
    bevel = bevel_text(spec["holes"])
    if bevel and [n["text"] for n in notes if n["id"] == "R02_BEVEL"] != [
        [bevel + "。倒角均为 45 度。"]
    ]:
        raise ValueError("Missing chamfer instruction")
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
    return {
        "size": size,
        "holes": holes,
        "slots": slots,
        **({"frame": spec["frame"]} if "frame" in spec else {}),
        **outline,
    }


def _section_dimensions(width, vals, groups, cuts):
    """Choose a real hole on each cut and distinct offsets from the stock edges."""
    rows = {i: row for row, indices in cuts.items() for i in indices}
    reps = {
        i: next(p for p in positions if i not in rows or p[1] == rows[i])
        for i, positions in enumerate(groups.values(), 1)
    }
    offsets = {"THICKNESS": 11}
    for j, indices in enumerate(cuts.values()):
        # Preserve the R4 single-depth offsets on the right and left.
        order = sorted(indices, key=lambda i: -abs(reps[i][0] - width / 2))
        keys = [
            (i, f"H{i}_{s}")
            for i in order
            for s in ("STEP", "DEPTH")
            if f"H{i}_{s}" in vals
        ]
        lanes = [0, 0]
        for i, key in keys:
            right = int(reps[i][0] >= width / 2)
            offset = 19 if right and len(keys) == 1 else 14 + 12 * lanes[right]
            offsets[key] = offset if right else -offset
            lanes[right] += 1
        if not j and len(keys) > 1:
            offsets["THICKNESS"] = 11 + 12 * lanes[1]
    return reps, offsets


def _fit(spec, vals, groups, cuts, offsets):
    w, h, t = spec["size"]
    if not cuts or any(v <= 0 or abs(v - round(v, 3)) > 1e-7 for v in vals.values()):
        return
    back = any(k[1] < 0 for k in groups)
    pitch = min(v for k, v in vals.items() if k.startswith(("X_", "Y_")))
    diameters = [k[0] for k in groups] + [s["width"] for s in spec["slots"]]
    if "loop" in spec:
        if back or len(cuts) > 2:
            return
        spacing = min(
            pitch, *(b - a for arr in outline_axes(spec) for a, b in pairwise(arr))
        )
        return next(
            (
                den
                for den in (0.1, 0.2, 0.5, 1, 2, 5, 10)
                if w / den <= 420
                and h / den <= 392
                and t / den <= 64
                and spacing / den >= 8
                and min(diameters) / den >= 3
                and max(map(abs, offsets.values())) <= 60
            ),
            None,
        )
    for den in (0.2, 0.5, 1, 2, 5, 10):
        # Two opposed base views occupy [90, 534] on the A2 sheet.
        # Leave clearance for each section label between adjacent views.
        room = 444 - 2 * h / den if back else 416 - h / (2 * den) - 68
        if (
            w / den <= 320
            and 228 - w / (2 * den) + min(offsets.values()) >= 30
            and 228 + w / (2 * den) + max(offsets.values()) <= 410
            and h / den <= 201
            and t / den <= 46
            and room >= len(cuts) * t / den + (len(cuts) + 1) * 24
            and pitch / den >= 8
            and min(diameters) / den >= 3
        ):
            return den


def scale(spec):
    vals, _, groups, cuts = layout(spec)
    _, offsets = _section_dimensions(spec["size"][0], vals, groups, cuts)
    return _fit(spec, vals, groups, cuts, offsets)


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


def slot_width(slot):
    a, b = slot["a"], slot["b"]
    u, v = [(y - x) / dist(a, b) for x, y in zip(a, b, strict=True)]
    x, y = b
    r = slot["width"] / 2
    return b, [x - r * v, y + r * u], [x + r * v, y - r * u], (u, v)


def plan(step, spec, bodies):
    vals, coords, groups, cuts = layout(spec)
    w, h, t = spec["size"]
    representatives, offsets = _section_dimensions(w, vals, groups, cuts)
    den = _fit(spec, vals, groups, cuts, offsets)
    if den is None:
        raise ValueError("Plate dimensions or sections do not fit the sheet")
    frame = spec.get(
        "frame",
        {"origin": step["bbox_mm"][:3], "axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
    )
    ux, uy, uz = frame["axes"]
    back = any(k[1] < 0 for k in groups)
    cx, cy = 228, 534 - h / (2 * den) if back else 416
    outline = spec.get("loop")
    if outline:
        cx, cy = 307, 566
    l, r = cx - w / (2 * den), cx + w / (2 * den)
    bottom, top = cy - h / (2 * den), cy + h / (2 * den)
    views = [
        {
            "id": "FRONT",
            "kind": "base",
            "matrix": [*ux, *uy, *uz],
            "x_mm": cx,
            "y_mm": cy,
            "scale_denominator": den,
            "calibration_model_mm": plate_frame.world(frame, w / 2, h / 2, t / 2),
        }
    ]
    if back:
        # Rotate about X. A rear opening must be dimensioned on its own
        # visible rim, with the same X datum and reversed paper Y.
        views.append(
            dict(
                views[0],
                id="BACK",
                matrix=[*ux, *[-v for v in uy + uz]],
                y_mm=90 + h / (2 * den),
            )
        )

    def edge(x, y, z=t, d=None):
        return bind(bodies, plate_frame.world(frame, x, y, z), d / 2 if d else None)

    dims, axes = [], []
    centers, radii = {}, {}
    bevels = {
        (h["x"], h["y"]): h["bevel"].get("top", 0)
        for h in spec["holes"]
        if h.get("bevel")
    }
    for (d, depth, bore, _), positions in groups.items():
        for x, y in positions:
            if depth > 0:
                centers[x, y] = edge(x, y, t, (bore or d) + 2 * bevels.get((x, y), 0))
            elif (x, y) not in centers:
                centers[x, y] = (
                    edge(x, y, t, d) if near(-depth, t) else edge(x, y, 0, bore or d)
                )
            radii[x, y] = max(radii.get((x, y), 0), (bore or d) / 2)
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

    corner = (w, 0)
    if outline:
        # Separate chains: locate hole centres at the top and left, outline at
        # the bottom and right. Reserve the last interval for the overall size.
        vertices = outline_axes(spec)
        for j, (axis, arr) in enumerate(zip("UV", vertices, strict=True)):
            points = [
                (max if j else min)(
                    (p for p in outline if p[j] == v), key=lambda p: p[1 - j]
                )
                for v in arr
            ]
            for i, (a, b) in enumerate(pairwise(points[:-1]), 1):
                mid = (a[j] + b[j]) / (2 * den)
                linear(
                    f"{axis}_{i}",
                    edge(*a),
                    edge(*b),
                    r + 21 if j else l + mid,
                    bottom + mid if j else bottom - 19,
                    bool(j),
                )
            linear(
                "WIDTH" if j else "LENGTH",
                edge(*points[0]),
                edge(*points[-1]),
                r + 42 if j else cx,
                cy if j else bottom - 40,
                bool(j),
            )
        corner = max(outline)
    else:
        linear("LENGTH", edge(0, h), edge(w, h), cx, top + 40)
        linear("WIDTH", edge(0, 0), edge(0, h), l - 34, cy, True)
    for axis, arr in zip("XY", coords, strict=True):
        prev = 0
        if outline:
            start = edge(
                *(
                    min(outline, key=lambda p: (p[0], -p[1]))
                    if axis == "X"
                    else min(outline, key=lambda p: (p[1], p[0]))
                )
            )
        else:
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
    if back:
        axes.extend(
            [[[x, cy + views[1]["y_mm"] - y] for x, y in segment] for segment in axes]
        )
    sections = {}
    lower = 90 + h / den if back else 68
    gap = (bottom - lower - len(cuts) * t / den) / (len(cuts) + 1)
    for j, indices in enumerate(cuts.values()):
        name = chr(65 + j)
        if outline:
            y = 255 - j * 115 if len(cuts) == 2 else 194
        elif back or len(cuts) > 2:
            y = bottom - (j + 1) * gap - (j + 0.5) * t / den
        else:
            y = 228 - j * 101 if len(cuts) == 2 else 185
        a = (
            centers[representatives[indices[0]]]
            if indices
            else centers[tuple(spec["slots"][0]["a"])]
        )
        views.append(
            dict(
                id=name,
                kind="section",
                parent="FRONT",
                # UF_DRAW_create_simple_sxview uses the parent drawing plane.
                cut_direction=[1, 0, 0],
                arrow_direction=[0, 1, 0],
                section_caption=True,
                x_mm=cx,
                y_mm=y,
                scale_denominator=den,
                **a,
            )
        )
        for i in indices:
            sections[i] = (name, y)
        if not j:
            linear(
                "THICKNESS",
                edge(*corner, 0),
                edge(*corner),
                r + offsets["THICKNESS"],
                y,
                True,
                name,
            )
    for i, ((dia, signed, bore, cbdepth), positions) in enumerate(groups.items(), 1):
        x, y = representatives[i]
        chamfer = bevels.get((x, y), 0)
        sign = 1 if signed > 0 else -1
        entry = t if sign > 0 else 0
        view = "FRONT" if sign > 0 else "BACK"
        u = l + x / den
        v = bottom + y / den if sign > 0 else 90 + (h - y) / den
        prefix = {"before_text": f"{len(positions)}X "} if len(positions) > 1 else {}

        direction = 1 if x < w / 2 else -1
        diameters = [
            (
                "D",
                dia,
                entry - sign * (cbdepth or chamfer),
                24 * direction,
                -(dia / den / 2 + (9 if bore else 15)),
            )
        ]
        if bore:
            diameters.append(
                ("CB", bore, entry - chamfer, 31 * direction, bore / den / 2 + 13)
            )
        for suffix, d, z, sx, sy in diameters:
            dims.append(
                dimension(
                    f"H{i}_{suffix}",
                    view,
                    "diameter",
                    d,
                    edge(x, y, z, d),
                    u + sx,
                    v + sy,
                    target_model_mm=plate_frame.world(frame, x + d / 2, y, z),
                    single_leader=True,
                    **prefix,
                )
            )

        for suffix, d in (("STEP", bore), ("DEPTH", dia)):
            key = f"H{i}_{suffix}"
            if key not in offsets:
                continue
            section, sv = sections[i]
            sx = (r if offsets[key] > 0 else l) + offsets[key]
            z = entry - sign * vals[key]
            linear(
                key,
                edge(x, y, z, d),
                edge(x, y, entry, (bore or dia) + 2 * chamfer),
                sx,
                sv + (entry + z - t) / (2 * den),
                True,
                section,
            )
    for i, slot in enumerate(spec["slots"], 1):
        a, b = slot["a"], slot["b"]
        horizontal = near(a[1], b[1])
        if not horizontal and not near(a[0], b[0]):
            (x, y), p, q, unit = slot_width(slot)
            offset = slot["width"] / 2 / den + 15
            dims.append(
                dimension(
                    f"S{i}_WIDTH",
                    "FRONT",
                    "parallel",
                    slot["width"],
                    edge(*p),
                    l + x / den + unit[0] * offset,
                    bottom + y / den + unit[1] * offset,
                    edge(*q),
                )
            )
            continue
        rad = slot["width"] / 2
        dx, dy = (0, rad) if horizontal else (rad, 0)
        single = horizontal and len(spec["slots"]) == 1
        axis = 0 if horizontal else 1
        far_end = single or a[axis] + b[axis] >= spec["size"][axis]
        x, y = (max if far_end else min)(a, b)
        offset = (1 if far_end else -1) * (rad / den + (21 if single else 12))
        linear(
            f"S{i}_WIDTH",
            edge(x - dx, y - dy),
            edge(x + dx, y + dy),
            l + x / den + (offset if horizontal else 0),
            bottom + y / den + (0 if horizontal else offset),
            horizontal,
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

    note("TITLE", "异形板    零件图" if outline else "安装板    零件图", 269, 58, 5)
    if back:
        note("BACK", "反面视图", cx - 8, 80)
    note("ID", step["source_sha256"][:12], 269, 38)
    ratio = f"1:{den:g}" if den >= 1 else f"{1 / den:g}:1"
    note(
        "SCALE",
        ("A1" if outline else "A2") + "    比例 " + ratio + "   共 1 张",
        269,
        22,
    )
    note("RULE", "技术要求", 35, 57, 4)
    note(
        "THRU",
        "1. 未注深度的圆孔及长圆槽均贯穿，长圆槽两端为半圆。"
        if spec["slots"]
        else "1. 未注深度的圆孔贯穿板厚。",
        35,
        43,
    )
    note("CONFIRM", "2. 孔位标至中心，孔深自对应入口端面起算。", 35, 31)
    note("UNIT", "第一角法    单位 mm", 35, 18)
    if text := bevel_text(spec["holes"]):
        note("BEVEL", text + "。倒角均为 45 度。", 114, 18)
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
    if outline:
        for segment in frame:
            for p in segment:
                if p[0] in (258, 415):
                    p[0] += 174
                if p[1] == 589:
                    p[1] = 836
        for item in notes:
            if item["x_mm"] == 269:
                item["x_mm"] += 174
    return {
        "name": "PLATE",
        "width_mm": 594 if outline else 420,
        "height_mm": 841 if outline else 594,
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
            "titleblock_mm": [432, 5, 589, 68] if outline else [258, 5, 415, 68],
        },
    }
