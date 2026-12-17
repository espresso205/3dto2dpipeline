"""Start with STEP face occurrences and recognized bores, not a list of planned dimensions."""

from collections import Counter, defaultdict
from itertools import combinations
from math import dist, isfinite, sumprod

from case_tools.nx75_demo import axial, block, contour, on_view, plate_frame

from .nx_links import EPS, _projects


def delta(a, b):
    return [x - y for x, y in zip(a, b, strict=True)]


def along(p, origin, axis):
    return sumprod(delta(p, origin), axis)


def near(a, b):
    return abs(a - b) <= EPS


def shown(d):
    return round(d["actual_mm"], d["decimal_places"])


def stations(frame, dimensions, plan, kind):
    """Connect actual NX witness pairs back to a datum. A broken chain gives no credit."""
    edges = defaultdict(list)
    keys = {key: j for j, key in enumerate(contour.KEYS)}
    keys.update({span["id"]: span["axis"] for span in plan.get("spans", [])})
    if kind == block.KIND:
        keys.update(LENGTH=0, WIDTH=1, THICKNESS=2)
        for key in dimensions:
            if key.startswith(("X_", "U_", "Y_", "V_")):
                keys[key] = int(key[0] in "YV")
    for key, j in keys.items():
        d = dimensions.get(key)
        if not d or len(d["association_witnesses"]) != 2:
            continue
        a, b = [
            plate_frame.local(frame, w["pick_mm"])[j]
            for w in d["association_witnesses"]
        ]
        if not near(abs(b - a), shown(d)):
            continue
        a, b = round(a, 6), round(b, 6)
        edges[j, a].append((b, key))
        edges[j, b].append((a, key))
    result = {}
    for j in range(3):
        pending = [(0.0, [])]
        for a, chain in pending:
            if (j, a) in result:
                continue
            result[j, a] = chain
            pending.extend((b, chain + [key]) for b, key in edges[j, a])
    return result


def plane_evidence(f, frame, chains, by_id, linked, dims):
    """An axial end, dimensioned station, clipped vertex pair or tangent window edge."""
    normal = f["normal"]
    for key in ("LENGTH", "WIDTH", "THICKNESS"):
        if key not in dims:
            continue
        p = [w["pick_mm"] for w in dims[key]["association_witnesses"]]
        if (
            len(p) == 2
            and near(abs(along(*p, normal)), shown(dims[key]))
            and any(near(along(q, f["location_mm"], normal), 0) for q in p)
        ):
            return "端面尺寸", [key]
    local = plate_frame.local(frame, f["centroid_mm"])
    for j, axis in enumerate(frame["axes"]):
        if abs(sumprod(axis, normal)) < 1 - 1e-9:
            continue
        for (k, x), chain in chains.items():
            if k == j and near(x, local[j]):
                if chain:
                    return "轮廓尺寸链", chain
                first = [v[0] for (k, _), v in chains.items() if k == j and v]
                if first:
                    return "尺寸基准", [first[0]]
    # An oblique straight edge requires two different, independently located vertices.
    points = {}
    for p in f.get("outer_points_mm", []):
        q = plate_frame.local(frame, p)
        for j, axis in enumerate(frame["axes"]):
            if abs(sumprod(axis, normal)) > 1e-9:
                continue
            ab = tuple((k, round(x, 6)) for k, x in enumerate(q) if k != j)
            if all(a in chains for a in ab):
                points.setdefault(j, {})[ab] = [key for a in ab for key in chains[a]]
    for pts in points.values():
        if len(pts) >= 2 and any(pts.values()):
            return "轮廓交点", [key for group in pts.values() for key in group]
    arcs = []
    for key in f["neighbors"]:
        a = by_id[key]
        if (
            a["kind"] == "cylinder"
            and abs(sumprod(a["axis"], normal)) < 1e-9
            and near(
                abs(along(a["location_mm"], f["location_mm"], normal)), a["radius_mm"]
            )
        ):
            ids = {k for k in linked[key] if k.startswith("R02_")}
            if ids:
                arcs.append((a, ids))
    for a, ids in arcs:
        for b, other in arcs:
            if (
                ids & other
                and abs(sumprod(a["axis"], b["axis"])) > 1 - 1e-9
                and not _projects(a, b["axis"], b["location_mm"])
            ):
                return "窗口相切直边", sorted(ids & other)
    return None


