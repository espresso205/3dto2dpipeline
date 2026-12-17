"""Read saved DXF, STEP and review evidence in the coordinate system of each sheet."""

import math
from functools import lru_cache
from pathlib import Path

import ezdxf
from ezdxf import bbox
from simplecadapi._cpp._native import _occt as occ
from simplecadapi.kernel.ocp_mesh import tessellate_face

from case_tools.compare_step import read_step
from case_tools.model import bounds, indexed

from .. import NX_R8, NX_R9, NX_RECIPE, nx_links, nx_reverse
from ..storage import atomic_json, digest
from .library import NEMA, fingerprint, read

LABELS = dict(
    width="外形宽度",
    depth="外形深度",
    height="外形高度",
    bore_d="中心通孔直径",
    bore_y="中心孔横向定位",
    bore_z="中心孔高度",
    bolt_d="安装孔直径",
    bolt_pitch_y="安装孔横向孔距",
    bolt_pitch_z="安装孔纵向孔距",
    bolt_y0="安装孔横向定位",
    bolt_z0="安装孔高度",
    slot_width="长圆槽宽度",
    slot_end_r="槽端半径",
    slot_pitch_x="槽端中心距",
    slot_pitch_y="长圆槽间距",
    slot_x0="槽端纵向定位",
    slot_y0="槽端横向定位",
    web_t="加强筋厚度",
    web_blend_r="加强筋圆角",
    base_t="底板厚度",
    upright_t="立板厚度",
    inner_r="内侧根部圆角",
    outer_r="外侧根部圆角",
    chamfer_leg="角部倒角",
    corner_r="角部圆角",
    web_lower_x="筋板下端横坐标",
    web_lower_z="筋板下端高度",
    web_upper_x_delta="筋板上端水平距离",
    web_upper_z="筋板上端高度",
)


def linked_nx(rev):
    return bool(
        rev.upstream_manifest
        and rev.upstream_manifest["recipe"] in (NX_R8, NX_R9, NX_RECIPE)
    )


def geometry_review(rev):
    """Recompute the reverse index for old drawings without changing their receipts."""
    step, native, intent = [
        read(rev.upstream_asset(k + ".json")) for k in ("step", "nx-check", "intent")
    ]
    if step["source_sha256"] != rev.sha:
        raise ValueError("图版和源几何不一致")
    links = nx_links.build(step, native, intent)
    graph = read(rev.upstream_asset("feature-graph.json"))
    if rev.upstream_manifest["recipe"] in (NX_R9, NX_RECIPE) and links != graph.get(
        "annotation_links"
    ):
        raise ValueError("图版标注关联已改变")
    anchors = nx_links.paper_anchors(step, native)
    q = read(rev.upstream_asset("quiddity.json"))
    reverse = nx_reverse.build(step, q, intent, native, links)
    if rev.upstream_manifest["recipe"] == NX_RECIPE and reverse != graph.get("reverse"):
        raise ValueError("图版反查依据已改变")
    screen = step.get("interference")
    reverse.update(
        assembly=step["solids"] > 1,
        pairs=screen["pairs"] if screen else None,
        overlaps=screen["overlaps"] if screen else [],
        archived=rev.upstream_manifest["recipe"] == NX_RECIPE,
    )
    rows = [dict(row, anchors=anchors.get(row["id"], [])) for row in links["rows"]]
    return dict(rows=rows, reverse=reverse)


def annotation_rows(rev):
    return geometry_review(rev)["rows"]


def review_targets(reverse):
    return (
        {"drawing"}
        | {item["id"] for kind in ("faces", "holes") for item in reverse[kind]}
        | {f"pair-{i}" for i in range(len(reverse["overlaps"]))}
    )


