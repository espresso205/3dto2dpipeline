"""Compare saved dimension entities and leader callouts to original STEP features in paper coordinates."""

import math
import re
import numpy as np

from .sheets import ALONG, FRAMES


STRUCTURED_KINDS = {
    "bore",
    "outer cylinder",
    "slot",
    "plane",
    "radius",
    "sphere",
    "hex_socket",
    "inclined_plane",
    "chain_pitch",
    "tooth_edge",
    "crown",
    "instance",
    "bom",
}
VALUE = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
TOL = 0.001  # Model dimensions printed to three decimal places, in mm (or degrees for angles).
PAPER_TOL = 0.08


def numbers(text):
    return [float(v) for v in re.findall(VALUE, text)]


def equal(actual, expected):
    return len(actual) == len(expected) and all(
        abs(a - b) <= TOL for a, b in zip(actual, expected)
    )


def view_for(doc, page, name):
    return next(
        (v for v in doc["views"] if v["name"] == name and v["page"] == page), None
    )


def on_paper(view, uv):
    return (np.asarray(view["offset_mm"]) + view["scale"] * np.asarray(uv)).tolist()


def check_anchor(row, view, uv, radius=0):
    if not view or not row.get("actual_points"):
        row["issues"].append("缺少特征所在视图或引线落点")
        return
    expected = on_paper(view, uv)
    error = abs(math.dist(expected, row["actual_points"][0]) - radius * view["scale"])
    row.update(
        view=view["name"], attachment_error_mm=error, attachment_tolerance_mm=PAPER_TOL
    )
    if error > PAPER_TOL:
        row["issues"].append("引线落点偏离原始 STEP 特征")


def coordinates(line, axes):
    found = re.findall(r"([XYZ])\s*(?:=\s*)?(" + VALUE + ")", line, re.I)
    if len(found) != len(axes):
        return []
    fields = {a.upper(): float(v) for a, v in found}
    return [fields[a] for a in axes] if fields.keys() == set(axes) else []


XYZ = rf"({VALUE})/({VALUE})/({VALUE})"


def crop_coordinates(text, face):
    match = re.fullmatch(rf"F{face} XYZ {XYZ}–{XYZ}", text)
    return [float(v) for v in match.groups()] if match else []


def inclined_row(row, feature):
    """Compare native heading cells, the leader ID and every face's own crop."""
    cells = row["display"].split(" | ")
    fields = ["编号", "A XYZ", "B XYZ", "C XYZ", "内法向 XYZ"]
    if cells[:7] != [feature["code"], *fields, feature["code"]] or len(cells) != 11 + len(feature["trims"]):
        return False
    expected = [*feature["vertices"], -np.asarray(feature["normal"])]
    for cell, triple in zip(cells[7:11], expected, strict=True):
        match = re.fullmatch(XYZ, cell)
        if not match or not equal([float(v) for v in match.groups()], triple):
            return False
    for cell, trim in zip(cells[11:], feature["trims"], strict=True):
        if not equal(crop_coordinates(cell, trim["face"]), trim["limits"]):
            return False
    return equal(row["values_mm"], feature["values"])


