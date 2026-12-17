"""Versioned, executable subset of drafting rules. Tolerances below are audit limits."""

from math import dist, isfinite, sumprod

from case_tools.nx75_demo import axial, block, contour, envelope, prism, reflow, turning

DIM = "GB/T 4458.4—2003"
RULES = {
    "sheet": ("GB/T 14689—2008", "3.1、3.2", "基本图幅"),
    "values": (DIM, "3.1–3.3", "名义值与显示精度"),
    "unique": (DIM, "3.4", "同一尺寸要素重复标注筛查"),
    "extension": (DIM, "4.1.1", "标注关联与投影测距"),
    "diameter": (DIM, "5.2", "原生直径标注"),
    "lettering": (DIM, "4.3.4", "尺寸数字与长线段干涉筛查"),
    "repeat": ("GB/T 16675.2—2012", "4.2.2", "相同结构数量"),
    "section": ("GB/T 4458.6—2002", "6.1", "剖视标识与剖面线"),
    "design": ("GB/T 4458.5—2003", "4.1", "极限偏差待设计确认"),
}


def placement(native):
    p = native.get("placement")
    if not p:
        return {"method": "planner", "remaining": None}
    problems = reflow.inspect(native["dimensions"], p["constraints"])
    chosen = p["selected"]
    trials = p["attempts"]
    if not (
        1 <= len(trials) <= 3
        and 0 <= chosen < len(trials)
        and problems == trials[chosen]["conflicts"]
        and reflow.score(problems) == min(reflow.score(t["conflicts"]) for t in trials)
    ):
        raise ValueError("Inconsistent reopened layout")
    return {
        "method": "NX UF + PDF",
        "attempts": len(trials),
        "selected": chosen + 1,
        "initial": len(trials[0]["conflicts"]),
        "remaining": len(problems),
        "moved": sorted({key for t in trials[:chosen] for key in t["moves"]}),
    }