def source_faces(shape, topology):
    """Cross-check solid-local occurrence keys against the geometry actually tessellated."""
    global_faces = occ.TopTools_IndexedMapOfShape()
    occ.TopExp.MapShapes_s(shape, occ.TopAbs_FACE, global_faces)
    mapping = {}
    solids = occ.TopExp_Explorer(shape, occ.TopAbs_SOLID)
    body = 0
    count = 0
    for_body = {f["id"]: f for f in topology["faces"]}
    while solids.More():
        body += 1
        for local, face in enumerate(indexed(solids.Current(), occ.TopAbs_FACE), 1):
            name = f"B{body}.F{local}"
            expected = for_body.get(name)
            index = global_faces.FindIndex(face)
            if (
                not index
                or not expected
                or math.dist(bounds(face), expected["bounds_mm"]) > 1e-4
            ):
                raise ValueError("STEP 预览面与源几何不一致")
            props = occ.GProp_GProps()
            occ.BRepGProp.SurfaceProperties_s(face, props, 1e-8)
            if math.dist(
                props.CentreOfMass().Coord(), expected["centroid_mm"]
            ) > 1e-4 or not math.isclose(
                props.Mass(), expected["area_mm2"], abs_tol=1e-5, rel_tol=1e-8
            ):
                raise ValueError("STEP 预览面的面积或形心不一致")
            mapping.setdefault(index, []).append(name)
            count += 1
        solids.Next()
    if count != len(for_body):
        raise ValueError("STEP 预览缺少源几何面")
    return mapping


def triangulation(lib, rev):
    target = lib.home / "meshes" / (rev.sha + ".json")
    linked = linked_nx(rev)
    if linked:
        if digest(rev.step) != rev.sha:
            raise ValueError("预览源件已改变")
        step = read(rev.upstream_asset("step.json"))
        if step["source_sha256"] != rev.sha:
            raise ValueError("模型与图版不匹配")
        topology = step["topology"]
        binding = fingerprint(topology)
    if target.is_file():
        if not linked:
            return target
        cache = read(target)
        if cache.get("topology") == binding and cache.get("sha") == rev.sha:
            return target
    if not linked and digest(rev.step) != rev.sha:
        raise ValueError("源件 SHA-256 冲突")
    shape = read_step(rev.step)
    ids = source_faces(shape, topology) if linked else {}
    faces = []
    for i, f in enumerate(indexed(shape, occ.TopAbs_FACE), 1):
        vertices, triangles = tessellate_face(occ.TopoDS.Face_s(f), 0.12, 0.15)
        faces.append(
            dict(
                id=i,
                v=[round(x, 5) for p in vertices for x in p],
                t=[x for tri in triangles for x in tri],
            )
        )
        if linked:
            faces[-1]["source_faces"] = ids.get(i, [])
    atomic_json(
        target,
        {"sha": rev.sha, "faces": faces, "topology": binding if linked else None},
    )
    return target


def windows(rev, facts):
    if rev.sha == NEMA:
        if facts.get("layout_template", rev.version) == "02":
            return [(225 * i, 0, 216, 172) for i in range(2)]
        if rev.version == "01":
            return []
        return [(310 * i, 0, 297, 210) for i in range(len(rev.pages))]
    a, b = map(float, facts["paper_scale"].split(":"))
    s = b / a
    return [(310 * i * s, 0, 297 * s, 210 * s) for i in range(len(rev.pages))]


def marks(doc, handles, boxes):
    result = []
    for handle in handles:
        e = doc.entitydb.get(handle)
        if e is None:
            continue
        ext = bbox.extents([e])
        if not ext.has_data:
            continue
        low, high = ext.extmin, ext.extmax
        for page, (x, y, w, h) in enumerate(boxes, 1):
            if (
                x <= (low.x + high.x) / 2 <= x + w
                and y <= (low.y + high.y) / 2 <= y + h
            ):
                result.append(
                    dict(
                        page=page,
                        handle=handle,
                        kind=e.dxftype(),
                        rect=[
                            (low.x - x) / w,
                            1 - (high.y - y) / h,
                            max((high.x - low.x) / w, 0.004),
                            max((high.y - low.y) / h, 0.004),
                        ],
                    )
                )
                break
    return result


def nema_rows(doc, catalog, dim, boxes):
    rows = []
    reqs = {r["id"]: r for r in catalog["dimensions"]}
    for row in dim["items"]:
        key = row["id"]
        feature = reqs[key]["feature"]
        handles = row.get("outline_handles", []) + row.get("handles", [])
        rows.append(
            dict(
                id=key,
                label=LABELS.get(key, key),
                expected=row["expected_mm"],
                measured=row.get("geometry_mm"),
                display=row.get("display_text", ""),
                issues=row["issues"],
                faces=catalog["feature_faces"].get(feature, []),
                handles=handles,
                view=reqs[key]["view"],
                marks=marks(doc, handles, boxes),
            )
        )
    return rows


