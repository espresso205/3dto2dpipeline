"""Reproducible split plans and validated, write-once public/private packages."""

import json
import shutil
import tempfile

from ..storage import atomic_json, digest, now
from .grouping import allocate, groups
from .inspection import inspect
from .library import NEMA, fingerprint, read


class Conflict(ValueError):
    pass


def status(lib, rev, report=None):
    if rev.upstream_manifest:
        upstream = report["upstream_review"] if report else rev.upstream_report()
        return upstream["status"]
    history = lib.decisions(rev.id)
    decision = next((item for item in history if item["action"] in {"returned", "withdrawn"}), None)
    if decision:
        if decision["action"] == "withdrawn":
            return "withdrawn"
        if decision["binding"] != (report or inspect(rev))["binding"]:
            return "pending"
        if decision["action"] == "returned":
            return "returned"
    # A later spot check on unchanged bytes cannot clear a return. Repairs publish a child revision.
    try:
        review = lib.record("ai-review", rev.id)
    except KeyError:
        review = {}
    if review.get("state") == "returned":
        return "returned"
    if rev.id in ("Q01-r02", "Q01-r03") or rev.calibrated:
        return "approved"
    if rev.benchmark:
        return review.get("state", "pending")
    if rev.id == "Q01-r01":
        return "returned"
    docs = review.get("documents", [])
    if (rev.pdf and review.get("revision") == rev.id and review.get("sha") == rev.sha
            and review.get("binding") == (report or inspect(rev))["binding"]
            and len(docs) == 1 and docs[0].get("pdf_sha256") == digest(rev.pdf)):
        return review["state"]
    return "pending"


def public_manifest(rev, profile, case):
    if rev.evidence and (rev.dxf.parent / "TASK.md").is_file():
        task = (rev.dxf.parent / "TASK.md").read_bytes()
    else:
        task = (
            "按工程图的毫米尺寸和第三角视图复原单个封闭实体，提交候选 F3D。"
            "图中坐标从零件最小 X、Y、Z 基准量起，孔壁和轴段表中起止值为相应轴向坐标。\n"
        ).encode()
    if rev.sha == NEMA:
        task = task.replace(b"# Q01", ("# " + case).encode(), 1)
        if profile != "mixed":
            descriptions = {
                "png": b"Read the two PNG sheets in attachment order.",
                "dxf": b"Read the two dimensioned sheets in the attached DXF.",
            }
            task = task.replace(
                b"The DXF contains the same two sheets side by side. The PNG attachments preserve their reading order.",
                descriptions[profile],
            )
    files = rev.assets()
    order = (["drawing.dxf"] if profile in ("mixed", "dxf") else []) + (
        [f"sheet-{i}.png" for i in range(1, len(rev.pages) + 1)] if profile in ("mixed", "png") else []
    )
    if len(order) > 16:
        raise Conflict("附件数超过评测合同上限")
    import hashlib

    desc = dict(
        id="task",
        role="task",
        path="TASK.md",
        mime="text/markdown",
        bytes=len(task),
        sha256=hashlib.sha256(task).hexdigest(),
        display_name="TASK.md",
    )
    assets = [
        dict(
            id=p.split(".")[0],
            role="view" if p.endswith(".png") else "drawing",
            path=p,
            mime="image/png" if p.endswith(".png") else "application/dxf",
            bytes=files[p].stat().st_size,
            sha256=digest(files[p]),
            display_name=p,
        )
        for p in order
    ]
    return task, dict(schema="fusion-public-inputs/1", case_id=case, task=desc, attachments=assets)


def public_check(rev):
    import re

    import ezdxf

    doc = ezdxf.readfile(rev.dxf)
    if any(b.block.is_xref or b.block.is_xref_overlay for b in doc.blocks):
        raise Conflict(rev.id + " · DXF 含外部参照")
    forbidden = re.compile(r"https?://|[A-Za-z]:[\\/]|annotations\.json|\.(?:step|stp|f3d)\b", re.I)
    for e in doc.entitydb.values():
        if not e.is_alive:
            continue
        if e.dxftype() in {
            "IMAGEDEF",
            "PDFDEFINITION",
            "OLE2FRAME",
            "DGNDEFINITION",
            "DWFDEFINITION",
            "3DSOLID",
            "BODY",
            "REGION",
        }:
            raise Conflict(rev.id + " · DXF 含嵌入模型或外部资产 #" + e.dxf.handle)
        if e.dxftype() in {"TEXT", "MTEXT", "ATTRIB", "ATTDEF"} and (
            forbidden.search(e.dxf.text) or rev.sha in e.dxf.text
        ):
            raise Conflict(rev.id + " · 图纸文本含私有来源或答案引用 #" + e.dxf.handle)


