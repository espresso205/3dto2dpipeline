"""Read back dimensions, leader endpoints, assembly quantities and delivered PDF pages."""

import math
import re

import ezdxf
import pymupdf
from ezdxf import bbox

from .feature_readback import STRUCTURED_KINDS, verify_inventory
from .storage import digest


def verify_title_blocks(doc, drawing, page_count):
    blocks = sorted(
        doc.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'),
        key=lambda item: item.dxf.insert.x,
    )
    if len(blocks) != page_count:
        return [drawing["number"] + " 标题栏数量与图页不符"]
    issues = []
    text_boxes = [
        (e, bbox.extents([e], fast=True)) for e in doc.modelspace().query("TEXT MTEXT")
    ]
    for page_number, (title, sheet) in enumerate(
        zip(blocks, drawing["sheets"], strict=True), 1
    ):
        offset = (page_number - 1) * 310
        if tuple(title.dxf.insert)[:2] != (offset + 108, 9):
            issues.append(f"{drawing['number']} 第 {page_number} 页标题栏位置错误")
        fields = {attrib.dxf.tag: attrib.dxf.text for attrib in title.attribs}
        part_bounds = (
            bbox.extents([title.get_attrib("PART")])
            if title.has_attrib("PART")
            else None
        )
        if (
            not part_bounds
            or not part_bounds.has_data
            or part_bounds.extmax.x >= title.dxf.insert.x + 110
        ):
            issues.append(
                f"{drawing['number']} 第 {page_number} 页零件名称超出标题栏单元格"
            )
        if (
            fields.get("PART") != drawing["part_name"]
            or fields.get("NUMBER") != drawing["number"]
            or fields.get("SUBJECT") != sheet.get("subject")
            or fields.get("SHEET") != f"{page_number} / {page_count}"
            or fields.get("FORMAT") != "A4"
            or fields.get("UNITS") != "mm"
            or fields.get("MATERIAL") != "未指定"
            or fields.get("PROJECTION") != "第三角法"
            or not fields.get("REVISION")
            or not fields.get("SCALE")
            or not fields.get("DESC_1")
            or not fields.get("DESC_2")
        ):
            issues.append(f"{drawing['number']} 第 {page_number} 页标题栏字段无效")
        page_text = []
        for entity, extents in text_boxes:
            if not extents.has_data or not offset <= extents.center.x < offset + 310:
                continue
            local_left = extents.extmin.x - offset
            local_right = extents.extmax.x - offset
            if (
                local_left < 288
                and local_right > 108
                and extents.extmin.y < 65
                and extents.extmax.y > 9
            ):
                issues.append(
                    f"{drawing['number']} 第 {page_number} 页图面文字与标题栏重叠"
                )
            if (
                local_left < 9
                or local_right > 288
                or extents.extmin.y < 9
                or extents.extmax.y > 201
            ):
                issues.append(
                    f"{drawing['number']} 第 {page_number} 页文字 #{entity.dxf.handle} 越出图框"
                )
            for earlier, box in page_text:
                width = min(box.extmax.x, extents.extmax.x) - max(
                    box.extmin.x, extents.extmin.x
                )
                height = min(box.extmax.y, extents.extmax.y) - max(
                    box.extmin.y, extents.extmin.y
                )
                if width > 0.15 and height > 0.15:
                    issues.append(
                        f"{drawing['number']} 第 {page_number} 页文字重叠 #{earlier.dxf.handle} / #{entity.dxf.handle}"
                    )
            page_text.append((entity, extents))
    return issues


