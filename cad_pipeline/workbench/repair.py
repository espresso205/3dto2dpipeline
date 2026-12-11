"""Run a STEP-bound repair plan and publish only a completely reviewed drawing."""

import json
import math
import shutil
import subprocess
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import ezdxf

from .. import agent_settings, visual_review
from ..batch import worker
from ..drawing_checks import check_documents
from ..storage import atomic_bytes, atomic_json, check_drawing, digest, now, writer
from .contours import compare
from .inspection import inspect
from .library import NEMA, read
from .releases import Conflict, status

ACTIVE = {"queued", "repairing", "verifying"}
PLAN = visual_review.schema_object(
    {
        "action": {"type": "string", "enum": ["regenerate", "spread", "enlarge", "remeasure"]},
        "reason": visual_review.TEXT,
        "issues": {"type": "array", "items": visual_review.TEXT},
    }
)
LAYOUT = visual_review.schema_object({"moves": {"type": "array", "items": visual_review.schema_object({
    "document": visual_review.TEXT, "annotation": visual_review.TEXT,
    "x": {"type": "number"}, "y": {"type": "number"},
})}})


def tasks_for(lib, revision):
    return [t for t in lib.records("repair") if t["parent_revision"] == revision]


def _issues(lib, rev, audit):
    issues = list(audit["issues"])
    issues.extend(f"{row['label']}：{'、'.join(row['issues'])}" for row in audit["rows"] if row["issues"])
    decisions = lib.decisions(rev.id)
    if decisions and decisions[0]["action"] == "returned" and decisions[0]["binding"] == audit["binding"]:
        issues.insert(0, decisions[0]["note"])
    try:
        ai = lib.record("ai-review", rev.id)
    except KeyError:
        ai = {}
    if ai.get("state") == "returned":
        issues.extend([ai.get("reason"), *ai.get("issues", [])])
        for page in ai.get("pages", []):
            issues.extend(f"{page['number']} 第 {page['page']} 页　{i}" for i in page["issues"])
    return list(dict.fromkeys(i for i in issues if i)) or ["首审退回，需重新核验图面"]


def request(lib, revision, queue, retry_of=None, *, on_task=None):
    rev = lib.resolve(revision)
    audit = inspect(rev)
    if status(lib, rev, audit) != "returned":
        raise Conflict("当前图版未退回")
    issues = _issues(lib, rev, audit)
    versions = [int(r.version) for r in lib.revisions().values() if r.sha == rev.sha]
    created = False
    with lib.db() as db:
        db.execute("BEGIN IMMEDIATE")
        records = [
            json.loads(row[0])
            for row in db.execute("SELECT body FROM records WHERE kind='repair' ORDER BY rowid DESC")
        ]
        if retry_of:
            retry_target = next((t for t in records if t["id"] == retry_of), None)
            if (not retry_target or retry_target["parent_revision"] != rev.id
                    or retry_target["drawing_binding"] != audit["binding"] or retry_target["state"] != "failed"):
                raise Conflict("无法匹配要重试的退回记录")
            previous = next(
                (
                    t for t in records
                    if t.get("retry_of") == retry_of
                    and t["parent_revision"] == rev.id
                    and t["drawing_binding"] == audit["binding"]
                ),
                retry_target,
            )
        else:
            previous = next(
                (
                    t
                    for t in records
                    if t["parent_revision"] == rev.id
                    and t["drawing_binding"] == audit["binding"]
                    and (t["state"] in ACTIVE or t.get("parent_issues", t["issues"]) == issues)
                ),
                None,
            )
        if previous and (previous["state"] != "failed" or not retry_of or previous["id"] != retry_of):
            task = previous
        else:
            if retry_of and not previous:
                raise Conflict("无法匹配要重试的退回记录")
            reserved = [
                int(t["version"]) for t in records if t["step_sha256"] == rev.sha and t.get("version")
            ]
            task = {
                "id": "repair-" + uuid4().hex[:16],
                "parent_revision": rev.id,
                "drawing_binding": audit["binding"],
                "step_sha256": rev.sha,
                "parent_issues": issues,
                "issues": list(dict.fromkeys([*(previous.get("unresolved", []) if retry_of else []), *issues])),
                "attempt": min(2, int(read(rev.facts).get("repair", 0)) + 1),
                "version": f"{max(versions + reserved) + 1:02d}",
                "retry_of": retry_of,
                "state": "queued",
                "stage": "等待本机 Agent",
                "created": now(),
                "updated": now(),
                "drawing_path": str(rev.dxf),
                "step_path": str(rev.step),
            }
            db.execute(
                "INSERT INTO records VALUES (?,?,?)",
                ("repair", task["id"], json.dumps(task, ensure_ascii=False)),
            )
            created = True
    if on_task is not None:
        on_task(task)
    if queue is None and task["state"] in ACTIVE:
        return run(lib, task["id"])
    if created:
        try:
            queue.submit(run, lib, task["id"])
        except RuntimeError as error:
            _save(lib, task, state="failed", stage="任务未入队", failure_reason=str(error), unresolved=issues)
    return task