def inspect(rev):
    if rev.upstream_manifest:
        report = rev.upstream_report()
        manifest = rev.upstream_manifest
        return dict(
            policy=manifest["template"],
            binding=fingerprint(manifest),
            dxf_sha256=manifest["files"]["drawing.dxf"]["sha256"],
            facts=rev.model_facts(),
            upstream_review=report,
            issues=[i["message"] for i in report["issues"]],
            rows=[],
            covered=None,
            total=None,
        )
    if rev.benchmark:
        from ..storage import check_drawing

        folder = rev.dxf.parent
        manifest = check_drawing(folder, rev.sha, read(rev.manifest)["recipe"])
        numeric = read(folder / "numeric-review.json")
        signature = fingerprint(manifest)
        return dict(
            dxf_sha256=manifest["files"]["drawing.dxf"]["sha256"],
            binding=signature,
            dimension_digest=fingerprint(numeric["rows"]),
            format_digest=fingerprint(numeric["pages"]),
            geometry_report=numeric,
            format_report={"pages": numeric["pages"]},
            rows=numeric["rows"],
            issues=numeric["issues"],
            covered=numeric["covered"],
            total=numeric["total"],
            policy=manifest["template"],
            facts=read(rev.facts),
        )
    files = list(rev.assets().values()) + [rev.facts]
    if rev.manifest:
        files.append(rev.manifest)
    if rev.evidence:
        files += [
            rev.evidence / f
            for f in (
                "drawing-review.json",
                "format-review.json",
                "legacy-review.json",
                "catalog.json",
            )
            if (rev.evidence / f).is_file()
        ]
    signature = tuple(
        (str(p), p.stat().st_mtime_ns, p.stat().st_ctime_ns, p.stat().st_size)
        for p in files
    )
    return _inspect(
        rev.id,
        rev.sha,
        rev.version,
        rev.dxf,
        rev.facts,
        rev.evidence,
        tuple(rev.pages),
        tuple(sorted(rev.expected().items())),
        signature,
    )


def geometry_issues(rev, report):
    """Collect blocking source and DXF discrepancies for a manual decision or a new pack."""
    issues = list(report["issues"])
    if rev.upstream_manifest:
        if not report["upstream_review"]["complete_review_passed"]:
            issues.append("上游回执尚未确认完整特征覆盖")
        return issues
    if not report["total"] or report["total"] != report["covered"]:
        issues.append(f"必标尺寸仅覆盖 {report['covered']} / {report['total']} 项")
    if digest(rev.step) != rev.sha:
        return [*issues, "标准 STEP 摘要不符"]
    if rev.benchmark:
        from ..drawing_checks import check_documents

        facts = report["facts"]
        if (
            facts.get("drawing_format")
            and not facts.get("master")
            and facts["documents"][0].get("part_name") != rev.name
        ):
            issues.append("图纸标题栏名称与所选零件不符")
        reopened = check_documents(rev.dxf.parent, facts, source=rev.step)
        issues.extend(reopened["issues"])
        if reopened["covered"] != reopened["total"]:
            issues.extend(r["label"] for r in reopened["rows"] if r["issues"])
        if facts.get("drawing_format") and not facts.get("master"):
            from .contours import benchmark_contours

            issues.extend(benchmark_contours(rev.step, rev.dxf.parent, facts)["issues"])
    else:
        from .contours import compare

        if not compare(rev)["passed"]:
            issues.append("STEP 重新投影发现图纸轮廓冲突")
    return list(dict.fromkeys(issues))


