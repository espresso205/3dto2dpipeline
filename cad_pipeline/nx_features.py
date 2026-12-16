"""Source-first drawing requirements. No NX installation or OCCT needed for replay."""

from collections import defaultdict
from math import dist, pi, sumprod

from case_tools.nx75_demo import block, clamp_sheet, details, envelope, prism, turning
from case_tools.nx75_demo.prepare import KP08_SHA


def classify(face):
    kind = face["kind"]
    if kind == "cylinder":
        if abs(face["span_rad"] - 2 * pi) < 1e-5:
            return "内圆柱面" if face["inward"] else "外圆柱面"
        return "内圆弧过渡" if face["inward"] else "外圆弧过渡"
    if kind == "plane":
        return "斜面或倒角" if max(map(abs, face["normal"])) < 0.999999 else "平面轮廓"
    return {
        "cone": "圆锥面",
        "torus": "圆环面",
        "sphere": "球面",
        "bspline": "样条曲面",
    }.get(kind, "其他曲面")


def inventory(step, q, draft):
    topo = step["topology"]
    faces = {f["id"]: f for f in topo["faces"]}
    if not (
        step["source_sha256"] == q["source_sha256"] == draft["binding"]["source_sha256"]
        and len(faces) == topo["face_count"] > 0
        and topo["body_count"] == step["solids"] == len(q["solids"])
    ):
        raise ValueError("Incomplete or unbound face inventory")
    nodes = []
    links = []
    for f in faces.values():
        links.append([f["id"], "belongs_to", "B" + str(f["body"])])
        for other in f["neighbors"]:
            if (
                f["id"] not in faces[other]["neighbors"]
                or faces[other]["body"] != f["body"]
            ):
                raise ValueError("Inconsistent face adjacency")
            if other > f["id"]:
                links.append([f["id"], "adjacent", other])
    remaining = set(faces)

    def add(name, label, ids, keys=(), **props):
        ids = sorted(ids)
        remaining.difference_update(ids)
        keys = list(dict.fromkeys(keys))
        nodes.append(dict(id=name, label=label, faces=ids, requires=keys, **props))
        links.extend([name, "bounded_by", f] for f in ids)
        links.extend([name, "requires", k] for k in keys)

    route = "generic"
    spec = None
    auxiliary = []
    cylinders = [f for f in faces.values() if f["kind"] == "cylinder"]
    holes = [h for body in q["solids"] for h in body["holes"]]
    slots = details.slots(step) if step.get("closed_solid") else []
    if step["source_sha256"] == KP08_SHA:
        route = "kp08-assembly-interface"
        add("INTERFACE", "总装及安装接口", [], sorted(step["expected_mm"]))
    elif "clamp" in step:
        route = "spline-clamp"
        add(
            "CLAMP",
            "双片夹体与管位尺寸链",
            [],
            clamp_sheet.direct_values(step["clamp"]),
        )
        add("PROFILE", "原大截面样条", remaining, ["WIDTH"], attachment="profile.dxf")
    elif stock := turning.recognize(step):
        route = turning.KIND
        spec = stock
        walls = sorted(
            (f for f in cylinders if not f["inward"]),
            key=lambda f: sumprod(stock["axis"], f["centroid_mm"]),
        )
        for i, f in enumerate(walls, 1):
            add(f"JOURNAL{i}", "轴段", [f["id"]], [f"J{i}_D", f"J{i}_L"])
        if stock["bore"]:
            add(
                "THRU",
                "轴向通孔",
                [f["id"] for f in cylinders if f["inward"]],
                ["AXIAL_BORE"],
            )
        add(
            "SHOULDERS",
            "轴肩与端面",
            remaining,
            [f"J{i}_L" for i in range(1, len(walls) + 1)],
            derived=True,
        )
    elif (plate := block.feature_spec(step, q)) and block.scale(plate):
        route = block.KIND
        spec = plate
        vals, coords, groups, _ = block.layout(plate)
        ox, oy = step["bbox_mm"][:2]

        def chain(x, y):
            return [
                f"{axis}_{j + 1}"
                for axis, v, arr in zip("XY", (x, y), coords, strict=True)
                for j in range(arr.index(v) + 1)
            ]

        for i, ((dia, depth, bore, _), positions) in enumerate(groups.items(), 1):
            for j, (x, y) in enumerate(positions, 1):
                ids = [
                    f["id"]
                    for f in cylinders
                    if dist(f["location_mm"][:2], [ox + x, oy + y]) < 1e-5
                ]
                label = (
                    "阶梯沉孔"
                    if bore
                    else ("通孔" if abs(depth) == plate["size"][2] else "盲孔")
                )
                add(
                    f"HOLE{i}.{j}",
                    label,
                    ids,
                    chain(x, y) + [k for k in vals if k.startswith(f"H{i}_")],
                    side="top" if depth > 0 else "bottom",
                    repeat=len(positions),
                )
        for i, slot in enumerate(plate["slots"], 1):
            ids = [
                k
                for s in slots
                if any(
                    dist(s["a"][:2], [ox + x, oy + y]) < 1e-5
                    for x, y in [slot["a"], slot["b"]]
                )
                for k in s["faces"]
            ]
            add(
                f"SLOT{i}",
                "贯通长圆槽",
                ids,
                [f"S{i}_WIDTH", *chain(*slot["a"]), *chain(*slot["b"])],
            )
        add(
            "STOCK",
            "板厚、外形与切除边界",
            remaining,
            ["LENGTH", "WIDTH", "THICKNESS"],
            derived=True,
        )
    elif profile := prism.recognize(step):
        route = prism.KIND
        spec = profile
        chain = [k for k in prism.values(profile) if not k.endswith("_D")]
        for i, (x, y, d) in enumerate(profile["bores"], 1):
            p = prism.world(profile, x, y, profile["thickness"])
            ids = [
                f["id"]
                for f in cylinders
                if any(dist(c, p) < 0.001 for c in f["rim_centers_mm"])
            ]
            add(f"PROFILE_HOLE{i}", "通孔", ids, [f"P{i}_D", *chain])
        add("PRISM", "等厚多边形轮廓", remaining, chain)
    elif "round_stock" in step:
        add("STOCK", "圆柱坯", remaining, ["DIAMETER_OUTER", "THICKNESS"])
    else:
        auxiliary = details.candidates(step)
        add(
            "BOUNDS",
            "外形",
            [],
            ["SIZE_X", "SIZE_Y", "SIZE_Z"],
            plate_keys=["OVERALL_U", "OVERALL_V", "THICKNESS"],
        )
        for i, h in enumerate(holes, 1):
            ids = []
            for f in cylinders:
                if not f["inward"] or not block.near(
                    abs(sumprod(h["axis"], f["axis"])), 1
                ):
                    continue
                delta = [
                    a - b for a, b in zip(h["location"], f["location_mm"], strict=True)
                ]
                if dist(
                    delta, [sumprod(delta, f["axis"]) * v for v in f["axis"]]
                ) < 1e-5 and any(
                    seg and block.near(f["diameter_mm"], seg["diameter"])
                    for seg in (h, h.get("cbore"))
                ):
                    ids.append(f["id"])
            kind = (
                "锥形沉孔"
                if h.get("csink")
                else "阶梯沉孔"
                if h.get("cbore")
                else "通孔"
                if h["bottom"] == "through"
                else "盲孔"
            )
            add(f"BORE{i}", kind, ids, hole=h)
        for i, s in enumerate(slots, 1):
            add(
                f"SLOT{i}",
                "长圆槽",
                s["faces"],
                [e["id"] for e in auxiliary if e["id"].startswith("SLOT_")],
                slot=s,
            )
        for e in auxiliary:
            if e["id"].endswith("_WALL"):
                add(e["id"] + "_FEATURE", "壁厚", [], [e["id"]])
        for i, body in enumerate(q["solids"], 1):
            for j, c in enumerate(body["chamfers"], 1):
                add(f"CHAMFER{i}.{j}", "倒角", [], chamfer=c)
            for j, error in enumerate(body["errors"], 1):
                add(f"ERROR{i}.{j}", "识别未完成", [], error=error)
    groups = defaultdict(list)
    for k in sorted(remaining):
        f = faces[k]
        groups[f["body"], classify(f)].append(k)
    for i, ((body, label), ids) in enumerate(groups.items(), 1):
        add(f"B{body}.G{i}", label, ids)
    return {
        "schema": "nx75-intent/1",
        "source_sha256": step["source_sha256"],
        "route": route,
        "face_count": len(faces),
        "features": nodes,
        "relations": links,
        "spec": spec,
        "details": auxiliary,
        "draft_candidates": [d["id"] for d in draft["dimensions"]],
        "draft_risks": draft["problems"],
    }