def check_anchors(step, intent, native):
    """Do not accept a correct number on the wrong feature or on an unrelated edge."""
    kind = native["certificate_kind"]
    dims = {d["id"]: d for d in native["dimensions"]}
    views = {v["id"]: v for v in native["views"]}
    seen = set()
    for key, d in dims.items():
        if "dimension_type" not in d:
            continue
        a = d["association_witnesses"]
        points = [w["pick_mm"] for w in a]
        view = views[a[0]["view"]]
        typ = d["dimension_type"]
        # A bore and the outside journal can start at exactly the same centre.
        sig = (
            typ,
            round(d["actual_mm"], 5),
            tuple(sorted(tuple(round(x, 5) for x in p) for p in points)),
        )
        if sig in seen and not d.get("reference"):
            raise ValueError("Duplicate dimension anchors " + key)
        seen.add(sig)
        if (
            len(points) == 2
            and typ in ("HorizontalDimension", "VerticalDimension")
            and view.get("matrix")
        ):
            i = 3 if typ == "VerticalDimension" else 0
            axis = view["matrix"][i : i + 3]
            val = abs(sumprod(points[1], axis) - sumprod(points[0], axis))
            if abs(d["actual_mm"] - val) > 0.001:
                raise ValueError("Projected anchor mismatch " + key)
        if kind in (block.KIND, prism.KIND, turning.KIND, envelope.KIND):
            dia = (
                key.endswith(("_D", "_CB"))
                or key == "AXIAL_BORE"
                or key.startswith(("BORE_", "DIA_"))
            )
            if dia:
                if not (
                    typ in ("HoleDimension", "DiameterDimension")
                    and len(points) == 1
                    and any(
                        abs(f["diameter_mm"] - d["actual_mm"]) < 0.001
                        and any(dist(p, points[0]) < 0.001 for p in f["rim_centers_mm"])
                        for f in step["topology"]["faces"]
                        if f["kind"] == "cylinder"
                    )
                ):
                    raise ValueError("Unverified diameter anchor " + key)
            elif len(a) != 2:
                raise ValueError("Missing second anchor " + key)
    if kind == axial.KIND:
        spec = intent["spec"]
        for key, stations in axial.anchors(spec).items():
            d = dims[key]
            diameter = key.endswith("_D")
            if d["before_text"] != (["2X C"] if key == "CHAMFER" else []) or d[
                "dimension_type"
            ] not in (
                ("DiameterDimension", "HoleDimension")
                if diameter
                else ("VerticalDimension",)
            ):
                raise ValueError("Incorrect axial dimension type or prefix " + key)
            for (z, _), w in zip(stations, d["association_witnesses"], strict=True):
                p = turning.offset(spec["origin"], spec["axis"], z)
                if (
                    w["view"] != ("IX75_FRONT" if diameter else "IX75_A")
                    or dist(w["pick_mm"], p) > 0.001
                ):
                    raise ValueError("Unrelated axial rim " + key)
    if kind == block.KIND:
        spec = intent["spec"]
        vals, coords, groups, cuts = block.layout(spec)
        representatives, _ = block._section_dimensions(
            spec["size"][0], vals, groups, cuts
        )

        def local(w):
            if "frame" in spec:
                return block.plate_frame.local(spec["frame"], w["pick_mm"])
            return [
                x - y for x, y in zip(w["pick_mm"], step["bbox_mm"][:3], strict=True)
            ]

        if "loop" in spec:
            for j, arr in enumerate(block.outline_axes(spec)):
                spans = [
                    ("UV"[j] + "_" + str(i), arr[i - 1], arr[i])
                    for i in range(1, len(arr) - 1)
                ]
                spans.append((("LENGTH", "WIDTH")[j], arr[0], arr[-1]))
                for key, start, end in spans:
                    for w, value in zip(
                        dims[key]["association_witnesses"], (start, end), strict=True
                    ):
                        p = local(w)
                        if (
                            w["view"] != "IX75_FRONT"
                            or abs(p[j] - value) > 0.001
                            or not any(dist(p[:2], v) < 0.001 for v in spec["loop"])
                        ):
                            raise ValueError("Wrong outline vertex " + key)
        for axis, positions in enumerate(coords):
            start = 0
            for i, value in enumerate(positions, 1):
                key = "XY"[axis] + "_" + str(i)
                a, b = dims[key]["association_witnesses"]
                end = value
                if (
                    abs(local(a)[axis] - start) > 0.001
                    or abs(local(b)[axis] - end) > 0.001
                ):
                    raise ValueError("Broken coordinate chain " + key)
                start = end
        for i, ((dia, depth, cb, shoulder), positions) in enumerate(groups.items(), 1):
            x, y = representatives[i]
            for suffix in ("D", "CB", "DEPTH", "STEP"):
                key = f"H{i}_{suffix}"
                if key not in dims:
                    continue
                witnesses = dims[key]["association_witnesses"]
                if any(
                    dist(
                        local(w)[:2],
                        [x, y],
                    )
                    > 0.001
                    for w in witnesses
                ):
                    raise ValueError("Wrong hole centre " + key)
                if suffix in ("D", "CB"):
                    side = "IX75_FRONT" if depth > 0 else "IX75_BACK"
                    if witnesses[0]["view"] != side:
                        raise ValueError("Wrong hole entry view " + key)
        for i, slot in enumerate(spec["slots"], 1):
            if all(
                abs(x - y) > 1e-5 for x, y in zip(slot["a"], slot["b"], strict=True)
            ):
                _, p, q, _ = block.slot_width(slot)
                row = dims[f"S{i}_WIDTH"]
                a, b = row["association_witnesses"]
                if (
                    row["dimension_type"] != "ParallelDimension"
                    or any(w["view"] != "IX75_FRONT" for w in (a, b))
                    or dist(local(a), [*p, spec["size"][2]]) > 0.001
                    or dist(local(b), [*q, spec["size"][2]]) > 0.001
                ):
                    raise ValueError("Wrong oblique slot width anchors")
    elif kind == prism.KIND:
        spec = intent["spec"]
        for i, (x, y, d) in enumerate(spec["bores"], 1):
            witness = dims[f"P{i}_D"]["association_witnesses"][0]
            if (
                dist(prism.world(spec, x, y, spec["thickness"]), witness["pick_mm"])
                > 0.001
            ):
                raise ValueError("Profile bore centre differs")
    elif kind == turning.KIND:
        spec = intent["spec"]
        pos = spec["origin"]
        for i, length in enumerate(spec["lengths"], 1):
            a, b = dims[f"J{i}_L"]["association_witnesses"]
            end = turning.offset(pos, spec["axis"], length)
            if dist(pos, a["pick_mm"]) > 0.001 or dist(end, b["pick_mm"]) > 0.001:
                raise ValueError("Axial chain differs")
            pos = end
    elif kind == envelope.KIND:
        for e in intent["details"]:
            d = dims.get(e["id"])
            if not d:
                continue
            prefix = [str(e["count"]) + "X "] if e["count"] > 1 else []
            if d["before_text"] != prefix:
                raise ValueError("Incorrect repeated slot count")
            for k, w in zip(("a", "b"), d["association_witnesses"], strict=True):
                if w["view"] != "IX75_" + e["view"] or (
                    e[k]
                    and any(
                        p is not None and abs(p - q) > 0.001
                        for p, q in zip(e[k], w["pick_mm"], strict=True)
                    )
                ):
                    raise ValueError("Unrelated detail anchor " + e["id"])


