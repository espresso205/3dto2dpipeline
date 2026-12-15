"""Reconcile source features and NX readback. Pure Python for offline catalogue checks."""

import json
from itertools import combinations
from math import isclose

from case_tools.nx75_demo.prepare import KP08_SHA

GROUPS = {
    "外形及轴线": "TOTAL_LENGTH TOTAL_HEIGHT TOTAL_WIDTH SHAFT_BORE SHAFT_CENTER_HEIGHT",
    "轴承套圈": "INNER_RING_WIDTH OUTER_RING_WIDTH COLLAR_DIA",
    "总装安装孔": "FOOT_DIAMETER FOOT_PITCH",
    "座脚及座孔": "FOOT_WIDTH FOOT_THICKNESS CHAMFER_SIZE WEB_GAP SEAT_DIA",
    "安装孔及底面凹腔": "HOLE_PITCH HOLE_DIA RECESS_LENGTH RECESS_WIDTH RECESS_OFFSET ROUND_DEPTH RECESS_DEPTH",
    "座脚侧槽": "SIDE_SLOT_LENGTH SIDE_SLOT_HEIGHT SIDE_SLOT_DEPTH SIDE_SLOT_END_MARGIN SIDE_SLOT_BASE_MARGIN",
}
KP08_KEYS = {key for keys in GROUPS.values() for key in keys.split()}


def require(test, message):
    if not test:
        raise ValueError(message)


def close(x, y):
    return isclose(x, y, abs_tol=0.001, rel_tol=0)


def proposal_checks(step, draft):
    """Only compare dimensions when both the source feature and datum are known."""
    extents = {"width.length": 0, "depth.length": 1, "height.length": 2}
    bounds = step["bbox_mm"]
    checks = []
    for dim in draft["dimensions"]:
        for m in dim["measurements"] or []:
            key = m["parameter"]
            if m["feature"] == "envelope" and key in extents:
                i = extents[key]
                length = bounds[i + 3] - bounds[i]
                checks.append(
                    {
                        "candidate": dim["id"],
                        "check": key,
                        "value": m["value"],
                        "occt_mm": length,
                        "status": "matched" if close(m["value"], length) else "review",
                    }
                )
            if (
                step["source_sha256"] == KP08_SHA
                and key == "bore.diameter"
                and close(m["value"], step["expected_mm"]["HOLE_DIA"])
                and "THRU" in dim["label"]
            ):
                checks.append(
                    {
                        "candidate": dim["id"],
                        "check": m["feature"],
                        "status": "replace",
                        "require": [
                            "HOLE_DIA",
                            "ROUND_DEPTH",
                            "RECESS_DEPTH",
                            "RECESS_WIDTH",
                            "RECESS_LENGTH",
                            "RECESS_OFFSET",
                        ],
                        "view": "SECTION_BB",
                    }
                )
    return checks


def read(path):
    return json.loads(path.read_bytes())


def kp08_features(step, q):
    """Resolve through-to-pocket geometry, which a bare THRU callout loses."""
    case = max(q["solids"], key=lambda s: s["volume_mm3"])
    values = step["expected_mm"]
    require(
        values.keys() == KP08_KEYS and not case["errors"],
        "KP08 feature inventory is incomplete",
    )
    mounts = sorted(
        (h for h in case["holes"] if abs(h["axis"][2]) > 0.999999),
        key=lambda h: h["location"][1],
    )
    require(len(mounts) == 2, "Expected two mounting bores")
    for hole, box in zip(mounts, step["mounting_cylinder_bounds_mm"], strict=True):
        require(
            close(hole["diameter"], values["HOLE_DIA"])
            and close(hole["location"][1], (box[1] + box[4]) / 2)
            and close(hole["location"][0], (box[0] + box[3]) / 2)
            and close(hole["depth"], values["ROUND_DEPTH"])
            and close(hole["depth"] + values["RECESS_DEPTH"], values["FOOT_THICKNESS"]),
            "Mounting bore or recess is inconsistent",
        )
    require(
        any(
            close(h["diameter"], values["SEAT_DIA"]) and abs(h["axis"][0]) > 0.999999
            for h in case["holes"]
        ),
        "Bearing seat not corroborated",
    )
    require(
        len(case["chamfers"]) == 4
        and all(
            close(c["leg1"], values["CHAMFER_SIZE"])
            and close(c["leg2"], values["CHAMFER_SIZE"])
            and close(c["angle"], 45)
            for c in case["chamfers"]
        ),
        "Mounting chamfers disagree",
    )
    return {
        "housing_index": case["index"],
        "mounting_holes": mounts,
        "conclusion": "2 × Ø5 圆柱段深 2.7，下接 10 × 8.3、深 2.3 的矩形凹腔，孔腔中心偏置 1.3。"
        "不用 THRU 代替复合孔剖面。",
        "chamfer_count": 4,
        "side_slot_count": len(step["side_slots_mm"]),
    }