def recover(lib, queue):
    for task in reversed(lib.records("repair")):
        if task["state"] in ACTIVE:
            queue.submit(run, lib, task["id"])


def _save(lib, task, **changes):
    task.update(changes, updated=now())
    lib.save("repair", task["id"], task, replace=True)


def _inventory(folder):
    return {p.relative_to(folder).as_posix(): digest(p) for p in sorted(folder.rglob("*")) if p.is_file()}


def attempt_file(lib, key, name):
    task = lib.record("repair", key)
    expected = task.get("attempt_files", {}).get(name)
    if not expected:
        raise KeyError(name)
    root = lib.home / "repair-attempts" / key
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file() or digest(path) != expected:
        raise Conflict("尝试文件与任务记录的摘要不符")
    return path


def _stage_inputs(lib, parent, task, folder):
    step = folder / "source" / (parent.sha + ".step")
    assets = {k: v for k, v in parent.assets().items() if k != "model-preview.png"}
    copies = {folder / "parent" / name: path for name, path in assets.items()}
    copies[step] = parent.step
    pages = [f"parent/sheet-{i}.png" for i in range(1, len(parent.pages) + 1)]
    previous_id = task.get("retry_of")
    if previous_id:
        previous = lib.record("repair", previous_id)
        if previous["step_sha256"] != parent.sha or previous["drawing_binding"] != task["drawing_binding"]:
            raise Conflict("上一候选与当前模型或父图版不符")
        previous_files = previous.get("attempt_files", {})
        candidate = previous.get("candidate_directory", "drawing") + "/"
        if candidate + "model.json" in previous_files:
            docs = read(attempt_file(lib, previous_id, candidate + "model.json"))["documents"]
            names = [name for doc in docs for name in (doc["pdf"], doc["dxf"], *doc["pages"])]
            if names and all(candidate + name in previous_files for name in names):
                for name in names:
                    copies[folder / "previous" / name] = attempt_file(lib, previous_id, candidate + name)
                pages = ["previous/" + name for doc in docs for name in doc["pages"]]
        for name in ("visual.json", "geometry.json"):
            if name in previous_files:
                copies[folder / "previous" / name] = attempt_file(lib, previous_id, name)
    for destination, source in copies.items():
        if not destination.exists():
            atomic_bytes(destination, source.read_bytes())
        if digest(destination) != digest(source):
            raise Conflict("已保存的修图输入与父图版不符 " + destination.name)
    if digest(step) != task["step_sha256"]:
        raise Conflict("原始 STEP 摘要已变化")
    inputs = {
        "parent_revision": parent.id,
        "drawing_binding": task["drawing_binding"],
        "issues": task["issues"],
        "source": step.relative_to(folder).as_posix(),
        "files": {p.relative_to(folder).as_posix(): digest(p) for p in copies},
        "pages": pages,
        "previous_attempt": previous_id,
    }
    atomic_json(folder / "inputs.json", inputs)
    return inputs, step