def wall_section(items, h, stage, start):
    """Match the whole projected axial interval, including split cylindrical faces."""
    end = start + stage["depth"]
    sections = []
    for f in items:
        if f["kind"] != "cylinder" or not near(f["diameter_mm"], stage["diameter"]):
            continue
        lo, hi = sorted(along(p, h["location"], h["axis"]) for p in f["rim_centers_mm"])
        if min(end, hi) - max(start, lo) > EPS:
            sections.append((lo, hi, f["id"]))
    cursor = start
    for lo, hi, _ in sorted(sections):
        if (
            lo < start - EPS
            or lo > cursor + EPS
            or (hi > end + EPS and round(hi, 2) != end)
        ):
            return set()
        cursor = max(cursor, hi)
    # The recognizer reports trimmed through-wall lengths to hundredths.
    # Do not apply this rounding to any plotted or blind depth.
    clipped = stage is h and h["bottom"] == "through" and round(cursor, 2) == end
    return {k for _, _, k in sections} if near(cursor, end) or clipped else set()


def support(f, h, level, wall):
    return (
        f["kind"] == "plane"
        and set(f["neighbors"]) & wall
        and abs(sumprod(f["normal"], h["axis"])) > 1 - 1e-9
        and near(along(f["location_mm"], h["location"], h["axis"]), level)
    )


