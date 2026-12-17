"""Revision-bound technical conditions for NX drawings. Local sign-off is explicit."""

import re
from typing import Literal

import pymupdf
from pydantic import BaseModel, ConfigDict, Field

from .. import NX_R5, NX_R6
from ..storage import check_drawing, digest, now
from . import bore_review
from .library import fingerprint, read
from .releases import Conflict

FIELDS = {
    "material": "材料及状态",
    "tolerance": "未注公差及依据",
    "interfaces": "基准、配合与形位要求",
    "surface": "表面粗糙度与处理",
    "process": "热处理及其他工艺",
}
KIND = "drawing-design"


class Entry(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )


class Limit(Entry):
    key: str
    low: float
    high: float


class Requirements(Entry):
    binding: str
    token: str
    author: str = Field(min_length=1, max_length=20)
    material: str = Field(min_length=1, max_length=80)
    tolerance: str = Field(min_length=1, max_length=80)
    interfaces: str = Field(min_length=1, max_length=80)
    surface: str = Field(min_length=1, max_length=80)
    process: str = Field(min_length=1, max_length=80)
    limits: list[Limit] = Field(default_factory=list, max_length=100)


class Signoff(Entry):
    token: str
    reviewer: str = Field(min_length=1, max_length=20)
    confirmed: Literal[True]


def blockers(report):
    reasons = []
    coverage = report.get("feature_coverage", {})
    if coverage.get("mode") != "solid_verified" or coverage.get("unresolved") != 0:
        reasons.append("尚未按标注完整复建实体")
    if report.get("layout_check", {}).get("remaining") != 0:
        reasons.append("图面冲突尚未排除")
    if (
        not report.get("native_validation_passed")
        or not report.get("mechanical_checks_passed")
        or report.get("issues")
        or not report.get("dimension_count")
        or report.get("dimensions_verified") != report.get("dimension_count")
    ):
        reasons.append("图纸仍有待核验项")
    rules = report.get("rule_checks", {}).get("rules", [])
    if not rules or any(
        r["id"] != "design" and r["status"] not in ("passed", "not_applicable")
        for r in rules
    ):
        reasons.append("制图规则仍需复核")
    return reasons


def dimensions(rev):
    native = read(rev.upstream_asset("nx-check.json"))
    result = []
    for d in native["dimensions"]:
        key = d["id"]
        if "decimal_places" not in d or not d.get("association_witnesses"):
            continue
        view = d["association_witnesses"][0]["view"].removeprefix("IX75_")
        title = {
            "FRONT": "主视",
            "BACK": "背面",
            "LEFT": "左视",
            "RIGHT": "右视",
            "TOP": "俯视",
        }.get(view, view + " 剖视")
        label = {
            "LENGTH": "总长",
            "WIDTH": "宽度",
            "THICKNESS": "厚度",
            "OUTER_D": "外径",
            "BORE_D": "孔径",
            "CHAMFER": "外倒角",
            "MOUTH_D": "沉孔大径",
            "DEPTH": "孔深",
            "AXIAL_BORE": "轴孔",
        }.get(key)
        if not label:
            head, _, tail = key.partition("_")
            kind = {
                "D": "直径",
                "L": "长度",
                "CB": "沉孔直径",
                "DEPTH": "深度",
                "STEP": "沉孔深度",
                "WIDTH": "槽宽",
            }.get(tail)
            chain = {
                "X": "孔槽横向",
                "Y": "孔槽纵向",
                "U": "轮廓横向",
                "V": "轮廓纵向",
            }.get(head, head)
            label = (kind + " " + head[1:]) if kind else chain + "第 " + tail + " 段"
        value = round(d["actual_mm"], d["decimal_places"])
        result.append(
            {
                "key": key,
                "label": title + " · " + label,
                "value": value,
                "position": [round(d["x_mm"], 1), round(d["y_mm"], 1)],
            }
        )
    return result


def state(lib, rev):
    if not rev.upstream_manifest or rev.upstream_manifest["recipe"] not in (
        NX_R6,
        NX_R5,
    ):
        return None
    reasons = blockers(rev.upstream_report())
    try:
        record = lib.record(KIND, rev.id)
    except KeyError:
        record = {}
    if record and (
        record["binding"] != fingerprint(rev.upstream_manifest)
        or record["sha"] != rev.sha
    ):
        raise Conflict("技术要求与图版不一致")
    return {
        "blockers": reasons,
        "bores": len(bore_review.measured(rev))
        if reasons
        and rev.upstream_report().get("feature_coverage", {}).get("mode") == "partial"
        else 0,
        "choices": [] if reasons else dimensions(rev),
        "record": record,
        "token": fingerprint(record) if record else "",
        "reviewer": record.get("reviewer", ""),
    }


def checked(lib, rev, token):
    current = state(lib, rev)
    if current is None or current["blockers"]:
        raise Conflict("当前图版尚未满足加工签审条件")
    if current["token"] != token:
        raise Conflict("技术要求已变更，请刷新后复核")
    manifest = check_drawing(rev.dxf.parent, rev.sha, rev.upstream_manifest["recipe"])
    if manifest != rev.upstream_manifest or digest(rev.step) != rev.sha:
        raise Conflict("图版或源文件已变化")
    return current