def _plan(lib, task, root, inputs, step):
    path = root / "agent.json"
    if path.exists() and (previous := read(path)).get("finished"):
        return previous
    folder = root / "inputs"
    settings = agent_settings.public(lib.work)
    issues = "\n".join(f"{i}. {issue}" for i, issue in enumerate(task["issues"], 1))
    title_rule = "图号沿用原有图号。"
    if task["step_sha256"] == NEMA:
        title_rule += "Q01 母版的标题栏图号为 Q01-001。"
    prompt = (
        "你在修复一份实际退回的工程图。根据所附图页、原始 STEP 和退回项，"
        "为本机出图器选择操作，并用中文对每个问题给出具体修订指令。"
        "regenerate 按现行图框从 STEP 重新出图；spread 分开密集的尺寸；enlarge 放大详图并减少每页标注；"
        "remeasure 重新量取源件并补画能独立核验的特征，若仍缺定形尺寸请明确指出。"
        f"\n父图版 {task['parent_revision']}；任务 {task['id']}；新图版版本 {task['version']}。"
        "母版版本仅供版式参考。优先在同一视图内排好关联标注，能在 A4 上清晰打印的内容合并。" + title_rule + f"\n退回项\n{issues}"
    )
    if inputs.get("previous_attempt"):
        prompt += f"\n上次尝试 {inputs['previous_attempt']}。优先核对上次候选的逐页意见，保留已经修正的内容。"
    if settings["configured"]:
        transport = "原始 STEP 全文与逐页 PNG"
    else:
        transport = "只读工作目录内的原始 STEP、父图 DXF/PDF 及逐页 PNG"
        prompt += (
            f"\n请只读检查当前工作目录中的 {inputs['source']} 和 parent/ 下的父图。"
            "inputs.json 包含本次文件清单。所附图页按该清单 pages 列表排序。"
        )
    receipt = {
        "started": now(),
        "engine": "openai-api" if settings["configured"] else "codex-cli",
        "requested_model": settings["model"],
        "transport": transport,
        "prompt": prompt,
        "inputs": inputs,
        "state": "requested",
    }
    atomic_json(path, receipt)
    try:
        result = visual_review.codex_json(
            prompt, PLAN, [folder / p for p in inputs["pages"]], timeout=300,
            work=lib.work, workspace=folder, step=step
        )
        receipt["response"] = result
        if (
            result["action"] not in PLAN["properties"]["action"]["enum"]
            or not result["reason"].strip()
            or not result["issues"]
            or not all(i.strip() for i in result["issues"])
        ):
            raise ValueError("修图 Agent 未逐项返回可执行的修订指令")
        receipt["state"] = "received"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        receipt.update(state="failed", error=str(error))
    receipt["finished"] = now()
    atomic_json(path, receipt)
    return receipt


def _geometry(parent, step, stage, version, facts):
    current = read(stage / "numeric-review.json")
    reopened = check_documents(stage, facts, source=step)
    pages = [stage / p for doc in facts["documents"] for p in doc["pages"]]
    contour = compare(
        replace(
            parent,
            version=version,
            step=step,
            dxf=stage / "drawing.dxf",
            pdf=stage / "drawing.pdf",
            facts=stage / "model.json",
            pages=pages,
        )
    )
    issues = list(current["issues"]) + reopened["issues"] + contour.get("issues", [])
    if not contour["passed"]:
        issues.append("图纸可见轮廓与原始 STEP 不一致")
    report = current if facts.get("master") else reopened
    if not report["total"] or report["covered"] != report["total"]:
        issues.append(f"尺寸回读通过 {report['covered']} / {report['total']} 项")
    issues.extend(f"{r['label']}：{'、'.join(r['issues'])}" for r in report["rows"] if r["issues"])
    return {
        "covered": report["covered"],
        "total": report["total"],
        "rows": report["rows"],
        "source_sha256": digest(step),
        "contours": contour,
        "pages": len(pages),
        "issues": list(dict.fromkeys(issues)),
    }


