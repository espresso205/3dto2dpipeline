"""Idempotent visual review and bounded layout repair, independent from conversion timeouts."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from . import RECIPE
from .batch import worker
from .storage import check_drawing, digest, drawing_path, model_path, writer
from .visual_review import review
from .workbench.library import Library, read, fingerprint


def revision_id(folder):
    manifest = read(folder / "manifest.json")
    return f"P-{manifest['source_sha256'][:12]}-{digest(folder / 'manifest.json')[:12]}"


def directory(root, sha, attempt):
    return (
        root / drawing_path(sha) if attempt == 0 else root / "drawings" / f"{RECIPE}-repair-{attempt}" / sha
    )


def benchmark_receipt(work, folder, key, sha, attempt, repair_task=None, *, geometry=None, progress=None):
    manifest = check_drawing(folder, sha, read(folder / "manifest.json")["recipe"])
    facts = read(folder / "model.json")
    numeric = read(folder / "numeric-review.json")
    issues = numeric["issues"] + [r["label"] for r in numeric["rows"] if r["issues"]]
    if geometry is not None:
        issues = list(dict.fromkeys(issues + geometry))
    documents = facts["documents"]
    inventory = {d["number"]: {"by_page": {}} for d in documents}
    for row in numeric["rows"]:
        number = row.get("document") or documents[0]["number"]
        pages = {row["page"]} if row.get("page") else {m["page"] for m in row.get("marks", [])}
        feature = {"label": row["label"], "drawing": row.get("display")}
        if (reference := row.get("source_values")) is not None:
            feature["step"] = reference
        for page in pages:
            inventory[number]["by_page"].setdefault(page, []).append(feature)
    repair_context = None
    if repair_task:
        repair_context = dict(parent=repair_task["parent_revision"], task=repair_task["id"],
                              issues=repair_task["issues"], source_sha256=sha,
                              plan=repair_task.get("agent", {}).get("response"),
                              target_version=repair_task.get("version"), profile=repair_task.get("profile"),
                              delivered_titles=[
                                  {"number": s.get("fields", {}).get("NUMBER", d["number"]),
                                   "sheet": s["layout"]}
                                  for d in facts["documents"] for s in d["sheets"]
                              ],
                              geometry=dict(covered=numeric["covered"], total=numeric["total"],
                                            issues=numeric["issues"]))
    result = review(folder, facts["documents"], inventory, issues, work=work, repair_context=repair_context,
                    review_all_pages=geometry is not None, progress=progress)
    return dict(
        result,
        revision=key,
        sha=sha,
        attempt=attempt,
        manifest_sha256=digest(folder / "manifest.json"),
        numeric_sha256=manifest["files"]["numeric-review.json"]["sha256"],
    )


def record_receipt(db, entry, *, publish=True):
    body = json.dumps(entry, ensure_ascii=False)
    db.execute("INSERT OR REPLACE INTO records VALUES ('ai-event', ?, ?)", (fingerprint(entry), body))
    if publish:
        db.execute("INSERT OR REPLACE INTO records VALUES ('ai-review', ?, ?)", (entry["revision"], body))


def review_revision(lib, folder, key, sha, attempt, repair_task=None, *, progress=None):
    entry = benchmark_receipt(lib.work, folder, key, sha, attempt, repair_task, progress=progress)
    with lib.db() as db:
        record_receipt(db, entry)
    return entry


def audit_one(root, sha, timeout=240, *, retry_returned=False):
    lib = Library(root)
    target = lib.home / "review-locks" / sha
    try:
        with writer(target):
            for attempt in range(3):
                folder = directory(root, sha, attempt)
                if not folder.exists():
                    folder.parent.mkdir(parents=True, exist_ok=True)
                    with TemporaryDirectory(dir=folder.parent) as tmp:
                        stage = Path(tmp) / "drawing"
                        stage.mkdir()
                        proc = worker([root / model_path(sha), stage, attempt], timeout)
                        if proc.returncode:
                            raise ValueError(proc.stderr[-1000:])
                        check_drawing(stage, sha)
                        stage.rename(folder)
                key = revision_id(folder)
                check_drawing(folder, sha)
                try:
                    entry = lib.record("ai-review", key)
                except KeyError:
                    entry = {}
                stale_visual = (
                    entry.get("state") == "returned"
                    and entry.get("review_protocol") != "pdf-visual/2"
                    and any(len(d["pages"]) > 4 for d in entry.get("documents", []))
                )
                if entry.get("state") not in {"returned", "approved"} or stale_visual:
                    from .workbench import review_jobs
                    task = review_jobs.request(lib, lib.resolve(key), queue=None)
                    return dict(sha=sha, revision=task.get("result_revision", key),
                                review_task=task["id"], repair_task=task.get("repair_task"),
                                state="pending" if task["state"] == "failed" else task["state"],
                                job_state=task["state"], reason=task.get("reason", ""), attempt=attempt)
                if attempt < 2 and directory(root, sha, attempt + 1).is_dir():
                    continue
                from .workbench.repair import request, tasks_for
                if entry["state"] == "returned":
                    previous = tasks_for(lib, key) if retry_returned else []
                    retry_id = previous[0]["id"] if previous and previous[0]["state"] == "failed" else None
                    task = request(lib, key, queue=None, retry_of=retry_id)
                    state = {"completed": "approved", "failed": "returned"}.get(task["state"], task["state"])
                    return dict(sha=sha, revision=task.get("revision", key), repair_task=task["id"], state=state,
                                attempt=task["attempt"], reason=task.get("failure_reason", ""))
                return dict(sha=sha, revision=key, state=entry["state"], attempt=attempt, reason=entry.get("reason", ""))
    except (OSError, RuntimeError, ValueError, TimeoutError, subprocess.SubprocessError) as error:
        return dict(sha=sha, state="pending", reason=str(error))


def review_batch(root, items, workers, *, retry_returned=False):
    if not items:
        return []
    results = [None] * len(items)
    with ThreadPoolExecutor(max_workers=min(len(items), workers)) as pool:
        jobs = {pool.submit(audit_one, root, sha, retry_returned=retry_returned): i for i, sha in enumerate(items)}
        for done, future in enumerate(as_completed(jobs), 1):
            entry = future.result()
            results[jobs[future]] = entry
            print(f"[review {done}/{len(items)}] {entry['state']}  {entry.get('revision', entry['sha'])}",
                  file=sys.stderr, flush=True)
    return results


def interrupted(lib):
    states={r["revision"]:r["state"] for r in lib.records("ai-review")}
    missing=[]
    for model in lib.inventory()["models"]:
        if model["status"]!="converted":
            continue
        sha=model["sha"]
        newest=next((folder for attempt in (2,1,0) if (folder:=directory(lib.work,sha,attempt)).is_dir()),None)
        if newest and states.get(revision_id(newest)) not in {"approved","returned"}:
            missing.append(sha)
    return missing
