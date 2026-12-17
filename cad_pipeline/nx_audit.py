"""Reconcile source features and NX readback. Pure Python for offline catalogue checks."""

import json
from itertools import combinations
from math import dist, isclose, sumprod

from case_tools.nx75_demo import (
    axial,
    block,
    clamp_sheet,
    contour,
    details,
    envelope,
    on_view,
    plate_frame,
    prism,
    turning,
)
from case_tools.nx75_demo.prepare import KP08_SHA
from case_tools.nx75_demo.seams import planning_brep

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
    """Project STEP evidence into the actual reopened front view's U, V, N frame."""
    front = next((v for v in native["views"] if v["id"] == "IX75_FRONT"), None)
    if not front or native["certificate_kind"] != "plate":
        return {}
    matrix = front["matrix"]
    axes = [matrix[k : k + 3] for k in (0, 3, 6)]
    require(
        len(matrix) == 9
        and all(abs(sumprod(a, a) - 1) < 1e-8 for a in axes)
        and all(abs(sumprod(a, b)) < 1e-8 for a, b in combinations(axes, 2)),
        "Invalid plate view basis",
    )

    # Snap numerical noise on principal axes to preserve the original receipts.
    def project(p):
        return [sumprod(a, p) for a in axes]

    points = step.get("support_vertices_mm")
    if not points:
        if any(max(map(abs, a)) < 1 - 1e-12 for a in axes):
            return {}  # A rotated world bounding box cannot prove a dimension.
        axes = [[round(x) for x in a] for a in axes]
        points = [step["bbox_mm"][:3], step["bbox_mm"][3:]]
    spans = [(min(c), max(c)) for c in zip(*map(project, points), strict=True)]
    expected = {
        key: high - low
        for key, (low, high) in zip(
            ("OVERALL_U", "OVERALL_V", "THICKNESS"), spans, strict=True
        )
    }
    dimensions = {d["id"]: d for d in native["dimensions"]}
    matched = set()
    for h in q["solids"][0]["holes"]:
        direction = project(h["axis"])[2]
        if (
            any(h.get(t) for t in ("cbore", "csink", "spotface"))
            or abs(direction) < 0.999999
        ):
            continue
        location = project(h["location"])

        def at_center(p, uv=location[:2]):
            return dist(project(p)[:2], uv) <= 0.001

        walls = [
            c
            for c in step["cylinders"]
            if at_center(c["center"])
            and close(c["diameter_mm"], h["diameter"])
            and abs(project(c["axis"])[2]) > 0.999999
            and c.get("inward", True)
        ]
        require(walls, "Quiddity hole not found in OCCT geometry")
        ends = []
        for wall in walls:
            if "rim_centers_mm" in wall:
                ends.extend(project(p)[2] for p in wall["rim_centers_mm"])
            else:
                box = wall["bounds_mm"]
                ends.extend([project(box[:3])[2], project(box[3:])[2]])
        low, high = min(ends), max(ends)
        depth = high - low
        through = close(expected["THICKNESS"], depth)
        require(
            close(h["depth"], depth) and (h["bottom"] == "through") == through,
            "Through or blind hole depth disagrees",
        )
        mouth = low if direction > 0 else high
        require(
            close(location[2], mouth) and close(mouth, spans[2][int(direction < 0)]),
            "Hole opening or direction disagrees with STEP",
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
        for j, suffix in enumerate(("_U", "_V")):
            name = prefix + suffix
            require(name in dimensions, "Missing hole coordinate " + name)
            picks = [a["pick_mm"] for a in dimensions[name]["association_witnesses"]]
            require(
                len(picks) == 2
                and at_center(picks[-1])
                and any(close(project(picks[0])[j], v) for v in spans[j]),
                "Unexpected hole datum " + name,
            )
            expected[name] = abs(project(walls[0]["center"])[j] - project(picks[0])[j])
        name = prefix + "_DEPTH"
        if through:
            require(name not in dimensions, "Unexpected blind depth on through hole")
        else:
            witnesses = dimensions.get(name, {}).get("association_witnesses", [])
            require(
                len(witnesses) == 2
                and all(
                    w["view"] == "IX75_SEC_" + prefix and at_center(w["pick_mm"])
                    for w in witnesses
                )
                and all(
                    close(a, b)
                    for a, b in zip(
                        sorted(project(w["pick_mm"])[2] for w in witnesses),
                        (low, high),
                        strict=True,
                    )
                ),
                "Missing or misplaced blind depth " + name,
            )
            expected[name] = depth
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
        screen = step["interference"]
        if "pairs" in screen:
            require(
                screen["pairs"]
                == screen["separated"] + screen["boolean_checks"]
                == step["solids"] * (step["solids"] - 1) // 2
                and {tuple(x["solid_indices"]) for x in screen["overlaps"]}
                >= {(31, 32), (31, 33)},
                "Incomplete KP08 interference screen",
            )
        resolved = kp08_features(step, q)
        return step["expected_mm"], resolved
    if (
        step["source_sha256"] == clamp_sheet.SOURCE
        or "clamp" in step
        or native["certificate_kind"] == "spline-clamp"
    ):
        profile = step["clamp"]
        direct = "min_x" in profile
        rebuild = profile["reconstruction"]
        # The earliest file-bound receipt pre-dates the family prefilter.
        original_receipt = (
            step["source_sha256"] == clamp_sheet.SOURCE
            and "start_x" not in profile
            and "body_bounds_mm" not in step
            and len(profile["stations"]) == 10
            and profile["control_points"] == [349, 350, 350, 349]
        )
        require(
            profile["source_sha256"] == step["source_sha256"]
            and (original_receipt or clamp_sheet.candidate(step))
            and clamp_sheet.fits(profile)
            and step["solids"] == 2
            and native["certificate_kind"] == "spline-clamp"
            and len(native["sheets"]) == 1
            and len(native["views"]) == (6 if direct else 5)
            and rebuild["closed_solids"] == 2
            and rebuild["samples"] == 8 * 4097
            and 0 <= rebuild["max_deviation_mm"] <= 0.001
            and isclose(
                rebuild["rebuilt_volume_mm3"],
                rebuild["source_volume_mm3"],
                rel_tol=1e-5,
            )
            and isclose(
                native["native_volume_mm3"], rebuild["source_volume_mm3"], rel_tol=1e-5
            ),
            "Incomplete clamp reconstruction",
        )
        notes = {n["id"]: n["text"] for n in native["notes"]}
        if direct:
            expected = clamp_sheet.direct_values(profile)
            require(
                set(expected) == {d["id"] for d in native["dimensions"]}
                and {v["id"] for v in native["views"]}
                == {
                    "IX75_" + k
                    for k in ("FRONT", "TOP", "LEFT", "SEAT", "END", "CLEAR")
                }
                and not any(n.startswith("R02_P1_") or n == "R02_TABLE" for n in notes),
                "Missing direct clamp dimensions or detail views",
            )
            for d in native["dimensions"]:
                key = d["id"]
                view = {
                    "INNER": "SEAT",
                    "HEIGHT": "LEFT",
                    "MIN_CLEAR": "CLEAR",
                    "THICKNESS": "END",
                    "GAP": "END",
                    "WIDTH": "TOP",
                }.get(key, "FRONT")
                require(
                    len(d["associations"]) == 2
                    and all(
                        a["view"] == "IX75_" + view for a in d["association_witnesses"]
                    )
                    and close(
                        round(d["actual_mm"], d["decimal_places"]), expected[key]
                    ),
                    "Incorrect clamp view or precision",
                )
            return expected, {}
        for i, row in enumerate(profile["stations"], 1):
            require(
                len(row) == 4
                and all(
                    notes.get(f"R02_P{i}_{j}") == [f"{v:.3f}"]
                    for j, v in enumerate(row, 1)
                ),
                "Missing or wrong clamp station",
            )
        return clamp_sheet.values(profile), {}
    if native["certificate_kind"] == contour.KIND:
        spec = step["coordinate_spec"]
        proof = native["reconstruction"]
        if step.get("on_view"):
            decoded, view_values = on_view.readback(step, native)
        else:
            decoded = contour.readback(spec, native["dimensions"], native["notes"])
            view_values = dict(zip(contour.KEYS, spec["size"], strict=True))
        delta = abs(proof["rebuilt_volume_mm3"] - proof["source_volume_mm3"])
        if proof.get("pending"):
            require(
                step.get("coordinate_pending")
                and 1e-4 < delta
                and (delta < 0.001 or proof.get("empty_cuts") is True)
                and "symmetric_difference_mm3" not in proof,
                "Invalid pending proof",
            )
        else:
            require(
                not step.get("coordinate_pending")
                and 0 <= proof["symmetric_difference_mm3"] <= 1e-4
                and delta <= 1e-4
                and 0 <= proof["tip_bound_mm3"] <= proof["symmetric_difference_mm3"]
                and proof["tip_bound_mm3"] + proof["complement_difference_mm3"]
                == proof["symmetric_difference_mm3"],
                "Invalid coordinate proof",
            )
        require(
            proof["displayed"] == decoded
            and abs(step["volume_sum_mm3"] - proof["source_volume_mm3"]) <= 1e-4
            and {v["id"] for v in native["views"]}
            in (
                {"IX75_FRONT", "IX75_TOP", "IX75_LEFT", "IX75_A"},
                {"IX75_FRONT", "IX75_TOP", "IX75_LEFT", "IX75_ISO"},
            ),
            "Incomplete coordinate reconstruction",
        )
        for j, key in enumerate(contour.KEYS):
            dim = next(d for d in native["dimensions"] if d["id"] == key)
            require(
                len(dim["association_witnesses"]) == 2
                and all(
                    abs(
                        plate_frame.local(contour.reference(step, spec), w["pick_mm"])[
                            j
                        ]
                        - k * spec["size"][j]
                    )
                    < 0.001
                    and w["view"] == ("IX75_TOP" if j == 1 else "IX75_FRONT")
                    for k, w in enumerate(dim["association_witnesses"])
                ),
                "Wrong stock extent",
            )
        return view_values, {}
    if native["certificate_kind"] == axial.KIND:
        spec = axial.recognize(step)
        proof = native["reconstruction"]
        require(
            spec
            and len(native["views"]) == 2
            and any(
                v.get("section_letter") == "A"
                and v["section_hatches"]
                and v["has_view_label"]
                and v["section_solids"] == 1
                for v in native["views"]
            )
            and proof["displayed"]
            == axial.decode(spec, native["dimensions"], native["notes"])
            and 0 <= proof["symmetric_difference_mm3"] <= 1e-4
            and abs(step["volume_sum_mm3"] - proof["source_volume_mm3"]) <= 1e-4
            and abs(proof["source_volume_mm3"] - proof["rebuilt_volume_mm3"]) <= 1e-4,
            "Incomplete axial section or reconstruction",
        )
        if "DEPTH" in spec["values"]:
            from math import pi

            require(
                proof["difference_is_upper_bound"] is True
                and proof["tip_bound_mm3"] == pi * 0.005**2 * 0.02
                and proof["complement_difference_mm3"] >= 0
                and proof["symmetric_difference_mm3"]
                == proof["complement_difference_mm3"] + proof["tip_bound_mm3"],
                "Incorrect drill-point bound",
            )
        return spec["values"], {}
    if native["certificate_kind"] in (turning.KIND, prism.KIND):
        family = turning if native["certificate_kind"] == turning.KIND else prism
        spec = family.recognize(step)
        proof = native["reconstruction"]
        require(
            spec
            and len(native["views"]) == (3 if family is turning else 2)
            and proof["displayed"] == family.decode(spec, native["dimensions"])
            and 0 <= proof["symmetric_difference_mm3"] <= 1e-4
            and abs(step["volume_sum_mm3"] - proof["source_volume_mm3"]) <= 1e-4
            and abs(proof["source_volume_mm3"] - proof["rebuilt_volume_mm3"]) <= 1e-4
            and (
                not spec.get("bore")
                or any(
                    r["id"] == "AXIAL_BORE" and r["after_text"] == ["THRU"]
                    for r in native["dimensions"]
                )
            ),
            "Unproven reconstructed geometry",
        )
        return family.values(spec), {}
    if native["certificate_kind"] == block.KIND:
        spec = block.feature_spec(step, q)
        require(spec and block.scale(spec), "Unsupported plate profiles")
        vals, _, groups, cuts = block.layout(spec)
        dims = {d["id"]: d for d in native["dimensions"]}
        proof = native["reconstruction"]
        sections = {
            v["section_letter"]: v
            for v in native["views"]
            if v["native_type"] == "SectionView"
        }
        require(
            dims.keys() == vals.keys()
            and len(cuts) == len(sections)
            and all(
                v["section_hatches"]
                and v["has_view_label"]
                and v["section_solids"] == 1
                for v in sections.values()
            ),
            "Incomplete plate dimensions or section",
        )
        for i, positions in enumerate(groups.values(), 1):
            prefix = [str(len(positions)) + "X "] if len(positions) > 1 else []
            for key in (f"H{i}_D", f"H{i}_CB"):
                if key in dims:
                    require(
                        dims[key]["before_text"] == prefix,
                        "Incorrect hole repeat count",
                    )
        for j, indices in enumerate(cuts.values()):
            for i in indices:
                require(
                    all(
                        d["association_witnesses"]
                        and all(
                            a["view"] == "IX75_" + chr(65 + j)
                            for a in d["association_witnesses"]
                        )
                        for k, d in dims.items()
                        if k in (f"H{i}_DEPTH", f"H{i}_STEP")
                    ),
                    "Wrong section depth",
                )
        require(
            proof["displayed"]
            == block.decode(spec, native["dimensions"], native.get("notes", []))
            and 0 <= proof["symmetric_difference_mm3"] <= 1e-4
            and abs(proof["source_volume_mm3"] - proof["rebuilt_volume_mm3"]) <= 1e-4
            and abs(step["volume_sum_mm3"] - proof["source_volume_mm3"]) <= 1e-4,
            "Unproven plate reconstruction",
        )
        return vals, {}
    if native["certificate_kind"] == envelope.KIND:
        if step.get("partial_bores"):
            partial = on_view.local_bores(step, q)
            require(
                partial == step["partial_bores"]
                and native.get("limited_scope")
                and len(native["views"]) == 4,
                "Unverified local bore layout",
            )
            return on_view.readback(dict(step, coordinate_spec=partial), native)[1], {}
        require(
            native.get("limited_scope")
            and (
                len(native["views"]) == 3
                or (
                    step["solids"] > 1
                    and len(native["views"]) == 4
                    and {v["id"] for v in native["views"]}
                    == {"IX75_FRONT", "IX75_TOP", "IX75_LEFT", "IX75_ISO"}
                )
            )
            and (
                step.get("closed_solid")
                or len(step.get("body_bounds_mm", [])) == step["solids"]
            ),
            "Invalid envelope review",
        )
        if "bore_schedule" in native:
            schedule = envelope.bore_schedule(step, q)
            notes = {n["id"]: n["text"] for n in native["notes"]}
            require(
                schedule == native["bore_schedule"]
                and all(
                    notes.get(f"R02_BORE_{i}_{j}") == [text]
                    for i, row in enumerate(schedule, 1)
                    for j, text in enumerate(envelope.cells(row))
                ),
                "Invalid cylindrical segment schedule",
            )
        values = envelope.values(step)
        if "review_table" in native:
            table = envelope.review_table(step, q)
            notes = {n["id"]: n["text"] for n in native["notes"]}
            require(
                table
                and table == native["review_table"]
                and all(
                    notes.get(f"R02_WALL_{i}_{j}") == [value]
                    for i, row in enumerate(table, 1)
                    for j, value in enumerate(row)
                ),
                "Incorrect partial bore table",
            )
        if step.get("coil"):
            lines = [
                n["text"] for n in native["notes"] if n["id"].startswith("R02_COIL")
            ]
            require(
                not lines or lines == [[s] for s in envelope.coil_text(step["coil"])],
                "Incorrect coil geometry",
            )
        if "topology" in step:
            values.update({e["id"]: e["value"] for e in details.candidates(step)})
        if "bore_segments" in native:
            segments = envelope.bore_schedule(step, q)
            values.update(envelope.face_values(step, segments))
            require(segments == native["bore_segments"], "Mismatched bore segments")
            keys = list(
                dict.fromkeys(
                    (r["axis"], r["diameter"], r["depth"])
                    for r in segments
                    if r["axis"] in ("-X", "-Z", "+Y")
                )
            )
            values.update({f"BORE_{i}": k[1] for i, k in enumerate(keys, 1)})
        return {d["id"]: values[d["id"]] for d in native["dimensions"]}, {}
    require(step.get("closed_solid", True) is True, "Invalid or open STEP solid")
    if "seam_proof" in native:
        proof = native["seam_proof"]
        _, matches = planning_brep(proof["raw_brep"], step)
        require(matches == proof["matches"], "Inconsistent NX periodic seam evidence")
    if native["certificate_kind"] == "circular_disk" and "round_stock" in step:
        stock = step["round_stock"]
        return {
            "DIAMETER_OUTER": stock["diameter_mm"],
            "THICKNESS": stock["length_mm"],
        }, {}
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
    native_file = (
        "drawing-prt.zip"
        if sha == KP08_SHA or "drawing-prt.zip" in manifest["files"]
        else "drawing.prt"
    )
    required = {
        "feature-graph.json",
        "nx-check.json",
        "step.json",
        "quiddity.json",
        "draftwright.json",
        "drawing-dxf.zip",
        "upstream-review.json",
        native_file,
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
        and review["status"] == manifest["review"]
        and review["manufacturing_release"] is False
        and review["complete_review_passed"] is False,
        "Incorrect NX review state",
    )
    from . import NX_R4, NX_R5, NX_R6, NX_R7, NX_R8, NX_R9, NX_RECIPE

    if manifest["recipe"] in (NX_R7, NX_R8, NX_R9, NX_RECIPE):
        if manifest["recipe"] in (NX_R8, NX_R9, NX_RECIPE):
            require(
                bool(step.get("on_view"))
                == bool(step.get("coordinate_spec"))
                == review.get("on_view"),
                "Missing on-view dimension evidence",
            )
            require(
                not native.get("review_table")
                and not review["coordinate_rows"]
                and not any(
                    n["id"].startswith(("R02_CELL_", "R02_WALL_", "R02_TABLE"))
                    for n in native.get("notes", [])
                ),
                "R8 requires dimensions in drawing views",
            )
        ok = review["mechanical_checks_passed"]
        require(
            step.get("geometry_only") is True
            and review.get("geometry_only") is True
            and not review["questions"]
            and not graph["design_confirmation"]
            and review["status"]
            == ("mechanical_checks_passed" if ok else "needs_revision")
            and ok == (not review["issues"])
            and review["coordinate_rows"]
            == (
                len(contour.rows(step["coordinate_spec"]))
                if step.get("coordinate_spec") and not step.get("on_view")
                else 0
            )
            and (
                not ok
                or (
                    review["feature_coverage"]["mode"] == "solid_verified"
                    and not review["feature_coverage"]["unresolved"]
                    and not any(
                        r["status"] == "review" for r in review["rule_checks"]["rules"]
                    )
                    and review["layout_check"]["remaining"] == 0
                    and not step.get("interference", {}).get("overlaps")
                )
            ),
            "Invalid geometry-only conclusion",
        )
    else:
        require(
            review["status"] == "needs_input" and not step.get("geometry_only"),
            "Invalid historic review",
        )

    if manifest["recipe"] in (NX_R4, NX_R5, NX_R6, NX_R7, NX_R8, NX_R9, NX_RECIPE):
        require(
            manifest["template"] == native["certificate_kind"]
            and not native.get("bore_schedule")
            and not graph.get("bore_schedule")
            and not any(
                n["id"].startswith(("R02_BORE_", "R02_TABLE"))
                for n in native.get("notes", [])
            )
            and ("clamp" not in step or "min_x" in step["clamp"]),
            "R4 requires direct dimensions",
        )
    rows, resolved = reconcile(step, q, native)
    if manifest["recipe"] in (NX_R6, NX_R7, NX_R8, NX_R9, NX_RECIPE):
        require(step.get("measurement_version") == 6, "Missing R6 source evidence")
    if manifest["recipe"] in (NX_R5, NX_R6, NX_R7, NX_R8, NX_R9, NX_RECIPE):
        from . import nx_features, nx_rules

        required.add("intent.json")
        intent = nx_features.inventory(step, q, plan)
        if manifest["recipe"] in (NX_R9, NX_RECIPE):
            from . import nx_links

            links = graph.get("annotation_links")
            nx_links.validate(step, native, intent, links)
            if manifest["recipe"] == NX_RECIPE:
                from . import nx_reverse

                require(step.get("view_annotations") == 6, "Missing R10 view evidence")
                nx_reverse.validate(step, q, intent, native, graph, review)
            require(
                bool(links["unresolved"])
                == any(i["code"] == "geometry_link" for i in review["issues"]),
                "Inconsistent geometry links warning",
            )
        require(
            read(directory / "intent.json") == intent,
            "Modified source feature requirements",
        )
        coverage = nx_features.coverage(step, intent, native, rows)
        checks = nx_rules.evaluate(step, intent, native, rows, coverage)
        place = nx_rules.placement(native)
        require(
            graph["schema"] == "nx75-feature-graph/2"
            and graph["coverage"] == coverage == review["feature_coverage"]
            and graph["rule_checks"] == checks == review["rule_checks"]
            and graph["layout"]["reflow"] == place == review["layout_check"]
            and set(map(tuple, intent["relations"] + coverage["relations"]))
            <= set(map(tuple, graph["relations"]))
            and (
                coverage["mode"] != "partial"
                or any(i["code"] == "feature_gap" for i in review["issues"])
            )
            and (
                not place["remaining"]
                or any(i["code"] == "layout_conflict" for i in review["issues"])
            ),
            "Incomplete R5 drawing evidence",
        )
    if native["certificate_kind"] in (
        block.KIND,
        prism.KIND,
        turning.KIND,
        axial.KIND,
        contour.KIND,
    ):
        required.add("rebuilt.step")
        require(
            native["reconstruction"] == graph["reconstruction"]
            and native["reconstruction"]["rebuilt_sha256"]
            == manifest["files"]["rebuilt.step"]["sha256"],
            "Missing reconstructed solid",
        )
    if native.get("limited_scope"):
        require(
            graph.get("limited_scope") == native["limited_scope"]
            and graph.get("bore_schedule", []) == native.get("bore_schedule", [])
            and any(i["code"] == "envelope_only" for i in review["issues"])
            and review["mechanical_checks_passed"] is False,
            "Missing scope warning",
        )
    if "clamp" in step:
        require(graph["clamp"] == step["clamp"], "Mismatched clamp evidence")
        if "start_x" in step["clamp"]:
            required.add("with-profile.pdf")
        for name in ("profile.dxf", "rebuilt.step"):
            required.add(name)
            require(
                manifest["files"][name]["sha256"] == step["clamp"]["artifacts"][name],
                "Missing clamp reconstruction file",
            )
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
        {"drawing.pdf", native_file} <= native["artifacts"].keys(),
        "Missing native delivery hashes",
    )
    require(
        graph["dimensions"] == rows
        and graph["hole_check"] == resolved
        and graph.get("periodic_seams", [])
        == native.get("seam_proof", {}).get("matches", [])
        and graph.get("interference") == step.get("interference")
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