def check_bore(h, body, index, ctx):
    by_id, rows, dims, notes, frame, chains, patterns, kind = ctx
    axis, pt = h["axis"], h["location"]
    items = [
        f
        for f in by_id.values()
        if f["body"] == body
        and f["kind"] in ("cylinder", "cone")
        and f["inward"]
        and _projects(f, axis, pt)
    ]
    cb = h.get("cbore")
    depth = cb["depth"] if cb else 0
    top = wall_section(items, h, cb, 0) if cb else set()
    wall = wall_section(items, h, h, depth)
    ids = top | wall
    refs = set()
    gaps = []
    derived = {}
    if not wall or (cb and not top):
        gaps.append("孔壁范围或直径不符")
    if h.get("csink") or h.get("spotface"):
        gaps.append("需核对扩孔段")
    adjacent = {key for k in ids for key in by_id[k]["neighbors"]}
    if cb:
        shoulders = [
            k
            for k in adjacent
            if support(by_id[k], h, depth, top) and set(by_id[k]["neighbors"]) & wall
        ]
        if not shoulders:
            gaps.append("缺少相邻沉孔肩面")
        derived.update(dict.fromkeys(shoulders, "沉孔肩面"))
    end = depth + h["depth"]
    flat = [
        k
        for k in adjacent
        if support(by_id[k], h, end, wall)
        and set(by_id[k]["neighbors"]) <= wall
        and not by_id[k]["inner_wire_count"]
    ]
    tips = [
        f
        for f in items
        if f["kind"] == "cone"
        and f["id"] in adjacent
        and along(f["apex_mm"], pt, axis) > end + EPS
        and any(
            near(along(p, pt, axis), end) and near(2 * r, h["diameter"])
            for p, r in zip(f["rim_centers_mm"], f["end_radii_mm"], strict=True)
        )
    ]
    bottom = "flat" if flat else "drill_point" if tips else "through"
    if bottom != h["bottom"]:
        gaps.append("孔底形状不符")
    if flat:
        derived.update(dict.fromkeys(flat, "盲孔底面"))
    if tips:
        ids.update(f["id"] for f in tips)
    # A wall can have a location witness and still lack its diameter and bottom.
    candidates = [
        (k, t)
        for k, row in rows.items()
        if k in dims
        and (k in patterns or k == "BORE_D" or (k.startswith("H") and k.endswith("_D")))
        for t in row["targets"]
        if wall and wall <= set(t["faces"])
    ]
    if len(candidates) != 1:
        gaps.append("缺少唯一孔径标注")
    else:
        key, t = candidates[0]
        refs.add(key)
        d = dims[key]
        if key in patterns:
            bore = patterns[key]
            if (
                not ids <= set(t["faces"])
                or not near(shown(d), (cb or h)["diameter"])
                or (
                    d["after_text"] != [bore["suffix"]]
                    or d["before_text"] != ([bore["prefix"]] if bore["prefix"] else [])
                )
            ):
                gaps.append("孔径、数量、方向或注释不符")
            member = [
                x
                for x in bore["holes"]
                if dist(plate_frame.world(frame, *x["start"]), pt) <= EPS
                and sumprod(axis, frame["axes"]["XYZ".index(x["axis"][1])])
                * (1 if x["axis"][0] == "+" else -1)
                > 1 - 1e-9
            ]
            if len(member) != 1:
                gaps.append("孔口或方向不符")
            else:
                src = member[0]
                expected = [cb, h] if cb else [h]
                try:
                    stages = on_view.decode_stages(src, d)
                except (ValueError, IndexError):
                    stages = []
                if wall and src["bottom"] == "through" and h["bottom"] == "through":
                    exit_at = max(
                        along(p, pt, axis)
                        for k in wall
                        for p in by_id[k]["rim_centers_mm"]
                    )
                    # A through symbol terminates at the intersecting surface. A
                    # model cutter can deliberately continue inside that void.
                    if (
                        stages
                        and not near(exit_at, sum(v[1] for v in stages))
                        and exit_at < sum(v[1] for v in stages)
                    ):
                        finish = {
                            k
                            for k in adjacent
                            if by_id[k]["kind"] in ("torus", "cylinder")
                            and k not in ids
                            and any(
                                r in rows and (rows[r]["kind"] in ("note", "pattern"))
                                for r in rows_for_face(rows, k)
                            )
                        }
                        if finish and round(exit_at, 2) == h["depth"]:
                            stages[-1][1] = h["depth"]
                            refs.update(
                                r for k in finish for r in rows_for_face(rows, k)
                            )
                if len(stages) != len(expected) or any(
                    not near(a, b["diameter"]) or not near(l, b["depth"])
                    for (a, l), b in zip(stages, expected)
                ):
                    gaps.append("孔段深度或直径不符")
                tip = src["bottom"]
                if isinstance(tip, (float, int)):
                    if not tips or any(
                        not near(2 * f["semi_angle_deg"], tip) for f in tips
                    ):
                        gaps.append("钻尖角不符")
                elif tip != bottom:
                    gaps.append("孔底未充分标明")
        elif kind == block.KIND:
            prefix = key.split("_")[0] + "_"
            if not near(shown(d), h["diameter"]):
                gaps.append("孔径不符")
            if cb:
                for suffix in ("STEP", "CB"):
                    dk = prefix + suffix
                    if dk not in dims or not any(
                        top <= set(target["faces"]) for target in rows[dk]["targets"]
                    ):
                        gaps.append("缺少沉孔直径或深度")
                    else:
                        refs.add(dk)
                # Bevelled entry moves the first cylindrical rim below the stock face.
                if prefix + "STEP" in dims and "THICKNESS" in dims:
                    p = plate_frame.local(frame, pt)
                    setback = (
                        p[2]
                        if sumprod(axis, frame["axes"][2]) > 0
                        else shown(dims["THICKNESS"]) - p[2]
                    )
                    if not near(shown(dims[prefix + "STEP"]), depth + setback):
                        gaps.append("沉孔深度不符")
                elif "THICKNESS" not in dims:
                    gaps.append("缺少厚度依据")
                if prefix + "CB" in dims and not near(
                    shown(dims[prefix + "CB"]), cb["diameter"]
                ):
                    gaps.append("沉孔直径不符")
            if bottom != "through":
                dk = prefix + "DEPTH"
                if dk not in dims or not near(shown(dims[dk]), end):
                    gaps.append("盲孔深度不符")
                else:
                    refs.add(dk)
        elif kind == axial.KIND:
            if not near(shown(d), h["diameter"]):
                gaps.append("轴孔直径不符")
            if bottom != "through":
                if "DEPTH" not in dims or not near(shown(dims["DEPTH"]), end):
                    gaps.append("轴孔深度不符")
                else:
                    refs.add("DEPTH")
            if tips and "R02_ANGLE" not in notes:
                gaps.append("缺少钻尖角")
            refs.update({"MOUTH_D", "R02_ANGLE"} & rows.keys())
    if kind == axial.KIND:
        if not any(
            f["kind"] == "cylinder"
            and not f["inward"]
            and _projects(f, axis, pt)
            and f["id"] in rows.get("OUTER_D", {}).get("faces", [])
            for f in by_id.values()
        ):
            gaps.append("无法验证同轴定位")
        else:
            refs.add("OUTER_D")
    else:
        p = plate_frame.local(frame, pt)
        positions = [
            (j, round(p[j], 6))
            for j, v in enumerate(frame["axes"])
            if abs(sumprod(axis, v)) < 1e-9
        ]
        if len(positions) != 2 or not all(x in chains for x in positions):
            gaps.append("缺少两向定位尺寸链")
        for x in positions:
            refs.update(chains.get(x, []))
    ids.update(derived)
    return {
        "id": f"B{body}.H{index}",
        "faces": sorted(ids),
        "annotations": sorted(refs),
        "label": (
            "沉孔 "
            if cb
            else {"through": "通孔 ", "flat": "平底孔 ", "drill_point": "钻尖孔 "}.get(
                h["bottom"], "孔 "
            )
        )
        + f"⌀{h['diameter']:g}",
        "status": "review" if gaps else "checked",
        "gaps": gaps,
    }, derived