def plate_expectations(step, q, native):
    """Match straight bores by centre and direction, independent of hole numbering."""
    front = next((v for v in native["views"] if v["id"] == "IX75_FRONT"), None)
    if not front or native["certificate_kind"] != "plate":
        return {}
    m = front["matrix"]
    axes = []
    for offset in (0, 3, 6):
        direction = m[offset : offset + 3]
        i = max(range(3), key=lambda j: abs(direction[j]))
        if abs(direction[i]) < 0.99999999:
            return {}  # global bbox cannot prove a rotated profile
        axes.append(i)
    box = step["bbox_mm"]
    u, v, n = axes
    expected = {
        k: box[i + 3] - box[i]
        for k, i in zip(("OVERALL_U", "OVERALL_V", "THICKNESS"), axes, strict=True)
    }
    dimensions = {d["id"]: d for d in native["dimensions"]}
    matched = set()
    for h in q["solids"][0]["holes"]:
        if (
            any(h.get(t) for t in ("cbore", "csink", "spotface"))
            or abs(h["axis"][n]) < 0.999999
        ):
            continue

        def at_center(p, location=h["location"]):
            return all(close(p[j], location[j]) for j in (u, v))

        walls = [
            c
            for c in step["cylinders"]
            if at_center(c["center"])
            and close(c["diameter_mm"], h["diameter"])
            and abs(c["axis"][n]) > 0.999999
        ]
        require(walls, "Quiddity hole not found in OCCT geometry")
        depth = max(c["bounds_mm"][n + 3] for c in walls) - min(
            c["bounds_mm"][n] for c in walls
        )
        through = close(expected["THICKNESS"], depth)
        require(
            close(h["depth"], depth) and (h["bottom"] == "through") == through,
            "Through or blind hole depth disagrees",
        )
        ids = [
            key[:-2]
            for key, d in dimensions.items()
            if key.startswith("H")
            and key.endswith("_D")
            and any(at_center(w["pick_mm"]) for w in d["association_witnesses"])
        ]
        require(
            len(ids) == 1 and ids[0] not in matched,
            "Missing or ambiguous native diameter at hole centre",
        )
        prefix = ids[0]
        matched.add(prefix)
        expected[prefix + "_D"] = walls[0]["diameter_mm"]
        for suffix, j in (("_U", u), ("_V", v)):
            name = prefix + suffix
            require(name in dimensions, "Missing hole coordinate " + name)
            picks = [a["pick_mm"] for a in dimensions[name]["association_witnesses"]]
            require(
                len(picks) == 2
                and at_center(picks[-1])
                and any(close(picks[0][j], box[i]) for i in (j, j + 3)),
                "Unexpected hole datum " + name,
            )
            expected[name] = abs(walls[0]["center"][j] - picks[0][j])
        if not through:
            expected[prefix + "_DEPTH"] = depth
    return expected


def layout(sheets):
    # NX view bounds include the view margins. Audit each sheet in paper coordinates.
    checks = []
    for sheet in sheets:
        views = sheet["views"]
        require(
            views and all(not v.get("stale", v.get("out_of_date")) for v in views),
            "Outdated NX view",
        )
        width, height = sheet.get("size") or [sheet["width_mm"], sheet["height_mm"]]
        for view in views:
            x, y, X, Y = view["bounds_mm"]
            require(0 <= x < X <= width and 0 <= y < Y <= height, "Off-sheet NX view")
        for a, b in combinations(views, 2):
            x, y, X, Y = a["bounds_mm"]
            u, v, U, V = b["bounds_mm"]
            gap = max(x - U, u - X, y - V, v - Y)
            require(gap >= -0.001, f"Overlapping view bounds on {sheet['name']}")
            checks.append(
                {
                    "sheet": sheet["name"],
                    "views": [i.get("id", i.get("name")) for i in (a, b)],
                    "separating_gap_mm": round(gap, 4),
                }
            )
    return checks


def expected_values(step, q, native):
    require(
        len(q["solids"]) == step["solids"]
        and step["source_sha256"] == q["source_sha256"] == native["source_sha256"],
        "Feature source or solid count mismatch",
    )
    if step["source_sha256"] == KP08_SHA:
        resolved = kp08_features(step, q)
        return step["expected_mm"], resolved
    return plate_expectations(step, q, native), {}


