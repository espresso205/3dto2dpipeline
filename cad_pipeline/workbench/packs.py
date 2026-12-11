"""Freeze selected drawing revisions as a drawing-only agent input and matching coordinator STEP files."""

from pathlib import Path
from hashlib import sha256
import json
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

import pymupdf
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from ..storage import atomic_bytes, atomic_json, digest, now
from ..visual_review import REVIEW_DPI
from ..difficulty import grade, policy
from .catalogue import documents
from .inspection import geometry_issues, inspect
from .library import fingerprint, read
from .releases import Conflict, public_check, status

TASK = (
    "Use the supplied engineering drawings to reconstruct the nominal geometry in millimetres. "
    "For an assembly include every instance in its indicated relative position. Submit one STEP file."
)


def combine_pdf(rev, drawing_documents):
    assets = rev.assets()
    with pymupdf.open() as merged:
        for drawing in drawing_documents:
            with pymupdf.open(assets[drawing["pdf"]]) as source:
                if source.page_count != len(drawing["pages"]):
                    raise Conflict("最终 PDF 与图页清单不符")
                merged.insert_pdf(source)
        return merged.tobytes(deflate=True, garbage=3)


def verified_binding(lib, rev):
    report = inspect(rev)
    if issues := geometry_issues(rev, report):
        raise Conflict("图纸回读失败　" + "　".join(issues))
    if rev.benchmark:
        from ..visual_review import receipt_issues

        try:
            ai = lib.record("ai-review", rev.id)
        except KeyError:
            raise Conflict("尚缺与图版匹配的逐页审图回执") from None
        issues = receipt_issues(ai, rev.dxf.parent, rev.id, rev.sha, documents(rev))
        if issues:
            raise Conflict("　".join(issues))
    else:
        public_check(rev)
    return report["binding"]


def selected(lib, req):
    revisions = lib.revisions()
    rows, excluded = [], []
    keys = list(dict.fromkeys(req["revisions"]))
    if not keys:
        raise ValueError("请先选择图版")
    for key in keys:
        if key not in revisions:
            excluded.append(dict(revision=key, reason="找不到所选图版"))
            continue
        rev = revisions[key]
        state = status(lib, rev)
        assessment = grade(lib, rev)
        reason = ""
        if state != "approved":
            reason = {"returned": "图纸已退回修订", "pending": "等待审图", "withdrawn": "图版已撤回"}.get(state, state)
        elif not rev.credit or rev.credit.get("distributable") is False:
            reason = "缺少分发许可或已撤回"
        elif assessment["basic_primitive"]:
            reason = "单一基础几何体仅用于校准"
        elif not assessment["admitted"]:
            reason = f"复原难度 {assessment['score']} 低于准入线 {assessment['minimum']}"
        elif not rev.pdf:
            reason = "图版缺少 PDF"
        if reason:
            excluded.append(dict(revision=key, reason=reason))
            continue
        try:
            binding = verified_binding(lib, rev)
        except (ValueError, KeyError, OSError) as error:
            excluded.append(dict(revision=key, reason=str(error)))
            continue
        reviewed_pngs = {}
        if req["format"] == "png" and not rev.benchmark:
            try:
                receipt = lib.record("ai-review", key)
            except KeyError:
                receipt = {}
            if receipt.get("state") == "approved" and receipt.get("binding") == binding:
                reviewed_pngs = {d["number"]: [page["image_sha256"] for page in d["pages"]]
                                 for d in receipt["documents"]}
        rows.append(
            dict(
                case=f"Q{len(rows) + 1:03}",
                revision=key,
                sha=rev.sha,
                name=rev.name,
                credit=rev.credit,
                assessment=assessment,
                binding=binding,
                pages=len(rev.pages),
                documents=[
                    dict(
                        number=d["number"], pages=len(d["pages"]), pdf_sha256=digest(rev.assets()[d["pdf"]]),
                        **({"reviewed_pngs": reviewed_pngs[d["number"]]} if d["number"] in reviewed_pngs else {}),
                    )
                    for d in documents(rev)
                ],
            )
        )
    data = dict(
        schema="step-benchmark-plan/1", settings=req, admission=policy(lib), members=rows, excluded=excluded
    )
    return dict(data, plan_digest=fingerprint(data), plan_id="selection-" + fingerprint(data)[:24])