def check_documents(folder, facts, source=None):
    rows, issues, layouts = [], [], []
    first = 0
    for drawing in facts["documents"]:
        doc = ezdxf.readfile(folder / drawing["dxf"])
        if drawing.get("swept_clamp"):
            from case_tools.compare_step import read_step

            from . import swept_clamp

            if facts.get("source_sha256") != swept_clamp.SOURCE:
                issues.append("等宽管夹工程图的源件摘要错误")
            data = (
                swept_clamp.measure(read_step(source))
                if source
                else facts["swept_clamp"]
            )
            issues.extend(swept_clamp.verify(doc, drawing, data))
            if data != facts["swept_clamp"]:
                issues.append("上传 STEP 的样条测量与图纸依据不符")
        if doc.units != 4 or doc.audit().has_errors:
            issues.append(drawing["number"] + " DXF 结构或单位无效")
        sheets = drawing["sheets"]
        layouts.extend(sheets)
        if facts.get("drawing_format") == "a4-title-grid-cn/1":
            issues.extend(verify_title_blocks(doc, drawing, len(sheets)))
        with pymupdf.open(folder / drawing["pdf"]) as pdf:
            if len(pdf) != len(sheets) or len(sheets) != len(drawing["pages"]):
                issues.append(drawing["number"] + " PDF 页数不符")
            for i, page in enumerate(pdf):
                if (
                    max(
                        abs(x * 25.4 / 72 - y) for x, y in zip(page.rect.br, (297, 210))
                    )
                    > 0.2
                ):
                    issues.append(f"{drawing['number']} 第 {i + 1} 页图幅错误")
        for decl in drawing["annotations"]:
            row = dict(
                decl,
                kind=decl.get("kind", ""),
                issues=[],
                marks=[],
                view=drawing["number"] + " / " + str(decl["page"]),
                measured=None,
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
                    if dim.dimtype == 5:
                        points.append(dim.dxf.defpoint4)
                    override = dim.override()
                    value = dim.get_measurement() * override.get("dimlfac", 1)
                    geometry = dim.get_geometry_block()
                    visible = geometry.query("MTEXT") if geometry is not None else []
                    display = visible[0].plain_text() if visible else ""
                    numeric = display.replace(",", ".")
                    if row["kind"] in ("reference-length", "reference-angle"):
                        angular = row["kind"] == "reference-angle"
                        pattern = r"\(([-+\d.]+)°\)" if angular else r"\(([-+\d.]+)\)"
                        match = re.fullmatch(pattern, numeric)
                        numeric = match[1] if match and dim.dimtype in ((5,) if angular else (0, 1)) else ""
                    try:
                        displayed = float(numeric)
                    except ValueError:
                        displayed = None
                    if (
                        not math.isclose(value, decl["expected"], abs_tol=0.001)
                        or displayed is None
                        or abs(displayed - decl["expected"]) > 0.0011
                        or dim.dxf.text not in ("", "<>")
                        or any(
                            math.dist(tuple(p)[:2], q) > 0.001
                            for p, q in zip(points, decl["points"])
                        )
                    ):
                        row["issues"].append("尺寸、显示值或定义点错误")
                    row.update(
                        measured=value,
                        display=display,
                        actual_points=[list(p)[:2] for p in points],
                    )
                else:
                    texts = [e.dxf.text for e in entities if e.dxftype() == "TEXT"]
                    if (
                        row["kind"] or row["label"]
                    ) not in STRUCTURED_KINDS and " | ".join(texts) != decl["display"]:
                        row["issues"].append("图面注释与量值不符")
                    row["display"] = " | ".join(texts)
                    if dim.dxftype() == "LINE":
                        if row["kind"] == "section-axis":
                            row["linetype"] = dim.dxf.get("linetype", "BYLAYER")
                        row["actual_points"] = [
                            list(p)[:2] for p in (dim.dxf.start, dim.dxf.end)
                        ]
                    if decl["points"] and (
                        dim.dxftype() != "LINE"
                        or any(
                            math.dist(tuple(p)[:2], q) > 0.001
                            for p, q in zip(
                                (dim.dxf.start, dim.dxf.end), decl["points"]
                            )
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
                            rect=[
                                x / 297,
                                1 - (y + h) / 210,
                                max(w / 297, 0.005),
                                max(h / 210, 0.005),
                            ],
                        )
                    )
            rows.append(row)
        first += len(sheets)
    source_hash = digest(source) if source else facts.get("source_sha256")
    if source_hash != facts.get("source_sha256"):
        issues.append("原始 STEP 摘要与图纸依据不符")
    issues.extend(verify_inventory(facts, rows, source))
    return dict(
        rows=rows,
        issues=issues,
        pages=layouts,
        covered=sum(not r["issues"] for r in rows),
        total=len(rows),
        source_sha256=source_hash,
        measurement_source="original-step" if source else "saved-step-measurements",
        files={
            d[k]: digest(folder / d[k])
            for d in facts["documents"]
            for k in ("dxf", "pdf")
        },
    )
