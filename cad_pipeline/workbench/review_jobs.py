"""User-requested, revision-bound visual reviews of the delivered drawing pages."""

import json
import shutil
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .. import visual_review
from ..auto_review import benchmark_receipt, record_receipt
from ..storage import digest, now, writer
from .catalogue import documents
from .inspection import geometry_issues, inspect
from .releases import Conflict, status
from . import repair

ACTIVE = {"queued", "running"}


def _save_active(lib, job):
    with lib.db() as db:
        db.execute("""UPDATE records SET body=? WHERE kind='ai-review-job' AND id=?
                   AND json_extract(body,'$.id')=? AND json_extract(body,'$.state') IN ('running','queued')""",
                   (json.dumps(job, ensure_ascii=False), job["revision"], job["id"]))


def _repair_progress(job, task):
    job.update(stage=task["stage"], repair_task=task["id"], updated=task["updated"])
    if "pages_total" in task:
        job.update(pages_done=task.get("pages_done", 0), pages_total=task["pages_total"])
    if task.get("upstream_status"):
        job.update(state=task["upstream_status"], result_revision=task["upstream_revision"], stage=task["stage"],
                   reason=task.get("failure_reason") or task["stage"], finished=task["updated"])
    elif task["state"] == "completed":
        job.update(state="approved", result_revision=task["revision"], stage="修订图已通过复核",
                   finished=task["updated"])
    elif task["state"] == "failed":
        job.update(state="returned", reason=task.get("failure_reason", ""), stage="修图未通过复核，已留在处理区",
                   finished=task["updated"])


def _upstream_result(rev):
    report = rev.upstream_report()
    return dict(revision=rev.id, state=report["status"], mechanical_checks_passed=report["mechanical_checks_passed"],
                manufacturing_release=report["manufacturing_release"], uncovered_checks=report["uncovered_checks"],
                report=f"/v1/drawings/{rev.id}/assets/upstream-review.json")


def latest(lib, key):
    rev = lib.resolve(key)
    if rev.upstream_manifest:
        return _upstream_result(rev)
    try:
        job = lib.record("ai-review-job", key)
    except KeyError:
        return {"revision": key, "state": "idle"}
    if job.get("phase") == "repair" and job["state"] in ACTIVE and job.get("repair_task"):
        task = lib.record("repair", job["repair_task"])
        _repair_progress(job, task)
        if job["state"] not in ACTIVE:
            _save_active(lib, job)
    return job


def request(lib, rev, queue):
    if rev.upstream_manifest:
        return _upstream_result(rev)
    if not rev.pdf:
        raise ValueError("此图版缺少可送审的最终 PDF")
    binding = inspect(rev)["binding"]
    with lib.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT body FROM records WHERE kind='ai-review-job' AND id=?", (rev.id,)).fetchone()
        if row:
            previous = json.loads(row[0])
            if previous["state"] in ACTIVE:
                if previous["binding"] != binding:
                    raise Conflict("当前审图任务的图版依据已变化")
                return previous
        job = dict(id="review-" + uuid4().hex[:16], revision=rev.id, binding=binding,
                   state="queued", phase="queued", pages_done=0, pages_total=len(rev.pages),
                   stage="已排队，等待审图", created=now())
        db.execute("INSERT OR REPLACE INTO records VALUES ('ai-review-job', ?, ?)",
                   (rev.id, json.dumps(job, ensure_ascii=False)))
    if queue is None:
        run(lib, rev.id, job["id"])
        return latest(lib, rev.id)
    try:
        queue.submit(run, lib, rev.id, job["id"])
    except RuntimeError as error:
        job.update(state="failed", reason=str(error), finished=now())
        lib.save("ai-review-job", rev.id, job, replace=True)
    return job


def recover(lib, queue):
    for job in reversed(lib.records("ai-review-job")):
        if job["state"] in ACTIVE:
            queue.submit(run, lib, job["revision"], job["id"])