def cylinder_or_slot(row, feature, bounds, doc):
    kind, axis, values = (feature[k] for k in ("kind", "axis", "values"))
    ai = "XYZ".index(axis)
    axes = [a for a in "XYZ" if a != axis]
    lines = row["display"].split(" | ")
    start, end = values[-2:]
    diam = values[-3]
    through = abs(start) < TOL and abs(end - bounds[ai + 3] + bounds[ai]) < TOL
    size = numbers(lines[0])
    center = coordinates(lines[1], axes) if len(lines) > 1 else []
    measured = dict(
        center_uv_mm=center, axis=axis, diameter_mm=size[0] if size else None
    )
    symbol = (
        re.search(r"(?:宽|\bW)\s*" + VALUE + r"\s+R\s*" + VALUE, lines[0], re.I)
        if kind == "slot"
        else (re.search(r"(?:Ø|⌀|Φ|%%c)\s*" + VALUE, lines[0], re.I))
    )
    ok = (
        bool(symbol)
        and equal(size, [diam, diam / 2] if kind == "slot" else [diam])
        and equal(center, values[:2])
    )
    if kind == "slot":
        other = coordinates(lines[2], axes) if len(lines) > 2 else []
        measured["second_center_uv_mm"] = other
        ok &= equal(other, values[2:4])
    tail = lines[-1]
    if kind == "bore" and not through:
        depth = re.search(r"(?:DEPTH|深度?)\s*(" + VALUE + ")", tail, re.I)
        measured["depth_mm"] = float(depth[1]) if depth else None
        measured["termination"] = "blind"
        ok &= bool(depth) and equal([float(depth[1])], [end - start])
    if through and kind != "outer cylinder":
        measured["termination"] = (
            "through"
            if re.fullmatch(r"贯通|通孔|THRU|THROUGH", tail.strip(), re.I)
            else None
        )
        ok &= measured["termination"] == "through"
    else:
        span = re.search(
            axis + r"\s*(?:向范围\s*)?(" + VALUE + r")\s*(?:至|to)\s*(" + VALUE + ")",
            tail,
            re.I,
        )
        measured["axial_interval_mm"] = (
            [float(v) for v in span.groups()] if span else []
        )
        ok &= equal(measured["axial_interval_mm"], [start, end])
    row.update(readback=measured, source_values=values, tolerance_mm=TOL)
    if not ok:
        row["issues"].append("图面直径、中心、范围或深度与 STEP 不符")
    uv = [bounds["XYZ".index(a)] + x for a, x in zip(axes, values[:2])]
    check_anchor(row, view_for(doc, row["page"], ALONG[axis]), uv, diam / 2)


def source_bodies(facts, source):
    if source is None:
        assembly = facts.get("assembly")
        return (
            [(d["number"], d["facts"]) for d in assembly["definitions"]]
            if assembly
            else [(facts["documents"][0]["number"], facts)]
        ), assembly
    from case_tools.compare_step import read_step, describe
    from .components import components
    from .engineering import feature_notes
    from . import radial, turned, trimmed_faces

    shape = read_step(source)
    root = describe(shape, "source")
    assembly = None
    if root["solids"] == 1:
        parts = [("P001", root, shape)]
    else:
        defs, instances, shapes = components(source, root)
        assembly = dict(
            definitions=defs, instances=instances, bounds_mm=root["bounds_mm"]
        )
        parts = [
            (d["number"], d["facts"], s) for d, s in zip(defs, shapes, strict=True)
        ]
    turned_docs = {d["number"] for d in facts["documents"] if d.get("turned_section")}
    chamfered_docs = {
        d["number"] for d in facts["documents"] if d.get("chamfered_plate")
    }
    for number, body, shape in parts:
        if number in chamfered_docs:
            from . import chamfered_plate

            body["chamfered_plate"] = chamfered_plate.measure(shape, body)
            continue
        if number in turned_docs:
            body["turned_profile"] = turned.measure(shape, body, source)
            continue
        notes = feature_notes(shape, body)
        if next(d for d in facts["documents"] if d["number"] == number).get(
            "surface_limits"
        ):
            body["surface_limits"] = trimmed_faces.measure(shape, body)
            body["inclined_planes"] = [
                trimmed_faces.set_group_values(shape, group, body["bounds_mm"][:3])
                for group in trimmed_faces.inclined_planes(shape, body["bounds_mm"][:3])
            ]
        else:
            body["inclined_planes"] = []
        profile = radial.measure(shape, body)
        body["profile"] = profile
        body["independent_notes"] = [
            (slot, r)
            for slot, group in notes.items()
            for r in group
            if r["kind"] in {"plane", "radius", "sphere", "hex_socket"}
            and not (profile and slot == "top" and r["kind"] == "radius")
        ]
    return [(number, body) for number, body, _ in parts], assembly