def preview(lib, settings, save=True):
    name, seed, ratios = settings["dataset"], settings["seed"], settings["ratios"]
    if len(ratios) != 3 or min(ratios) < 0 or sum(ratios) != 100:
        raise ValueError("训练、验证、测试的比例合计应为 100")
    revisions = lib.revisions()
    latest = {}
    for rev in revisions.values():
        if rev.sha not in latest or rev.version > latest[rev.sha].version:
            latest[rev.sha] = rev
    selected = settings.get("revisions") or [r.id for r in latest.values()]
    excluded, members = [], []
    eligible = []
    for key in sorted(set(selected), key=lambda k: (not k.startswith("Q01"), k)):
        rev = revisions[key]
        if settings.get("family") and rev.family != settings["family"]:
            continue
        if settings.get("source") and settings["source"].lower() not in rev.origin.lower():
            continue
        if settings.get("license") and (rev.credit or {}).get("license") != settings["license"]:
            continue
        if settings.get("max_pages") and len(rev.pages) > settings["max_pages"]:
            continue
        if settings.get("max_faces"):
            facts = read(rev.facts)
            if facts.get("faces", facts.get("face_count", 0)) > settings["max_faces"]:
                continue
        reason = ""
        if not rev.credit or not rev.credit.get("license") or not rev.credit.get("author"):
            reason = "缺少逐件许可或署名"
        elif rev.credit.get("distributable") is False:
            reason = "分发许可已撤回"
        elif lib.decisions(key) and lib.decisions(key)[0]["action"] == "withdrawn":
            reason = "已撤回"
        elif status(lib, rev) != "approved":
            reason = "等待审图通过"
        if (
            not reason
            and len(rev.pages) + (settings["input_profile"] == "mixed") > 16
            and settings["input_profile"] != "dxf"
        ):
            reason = "附件数超过插件上限"
        if reason:
            excluded.append(dict(revision=key, reason=reason))
            continue
        try:
            audit = inspect(rev)
        except (OSError, ValueError, KeyError) as error:
            raise Conflict(key + " · 审图文件缺失或损坏") from error
        if audit["issues"] or audit["total"] != audit["covered"]:
            raise Conflict("审图证据冲突 " + key + " " + " ".join(audit["issues"]))
        if digest(rev.step) != rev.sha:
            raise Conflict("源件摘要冲突 " + key)
        public_check(rev)
        from .contours import compare

        outlines = compare(rev)
        if not outlines["passed"]:
            raise Conflict(key + " · 独立 STEP 投影和图纸轮廓冲突")
        eligible.append((rev, audit, outlines))
    previous = [s for s in lib.records("release") if s["name"] == name]
    historical = {m["revision"] for s in previous for m in s["members"]}
    grouped, links, assigned, conflicts = groups(
        [r for r, _, _ in eligible] + [revisions[k] for k in sorted(historical)], previous
    )
    splits = allocate([r for r, _, _ in eligible], grouped, assigned, seed, ratios)
    for rev, audit, outlines in eligible:
        key = rev.id
        group = grouped[rev.sha]
        split = splits[group]
        case = f"Q{len(members) + 1:02d}"
        _, manifest = public_manifest(rev, settings["input_profile"], case)
        members.append(
            dict(
                case=case,
                revision=key,
                name=rev.name,
                sha=rev.sha,
                group=group,
                split=split,
                family=rev.family,
                binding=audit["binding"],
                dimension_digest=audit["dimension_digest"],
                format_digest=audit["format_digest"],
                credit=rev.credit,
                inputs=manifest,
                source_manifest_sha256=digest(rev.manifest) if rev.manifest else None,
                projection_check=outlines,
            )
        )
    payload = dict(
        settings=settings, members=members, excluded=excluded, group_links=links, conflicts=conflicts
    )
    plan_digest = fingerprint(payload)
    result = dict(**payload, plan_digest=plan_digest, plan_id="plan-" + plan_digest[:24])
    if save:
        lib.save("plan", result["plan_id"], result, replace=True)
    return result


