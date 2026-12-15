"""Track repair requests and publish the stock converter's evidence for historical revisions."""

import json
import math
from contextlib import ExitStack
from uuid import uuid4

import ezdxf

from .. import visual_review
from ..storage import atomic_bytes, atomic_json, digest, now, writer
from .inspection import inspect
from .library import read
from .releases import Conflict, status
from .revisions import generate_upstream, register_upstream

ACTIVE = {"queued", "repairing", "verifying"}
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
    if rev.upstream_manifest:
        raise Conflict("此图版的修订需要通过上游制图流程发布")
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
                "stage": "等待上游出图",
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


def _execute(lib, task, root):
    parent = lib.resolve(task["parent_revision"])
    if parent.upstream_manifest:
        raise Conflict("此图版的修订需要通过上游制图流程发布")
    if inspect(parent)["binding"] != task["drawing_binding"] or digest(parent.step) != task["step_sha256"]:
        raise Conflict("退回图版或源 STEP 已变化，请从当前版本重新发起")
    if task["state"] != "queued":
        task.setdefault("resumed", []).append(now())
    if not task.get("version"):
        task["version"] = (
            f"{max(int(r.version) for r in lib.revisions().values() if r.sha == parent.sha) + 1:02d}"
        )
    _save(lib, task, state="repairing", stage="正在运行上游出图与审查")
    _stage_inputs(lib, parent, task, root / "inputs")
    # Keep incomplete attempts in place: their original receipts can contain absolute paths.
    candidate = task.get("candidate_directory", "drawing")
    stage = root / candidate
    manifest = stage / "manifest.json"
    from .. import UPSTREAM_PREFIXES
    if stage.exists() and (not manifest.is_file() or not read(manifest).get("recipe", "").startswith(UPSTREAM_PREFIXES)):
        candidate = "drawing-" + uuid4().hex[:8]
        stage = root / candidate
    _save(lib, task, candidate_directory=candidate)
    key, report = generate_upstream(lib, parent, stage, task["version"])
    register_upstream(lib, parent, stage, key, task["version"], "上游重新出图")
    findings = ["　".join(filter(None, (issue["code"], issue.get("file"), issue["message"])))
                for issue in report["issues"]]
    if not findings:
        findings = list(report["uncovered_checks"])
    verdict = report["status"]
    state, message = {
        "needs_revision": ("failed", "候选图需修订"),
        "mechanical_checks_passed": ("pending_review", "已出图，等待人工工程复核"),
        "needs_input": ("needs_input", "已出图，等待补充输入"),
    }[verdict]
    _save(lib, task, state=state, stage=message + "　" + verdict,
          upstream_revision=key, upstream_status=verdict,
          failure_reason="　".join([verdict, *findings]) if state == "failed" else "",
          unresolved=list(dict.fromkeys([*task["issues"], *findings])),
          attempt_files=_inventory(root))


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
