"""Isolated NX 7.5 drawing worker. NX, recognisers and OCCT each use their own runtime."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

import pymupdf

from case_tools.nx75_demo import (
    axial,
    block,
    clamp_sheet,
    contour,
    details,
    envelope,
    generic,
    native_sheet,
    on_view,
    prism,
    turning,
)
from case_tools.nx75_demo.exchange.plot import export_plot
from case_tools.nx75_demo.prepare import ARCHIVE_SHA, KP08_SHA, REPO, nx_environment

from . import NX_RECIPE, PROJECT_URL, nx_features, nx_links, nx_reverse, nx_rules
from .nx_audit import layout, proposal_checks, read, reconcile, require
from .storage import atomic_json, digest, writer

SCRIPTS = REPO / "case_tools/nx75_demo"
HOME = Path(os.getenv("CAD_NX75_HOME", REPO / ".pipeline/nx75")).resolve()
OCCT = REPO / ".venv/Scripts/python.exe"
TOOLS = HOME / "tools/Scripts"


def preflight():
    setup = read(HOME / "setup.json")
    require(
        setup["archive_sha256"] == ARCHIVE_SHA
        and setup["nx_version"].startswith("7.5.")
        and setup["architecture"] == "x86",
        "Unsupported NX installation or kit",
    )
    for f in (
        OCCT,
        TOOLS / "python.exe",
        TOOLS / "draftwright.exe",
        HOME / "gb/scripts/part_drawings.py",
        HOME / "gb/references/clause-matrix.json",
        HOME / "gb/references/gb-policy.json",
    ):
        require(f.is_file(), f"Missing {f.name}, run case_tools/nx75_demo/prepare.py")
    return nx_environment()


def run_tool(args, log, env, stdout=None, timeout=300):
    with log.open("ab") as stream:
        result = subprocess.run(
            args,
            stdout=stdout or stream,
            stderr=stream,
            stdin=subprocess.DEVNULL,
            check=False,
            env=env,
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    if result.returncode:
        detail = log.read_bytes()[-700:].decode("utf-8", errors="replace")
        raise RuntimeError(f"Tool exit {result.returncode}, see {log}\n{detail}")


def overview_only(step):
    # KP08 enters analyse without a prior scan and has a dedicated interface sheet.
    return bool(step and step["solids"] > 1 and "clamp" not in step)


def analyse(source, job, env, step=None):
    # Keep content hashes out of candidate title blocks. The immutable binding
    # remains the STEP digest, never this human-readable name.
    drawing_source = job / ("KP08.step" if digest(source) == KP08_SHA else "model.step")
    shutil.copyfile(source, drawing_source)
    overview = overview_only(step)
    with ThreadPoolExecutor(max_workers=3) as pool:
        if step is None:
            occt = pool.submit(
                run_tool,
                [OCCT, SCRIPTS / "measure.py", job / "step.json", source],
                job / "occt.log",
                env,
            )
        q = pool.submit(
            run_tool,
            [
                TOOLS / "python.exe",
                SCRIPTS / "recognize.py",
                job / "quiddity.json",
                source,
            ],
            job / "recognize.log",
            env,
        )
        with (job / "proposal.json").open("wb") as stream:
            draft = pool.submit(
                run_tool,
                [
                    TOOLS / "draftwright.exe",
                    "plan",
                    drawing_source,
                    "--units",
                    "mm",
                    "--paper",
                    "iso",
                    *(["--no-features"] if overview else []),
                ],
                job / "plan.log",
                env,
                stream,
            )
            if step is None:
                occt.result()
                step = read(job / "step.json")
            q.result()
            draft.result()
    plan = read(job / "proposal.json")
    require(
        plan["schema"] == "draftwright.plan/1"
        and plan["binding"]["source_sha256"] == step["source_sha256"],
        "Unbound Draftwright plan",
    )
    summary = {k: plan[k] for k in ("schema", "binding", "status", "completeness")}
    summary["feature_dispositions"] = plan.get("feature_dispositions", [])
    summary["sheet_basis"] = plan["sheet"]["basis"]
    summary["problems"] = dict(Counter(p["code"] for p in plan.get("problems", [])))
    if overview:
        summary["scope"] = "assembly_envelope"
    summary["dimensions"] = [
        {
            k: d.get(k)
            for k in ("id", "label", "view", "measurements", "placed", "state")
        }
        for d in plan["dimensions"]
    ]
    return step, read(job / "quiddity.json"), summary


def draw_kp08(source, job, out, env):
    result = job / "native"
    run_tool(
        [
            sys.executable,
            SCRIPTS / "deliver.py",
            "--work",
            HOME,
            "--out",
            result,
            "--source",
            source,
        ],
        job / "nx.log",
        env,
        timeout=480,
    )
    evidence = result / "verification"
    main, detail = read(evidence / "reopen.json")
    summary = read(evidence / "summary.json")
    sheets = [r["sheets"][0] for r in (main, detail)]
    views = [dict(v, id=v["name"], sheet=s["name"]) for s in sheets for v in s["views"]]
    dims = [
        {
            "id": d["name"],
            "kind": d["kind"],
            "actual_mm": d["measured"],
            "text": d["text"],
            "associations": [a["id"] for a in d["links"]],
            "association_witnesses": d["links"],
        }
        for r in (main, detail)
        for d in r["dimensions"]
    ]
    artifacts = {}
    for name, local in (
        ("KP08-NX75.pdf", "drawing.pdf"),
        ("KP08-NX75-PRT.zip", "drawing-prt.zip"),
        ("KP08-NX75-DXF.zip", "drawing-dxf.zip"),
    ):
        shutil.copyfile(result / name, out / local)
        artifacts[local] = summary["files"][name]
    assembly = read(evidence / "assembly.json")
    return {
        "source_sha256": summary["input"]["source_sha256"],
        "host_version": summary["nx"],
        "certificate_kind": "kp08-assembly-interface",
        "status": "passed",
        "issues": [],
        "sheets": sheets,
        "views": views,
        "dimensions": dims,
        "balloons": assembly["balloons"],
        "bom": assembly["table"],
        "inventory": summary["input"],
        "paper_gate": read(evidence / "pdf.json"),
        "artifacts": artifacts,
        "manufacturing_release": False,
    }


def draw_part(source, job, out, title, step, q, intent):
    native = job / "native"

    def overview(reason):
        rows = envelope.bore_schedule(step, q)
        step["clipped_drills"] = True
        step["local_edges"] = True
        partial = (
            on_view.local_bores(step, q)
            if not rows and not intent["details"] and step["solids"] == 1
            else []
        )

        def plan(bodies):
            if partial:
                try:
                    candidate = on_view.plan(
                        dict(step, partial_bores=True, coordinate_pending=True),
                        partial,
                        bodies,
                    )
                except contour.LayoutUnavailable:
                    pass
                else:
                    step["partial_bores"] = partial
                    return candidate
            sheet = envelope.plan(step, bodies, rows)
            details.annotate(sheet, step, bodies, intent["details"])
            return sheet

        evidence = native_sheet.convert(
            HOME,
            source,
            native,
            step,
            plan,
            envelope.KIND,
        )
        evidence["bore_segments"] = rows
        if step.get("partial_bores"):
            evidence["limited_scope"] = "已标出外形和已确认的圆柱段，其他结构待复核"
            return evidence
        evidence["limited_scope"] = (
            "仅核对已标出的外形与局部特征"
            if any(d["id"].startswith("BORE_") for d in evidence["dimensions"])
            else reason
        )
        return evidence

    spec = intent["spec"]
    if "clamp" in step:
        evidence = native_sheet.convert(
            HOME,
            source,
            native,
            step,
            lambda bodies: clamp_sheet.plan(step["clamp"], bodies),
            "spline-clamp",
        )
        for name in step["clamp"]["artifacts"]:
            shutil.copyfile(job / name, out / name)
    elif intent["route"] in (
        block.KIND,
        prism.KIND,
        turning.KIND,
        axial.KIND,
        contour.KIND,
    ):
        family = {part.KIND: part for part in (block, turning, prism, axial, contour)}[
            intent["route"]
        ]
        evidence = native_sheet.convert(
            HOME,
            source,
            native,
            step,
            lambda bodies: (on_view if family is contour else family).plan(
                step, spec, bodies
            ),
            family.KIND,
        )
        decoded = (
            on_view.readback(step, evidence)[0]
            if family is contour
            else family.decode(spec, evidence["dimensions"], evidence["notes"])
            if family in (axial, block)
            else family.decode(spec, evidence["dimensions"])
        )
        atomic_json(job / "displayed.json", decoded)
        run_tool(
            [OCCT, "-m", family.__name__ + "_proof", source, job],
            job / "rebuild.log",
            nx_environment(),
        )
        shutil.copyfile(job / "rebuilt.step", out / "rebuilt.step")
        evidence["reconstruction"] = dict(
            read(job / "rebuild.json"),
            displayed=decoded,
            rebuilt_sha256=digest(out / "rebuilt.step"),
        )
    elif step["solids"] > 1:
        evidence = overview("多实体，仅核对整体外形")
    elif any(f["kind"] == "bspline" for f in step["topology"]["faces"]):
        evidence = overview("样条曲面，仅核对外形")
    else:
        try:
            evidence = generic.convert(HOME, source, native, title, step=step)
        except generic.WrappedSolid:
            evidence = overview("装配内单实体，仅核对整体外形")
        except generic.Rejected as exc:
            if not any(
                code in str(exc)
                for code in (
                    "unsupported_curve_or_surface",
                    "unproven_prism",
                    "unproven_axial",
                )
            ):
                raise
            evidence = overview("完整特征认证未通过，仅核对整体外形")
    for name in evidence["artifacts"]:
        shutil.copyfile(native / name, out / name)
    # Absolute job paths belong only to the private NX receipt.
    return {
        k: v
        for k, v in evidence.items()
        if k not in {"native_receipt", "source", "step214_receipt", "audit"}
    }


def attach_profile(pdf, profile, output):
    """Deliver the full-size construction curves without modifying the NX plot."""
    data = profile.read_bytes()
    with pymupdf.open(pdf) as source:
        require(len(source) == 1 and not source.embfile_count(), "Unexpected NX PDF")
        original = source[0].get_pixmap(dpi=180).digest
        source.embfile_add(
            "profile.dxf",
            data,
            filename="profile.dxf",
            desc="Full-scale XZ section, millimetres. Extrude to the dimensioned width.",
        )
        source.save(output, deflate=True)
    with pymupdf.open(output) as check:
        require(
            len(check) == 1
            and check[0].get_pixmap(dpi=180).digest == original
            and check.embfile_names() == ["profile.dxf"]
            and check.embfile_get("profile.dxf") == data,
            "Profile attachment or NX plot changed",
        )


def export_sheets(out, name, native):
    pages = []
    archive = out / "drawing-dxf.zip"
    if archive.is_file():
        with ZipFile(archive) as z:
            for i in range(1, len(native["sheets"]) + 1):
                (out / f"sheet-{i}.dxf").write_bytes(z.read(f"KP08-{i:02d}.dxf"))
    else:
        plots = export_plot(out / "drawing.pdf", out, prefix="page")
        for i, plot in enumerate(plots, 1):
            (out / plot["file"]).rename(out / f"sheet-{i}.dxf")
        with ZipFile(archive, "x", compression=8) as z:
            for path in sorted(out.glob("sheet-*.dxf")):
                z.write(path, path.name)
            if (out / "profile.dxf").exists():
                z.write(out / "profile.dxf", "profile.dxf")
    shutil.copyfile(out / "sheet-1.dxf", out / "drawing.dxf")
    if (out / "profile.dxf").is_file():
        attach_profile(
            out / "drawing.pdf", out / "profile.dxf", out / "with-profile.pdf"
        )
    with pymupdf.open(out / "drawing.pdf") as document:
        require(len(document) == len(native["sheets"]) > 0, "Missing PDF page")
        for i, page in enumerate(document, 1):
            stem = f"sheet-{i}"
            with pymupdf.open() as one:
                one.insert_pdf(document, from_page=i - 1, to_page=i - 1)
                one.save(out / (stem + ".pdf"), deflate=True)
            page.get_pixmap(dpi=180, alpha=False).save(out / (stem + ".png"))
            svg = page.get_svg_image(text_as_path=True)
            require("<path" in svg and "<image" not in svg, "Expected a vector SVG")
            # PDF user units are points. SVG without units is displayed in CSS pixels.
            svg = re.sub(r'(width|height)="([\d.]+)"', r'\1="\2pt"', svg, count=2)
            (out / (stem + ".svg")).write_text(svg, encoding="utf-8")
            pages.append(
                {
                    "number": native["sheets"][i - 1]["name"],
                    "part_name": name,
                    "pages": [stem + ".png"],
                    "preview": stem + ".png",
                    "pdf": stem + ".pdf",
                    "svg": stem + ".svg",
                    "dxf": stem + ".dxf",
                }
            )
    return pages


def feature_graph(step, q, draft, native, intent):
    rules = HOME / "gb/references"
    policy = read(rules / "gb-policy.json")
    matrix = read(rules / "clause-matrix.json")
    require(
        policy["units"] == "mm"
        and policy["projection"] == "first_angle"
        and policy["geometry_numeric_audit_mm"] == 0.001,
        "Unsupported GB policy",
    )
    references = {s["id"]: s["designation"] for s in matrix["standards"]}
    clauses = {
        c["id"]: {"standard": references[c["standard"]], "clause": c["clause"]}
        for c in matrix["clauses"]
        if c["id"]
        in {
            "sheet_size",
            "cut_name",
            "values_units",
            "diameter_radius",
            "same_dimension",
            "dimension_line",
            "extension",
            "radial_leader",
            "no_line_through_digits",
            "small_dimension",
            "scale_series",
            "repeat_group",
            "limit_deviation",
        }
    }
    rows, hole_check = reconcile(step, q, native)
    coverage = nx_features.coverage(step, intent, native, rows)
    checks = nx_rules.evaluate(step, intent, native, rows, coverage)
    sheets = native["sheets"]
    issues = draft["problems"]
    risks = {
        k: v
        for k, v in issues.items()
        if k
        in {
            "annotation_overlap",
            "annotation_leader_crossing",
            "page_fit_uncertain",
            "label_crowded",
            "title_field_overflow",
            "annotation_off_sheet",
            "layout_recovery_exhausted",
        }
    }
    links = []
    for row in rows:
        links.append([row["feature"], "requires", row["id"]])
        links.append([row["id"], "checked_against", "values_units"])
        links.extend([row["id"], "placed_in", v] for v in row["views"])
    proposals = proposal_checks(step, draft)
    for proposal in proposals:
        if proposal["status"] == "replace":
            require(
                set(proposal["require"]) <= {r["id"] for r in rows}
                and any(
                    v["id"] == proposal["view"] and v["hatches"]
                    for v in native["views"]
                ),
                "Unresolved through-to-pocket proposal",
            )
            links.extend(
                [proposal["candidate"], "resolved_by", k] for k in proposal["require"]
            )
    annotations = nx_links.build(step, native, intent)
    reverse = nx_reverse.build(step, q, intent, native, annotations)
    return {
        "schema": "nx75-feature-graph/2",
        "coverage": coverage,
        "rule_checks": checks,
        "source_sha256": step["source_sha256"],
        "dimensions": rows,
        "annotation_links": annotations,
        "reverse": reverse,
        "relations": links + intent["relations"] + coverage["relations"],
        "standards": clauses,
        "policy_sha256": digest(rules / "gb-policy.json"),
        "hole_check": hole_check,
        "periodic_seams": native.get("seam_proof", {}).get("matches", []),
        "clamp": step.get("clamp"),
        "limited_scope": native.get("limited_scope"),
        "reconstruction": native.get("reconstruction"),
        "view_checks": layout(sheets),
        "proposal_checks": proposals,
        "design_confirmation": [],
        "interference": step.get("interference"),
        "layout": {
            "strategy": "KP08 两页专用布局"
            if hole_check
            else "三视图及特征尺寸引注"
            if native["certificate_kind"] == contour.KIND
            else "异形板局部坐标与正投影视图"
            if native["certificate_kind"] == prism.KIND
            else "阶梯轴主视与两端投影"
            if native["certificate_kind"] == turning.KIND
            else "回转件端视图与轴向全剖视"
            if native["certificate_kind"] == axial.KIND
            else "管夹单页总图、实测峰距尺寸链和三处放大"
            if "clamp" in step
            else "孔槽板主视图、关联孔径与深度剖视"
            if native["certificate_kind"] == block.KIND
            else "单页外形审阅"
            if native.get("limited_scope")
            else "GB 规划器优先同页布置投影和局部剖视",
            "proposal_risks": risks,
            "pages": len(sheets),
            "native_views": len(native["views"]),
            "reflow": nx_rules.placement(native),
        },
    }


def review(step, draft, graph):
    sha = step["source_sha256"]
    issues = [
        {"code": "reverse_geometry", "message": message}
        for message in graph.get("reverse", {}).get("issues", [])
    ]
    if unresolved := graph.get("annotation_links", {}).get("unresolved"):
        issues.append(
            {
                "code": "geometry_link",
                "message": f"有 {len(unresolved)} 项标注尚未可靠关联到源模型，请核对。",
            }
        )
    coverage = graph["coverage"]
    layout = graph["layout"]["reflow"]
    if coverage["mode"] == "reconstruction_pending":
        issues.append(
            {
                "code": "rebuild_difference",
                "message": "图示尺寸已读回，复建体积与原件的偏差超过核验限值，请复核相交特征。",
            }
        )
    if coverage["mode"] == "partial":
        issues.append(
            {
                "code": "feature_gap",
                "message": f"有 {coverage['unresolved']} 组几何特征缺少充分标注或独立证据。",
            }
        )
    if layout.get("remaining"):
        issues.append(
            {
                "code": "layout_conflict",
                "message": f"重排后仍有 {layout['remaining']} 处图面冲突需复核。",
            }
        )
    if graph.get("limited_scope"):
        issues.append(
            {
                "code": "envelope_only",
                "message": graph["limited_scope"] + "。特征未完整标注，不能据此复建。",
            }
        )
    if draft.get("scope") == "assembly_envelope":
        issues.append(
            {
                "code": "assembly_envelope",
                "message": "总装仅规划外形，零件明细、接口和装配关系待核对。",
            }
        )
    if any(p["status"] == "review" for p in graph["proposal_checks"]):
        issues.append(
            {
                "code": "draft_envelope",
                "message": "候选投影外形尺寸与 STEP 轴向包围盒不同，请确认基准。",
            }
        )
    screening = step.get("interference", {})
    if screening.get("overlaps"):
        count = len(screening["overlaps"])
        details = "、".join(
            f"实体 {r['solid_indices'][0] + 1} 与 {r['solid_indices'][1] + 1} 交叠 {r['volume_mm3']:.6f} mm³"
            for r in screening["overlaps"][:3]
        )
        issues.append(
            {
                "code": "solid_overlap",
                "message": f"检查 {screening['pairs']} 对实体，发现 {count} 处交叠"
                f"（{details}）。请核实装配位置和配合关系。",
            }
        )
    missing = draft["completeness"]["unplanned_features"]
    if missing and coverage["mode"] != "solid_verified":
        issues.append(
            {
                "code": "draft_unplanned",
                "message": f"Draftwright 候选图仍有 {missing} 个未规划特征，需按出图范围复核。",
            }
        )
    rows = graph["dimensions"]
    count = sum(r["status"] == "matched" for r in rows)
    if count < len(rows):
        issues.append(
            {
                "code": "native_only",
                "message": f"{len(rows) - count} 项仅通过 NX 原生检查，缺独立测量。",
            }
        )
    if coverage["mode"] != "solid_verified" and not issues:
        issues.append(
            {"code": "shape_review", "message": "尺寸已核对，仍需验证完整实体。"}
        )
    for rule in graph["rule_checks"]["rules"]:
        if rule["status"] == "review":
            issues.append(
                {"code": "drawing_rule", "message": rule["label"] + "需复核。"}
            )
    return {
        "source_sha256": sha,
        "expected_source_sha256": sha,
        "status": "needs_revision" if issues else "mechanical_checks_passed",
        "geometry_only": True,
        "drawing_size_mm": step.get("coordinate_spec", {}).get("size"),
        "coordinate_rows": 0,
        "on_view": bool(step.get("on_view")),
        "mechanical_checks_passed": not issues,
        "manufacturing_release": False,
        "complete_review_passed": False,
        "native_validation_passed": True,
        "needs_human_review": True,
        "issues": issues,
        "dimensions_verified": count,
        "dimension_count": len(rows),
        "feature_coverage": coverage,
        "rule_checks": graph["rule_checks"],
        "layout_check": layout,
        "questions": [{"prompt": s} for s in graph["design_confirmation"]],
        "scope": "精确复建依赖原大轮廓 profile.dxf 和图示宽度。可从随附轮廓的单页 PDF 提取 DXF。"
        if "clamp" in step
        else "核对名义几何、视图与图面标注。关联尺寸保存在 NX 图纸中。",
        "uncovered_checks": [
            "标注引线与文字的全页人工复核",
        ],
        "checks": [
            {"check": label, "file": file, "status": "passed"}
            for label, file in [
                ("NX 重开与关联", "nx-check.json"),
                ("图框及矢量线宽", "drawing.pdf"),
                ("视图边界与间距", "feature-graph.json"),
                (f"独立尺寸校验 {count}/{len(rows)}", "step.json"),
            ]
        ],
    }


def convert(args, env):
    source = args.source.resolve(strict=True)
    sha = digest(source)
    require(source.stem == sha, "Source changed in cache")
    job = (args.upstream_job or HOME / "jobs" / os.urandom(12).hex()).resolve()
    job.mkdir(parents=True, exist_ok=False)
    step = None
    if sha != KP08_SHA:
        # Do not run a costly assembly proposal for an unsupported product.
        run_tool(
            [OCCT, SCRIPTS / "measure.py", job / "step.json", source],
            job / "occt.log",
            env,
        )
        step = read(job / "step.json")
        if clamp_sheet.candidate(step):
            run_tool(
                [
                    OCCT,
                    "-c",
                    "from case_tools.nx75_demo.profiles import probe, Path; import sys; probe(*map(Path,sys.argv[1:]))",
                    source,
                    job,
                ],
                job / "profiles.log",
                env,
            )
        if (job / "profiles.json").is_file():
            step["clamp"] = read(job / "profiles.json")
            step["volume_sum_mm3"] = step["clamp"]["reconstruction"][
                "source_volume_mm3"
            ]
            atomic_json(job / "step.json", step)
        elif not step["closed_solid"] and not step.get("body_bounds_mm"):
            raise generic.Rejected("无法确认 STEP 中的实体全部闭合且有效，未生成图纸。")
    step, q, draft = analyse(source, job, env, step)
    step["geometry_only"] = True
    step["view_annotations"] = 6
    intent = nx_features.inventory(step, q, draft)
    if (
        intent["route"] == "generic"
        and step.get("closed_solid")
        and not step.get("round_stock")
    ):
        try:
            run_tool(
                [OCCT, "-m", contour.__name__ + "_proof", source, job],
                job / "coordinate.log",
                env,
            )
            spec = read(job / "contour.json")
            on_view.format_for(spec)
        except (RuntimeError, ValueError, subprocess.TimeoutExpired):
            pass
        else:
            step["coordinate_spec"] = spec
            step["on_view"] = True
            step["coordinate_pending"] = (job / "pending.json").exists()
            intent = nx_features.inventory(step, q, draft)
    atomic_json(job / "intent.json", intent)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as root:
        out = Path(root) / "out"
        out.mkdir()
        with writer(HOME / "session", wait_seconds=300):
            try:
                native = (
                    draw_kp08(source, job, out, env)
                    if sha == KP08_SHA
                    else draw_part(source, job, out, args.part_name, step, q, intent)
                )
            except contour.LayoutUnavailable:
                # Only a pre-draw planning failure may switch to the normal
                # generic planner. Never hide failed dimension or proof checks.
                step.pop("coordinate_spec")
                step.pop("on_view")
                step.pop("coordinate_pending")
                intent = nx_features.inventory(step, q, draft)
                atomic_json(job / "intent.json", intent)
                native = draw_part(source, job, out, args.part_name, step, q, intent)
        graph = feature_graph(step, q, draft, native, intent)
        report = review(step, draft, graph)
        documents = export_sheets(out, args.part_name, native)
        facts = {
            "part_name": args.part_name,
            "source_sha256": sha,
            "bounds_mm": step["bbox_mm"],
            "solids": step["solids"],
            "documents": documents,
        }
        for name, data in (
            ("model", facts),
            ("intent", intent),
            ("step", step),
            ("quiddity", q),
            ("draftwright", draft),
            ("feature-graph", graph),
            ("upstream-review", report),
            ("nx-check", native),
        ):
            atomic_json(out / (name + ".json"), data)
        files = {
            p.name: {"sha256": digest(p), "bytes": p.stat().st_size}
            for p in sorted(out.iterdir())
        }
        require(digest(source) == sha, "Source changed during publication")
        manifest = {
            "schema": "step-drawing/1",
            "recipe": NX_RECIPE,
            "repository": PROJECT_URL,
            "source_sha256": sha,
            "template": native["certificate_kind"],
            "review": report["status"],
            "files": files,
            "tools": {
                "nx": native["host_version"],
                "quiddity": q["version"],
                "draftwright": draft["binding"]["loader"],
                "kit_sha256": ARCHIVE_SHA,
            },
        }
        if args.version:
            manifest.update(version=args.version, parent=args.parent or "")
        atomic_json(out / "manifest.json", manifest)
        from .storage import check_drawing

        check_drawing(out, sha, NX_RECIPE)
        out.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    for name in ("source", "output", "offset", "part_name", "version", "parent"):
        parser.add_argument(
            name, nargs="?", type=Path if name in ("source", "output") else str
        )
    parser.add_argument("--upstream-job", type=Path)
    args = parser.parse_args()
    try:
        env = preflight()
        if not args.check:
            convert(args, env)
    except generic.Rejected as exc:
        print(exc, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