def freeze(lib, name, plan_id, plan_digest, version, make_annotations):
    plan = lib.record("plan", plan_id)
    if name != plan["settings"]["dataset"] or plan_digest != plan["plan_digest"]:
        raise Conflict("计划或数据集身份冲突")
    release_id = name + "-" + version
    existing = next((r for r in lib.records("release") if r["id"] == release_id), None)
    if existing:
        if existing["plan_digest"] == plan_digest:
            return existing
        raise Conflict("版本名已经被另一个计划使用")
    if not plan["members"]:
        raise Conflict("没有通过审图和许可检查的成员")
    if plan["conflicts"]:
        raise Conflict("近重复组已跨越历史划分 " + ", ".join(plan["conflicts"]))
    if len(plan["members"]) > 99:
        raise Conflict("当前插件题号支持 Q01 至 Q99，请缩小本次筛选范围")
    if preview(lib, plan["settings"], False)["plan_digest"] != plan_digest:
        raise Conflict("预览后附件、审图、署名或切分发生变化")
    final = lib.home / "releases" / release_id
    final.parent.mkdir(exist_ok=True)
    revisions = lib.revisions()
    with tempfile.TemporaryDirectory(dir=final.parent) as tmp:
        from pathlib import Path

        stage = Path(tmp) / "snapshot"
        private = stage / "private"
        private.mkdir(parents=True)
        cases = []
        for member in plan["members"]:
            rev = revisions[member["revision"]]
            case = member["case"]
            dest = stage / "public" / case
            dest.mkdir(parents=True)
            task, manifest = public_manifest(rev, plan["settings"]["input_profile"], case)
            if manifest != member["inputs"]:
                raise Conflict("附件变更 " + case)
            (dest / "TASK.md").write_bytes(task)
            for asset in manifest["attachments"]:
                target = dest / asset["path"]
                shutil.copyfile(rev.assets()[asset["path"]], target)
                if digest(target) != asset["sha256"]:
                    raise Conflict(case + " 附件摘要冲突")
            if rev.manifest and read(rev.manifest) == manifest:
                shutil.copyfile(rev.manifest, dest / "inputs.json")
            else:
                atomic_json(dest / "inputs.json", manifest)
            files = private / case
            files.mkdir()
            shutil.copyfile(rev.step, files / "gt.step")
            if digest(files / "gt.step") != rev.sha:
                raise Conflict(case + " 标准件摘要冲突")
            ann = make_annotations(rev, files)
            if ann["gt_sha256"] != rev.sha:
                raise Conflict("标注绑定了其他标准件")
            audit = inspect(rev)
            atomic_json(files / "dimension-review.json", audit["geometry_report"])
            atomic_json(files / "format-review.json", audit["format_report"])
            atomic_json(files / "annotations.json", ann)
            member.update(
                inputs_sha256=digest(dest / "inputs.json"),
                annotations_sha256=digest(files / "annotations.json"),
                probe_validation="fusion-v4" if (files / "gt-checks.json").exists() else "native-occt",
            )
            cases.append(
                dict(
                    case=case,
                    gt=case + "/gt.step",
                    annotations=case + "/annotations.json",
                    expected_hashes=dict(gt=rev.sha, annotations=digest(files / "annotations.json")),
                )
            )
        atomic_json(private / "cases.json", {"cases": cases})
        result = dict(
            id=release_id,
            name=name,
            version=version,
            created=now(),
            plan_digest=plan_digest,
            settings=plan["settings"],
            members=plan["members"],
            group_links=plan["group_links"],
            conflicts=plan["conflicts"],
            protocol="fusion-step-adapted-v4.0",
        )
        atomic_json(stage / "snapshot.json", result)
        atomic_json(stage / "attribution.json", {m["case"]: m["credit"] for m in plan["members"]})
        if final.exists():
            if read(final / "snapshot.json")["plan_digest"] != plan_digest:
                raise Conflict("已有快照目录与计划冲突")
            result = read(final / "snapshot.json")
        else:
            stage.rename(final)
        with lib.db() as db:
            for m in plan["members"]:
                db.execute("INSERT OR IGNORE INTO splits VALUES (?,?,?)", (name, m["group"], m["split"]))
                if (
                    db.execute(
                        "SELECT split FROM splits WHERE dataset=? AND grp=?", (name, m["group"])
                    ).fetchone()[0]
                    != m["split"]
                ):
                    raise Conflict("分组归属冲突")
            db.execute(
                "INSERT INTO records VALUES ('release',?,?)",
                (release_id, json.dumps(result, ensure_ascii=False)),
            )
        return result