def check_envelope(row, doc, bounds, axis):
    i = "XYZ".index(axis)
    view = view_for(doc, row["page"], "right" if axis == "Y" else "front")
    if view and row.get("actual_points"):
        u, v = FRAMES[view["name"]][2]
        start = on_paper(view, [bounds[u], bounds[v]])
        end = on_paper(
            view,
            [bounds[u], bounds[v + 3]] if axis == "Z" else [bounds[u + 3], bounds[v]],
        )
        if any(
            math.dist(a, b) > PAPER_TOL
            for a, b in zip(row["actual_points"], [start, end])
        ):
            row["issues"].append("外形尺寸定义点偏离 STEP 基准")
        row["view"] = view["name"]
    expected = bounds[i + 3] - bounds[i]
    row.update(source_values=[expected], tolerance_mm=TOL)
    if row["measured"] is None or not equal([row["measured"]], [expected]):
        row["issues"].append("外形尺寸与原始 STEP 不符")


def section_depth(body, doc, rows):
    from .engineering import bore_section

    bounds = body["bounds_mm"]
    section = bore_section(body["bore_walls"], bounds)
    if not section:
        return []
    wall, center, cut_axis = section
    slot = "front" if cut_axis == 1 else "right"
    matches = [
        r for r in rows if r["label"] == "Bore depth" and r["faces"] == [wall["face"]]
    ]
    for row in matches:
        view = next(
            (v for v in doc["views"] if v["page"] == row["page"] and v.get("section")),
            view_for(doc, row["page"], slot),
        )
        start, end = wall["axial_interval_mm"]
        row.update(source_values=[start, end, end - start], tolerance_mm=TOL, view=slot)
        if view and row.get("actual_points"):
            ai = "XYZ".index(wall["axis"])
            axes = FRAMES[slot][2]
            model_points = []
            for station in (start, end):
                point = list(center)
                point[ai] = bounds[ai] + station
                model_points.append(on_paper(view, [point[k] for k in axes]))
            error = max(
                math.dist(p, q) for p, q in zip(model_points, row["actual_points"])
            )
            row.update(attachment_error_mm=error, attachment_tolerance_mm=PAPER_TOL)
            cut = view.get("section", center)
            if (
                abs(cut[cut_axis] - center[cut_axis]) <= TOL
                and error <= PAPER_TOL
                and row["measured"] is not None
                and equal([row["measured"]], [end - start])
            ):
                continue
        row["issues"].append("剖面孔深或定义点偏离原始 STEP 孔壁")
    if len(matches) != 1 or matches[0]["issues"]:
        return [f"{doc['number']} F{wall['face']} 剖面孔深尺寸缺失或落点错误"]
    return []


def check_assembly(assembly, facts, rows, docs):
    issues = []
    bounds = assembly.get("bounds_mm", facts["bounds_mm"])
    declared = facts.get("assembly", {})
    if declared.get("instances") != assembly["instances"]:
        issues.append("装配实例或相对位姿与原始 STEP 不符")
    definitions = {d["number"]: d for d in assembly["definitions"]}
    if set(definitions) != set(docs) - {"A001"}:
        issues.append("装配详图与原始 STEP 的零件定义不符")
    for number in definitions:
        qty = sum(i["number"] == number for i in assembly["instances"])
        boms = [
            r for r in rows if r["document"] == "A001" and r["label"] == "BOM " + number
        ]
        for row in boms:
            fields = row["display"].split(" | ")
            row.update(
                source_values=[qty],
                view="明细表",
                readback=dict(
                    part=fields[0], quantity=fields[1] if len(fields) == 2 else None
                ),
            )
            if fields != [number, str(qty)]:
                row["issues"].append("件号或数量与独立 STEP 实例清单不符")
        if len(boms) != 1 or boms[0]["issues"]:
            issues.append("缺少详图或 BOM 数量冲突 " + number)
    for item in assembly["instances"]:
        number, index = item["number"], item["item"]
        row = next(
            (
                r
                for r in rows
                if r["document"] == "A001"
                and r["label"] in (f"Instance {index}", f"装配实例 {index}")
            ),
            None,
        )
        if row is None:
            issues.append(f"装配实例 {index} 缺少图面定位")
            continue
        lines = row["display"].split(" | ")
        rotation = np.array(item["rotation"])
        expected = [item["origin"], rotation[:, 0], rotation[:, 1]]
        if (
            len(lines) != 4
            or not re.fullmatch(
                r"(?:装配实例\s*)?" + f"0*{index}\\s+{number}", lines[0]
            )
            or any(
                not line.startswith(key) or not equal(numbers(line), values)
                for line, key, values in zip(lines[1:], "OXY", expected)
            )
        ):
            row["issues"].append("实例编号、图号或相对位姿与 STEP 不符")
        ref = definitions[number]["facts"]
        center = (
            rotation @ (np.array(ref["centroid_mm"]) - ref["bounds_mm"][:3])
            + item["origin"]
            + np.array(bounds[:3])
        )
        view = view_for(docs["A001"], row["page"], "iso")
        if view and row.get("kind") != "instance_table":
            right = view["right"]
            check_anchor(
                row, view, [center @ right, center @ np.cross(view["normal"], right)]
            )
        row.update(
            source_instance=item["path"],
            source_values=[v for part in expected for v in part],
            readback=dict(
                origin=numbers(lines[1]),
                x_axis=numbers(lines[2]),
                y_axis=numbers(lines[3]),
            )
            if len(lines) == 4
            else {},
            tolerance_mm=TOL,
        )
        if row["issues"]:
            issues.append(f"装配实例 {index} 定位冲突")
    return issues


