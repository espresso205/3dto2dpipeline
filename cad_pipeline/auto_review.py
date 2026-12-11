"""Idempotent visual review and bounded layout repair, independent from conversion timeouts."""

from concurrent.futures import ThreadPoolExecutor
import subprocess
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


def review_revision(lib, folder, key, sha, attempt):
    manifest = check_drawing(folder, sha)
    facts = read(folder / "model.json")
    numeric = read(folder / "numeric-review.json")
    issues = numeric["issues"] + [r["label"] for r in numeric["rows"] if r["issues"]]
    inventory = {
        d["number"]: dict(
            pages=len(d["pages"]),
            features=[a["display"] for a in d["annotations"]],
            drawings=[x["number"] for x in facts["documents"]],
        )
        for d in facts["documents"]
    }
    result = review(folder, facts["documents"], inventory, issues,work=lib.work)
    entry = dict(
        result,
        revision=key,
        sha=sha,
        attempt=attempt,
        manifest_sha256=digest(folder / "manifest.json"),
        numeric_sha256=manifest["files"]["numeric-review.json"]["sha256"],
    )
    lib.save("ai-event", fingerprint(entry), entry, replace=True)
    lib.save("ai-review", key, entry, replace=True)
    return entry


def audit_one(root, sha, timeout=240):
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
                    entry = review_revision(lib, folder, key, sha, attempt)
                radial_repair = attempt == 0 and entry.get("issues") == [
                    "源件存在尚缺少独立定形尺寸的曲面 · GeomAbs_Torus"
                ]
                if attempt < 2 and directory(root, sha, attempt + 1).is_dir():
                    continue
                if (
                    entry["state"] != "returned"
                    or (entry.get("repair") not in {"spread", "enlarge"} and not radial_repair)
                    or attempt == 2
                ):
                    return dict(
                        sha=sha,
                        revision=key,
                        state=entry["state"],
                        attempt=attempt,
                        reason=entry.get("reason", ""),
                    )
    except (OSError, RuntimeError, ValueError, TimeoutError, subprocess.SubprocessError) as error:
        return dict(sha=sha, state="pending", reason=str(error))


def review_batch(root, items, workers):
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(len(items), workers)) as pool:
        results = list(pool.map(lambda sha: audit_one(root, sha), items))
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