def apply_layout_feedback(stage, facts, problems, work, progress=None):
    """Let the agent place text on the actual regenerated sheets, preserving feature geometry."""
    from ..sheets import render_native

    moves = []
    for drawing in facts["documents"]:
        native = ezdxf.readfile(stage / drawing["dxf"])
        changed = False
        for page, name in enumerate(drawing["pages"], 1):
            number = drawing["number"]
            relevant = [p for p in problems if f"{number} 第 {page} 页" in p]
            if not relevant and len(facts["documents"]) == 1 and len(drawing["pages"]) == 1:
                relevant = problems
            if not relevant:
                continue
            offset = (page - 1) * 310
            labels, editable = [], {}
            for row in drawing["annotations"]:
                if row["page"] != page:
                    continue
                entities = [native.entitydb.get(h) for h in row["handles"]]
                types = [e.dxftype() if e is not None else None for e in entities]
                if types == ["DIMENSION"]:
                    text = entities[0].get_geometry_block().query("MTEXT")
                    if not text:
                        continue
                    pos = text[0].dxf.insert
                elif types[:2] == ["LINE", "LINE"] and types[2:] and set(types[2:]) == {"TEXT"} and row["points"]:
                    pos = entities[2].dxf.insert
                else:
                    continue
                editable[row["id"]] = (row, entities, pos)
                labels.append(dict(id=row["id"], label=row["label"], value=row["display"],
                                   x=round(pos.x-offset, 2), y=round(pos.y, 2)))
            for view in drawing.get("views", []):
                if view["page"] == page and (handle := view.get("title_handle")):
                    title = native.entitydb[handle]
                    pos = title.dxf.insert
                    key = "title-" + handle
                    editable[key] = (None, [title], pos)
                    labels.append(dict(id=key, label="视图标题", value=title.dxf.text,
                                       x=round(pos.x - offset, 2), y=round(pos.y, 2)))
            if not labels:
                continue
            if progress:
                progress(number, page)
            prompt = (
                "根据附图与退回意见调整视图标题、尺寸文字或引出说明第一行的位置。坐标为横向 A4 纸面毫米，左下角为 (0,0)，"
                "内框为 (9,9) 至 (288,201)，右下方 (108,9) 至 (288,65) 是标题栏。"
                "只返回确实需要移动的标注和新的文字坐标，使文字避开轮廓、其他标注和剖切线。"
                "标注内容、被测特征、尺寸界线端点和引线起点保持不变。无法用移动文字解决的问题返回空列表。"
                f"\n当前图号 {number}，第 {page} 页。意见 {json.dumps(relevant, ensure_ascii=False)}"
                f"\n可移动标注 {json.dumps(labels, ensure_ascii=False)}"
            )
            response = visual_review.codex_json(prompt, LAYOUT, [stage / name], work=work)
            used = set()
            for move in response["moves"]:
                key, x, y = move["annotation"], move["x"], move["y"]
                if (move["document"] != number or key not in editable or key in used
                        or not 9 < x < 288 or not 9 < y < 201 or (x >= 108 and y <= 65)):
                    raise ValueError(f"{number} 第 {page} 页返回的标注位置无效")
                used.add(key)
                row, entities, pos = editable[key]
                dx, dy = offset + x - pos.x, y - pos.y
                if math.hypot(dx, dy) < 0.2:
                    continue
                if row is None:
                    entities[0].translate(dx, dy, 0)
                elif entities[0].dxftype() == "DIMENSION":
                    dimension = entities[0].override()
                    dimension.set_location((offset + x, y), leader=False)
                    dimension.render()
                else:
                    leader, landing, *texts = entities
                    leader.dxf.end = leader.dxf.end + (dx, dy, 0)
                    landing.translate(dx, dy, 0)
                    for entity in texts:
                        entity.translate(dx, dy, 0)
                    row["points"][1] = list(leader.dxf.end)[:2]
                moves.append(dict(move, page=page, before=[pos.x-offset, pos.y]))
                changed = True
        if changed:
            native.saveas(stage / drawing["dxf"])
            render_native(stage / drawing["dxf"], stage / drawing["pdf"], drawing["sheets"])
    if moves:
        visual_review.render_pages(stage, facts["documents"])
    return moves