def evaluate(step, intent, native, rows, coverage):
    place = placement(native)
    dims = native["dimensions"]
    data = {d["id"]: d for d in dims}
    direct = native["certificate_kind"] in (
        contour.KIND,
        axial.KIND,
        block.KIND,
        prism.KIND,
        turning.KIND,
        envelope.KIND,
        "spline-clamp",
    )
    if direct and (
        not native.get("placement")
        or not all("dimension_type" in d and "text_box_mm" in d for d in dims)
    ):
        raise ValueError("Incomplete NX text evidence")
    check_anchors(step, intent, native)
    checked = 0
    for row in rows:
        r = data[row["id"]]
        if row["status"] != "matched" or "decimal_places" not in r:
            continue
        value = round(r["actual_mm"], r["decimal_places"])
        if not isfinite(value) or abs(value - row["expected_mm"]) > 0.00100001:
            raise ValueError("Insufficient display precision " + row["id"])
        checked += 1
    sections = [v for v in native["views"] if v.get("native_type") == "SectionView"]
    paper = all(
        tuple(sorted(s.get("size") or [s["width_mm"], s["height_mm"]]))
        in {(210, 297), (297, 420), (420, 594), (594, 841), (841, 1189)}
        for s in native["sheets"]
    )
    has_dia = any(
        d.get("dimension_type") in ("DiameterDimension", "HoleDimension") for d in dims
    )
    repeat = any(d.get("before_text") for d in dims)

    def result(key, status):
        standard, clause, label = RULES[key]
        return {
            "id": key,
            "standard": standard,
            "clause": clause,
            "label": label,
            "status": "not_applicable"
            if status is None
            else "passed"
            if status
            else "review",
        }

    return {
        "schema": "nx75-gb/1",
        "rules": [
            result("sheet", paper),
            result("values", checked == len(rows)),
            result("unique", direct),
            result("extension", direct and checked == len(rows)),
            result("diameter", True if direct and has_dia else None),
            result("lettering", place.get("remaining") == 0),
            result(
                "repeat",
                native["certificate_kind"]
                in (block.KIND, envelope.KIND, axial.KIND, contour.KIND)
                if repeat
                else None,
            ),
            result(
                "section",
                all(
                    v.get("section_letter")
                    and v.get("section_hatches")
                    and v.get("has_view_label")
                    for v in sections
                )
                if sections
                else None,
            ),
            *([] if step.get("geometry_only") else [result("design", False)]),
        ],
        "scope": coverage["mode"],
    }