def validate_text(text):
    if re.search(
        r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", text
    ) or text.casefold() in ("待定", "未知", "待确认", "tbd", "?", "？", "-"):
        raise ValueError("请填写明确的工艺要求，未指定特殊要求时请写明")
    font = pymupdf.Font("cjk")
    if any(not font.has_glyph(ord(c)) for c in text):
        raise ValueError("技术要求含无法打印的字符，请改用文字或常用符号")


def save(lib, rev, req):
    current = checked(lib, rev, req.token)
    if req.binding != fingerprint(rev.upstream_manifest):
        raise Conflict("图版已变化，请重新核对")
    for text in [req.author, *[getattr(req, k) for k in FIELDS]]:
        validate_text(text)
    sizes = {d["key"]: d["value"] for d in current["choices"]}
    for row in req.limits:
        value = sizes.pop(row.key, None)
        if (
            value is None
            or row.low >= row.high
            or value + row.low <= 0
            or any(abs(v) > 100000 or v != round(v, 6) for v in (row.low, row.high))
        ):
            raise ValueError("请检查尺寸是否重复、偏差顺序及极限尺寸，最多保留六位小数")
    data = req.model_dump(exclude={"token"})
    lib.save(
        KIND,
        rev.id,
        dict(data, sha=rev.sha, revision=rev.id, updated=now(), reviewer=""),
        replace=True,
    )
    return state(lib, rev)


def sign(lib, rev, req):
    item = checked(lib, rev, req.token)["record"]
    if not item or item["reviewer"] or not req.confirmed:
        raise Conflict("请先保存并复核当前技术要求")
    validate_text(req.reviewer)
    lib.save(
        KIND, rev.id, dict(item, reviewer=req.reviewer, signed=now()), replace=True
    )
    return state(lib, rev)


def pdf(lib, rev, token):
    current = checked(lib, rev, token)
    data = current["record"]
    if not data:
        raise Conflict("请先保存技术要求")
    dims = {d["key"]: d for d in current["choices"]}
    signed = bool(data["reviewer"])
    font = pymupdf.Font("cjk")
    with pymupdf.open() as packet:
        rows = data["limits"]
        groups = [rows[i : i + 9] for i in range(0, len(rows), 9)] or [[]]
        for i, group in enumerate(groups, 1):
            page = packet.new_page(width=595.276, height=841.89)
            writer = pymupdf.TextWriter(page.rect)

            def put(x, y, text, size=10, writer=writer):
                if x + font.text_length(text, fontsize=size) > 561:
                    raise ValueError("技术要求文字超出图幅，请缩短后重试")
                writer.append((x, y), text, font=font, fontsize=size)

            def rule(y, page=page):
                page.draw_line((38, y), (557, y), color=(0.25, 0.36, 0.41), width=0.6)

            page.draw_rect((26, 26, 569, 816), color=(0.12, 0.19, 0.25))
            put(40, 64, "加工技术要求", 20)
            put(418, 62, "已人工复核" if signed else "待人工复核", 12)
            rule(81)
            put(40, 104, "图版 " + rev.version + "  /  " + rev.name[:32], 11)
            put(
                40,
                123,
                "随附原图    "
                + rev.sha[:12]
                + "     条件单    "
                + token[:12]
                + "     单位    mm",
                9,
            )
            rule(137)
            for idx, (key, title) in enumerate(FIELDS.items()):
                y = 160 + idx * 50
                put(40, y, title)
                text = data[key]
                put(157, y, text[:40], 9.5)
                if text[40:]:
                    put(157, y + 16, text[40:], 9.5)
                rule(y + 27)
            put(40, 413, "单项尺寸偏差", 12)
            put(185, 413, "图上位置按图纸左下角起算，先横向后纵向。", 9)
            for x, label in zip(
                (40, 197, 310, 395, 480),
                ("尺寸", "图上位置", "基本尺寸", "下偏差", "上偏差"),
                strict=True,
            ):
                put(x, 441, label, 9)
            rule(450)
            if not group:
                put(40, 474, "没有单列的尺寸偏差，请按上述公差要求执行。")
            for j, row in enumerate(group):
                d = dims[row["key"]]
                y = 470 + j * 23
                put(40, y, d["label"], 9)
                put(197, y, " / ".join(f"{v:g}" for v in d["position"]), 9)
                put(310, y, str(d["value"]), 9)
                for x, k in ((395, "low"), (480, "high")):
                    put(x, y, format(row[k], "+.6f").rstrip("0").rstrip("."), 9)
            rule(676)
            put(40, 700, "编制    " + data["author"])
            put(300, 700, "复核    " + (data["reviewer"] or "待签审"))
            put(
                40,
                724,
                "记录时间（UTC）    "
                + data.get("signed", data["updated"])[:19].replace("T", " "),
                9,
            )
            rule(740)
            put(
                40,
                762,
                "本单与随附图版配套使用。签审记录仅用于设计复核，投产前须由责任人正式放行。",
                9,
            )
            put(40, 790, "图版或技术要求变更后须重新复核。", 9)
            put(460, 790, f"条件单  {i} / {len(groups)}", 9)
            writer.write_text(page, color=(0.06, 0.14, 0.19))
        with pymupdf.open(rev.upstream_asset("drawing.pdf")) as drawing:
            packet.insert_pdf(drawing)
        return packet.tobytes(deflate=True, garbage=4)