def _legacy_receipt(work, rev, audit, issues, progress):
    docs = documents(rev)
    with TemporaryDirectory(prefix="cad-review-pages-") as tmp:
        folder = Path(tmp)
        doc, = docs
        shutil.copyfile(rev.pdf, folder / doc["pdf"])
        visual_review.render_pages(folder, docs)
        if len(doc["pages"]) != len(rev.pages):
            issues.append("最终 PDF 页数与图版附件不符")
        inventory = {doc["number"]: {"features": [
            {"label": row["label"], "expected": row["expected"]} for row in audit["rows"]
        ]}}
        receipt = visual_review.review(folder, docs, inventory, issues, work=work, review_all_pages=True,
                                       progress=progress)
    return dict(receipt, revision=rev.id, sha=rev.sha)


def run(lib, key, job_id):
    # Only one service may consume a job, including while another service is restarting.
    with ExitStack() as stack:
        try:
            stack.enter_context(writer(lib.home / "manual-review-locks" / job_id))
        except ValueError:
            return
        job = latest(lib, key)
        if job.get("id") != job_id or job["state"] not in ACTIVE:
            return
        if job.get("phase") == "repair" and job.get("repair_task"):
            _repair_progress(job, repair.run(lib, job["repair_task"]))
            _save_active(lib, job)
            return
        def progress(phase, stage, done, total):
            job.update(phase=phase, stage=stage, pages_done=done, pages_total=total, updated=now())
            _save_active(lib, job)

        job.update(state="running", started=job.get("started") or now())
        progress("geometry", "比对原始 STEP、图纸轮廓与尺寸", 0, job.get("pages_total", 0))
        receipt = None
        try:
            rev = lib.resolve(key)
            audit = inspect(rev)
            if audit["binding"] != job["binding"]:
                raise Conflict("送审图版已变化")
            issues = geometry_issues(rev, audit)
            if rev.benchmark:
                entry = benchmark_receipt(lib.work, rev.dxf.parent, key, rev.sha,
                                          audit["facts"].get("repair", 0), geometry=issues, progress=progress)
            else:
                entry = _legacy_receipt(lib.work, rev, audit, issues, progress)
                if entry["documents"] and entry["documents"][0]["pdf_sha256"] != digest(rev.pdf):
                    raise Conflict("送审期间最终 PDF 已变化")
            if inspect(rev)["binding"] != job["binding"]:
                raise Conflict("送审期间图版依据已变化")
            receipt = dict(entry, binding=job["binding"], job_id=job_id)
            if receipt["state"] == "pending":
                raise ValueError(receipt["reason"])
            with lib.db() as db:
                record_receipt(db, receipt)
            job["pages"] = len(receipt["pages"])
            if receipt["state"] == "returned" and status(lib, rev, audit) == "returned":
                progress("repair", "图纸已退回，正在自动修图并复核", job["pages"], len(rev.pages))
                previous = repair.tasks_for(lib, key)
                retry = previous[0]["id"] if previous and previous[0]["state"] == "failed" else None
                def bind_task(task):
                    job.update(repair_task=task["id"], stage=task["stage"], pages_done=0, pages_total=0)
                    _save_active(lib, job)
                task = repair.request(lib, key, queue=None, retry_of=retry, on_task=bind_task)
                _repair_progress(job, task)
                if job["state"] in ACTIVE:
                    return
            else:
                job.update(state=receipt["state"], stage="图纸审核完成")
        except Exception as error:  # Surface background failures and allow an explicit retry.
            job.update(state="failed", reason=str(error)[:1000])
        job["finished"] = now()
        with lib.db() as db:
            if receipt is not None and receipt["state"] == "pending":
                record_receipt(db, receipt, publish=False)
            db.execute("""UPDATE records SET body=? WHERE kind='ai-review-job' AND id=?
                       AND json_extract(body,'$.id')=?""", (json.dumps(job, ensure_ascii=False), key, job_id))