def verify_inventory(facts, rows, source):
    if facts.get("swept_clamp"):
        from . import swept_clamp

        return swept_clamp.verify_rows(rows, facts["swept_clamp"])
    if facts.get("clamp_drawing"):
        from . import clamp
        from case_tools.compare_step import read_step
        from .storage import digest

        if source is not None and digest(source) != clamp.SOURCE:
            return ["管夹工程图对应的原始 STEP 摘要冲突"]
        data = (
            clamp.profile(read_step(source), include_plan=False)
            if source is not None
            else {"measures": facts["clamp_measures"]}
        )
        return clamp.verify(data, rows, facts["documents"][0])
    if facts.get("master"):
        return []  # Q01 has its own STEP catalog and native DIMENSION readback.
    docs = {d["number"]: d for d in facts["documents"]}
    bodies, assembly = source_bodies(facts, source)
    issues = check_assembly(assembly, facts, rows, docs) if assembly else []
    for number, body in bodies:
        doc = docs.get(number)
        if not doc:
            issues.append(number + " 缺少零件图")
            continue
        bounds = body["bounds_mm"]
        annotations = [r for r in rows if r["document"] == number]
        if doc.get("chamfered_plate"):
            from . import chamfered_plate

            issues.extend(
                chamfered_plate.verify(
                    body.get("chamfered_plate"), annotations, doc, bounds
                )
            )
            continue
        if doc.get("turned_section"):
            from . import turned

            issues.extend(turned.verify(body.get("turned_profile"), annotations, doc))
            continue
        for feature in body.get("surface_limits", []):
            matches = [
                r
                for r in annotations
                if r["label"] == feature["kind"] and r["faces"] == feature["faces"]
            ]
            if len(matches) != 1:
                issues.append(number + " 缺少源件座孔或端部边界")
                continue
            row = matches[0]
            row.update(
                source_values=feature["values"],
                tolerance_mm=TOL,
                view="座孔剖面与端部定形",
            )
            if feature["kind"] == "斜面边界":
                face = feature["faces"][0]
                code = next((f["code"] for f in body.get("inclined_planes", []) if face in f["faces"]), None)
                parts = row["display"].split(" | ")
                shown = crop_coordinates(parts[1], face) if len(parts) == 2 and parts[0] == code else []
            else:
                shown = numbers(row["display"])
            if not equal(row["values_mm"], feature["values"]) or not equal(shown, feature["values"]):
                row["issues"].append("座面或端部坐标与原始 STEP 不符")
        for feature in body.get("inclined_planes", []):
            matches = [r for r in annotations if r["kind"] == "inclined_plane"
                       and r["faces"] == feature["faces"]]
            if len(matches) != 1:
                issues.append(f"{number} {feature['code']} 缺少斜面定形点、材料侧、裁边或对应投影视图")
                continue
            row = matches[0]
            axes = FRAMES[feature["view"]][2]
            tip = np.asarray(feature["anchor"])[list(axes)]+np.asarray(bounds[:3])[list(axes)]
            check_anchor(row, view_for(doc, row["page"], feature["view"]), tip)
            row.update(source_values=feature["values"], tolerance_mm=TOL,
                       source_normal=feature["normal"], view=feature["view"])
            if not inclined_row(row, feature):
                row["issues"].append("斜面定形点、实体侧、投影裁边或面编号与原始 STEP 不符")
            if row["issues"]:
                issues.append(f"{number} {feature['code']} 原始 STEP 面回读未通过")
            if doc.get("trim_dimensions"):
                from .trimmed_faces import trim_dimensions
                for trim in feature["trims"]:
                    detail = trim_dimensions(trim)
                    if not detail:
                        continue
                    matches = [r for r in annotations if r["kind"] == "trim_profile" and r["faces"] == [trim["face"]]]
                    if len(matches) != 1 or matches[0]["display"].split(" | ")[1:] != detail:
                        issues.append(f"{number} F{trim['face']} 缺少裁边顶点或相交圆柱的定形尺寸")
        from . import drill_points
        issues.extend(drill_points.verify(body.get("drill_points", []), annotations, doc, bounds))
        issues.extend(section_depth(body, doc, annotations))
        for axis in "XYZ":
            matches = [r for r in annotations if r["label"] == "Envelope " + axis]
            for row in matches:
                check_envelope(row, doc, bounds, axis)
            if not any(not r["issues"] for r in matches):
                issues.append(f"{number} 外形 {axis} 缺少可量取尺寸")
        features = [
            dict(
                kind="bore",
                faces=[w["face"]],
                axis=w["axis"],
                values=[*w["center_uv_mm"], w["diameter_mm"], *w["axial_interval_mm"]],
            )
            for w in body["bore_walls"]
        ] + body["feature_schedule"]
        for f in features:
            kind = f["kind"]
            matches = [
                r
                for r in annotations
                if r["label"] == kind and set(f["faces"]) <= set(r["faces"])
            ]
            for row in matches:
                if kind in {"bore", "outer cylinder", "slot"}:
                    cylinder_or_slot(row, f, bounds, doc)
                elif not equal(numbers(row["display"]), f["values"]) or not row[
                    "display"
                ].startswith(f["axis"]):
                    row["issues"].append("台阶轴向位置与 STEP 不符")
            if not any(not r["issues"] for r in matches):
                detail = (
                    "孔的直径、定位或深度未覆盖"
                    if kind == "bore"
                    else kind + " 特征未覆盖"
                )
                issues.append(f"{number} F{f['faces'][0]} {detail}")
        for slot, note in body.get("independent_notes", []):
            matches = [
                r
                for r in annotations
                if r["label"] == note["kind"] and set(note["faces"]) == set(r["faces"])
            ]
            for row in matches:
                check_anchor(row, view_for(doc, row["page"], slot), note["point"])
                row.update(source_values=note["values_mm"], tolerance_mm=TOL)
                if note["kind"] == "hex_socket":
                    sound = ("正六角盲孔" in row["display"] and
                             (("与外圆同轴" in row["display"]) == note["lines"][1].startswith("与外圆同轴"))
                             and len(note["faces"]) == 7)
                    if not sound or not equal(numbers(row["display"]), note["values_mm"]):
                        row["issues"].append("六角盲孔正六边形、同轴、孔心或盲孔深度与源面不符")
                elif note["kind"] == "sphere":
                    sounds = (("球冠" in row["display"]) == ("球冠" in note["lines"][0]) and
                              "U°" in row["display"] and "V°" in row["display"]
                              and "角度轴 XYZ" in row["display"]
                              and "材料内法向XYZ" in row["display"])
                    if not sounds or not equal(numbers(row["display"]), note["values_mm"]):
                        row["issues"].append("球面保留弧段、参数修剪域或材料侧与源面不符")
                elif not equal(numbers(row["display"]), note["values_mm"]):
                    row["issues"].append("特征半径、基准坐标或范围与 STEP 不符")
            if not any(not r["issues"] for r in matches):
                issues.append(
                    f"{number} F{note['faces'][0]} 缺少 {note['kind']} 特征的有效标注"
                )
        if body.get("profile") is not None:
            from .radial import verify_details

            issues.extend(verify_details(body, doc, annotations))
    return issues