def reconcile(step, q, native):
    expected, resolved = expected_values(step, q, native)
    dimensions = {d["id"]: d for d in native["dimensions"]}
    require(
        len(dimensions) == len(native["dimensions"])
        and dimensions
        and expected.keys() <= dimensions.keys(),
        "Duplicate or missing NX dimension",
    )
    rows = []
    for key, d in dimensions.items():
        require(d["associations"], "Detached dimension " + key)
        value = expected.get(key)
        if value is not None:
            require(close(value, d["actual_mm"]), "NX disagrees with STEP on " + key)
        views = sorted({a["view"] for a in d["association_witnesses"] if a.get("view")})
        require(
            views and set(views) <= {v["id"] for v in native["views"]},
            "Missing dimension view " + key,
        )
        group = next(
            (g for g, keys in GROUPS.items() if key in keys.split()), key.split("_")[0]
        )
        rows.append(
            {
                "id": key,
                "feature": group,
                "views": views,
                "expected_mm": value,
                "actual_mm": d["actual_mm"],
                "status": "matched" if value is not None else "native_only",
            }
        )
    return rows, resolved


def validate_package(directory, manifest, sha):
    """Recompute the coverage from the published evidence even when the CLI has no NX."""
    required = {
        "feature-graph.json",
        "nx-check.json",
        "step.json",
        "quiddity.json",
        "draftwright.json",
        "drawing-dxf.zip",
        "upstream-review.json",
        "drawing-prt.zip" if sha == KP08_SHA else "drawing.prt",
    }
    require(required <= manifest["files"].keys(), "Missing NX evidence")
    native, model, review, graph, step, q, plan = [
        read(directory / (n + ".json"))
        for n in (
            "nx-check",
            "model",
            "upstream-review",
            "feature-graph",
            "step",
            "quiddity",
            "draftwright",
        )
    ]
    require(
        all(d["source_sha256"] == sha for d in (native, model, review, graph, step, q))
        and plan["binding"]["source_sha256"] == sha == review["expected_source_sha256"],
        "Incorrect NX source",
    )
    require(
        native["status"] == "passed"
        and not native["issues"]
        and review["status"] == manifest["review"] == "needs_input"
        and review["manufacturing_release"] is False
        and review["complete_review_passed"] is False,
        "Incorrect NX review state",
    )
    rows, resolved = reconcile(step, q, native)
    require(
        graph["proposal_checks"] == proposal_checks(step, plan)
        and review["dimension_count"] == len(rows)
        and review["dimensions_verified"]
        == sum(d["status"] == "matched" for d in rows),
        "Inconsistent NX audit totals",
    )
    require(
        native["manufacturing_release"] is False
        and native["host_version"].startswith("7.5.")
        and len(native["paper_gate"]["pages"]) == len(native["sheets"])
        and all(
            not p["issues"] and not p["images"] for p in native["paper_gate"]["pages"]
        ),
        "Incomplete paper verification",
    )
    require(
        {"drawing.pdf", "drawing-prt.zip" if sha == KP08_SHA else "drawing.prt"}
        <= native["artifacts"].keys(),
        "Missing native delivery hashes",
    )
    require(
        graph["dimensions"] == rows
        and graph["hole_check"] == resolved
        and graph["view_checks"] == layout(native["sheets"]),
        "Incorrect NX feature coverage",
    )
    if sha == KP08_SHA:
        require(
            len(rows) == len(KP08_KEYS)
            and len(native["views"]) == 11
            and sorted(b["item"] for b in native["balloons"] if b["attachment"])
            == list(range(1, 8)),
            "Incomplete KP08 assembly receipt",
        )
    require(len(model["documents"]) == len(native["sheets"]) > 0, "Missing NX sheet")
    for i, doc in enumerate(model["documents"], 1):
        name = f"sheet-{i}"
        require(
            doc["pages"] == [name + ".png"]
            and all(
                doc[k] == name + "." + ext
                for k, ext in (
                    ("preview", "png"),
                    ("svg", "svg"),
                    ("pdf", "pdf"),
                    ("dxf", "dxf"),
                )
            ),
            "Invalid NX page mapping",
        )
        required.update(name + "." + ext for ext in ("png", "svg", "pdf", "dxf"))
    for name, digest in native["artifacts"].items():
        require(
            manifest["files"][name]["sha256"] == digest, "NX receipt mismatch " + name
        )
    return required