def _verify_candidate(lib, parent, task, root, step, stage):
    manifest = check_drawing(stage, parent.sha)
    facts = read(stage / "model.json")
    _save(lib, task, state="verifying", stage="从源 STEP 复测并回读候选 DXF", candidate_directory=stage.name)
    geometry = _geometry(parent, step, stage, task["version"], facts)
    atomic_json(root / "geometry.json", geometry)
    summary = {k: geometry[k] for k in ("covered", "total", "pages", "issues", "source_sha256")}
    _save(lib, task, geometry=summary)
    if geometry["issues"]:
        _save(lib, task, visual={"state": "skipped", "reason": "几何核验未通过"})
        return None, geometry["issues"]
    manifest.update(parent=parent.id, version=task["version"], repair_task=task["id"],
                    note="本机 Agent 修图并复核　" + task["id"])
    atomic_json(stage / "manifest.json", manifest)
    key = f"P-{parent.sha[:12]}-{digest(stage / 'manifest.json')[:12]}"
    _save(lib, task, stage="逐页复核最终 PDF 与 PNG", pages_done=0, pages_total=summary["pages"])
    from ..auto_review import review_revision

    def page_progress(_phase, message, done, total):
        _save(lib, task, stage="修订图复核　" + message, pages_done=done, pages_total=total)
    try:
        review = lib.record("ai-review", key)
    except KeyError:
        review = {}
    if review.get("state") not in {"approved", "returned"}:
        review = review_revision(lib, stage, key, parent.sha, task["profile"], repair_task=task, progress=page_progress)
    atomic_json(root / "visual.json", review)
    _save(lib, task, visual={k: review[k] for k in ("state", "engine", "started", "finished", "reason") if k in review})
    return key, visual_review.receipt_issues(review, stage, key, parent.sha, facts["documents"])


def _layout_revision(lib, task, root, parent, step, problems):
    target = root / "revised-drawing"
    if target.is_dir():
        return target  # Renamed only after a complete render, numerical check and manifest.
    originals = root / "drawing"
    facts = read(originals / "model.json")
    if facts.get("master") or not problems:
        return None
    for name in ("geometry.json", "visual.json"):
        if (root / name).is_file():
            atomic_bytes(root / ("initial-" + name), (root / name).read_bytes())
    def progress(number, page):
        _save(lib, task, state="repairing", stage=f"Agent 正在调整 {number} 第 {page} 页标注")
    with TemporaryDirectory(dir=root) as tmp:
        candidate = Path(tmp) / "drawing"
        shutil.copytree(originals, candidate)
        moves = apply_layout_feedback(candidate, facts, problems, lib.work, progress)
        if not moves:
            return None
        atomic_json(candidate / "model.json", facts)
        numeric = check_documents(candidate, facts, source=step)
        for body in [facts, *[d["facts"] for d in facts.get("assembly", {}).get("definitions", [])]]:
            if body.get("unbound_surfaces"):
                numeric["issues"].append("曲面缺少定形尺寸　" + "、".join(body["unbound_surfaces"]))
        atomic_json(candidate / "numeric-review.json", numeric)
        manifest = read(candidate / "manifest.json")
        for name in manifest["files"]:
            path = candidate / name
            manifest["files"][name] = dict(sha256=digest(path), bytes=path.stat().st_size)
        atomic_json(candidate / "manifest.json", manifest)
        check_drawing(candidate, parent.sha)
        atomic_json(root / "layout-edits.json", dict(issues=problems, moves=moves))
        candidate.rename(target)
    return target


