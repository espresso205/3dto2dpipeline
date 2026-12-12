"""Read upstream conversion verdicts and retain visual review for historical drawings."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import sys

from .storage import check_drawing, digest, drawing_path
from .visual_review import review
from .workbench.library import read, fingerprint


def revision_id(folder):
    manifest = read(folder / "manifest.json")
    return f"P-{manifest['source_sha256'][:12]}-{digest(folder / 'manifest.json')[:12]}"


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


def audit_one(root, sha):
    folder = root / drawing_path(sha)
    try:
        check_drawing(folder, sha)
        report_path = folder / "upstream-review.json"
        report = read(report_path)
        return dict(sha=sha, revision=revision_id(folder), state=report["status"],
                    mechanical_checks_passed=report["mechanical_checks_passed"],
                    manufacturing_release=report["manufacturing_release"], report=str(report_path))
    except (OSError, ValueError, KeyError) as error:
        return dict(sha=sha, state="pending", reason=str(error))


def review_batch(root, items, workers):
    if not items:
        return []
    results = [None] * len(items)
    with ThreadPoolExecutor(max_workers=min(len(items), workers)) as pool:
        jobs = {pool.submit(audit_one, root, sha): i for i, sha in enumerate(items)}
        for done, future in enumerate(as_completed(jobs), 1):
            entry = future.result()
            results[jobs[future]] = entry
            print(f"[review {done}/{len(items)}] {entry['state']}  {entry.get('revision', entry['sha'])}",
                  file=sys.stderr, flush=True)
    return results


def interrupted(lib):
    return [m["sha"] for m in lib.inventory()["models"] if m["status"] == "converted"
            and not (lib.work / drawing_path(m["sha"]) / "upstream-review.json").is_file()]