def hole_keys(step, native, h):
    origin = h["location"]
    if native["certificate_kind"] == "plate":
        for d in native["dimensions"]:
            if d["id"].endswith("_D") and any(
                dist(w["pick_mm"], origin) < 0.001 for w in d["association_witnesses"]
            ):
                return [
                    d["id"][:-2] + suffix
                    for suffix in ["_D", "_U", "_V"]
                    + ([] if h["bottom"] == "through" else ["_DEPTH"])
                ]
    if native["certificate_kind"] == envelope.KIND:
        entries = native["bore_segments"]
        unique = list(
            dict.fromkeys(
                (e["axis"], e["diameter"], e["depth"])
                for e in entries
                if e["axis"] in ("-X", "-Z", "+Y")
            )
        )
        for s in entries:
            key = (s["axis"], s["diameter"], s["depth"])
            if (
                key not in unique
                or dist(
                    s["start"],
                    [a - b for a, b in zip(origin, step["bbox_mm"][:3], strict=True)],
                )
                > 0.001
            ):
                continue
            ids = [f"BORE_{unique.index(key) + 1}"]
            if key[0] == "-X":
                ids.extend(envelope.face_values(step, entries))
                if len(ids) > 1 and h["bottom"] == "through" and not h["cbore"]:
                    return ids + ["SIDE_WALL"]
            return ids + ["缺定位或孔底定义"]
    return []