def rows_for_face(rows, key):
    return [r for r, row in rows.items() if key in row["faces"]]


def build(step, q, intent, native, links):
    sha = step["source_sha256"]
    if any(x["source_sha256"] != sha for x in (q, intent, native, links)):
        raise ValueError("Reverse evidence belongs to a different STEP")
    by_id = {f["id"]: f for f in step["topology"]["faces"]}
    dims = {d["id"]: d for d in native["dimensions"]}
    notes = {n["id"]: n for n in native.get("notes", [])}
    rows = {
        r["id"]: r
        for r in links["rows"]
        if r["linked"] and (r["id"] in dims or r["id"] in notes)
    }
    dims = {k: d for k, d in dims.items() if k in rows}
    linked = defaultdict(list)
    for key, r in rows.items():
        for f in r["faces"]:
            linked[f].append(key)
    spec = step.get("coordinate_spec") or step.get("partial_bores")
    frame = contour.reference(step, spec or intent.get("spec") or {})
    kind = native["certificate_kind"]
    plan = (
        on_view.requirements(spec, revision=step.get("view_annotations", 1))
        if spec
        else {}
    )
    patterns = {
        p["id"]: dict(p, holes=[spec["holes"][i] for i in p["members"]])
        for p in plan.get("bores", [])
    }
    chains = stations(frame, dims, plan, kind)
    ctx = by_id, rows, dims, notes, frame, chains, patterns, kind
    assembly = step["solids"] > 1
    issues = []
    derived = {}
    holes = []
    if not assembly:
        claimed = set()
        for body, s in enumerate(q["solids"], 1):
            for index, h in enumerate(s.get("holes", []), 1):
                hole, extra = check_bore(h, body, index, ctx)
                if claimed.intersection(hole["faces"]):
                    hole["gaps"].append("重复占用同一孔壁")
                    hole["status"] = "review"
                holes.append(hole)
                claimed.update(hole["faces"])
                if hole["status"] == "checked":
                    derived.update(
                        {k: (v, hole["annotations"]) for k, v in extra.items()}
                    )
        unidentified = {
            k
            for row in rows.values()
            if row["kind"] == "pattern"
            for k in row["faces"]
            if by_id[k]["kind"] == "cylinder"
        } - claimed
        if unidentified:
            issues.append("有标注孔壁未与独立识别的孔对应")
        if count := sum(h["status"] == "review" for h in holes):
            issues.append(f"{count} 处孔的孔型、尺寸或定位待核对")
    else:
        issues.append("装配图不逐一验证零件内部尺寸")
    faces = []
    for key, f in by_id.items():
        refs = linked[key]
        if refs:
            status, reason = "direct", "标注关联面"
        elif assembly:
            status, reason = "out_of_scope", "装配内部"
        else:
            proof = derived.get(key)
            if not proof and f["kind"] == "plane":
                proof = plane_evidence(f, frame, chains, by_id, linked, dims)
            if not proof and f["kind"] == "cone" and f["inward"]:
                for a in by_id.values():
                    if (
                        a["kind"] == "cone"
                        and a["body"] == f["body"]
                        and a["inward"]
                        and linked[a["id"]]
                        and dist(a["apex_mm"], f["apex_mm"]) <= EPS
                        and _projects(a, f["axis"], f["location_mm"])
                        and sumprod(a["axis"], f["axis"]) > 0
                        and near(a["semi_angle_deg"], f["semi_angle_deg"])
                        and set(a["neighbors"]) & set(f["neighbors"])
                    ):
                        proof = ("相交孔截断锥面", linked[a["id"]])
                        break
            if proof:
                status = "derived"
                reason, refs = proof
            else:
                status, reason = "missing", "缺少图示依据"
        if f["kind"] == "bspline" and step.get("coil"):
            status, reason = "missing", "簧丝曲线与端部仍需定义"
        faces.append(
            {
                "id": key,
                "status": status,
                "reason": reason,
                "annotations": sorted(set(refs)),
            }
        )
    counts = Counter(f["status"] for f in faces)
    if counts["missing"]:
        issues.append(f"{counts['missing']} 个面缺少充分图示依据")
    return {
        "schema": "nx75-reverse/1",
        "source_sha256": sha,
        "counts": dict(counts),
        "faces": faces,
        "holes": holes,
        "issues": issues,
    }