def export_approved(lib, destination, hashes, output_format="pdf"):
    if destination.exists():
        raise FileExistsError("请为导出选择新目录")
    latest = {}
    for rev in lib.revisions().values():
        if rev.sha not in latest or int(rev.version) > int(latest[rev.sha].version):
            latest[rev.sha] = rev
    if set(hashes) - latest.keys():
        raise ValueError("所选模型没有图版")
    keys = [latest[sha].id for sha in (hashes or sorted(latest))]
    if output_format not in {"pdf", "png"}:
        raise ValueError("命令行导出格式只能为 PDF 或 PNG")
    settings = dict(dataset="export", format=output_format, include_dxf=False, revisions=keys)
    plan = preview(lib, settings)
    if not plan["members"]:
        raise ValueError("没有符合准入、授权与审图条件的图版")
    if not hashes and plan["excluded"]:
        settings["revisions"] = [m["revision"] for m in plan["members"]]
        plan = preview(lib, settings)
    from types import SimpleNamespace

    snap = freeze(
        lib,
        "export",
        SimpleNamespace(
            plan_id=plan["plan_id"], plan_digest=plan["plan_digest"], version=plan["plan_digest"][:16]
        ),
    )
    import shutil

    list(checked_files(lib, snap, True))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "export"
        shutil.copytree(lib.home / "packs" / snap["id"], stage)
        stage.rename(destination)
    return dict(exported=len(snap["members"]), dataset=str(destination / "snapshot.json"))


def preview(lib, req):
    plan = selected(lib, req)
    lib.save("selection", plan["plan_id"], plan, replace=True)
    return plan


def freeze(lib, name, req):
    plan = lib.record("selection", req.plan_id)
    if name != plan["settings"]["dataset"] or req.plan_digest != plan["plan_digest"]:
        raise Conflict("打包计划与选择不符")
    if not plan["members"] or plan["excluded"]:
        raise Conflict("所选图版含未通过项")
    key = name + "-" + req.version
    for old in lib.records("pack") + lib.records("release"):
        if key == old["id"]:
            if old.get("plan_digest") == req.plan_digest:
                return old
            raise Conflict("版本号已被占用")
    if selected(lib, plan["settings"]) != plan:
        raise Conflict("选定图版、署名或审查结果已变化")
    base = lib.home / "packs"
    base.mkdir(exist_ok=True)
    settings = plan["settings"]
    members = []
    revisions = lib.revisions()
    with TemporaryDirectory(dir=base) as tmp:
        stage = Path(tmp) / "pack"
        for m in plan["members"]:
            rev = revisions[m["revision"]]
            folder = stage / "public" / m["case"]
            folder.mkdir(parents=True)
            task = TASK
            if rev.sha.startswith("ee28ab7d") and not rev.benchmark:
                task += " Use the drawing's indicated view directions."
            atomic_bytes(folder / "TASK.md", task.encode())
            paths = ["TASK.md"]
            drawing_documents = documents(rev)
            document_pages = []
            next_page = 1
            for drawing in drawing_documents:
                page_count = len(drawing["pages"])
                document_pages.append(
                    dict(number=drawing["number"], first=next_page, last=next_page + page_count - 1)
                )
                next_page += page_count
            if settings["format"] == "pdf" and len(drawing_documents) > 1:
                filename = "DRAWINGS.pdf"
                atomic_bytes(folder / filename, combine_pdf(rev, drawing_documents))
                paths.append(filename)
            for d, planned in zip(drawing_documents, m["documents"], strict=True):
                src = rev.assets()[d["pdf"]]
                if digest(src) != planned["pdf_sha256"]:
                    raise Conflict("打包期间最终 PDF 已变化")
                if settings["format"] == "pdf" and len(drawing_documents) == 1:
                    filename = d["number"] + ".pdf"
                    atomic_bytes(folder / filename, src.read_bytes())
                    paths.append(filename)
                elif settings["format"] == "png" and "reviewed_pngs" not in planned:
                    for i, image in enumerate(d["pages"], 1):
                        filename = f"{d['number']}-{i:02}.png"
                        atomic_bytes(folder / filename, rev.assets()[image].read_bytes())
                        paths.append(filename)
                elif settings["format"] in {"png", "jpeg"}:
                    with pymupdf.open(src) as pdf:
                        reviewed = planned.get("reviewed_pngs")
                        if reviewed is not None and pdf.page_count != len(reviewed):
                            raise Conflict("送审 PNG 页数与最终 PDF 不符")
                        for i, page in enumerate(pdf, 1):
                            filename = f"{d['number']}-{i:02}." + settings["format"]
                            if reviewed is None:
                                page.get_pixmap(dpi=200, alpha=False).save(folder / filename)
                            else:
                                png = page.get_pixmap(dpi=REVIEW_DPI, alpha=False).tobytes("png")
                                if sha256(png).hexdigest() != reviewed[i - 1]:
                                    raise Conflict(f"{d['number']} 第 {i} 页与 AI 送审 PNG 摘要不符")
                                atomic_bytes(folder / filename, png)
                            paths.append(filename)
                if settings["include_dxf"]:
                    filename = d["number"] + ".dxf"
                    atomic_bytes(folder / filename, rev.assets()[d["dxf"]].read_bytes())
                    paths.append(filename)
            inputs = dict(
                case=m["case"],
                files=[
                    dict(path=n, sha256=digest(folder / n), bytes=(folder / n).stat().st_size)
                    for n in paths
                ],
                document_pages=document_pages,
            )
            atomic_json(folder / "inputs.json", inputs)
            gt = stage / "gt" / m["case"] / "gt.step"
            atomic_bytes(gt, rev.step.read_bytes())
            if digest(gt) != m["sha"]:
                raise Conflict("真值 STEP 在打包期间变化")
            members.append(dict(m, inputs=inputs, inputs_sha256=digest(folder / "inputs.json")))
        snap = dict(
            id=key,
            name=name,
            version=req.version,
            created=now(),
            schema="step-benchmark/1",
            plan_digest=req.plan_digest,
            settings=settings,
            admission=plan["admission"],
            members=members,
        )
        atomic_json(stage / "attribution.json", {m["case"]: m["credit"] for m in members})
        atomic_json(stage / "snapshot.json", snap)
        final = base / key
        if final.exists():
            prior = read(final / "snapshot.json")
            if prior["plan_digest"] != req.plan_digest:
                raise Conflict("快照路径冲突")
            snap = prior
        else:
            stage.rename(final)
        lib.save("pack", key, snap, replace=True)
    return snap