def _execute(lib, task, root):
    parent = lib.resolve(task["parent_revision"])
    if inspect(parent)["binding"] != task["drawing_binding"] or digest(parent.step) != task["step_sha256"]:
        raise Conflict("退回图版或源 STEP 已变化，请从当前版本重新发起")
    if task["state"] != "queued":
        task.setdefault("resumed", []).append(now())
    if not task.get("version"):
        task["version"] = (
            f"{max(int(r.version) for r in lib.revisions().values() if r.sha == parent.sha) + 1:02d}"
        )
    _save(lib, task, state="repairing", stage="向本机 Agent 交付父图、原始 STEP 与退回项")
    inputs, step = _stage_inputs(lib, parent, task, root / "inputs")
    plan = _plan(lib, task, root, inputs, step)
    action = plan.get("response", {}).get("action") if plan["state"] == "received" else None
    profile = {"regenerate": 0, "spread": max(1, task["attempt"]), "enlarge": 2}.get(action, task["attempt"])
    _save(lib, task, agent=plan, profile=profile, stage="按原始 STEP 重生成候选图纸")
    stage = root / "drawing"
    if not (stage / "manifest.json").is_file():
        if stage.exists():
            stage.rename(root / ("interrupted-drawing-" + uuid4().hex[:8]))
        stage.mkdir()
        result = worker([step, stage, profile, parent.name, task["version"]], 240)
        if result.returncode:
            raise ValueError(
                result.stderr.strip()[-1800:] or result.stdout.strip()[-1800:] or "本机出图进程失败"
            )
    if (root / "revised-drawing").is_dir():
        stage = root / "revised-drawing"
    key, problems = _verify_candidate(lib, parent, task, root, step, stage)
    if problems and plan["state"] == "received" and stage.name == "drawing":
        if revised := _layout_revision(lib, task, root, parent, step, problems):
            stage = revised
            key, problems = _verify_candidate(lib, parent, task, root, step, stage)
    if plan["state"] != "received":
        problems = [plan["error"], *problems]
    if problems:
        _save(
            lib,
            task,
            state="failed",
            stage="修图未通过复核",
            failure_reason="；".join(problems),
            unresolved=list(dict.fromkeys(task["issues"] + problems)),
            attempt_files=_inventory(root),
        )
        return
    manifest = check_drawing(stage, parent.sha)
    sha = digest(stage / "manifest.json")
    facts = read(stage / "model.json")
    target = lib.home / "revisions" / key
    target.parent.mkdir(exist_ok=True)
    if not target.is_dir():
        with TemporaryDirectory(dir=target.parent) as tmp:
            candidate = Path(tmp) / "drawing"
            shutil.copytree(stage, candidate)
            check_drawing(candidate, parent.sha)
            candidate.rename(target)
    if digest(target / "manifest.json") != sha:
        raise Conflict("子图版清单摘要冲突")
    check_drawing(target, parent.sha)
    pages = [p for d in facts["documents"] for p in d["pages"]]
    child = {
        "id": key,
        "parent": parent.id,
        "version": task["version"],
        "note": manifest["note"],
        "benchmark": True,
        "created": now(),
        "pages": pages,
        "manifest_sha256": sha,
    }
    task.update(
        state="completed",
        stage="完成几何核验与逐页复核",
        revision=key,
        result=task["geometry"],
        unresolved=[],
        attempt_files=_inventory(root),
        updated=now(),
    )
    # A restart after the atomic directory rename can finish this transaction using the same staged bytes.
    with lib.db() as db:
        db.execute(
            "INSERT OR IGNORE INTO records VALUES (?,?,?)",
            ("revision", key, json.dumps(child, ensure_ascii=False)),
        )
        db.execute(
            "UPDATE records SET body=? WHERE kind='repair' AND id=?",
            (json.dumps(task, ensure_ascii=False), task["id"]),
        )


def run(lib, task_id):
    root = lib.home / "repair-attempts" / task_id
    with ExitStack() as stack:
        try:
            stack.enter_context(writer(lib.home / "repair-locks" / task_id))
        except ValueError:
            return lib.record("repair", task_id)
        task = lib.record("repair", task_id)
        if task["state"] in ACTIVE:
            root.mkdir(parents=True, exist_ok=True)
            try:
                _execute(lib, task, root)
            except Exception as error:  # noqa: BLE001 -- persist terminal outcomes for background jobs
                _save(
                    lib,
                    task,
                    state="failed",
                    stage="修图未完成",
                    failure_reason=str(error),
                    unresolved=list(dict.fromkeys(task["issues"] + [str(error)])),
                    attempt_files=_inventory(root),
                )
    return lib.record("repair", task_id)