def validate_screen(step):
    screen = step.get("interference", {})
    total = step["solids"] * (step["solids"] - 1) // 2
    if not total:
        return
    checks = screen.get("results", [])
    pairs = [r["solid_indices"] for r in checks]
    if (
        screen.get("pairs") != total
        or screen.get("boolean_checks") != len(pairs)
        or screen.get("separated") != total - len(pairs)
        or screen.get("volume_threshold_mm3") != 1e-6
        or any(not isfinite(v["volume_mm3"]) or v["volume_mm3"] < -1e-6 for v in checks)
        or screen.get("overlaps")
        != [
            dict(v, volume_mm3=round(v["volume_mm3"], 6))
            for v in checks
            if v["volume_mm3"] > 1e-6
        ]
    ):
        raise ValueError("Incorrect solid interference results")
    boxes = step.get("body_bounds_mm")
    if boxes is not None:
        expected = [
            [i, j]
            for i, j in combinations(range(len(boxes)), 2)
            if all(
                max(boxes[i][k], boxes[j][k]) - min(boxes[i][k + 3], boxes[j][k + 3])
                <= 1e-6
                for k in range(3)
            )
        ]
        if len(boxes) != step["solids"] or pairs != expected:
            raise ValueError("Incomplete solid interference pairs")


def validate(step, q, intent, native, graph, review):
    validate_screen(step)
    expected = build(step, q, intent, native, graph["annotation_links"])
    if (
        graph.get("reverse") != expected
        or [i["message"] for i in review["issues"] if i["code"] == "reverse_geometry"]
        != expected["issues"]
        or bool(step.get("interference", {}).get("overlaps"))
        != any(i["code"] == "solid_overlap" for i in review["issues"])
    ):
        raise ValueError("Inconsistent reverse geometry audit")