@lru_cache(maxsize=256)
def _inspect(rev_id, sha, version, dxf, model, evidence, pages, expected, signature):
    from types import SimpleNamespace

    facts = read(model)
    expected = dict(expected)
    actual = digest(dxf)
    problems = []
    if expected.get("drawing.dxf") != actual:
        problems.append("DXF 摘要与附件清单冲突")
    if (
        len([k for k in expected if k.startswith("sheet-") and k.endswith(".png")])
        != len(pages)
        and version != "01"
    ):
        problems.append("渲染页数与图版清单冲突")
    for p in (
        model,
        *(
            Path(item[0])
            for item in signature
            if item[0].endswith((".pdf", "-review.json", "catalog.json"))
        ),
    ):
        if p.name in expected and digest(p) != expected[p.name]:
            problems.append(p.name + " 摘要与产物清单冲突")
    if facts["source_sha256"] != sha:
        problems.append("模型测量报告引用了其他源件")
    for i, page in enumerate(pages, 1):
        key = f"sheet-{i}.png"
        if key in expected and expected[key] != digest(page):
            problems.append(f"第 {i} 页 PNG 摘要与附件清单冲突")
    doc = ezdxf.readfile(dxf)
    if doc.units != 4:
        problems.append("DXF 单位应为毫米")
    boxes = windows(SimpleNamespace(sha=sha, version=version, pages=pages), facts)
    rows = []
    fmt = {"dxf_sha256": actual, "pages": []}
    for layout in doc.layouts:
        if layout.name == "Model":
            continue
        fmt["pages"].append(
            {
                "layout": layout.name,
                "paper_mm": [layout.dxf.paper_width, layout.dxf.paper_height],
            }
        )
    if sha == NEMA:
        catalog = read(evidence / "catalog.json")
        dim = read(
            evidence
            / ("legacy-review.json" if version == "01" else "drawing-review.json")
        )
        if dim["dxf_sha256"] != actual or dim["model_sha256"] != sha:
            problems.append("尺寸报告引用了其他图版或源件")
        if dim.get("canonical_catalog_sha256") != fingerprint(catalog):
            problems.append("尺寸报告与必标清单不符")
        if not dim["dimensions_verified"] and version != "01":
            problems.append("必标清单或尺寸实体关联未通过")
        if (evidence / "format-review.json").is_file() and version != "01":
            fmt = read(evidence / "format-review.json")
            if fmt["dxf_sha256"] != actual:
                problems.append("版面报告引用了其他 DXF")
            problems.extend(fmt.get("issues", []))
        rows = nema_rows(doc, catalog, dim, boxes)
        policy = "nema17-r03" if version != "01" else "legacy"
    else:
        b = facts["bounds_mm"]
        for item, (key, axis) in zip(
            facts["dimensions"],
            (("width", 0), ("height", 2), ("depth", 1)),
            strict=True,
        ):
            handle = item["handle"]
            e = doc.entitydb.get(handle)
            nominal = b[axis + 3] - b[axis]
            value = e.get_measurement() if e and e.dxftype() == "DIMENSION" else None
            view = facts["views"][1 if key == "depth" else 0]
            ix, iy = (1, 2) if key == "depth" else (0, 2)
            ox, oy = view["offset_mm"]
            points = [[ox + b[ix], oy + b[iy]], [ox + b[ix + 3], oy + b[iy]]]
            if key == "height":
                points[1] = [ox + b[ix], oy + b[iy + 3]]
            visible_text = (
                [t.plain_text() for t in e.get_geometry_block().query("MTEXT")]
                if value is not None and e.get_geometry_block() is not None
                else []
            )
            try:
                display_ok = (
                    len(visible_text) == 1
                    and abs(float(visible_text[0].replace(",", ".")) - nominal) < 0.01
                )
            except ValueError:
                display_ok = False
            good = (
                value is not None
                and math.isclose(nominal, value, abs_tol=0.01)
                and e.dxf.text in ("<>", "")
                and display_ok
                and all(
                    math.dist(p, list(q)[:2]) < 0.01
                    for p, q in zip(points, [e.dxf.defpoint2, e.dxf.defpoint3])
                )
            )
            rows.append(
                dict(
                    id=key,
                    label=LABELS[key],
                    expected=nominal,
                    measured=value,
                    display=" ".join(visible_text),
                    issues=[] if good else ["外形尺寸、显示值或基准端点不符"],
                    faces=[],
                    handles=[handle],
                    view="envelope",
                    marks=marks(doc, [handle], boxes),
                )
            )
        # The bore schedule is written as columns of TEXT at fixed paper coordinates.
        all_text = list(doc.modelspace().query("TEXT"))

        def visible(e):
            return e is not None and not (
                e.dxf.get("invisible", 0)
                or doc.layers.get(e.dxf.layer).is_off()
                or doc.layers.get(e.dxf.layer).is_frozen()
            )

        for i, wall in enumerate(facts.get("bore_walls", [])):
            page = i // 12 + 1
            x, _, w, _ = boxes[page]
            s = w / 297
            y = (129 - 8 * (i % 12)) * s
            values = [
                f"F{wall['face']}",
                wall["axis"],
                *[
                    f"{v:.3f}".rstrip("0").rstrip(".")
                    for v in (
                        *wall["center_uv_mm"],
                        wall["diameter_mm"],
                        *wall["axial_interval_mm"],
                    )
                ],
            ]
            handles, issues = [], []
            for col, value in zip((16, 48, 78, 117, 155, 198, 242), values):
                cell = next(
                    (
                        e
                        for e in all_text
                        if abs(e.dxf.insert.x - (x + col * s)) < 0.01
                        and abs(e.dxf.insert.y - y) < 0.01
                    ),
                    None,
                )
                if not visible(cell) or cell.dxf.text != value:
                    issues.append(f"孔表第 {page + 1} 页 F{wall['face']} 单元格 {col}")
                if cell:
                    handles.append(cell.dxf.handle)
            rows.append(
                dict(
                    id=f"F{wall['face']}",
                    label=f"圆柱孔壁 F{wall['face']}",
                    expected=wall["diameter_mm"],
                    measured=wall["diameter_mm"] if not issues else None,
                    display="Ø" + values[4],
                    issues=issues,
                    faces=[wall["face"]],
                    handles=handles,
                    view="bore schedule",
                    marks=marks(doc, handles, boxes),
                )
            )
        for row in facts.get("feature_schedule", []):
            entity = doc.entitydb.get(row["handle"])
            locations = marks(doc, [row["handle"]], boxes)
            good = (
                visible(entity)
                and entity.dxftype() == "TEXT"
                and entity.dxf.text == row["text"]
                and locations
                and locations[0]["page"] == row["page"]
            )
            rows.append(
                dict(
                    id="feature-" + row["handle"],
                    label={
                        "plane": "基准平面",
                        "slot": "长圆槽",
                        "outer cylinder": "轴段",
                    }[row["kind"]]
                    + " · "
                    + row["axis"],
                    expected=row["values"][-1],
                    measured=row["values"][-1] if good else None,
                    display=row["text"] if good else "",
                    issues=[] if good else ["特征坐标或图页不符"],
                    faces=row["faces"],
                    handles=[row["handle"]],
                    view=f"第 {row['page']} 页 · 最小 XYZ 基准",
                    marks=locations,
                )
            )
        if len(fmt["pages"]) != len(pages) or doc.audit().has_errors:
            problems.append("图纸布局页数或 DXF 结构异常")
        for p in fmt["pages"]:
            if not all(abs(a - b) < 0.1 for a, b in zip(p["paper_mm"], [297, 210])):
                problems.append(p["layout"] + " 图幅异常")
        for i, p in enumerate(fmt["pages"]):
            x, y, w, h = boxes[i] if i < len(boxes) else (0, 0, 0, 0)
            vp = [
                v
                for v in doc.layouts.get(p["layout"]).query("VIEWPORT")
                if v.dxf.id > 1 and v.dxf.status > 0
            ]
            if (
                len(vp) != 1
                or math.dist(
                    tuple(vp[0].dxf.view_center_point)[:2], (x + w / 2, y + h / 2)
                )
                > 0.01
                or abs(vp[0].dxf.view_height - 209 * w / 297) > 0.01
            ):
                problems.append(p["layout"] + " 视口中心或打印比例冲突")
        for e in doc.modelspace().query("TEXT"):
            ext = bbox.extents([e])
            if ext.has_data and not any(
                x <= ext.extmin.x <= ext.extmax.x <= x + w
                and y <= ext.extmin.y <= ext.extmax.y <= y + h
                for x, y, w, h in boxes
            ):
                problems.append(f"文字 #{e.dxf.handle} 超出打印区域")
        dim = {"dxf_sha256": actual, "model_sha256": sha, "items": rows}
        policy = "third-angle-a4"
    fmt_hash, dim_hash = fingerprint(fmt), fingerprint(dim)
    binding = fingerprint(
        [sha, actual, dim_hash, fmt_hash, [(p.name, digest(p)) for p in pages]]
    )
    return dict(
        dxf_sha256=actual,
        binding=binding,
        dimension_digest=dim_hash,
        format_digest=fmt_hash,
        geometry_report=dim,
        format_report=fmt,
        rows=rows,
        issues=problems,
        policy=policy,
        covered=sum(not r["issues"] for r in rows),
        total=len(rows),
        facts=facts,
    )