def coverage(step, intent, native, rows):
    kind = native["certificate_kind"]
    if intent["route"] not in ("generic", kind):
        raise ValueError("Plan and drawing disagree")
    matched = {r["id"] for r in rows if r["status"] == "matched"}
    states = []
    links = []
    for n in intent["features"]:
        keys = n["requires"]
        if kind == "plate" and "plate_keys" in n:
            keys = n["plate_keys"]
        if "hole" in n:
            keys = hole_keys(step, native, n["hole"])
        missing = [k for k in keys if k not in matched]
        status = "missing"
        if keys and not missing:
            status = "derived" if n.get("derived") else "direct"
            if n.get("attachment"):
                status = "attachment"
        if "slot" in n:
            s = n["slot"]
            if not (
                s["axis"] == 0
                and any(
                    d["id"] == "SLOT_PITCH"
                    and dist(s["a"][::2], d["a"][::2]) < 0.001
                    and dist(s["b"][::2], d["b"][::2]) < 0.001
                    for d in intent["details"]
                )
                and any(
                    e["id"].startswith("SLOT_Y") and dist(s["a"], e["b"]) < 0.001
                    for e in intent["details"]
                )
            ):
                status = "missing"
        if "hole" in n and not n["faces"]:
            status = "missing"
        if (
            kind == "plate"
            and n.get("faces")
            and not keys
            and n["label"] == "平面轮廓"
            and step.get("support_vertices_mm")
        ):
            status = "derived"
            keys = ["OVERALL_U", "OVERALL_V", "THICKNESS"]
        states.append(
            {
                "id": n["id"],
                "label": n["label"],
                "status": status,
                "dimensions": keys,
                "missing": missing,
                "face_count": len(n["faces"]),
            }
        )
        links.extend([n["id"], "verified_by", k] for k in keys if k in matched)
    missing = [n for n in states if n["status"] == "missing"]
    mode = "partial"
    if not missing and len(matched) == len(rows) and not native.get("limited_scope"):
        if kind in (block.KIND, prism.KIND, turning.KIND):
            mode = "solid_verified"
        elif kind == "spline-clamp":
            mode = "profile_required"
        else:
            mode = "dimensions_checked"
    return {
        "features": states,
        "relations": links,
        "mode": mode,
        "face_count": intent["face_count"],
        "total": len(states),
        "unresolved": len(missing),
        "resolved": len(states) - len(missing),
    }