def checked_files(lib, snap, include_gt):
    yield from check_directory(lib.home / "packs" / snap["id"], snap, include_gt)


def check_directory(root, snap, include_gt):
    if len({m["case"] for m in snap["members"]}) != len(snap["members"]):
        raise Conflict("快照题号重复")
    if read(root / "snapshot.json") != snap:
        raise Conflict("快照与数据库冲突")
    credits = root / "attribution.json"
    if read(credits) != {m["case"]: m["credit"] for m in snap["members"]}:
        raise Conflict("署名清单冲突")
    yield credits, "attribution.json"
    for m in snap["members"]:
        case = m["case"]
        if not case.startswith("Q") or not case[1:].isdigit():
            raise Conflict("快照题号无效")
        folder = root / "public" / case
        for f in [*m["inputs"]["files"], dict(path="inputs.json", sha256=m["inputs_sha256"])]:
            if Path(f["path"]).name != f["path"] or f["path"] in ("", ".", ".."):
                raise Conflict("附件路径无效")
            p = folder / f["path"]
            if digest(p) != f["sha256"]:
                raise Conflict("冻结题面摘要不符 " + p.name)
            yield p, p.relative_to(root).as_posix()
        if include_gt:
            p = root / "gt" / case / "gt.step"
            if digest(p) != m["sha"]:
                raise Conflict("冻结真值摘要不符 " + case)
            yield p, p.relative_to(root).as_posix()


def download(lib, key, include_gt):
    snap = lib.record("pack", key)
    revisions = lib.revisions()
    for m in snap["members"]:
        rev = revisions[m["revision"]]
        if (
            status(lib, rev) in ("withdrawn", "returned")
            or (rev.credit or {}).get("distributable") is False
        ):
            raise Conflict("图版或授权已撤回 " + rev.id)
    with NamedTemporaryFile(dir=lib.home, suffix=".zip", delete=False) as f:
        path = Path(f.name)
    try:
        with ZipFile(path, "w", ZIP_DEFLATED) as z:
            for p, name in checked_files(lib, snap, include_gt):
                if name == "attribution.json" and not include_gt:
                    credits = {
                        k: {
                            field: v[field]
                            for field in ("author", "license", "license_url", "changes")
                            if v.get(field)
                        }
                        for k, v in read(p).items()
                    }
                    z.writestr(name, json.dumps(credits, ensure_ascii=False, indent=2).encode())
                else:
                    z.write(p, name)
        return FileResponse(
            path,
            filename=key + ("-paired.zip" if include_gt else "-public.zip"),
            background=BackgroundTask(path.unlink),
        )
    except BaseException:
        path.unlink(missing_ok=True)
        raise
