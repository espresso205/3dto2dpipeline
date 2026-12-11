"""Read back dimensions, leader endpoints, assembly quantities and delivered PDF pages."""

import math

import ezdxf
from ezdxf import bbox
import pymupdf
from .storage import digest


def verify_feature_inventory(facts, rows):
    """Audit the independent STEP measurements against the annotations read from the saved DXF."""
    from .sheets import n

    issues = []
    bodies = [(d["number"], d["facts"]) for d in facts.get("assembly", {}).get("definitions", [])]
    if not bodies and not facts.get("master"):
        bodies = [(facts["documents"][0]["number"], facts)]
    for number, body in bodies:
        checked = [r for r in rows if r["document"] == number and not r["issues"]]
        bounds = body["bounds_mm"]
        for i, axis in enumerate("XYZ"):
            span = bounds[i + 3] - bounds[i]
            if not any(
                r["label"] == "Envelope " + axis
                and r["measured"] is not None
                and math.isclose(r["measured"], span, abs_tol=0.001)
                for r in checked
            ):
                issues.append(f"{number} 外形 {axis} 缺少可量取尺寸")
        for w in body.get("bore_walls", []):
            axis = "XYZ".index(w["axis"])
            start, end = w["axial_interval_mm"]
            u, v = [k for k in "XYZ" if k != w["axis"]]
            through = abs(start) < 0.001 and abs(end - bounds[axis + 3] + bounds[axis]) < 0.001
            expected = [
                f"BORE  Ø{n(w['diameter_mm'])}",
                f"Centre  {u} {n(w['center_uv_mm'][0])}   {v} {n(w['center_uv_mm'][1])}",
                "THRU" if through else f"DEPTH {n(end - start)}   {w['axis']} {n(start)} to {n(end)}",
            ]
            if not any(w["face"] in r["faces"] and r["display"].split(" | ") == expected for r in checked):
                issues.append(f"{number} F{w['face']} 孔的直径、定位或深度未覆盖")
        for feature in body.get("feature_schedule", []):
            if not any(
                r["label"] == feature["kind"] and set(feature["faces"]).issubset(r["faces"])
                for r in checked
            ):
                issues.append(f"{number} {feature['kind']} 特征未覆盖 · {feature['faces']}")
    return issues


def check_documents(folder, facts):
    rows, issues, layouts = [], [], []
    first = 0
    for drawing in facts["documents"]:
        doc = ezdxf.readfile(folder / drawing["dxf"])
        if doc.units != 4 or doc.audit().has_errors:
            issues.append(drawing["number"] + " DXF 结构或单位无效")
        sheets = drawing["sheets"]
        layouts.extend(sheets)
        with pymupdf.open(folder / drawing["pdf"]) as pdf:
            if len(pdf) != len(sheets) or len(sheets) != len(drawing["pages"]):
                issues.append(drawing["number"] + " PDF 页数不符")
            for i, page in enumerate(pdf):
                if max(abs(x * 25.4 / 72 - y) for x, y in zip(page.rect.br, (297, 210))) > 0.2:
                    issues.append(f"{drawing['number']} 第 {i + 1} 页图幅错误")
        for decl in drawing["annotations"]:
            row = dict(
                decl, issues=[], marks=[], view=drawing["number"] + " / " + str(decl["page"]), measured=None
            )
            entities = [doc.entitydb.get(h) for h in row["handles"]]
            if not entities or any(e is None or not e.is_alive for e in entities):
                row["issues"].append("缺少关联标注")
            else:
                if any(
                    doc.layers.get(e.dxf.layer).is_off()
                    or doc.layers.get(e.dxf.layer).is_frozen()
                    or e.dxf.get("invisible", 0)
                    for e in entities
                ):
                    row["issues"].append("标注隐藏")
                dim = entities[0]
                if dim.dxftype() == "DIMENSION":
                    points = [dim.dxf.defpoint2, dim.dxf.defpoint3]
                    override = dim.override()
                    value = dim.get_measurement() * override.get("dimlfac", 1)
                    visible = dim.get_geometry_block().query("MTEXT")
                    try:
                        displayed = float(visible[0].plain_text().replace(",", "."))
                    except (ValueError, IndexError):
                        displayed = None
                    if (
                        not math.isclose(value, decl["expected"], abs_tol=0.001)
                        or displayed is None
                        or abs(displayed - decl["expected"]) > 0.0011
                        or dim.dxf.text not in ("", "<>")
                        or any(math.dist(tuple(p)[:2], q) > 0.001 for p, q in zip(points, decl["points"]))
                    ):
                        row["issues"].append("尺寸、显示值或定义点错误")
                    row["measured"] = value
                else:
                    texts = [e.dxf.text for e in entities if e.dxftype() == "TEXT"]
                    if " | ".join(texts) != decl["display"]:
                        row["issues"].append("图面注释与量值不符")
                    if decl["points"] and (
                        dim.dxftype() != "LINE"
                        or any(
                            math.dist(tuple(p)[:2], q) > 0.001
                            for p, q in zip((dim.dxf.start, dim.dxf.end), decl["points"])
                        )
                    ):
                        row["issues"].append("引线端点错移")
                page = decl["page"]
                for e in entities:
                    bounds = bbox.extents([e], fast=True)
                    if not bounds.has_data:
                        continue
                    x, y = bounds.extmin.x - (page - 1) * 310, bounds.extmin.y
                    w, h = bounds.size.x, bounds.size.y
                    if x < 8.5 or x + w > 288.5 or y < 8.5 or y + h > 201.5:
                        row["issues"].append("标注越出图框")
                    row["marks"].append(
                        dict(
                            page=first + page,
                            handle=e.dxf.handle,
                            kind=e.dxftype(),
                            rect=[x / 297, 1 - (y + h) / 210, max(w / 297, 0.005), max(h / 210, 0.005)],
                        )
                    )
            rows.append(row)
        first += len(sheets)
    issues.extend(verify_feature_inventory(facts, rows))
    if facts.get("assembly"):
        a = facts["assembly"]
        numbers = {d["number"] for d in facts["documents"][1:]}
        for definition in a["definitions"]:
            number = definition["number"]
            qty = sum(row["number"] == number for row in a["instances"])
            if (
                number not in numbers
                or qty != definition["quantity"]
                or not any(
                    r["label"] == "BOM " + number and r["display"] == f"{number} | {qty}" for r in rows
                )
            ):
                issues.append("缺少详图或 BOM 数量冲突 " + number)
        from .sheets import n

        for row in a["instances"]:
            r = row["rotation"]
            xyz = lambda v: " / ".join(n(x) for x in v)
            expected = " | ".join(
                [
                    f"{row['item']:02}   {row['number']}",
                    "O   " + xyz(row["origin"]),
                    "X   " + xyz([v[0] for v in r]),
                    "Y   " + xyz([v[1] for v in r]),
                ]
            )
            if not any(m["label"] == f"Instance {row['item']}" and m["display"] == expected for m in rows):
                issues.append(f"装配实例 {row['item']} 定位冲突")
    return dict(
        rows=rows,
        issues=issues,
        pages=layouts,
        covered=sum(not r["issues"] for r in rows),
        total=len(rows),
        files={d[k]: digest(folder / d[k]) for d in facts["documents"] for k in ("dxf", "pdf")},
    )
