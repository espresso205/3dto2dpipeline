"""Acquisition budgets, durable per-item outcomes and isolated drawing jobs."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from urllib.parse import quote

from . import PROJECT_URL, RECIPE
from .sources import DEFAULT_PREFIX, DEFAULT_REPO, GitHub, RateLimited, local_bytes, local_files
from .storage import atomic_bytes, atomic_json, catalog, check_drawing, digest, drawing_path, model_path, now, pending


ROOT = Path(__file__).resolve().parents[1]


def acquire(db, root, item, download, limit):
    if item.size < 1 or item.size > limit:
        return "skipped", None, f"File size {item.size} is outside 1..{limit} bytes"
    if item.blob:
        cached = db.execute("SELECT sha FROM sources WHERE blob=? AND sha IS NOT NULL LIMIT 1",
                            (item.blob,)).fetchone()
        if cached:
            path = root / model_path(cached[0])
            if path.is_file() and path.stat().st_size == item.size and digest(path) == cached[0]:
                return "reused", cached[0], None
    data = download(item, limit)
    if len(data) != item.size:
        raise ValueError(f"Expected {item.size} bytes, received {len(data)}")
    if item.blob:
        git_sha = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        if git_sha != item.blob:
            raise ValueError("Downloaded bytes differ from Git tree blob")
    if not data[:4096].lstrip(b"\xef\xbb\xbf \r\n\t").upper().startswith(b"ISO-10303-21;"):
        return "skipped", None, "Missing ISO-10303-21 header (not a STEP exchange file)"
    sha = hashlib.sha256(data).hexdigest()
    path = root / model_path(sha)
    if path.is_file() and digest(path) == sha:
        return "reused", sha, None
    atomic_bytes(path, data)
    return "fetched", sha, None


def fetch(db, root, args, report):
    if args.local_dir:
        items = local_files(args.local_dir, root)
        def download(item, limit):
            return local_bytes(args.local_dir, item, limit)
    else:
        repo = args.repo or DEFAULT_REPO
        prefix = args.prefix if args.prefix is not None else (DEFAULT_PREFIX if repo == DEFAULT_REPO else "")
        source = GitHub(repo, args.network_timeout, args.retries)
        items = source.files(args.ref, prefix, root / "trees")
        download = source.download
    counted = 0
    for item in items:
        previous = db.execute("SELECT status FROM sources WHERE origin=? AND revision=? AND path=?",
                              item.key).fetchone()
        if previous and previous[0] != "deferred" and not (args.retry_failed and previous[0] in {"failed", "skipped"}):
            continue
        stop = False
        try:
            status, sha, detail = acquire(db, root, item, download, args.max_mib * 1024 * 1024)
        except (OSError, ValueError, HTTPException, RateLimited) as error:
            stop = isinstance(error, RateLimited)
            status, sha, detail = "deferred" if stop else "failed", None, str(error)
        stamp = now()
        new = False
        with db:
            if sha:
                change = db.execute("INSERT OR IGNORE INTO models VALUES (?,?,?)", (sha, item.size, stamp))
                new = change.rowcount == 1
            db.execute("INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?,?,?,?,?)",
                       (*item.key, item.size, item.blob, sha, status, detail, stamp))
        report.append(dict(origin=item.origin, revision=item.revision, path=item.path,
                           status=status, sha=sha, new_model=new, detail=detail))
        counted += int(new) if args.fill else 1
        print(f"[fetch {counted}/{args.fetch_count}] {status}  {item.path}", file=sys.stderr)
        if stop or counted >= args.fetch_count:
            break


def worker(args, timeout):
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "cad_pipeline.worker", *map(str, args)],
                          cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


def convert_one(root, sha, timeout):
    final = root / drawing_path(sha)
    try:
        if final.exists():
            check_drawing(final, sha)  # previous run may have exited just before DB commit
        else:
            final.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=final.parent, prefix=".job-") as temp:
                staging = Path(temp) / "drawing"
                staging.mkdir()
                result = worker([root / model_path(sha), staging], timeout)
                if result.returncode:
                    detail = result.stderr.strip() or result.stdout.strip() or f"worker exit {result.returncode}"
                    return ("rejected" if result.returncode == 3 else "failed"), detail[-1600:]
                check_drawing(staging, sha)
                staging.rename(final)
        return "converted", None
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        return "failed", str(error)


def convert(db, root, args, report):
    queue = pending(db, -1 if args.fill else args.convert_count, args.retry_failed)
    if not queue:
        return
    ready = worker(["--check"], 90)
    if ready.returncode:
        raise RuntimeError("Drawing dependencies unavailable. Install case_tools/requirements.txt.\n" +
                           ready.stderr.strip()[-1000:])
    remaining = args.convert_count
    offset = 0
    def timed(sha):
        started=time.monotonic()
        status,detail=convert_one(root,sha,args.part_timeout)
        return status,detail,round(time.monotonic()-started,3)
    with ThreadPoolExecutor(max_workers=min(args.workers, remaining, len(queue))) as pool:
        while remaining and offset < len(queue):
            group = queue[offset:offset+remaining]
            offset += len(group)
            jobs = {pool.submit(timed,sha): sha for sha in group}
            for job in as_completed(jobs):
                sha = jobs[job]
                status, detail, seconds = job.result()
                with db:
                    db.execute("INSERT OR REPLACE INTO drawings VALUES (?,?,?,?,?)",
                               (sha, RECIPE, status, detail, now()))
                report.append(dict(sha=sha, status=status, detail=detail,seconds=seconds))
                if not args.fill or status == "converted":
                    remaining -= 1
                print(f"[convert {args.convert_count-remaining}/{args.convert_count}] {status}  {sha[:12]}"
                      + (f"  {detail.splitlines()[-1]}" if detail else ""), file=sys.stderr)


def verify(db, root):
    issues = []
    snapshot = catalog(db)
    for model in snapshot["models"]:
        try:
            if digest(root / model["step"]) != model["sha"]:
                raise ValueError(f"STEP digest mismatch at {model['step']}")
            if model["status"] == "converted":
                check_drawing(root / drawing_path(model["sha"]), model["sha"])
        except (OSError, ValueError, KeyError) as error:
            issues.append({"sha": model["sha"], "error": str(error)})
    return {"models_checked": len(snapshot["models"]), "issues": issues}


def export_dataset(db, root, destination, selected, credits_path=None):
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"Choose a new dataset directory: {destination}")
    inventory = catalog(db)
    models = [m for m in inventory["models"] if m["status"] == "converted" and
              (not selected or m["sha"] in selected)]
    if not models or set(selected) - {m["sha"] for m in models}:
        raise ValueError("Select hashes of converted models. Use status --details to see the catalog.")
    if credits_path is None:
        bundled = ROOT/"data"/"attribution.json"
        credits = json.loads(bundled.read_bytes()) if bundled.is_file() else {}
    else:
        credits = json.loads(credits_path.read_bytes())
    if not isinstance(credits, dict):
        raise ValueError("Expected attribution JSON keyed by source SHA-256")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "dataset"
        stage.mkdir()
        members = []
        for m in models:
            sha = m["sha"]
            target = stage / sha
            target.mkdir()
            step = target / "source.step"
            shutil.copyfile(root / m["step"], step)
            if digest(step) != sha:
                raise ValueError(f"Corrupt source {sha}")
            folder = target / "drawing"
            folder.mkdir()
            original = root / drawing_path(sha)
            files = check_drawing(original, sha)["files"]
            for name in ("manifest.json", *files):
                shutil.copyfile(original/name, folder/name)
            manifest = check_drawing(folder, sha)
            refs = []
            for src in inventory["sources"]:
                if src["sha"] == sha:
                    ref = {k: src[k] for k in ("origin", "path", "revision", "blob", "updated")}
                    if ref["origin"].startswith("file:"):
                        ref["origin"] = "local"
                    else:
                        ref["url"] = f"{ref['origin']}/blob/{ref['revision']}/{quote(ref['path'])}"
                    refs.append(ref)
            members.append(dict(sha256=sha, step=f"{sha}/source.step", sources=refs,
                                drawing=f"{sha}/drawing/manifest.json", review=manifest["review"],
                                code_commit=manifest.get("code_commit"), attribution=credits.get(sha),
                                drawing_manifest_sha256=digest(folder/"manifest.json")))
        atomic_json(stage/"dataset.json", dict(schema="step-drawing-dataset/1", recipe=RECIPE,
                    repository=PROJECT_URL, members=members))
        stage.rename(destination)
    return {"exported": len(members), "dataset": str(destination / "dataset.json")}


def verify_dataset(root):
    data = json.loads((root / "dataset.json").read_bytes())
    if data["schema"] != "step-drawing-dataset/1" or not data["members"]:
        raise ValueError("Unknown or empty dataset")
    problems, seen = [], set()
    for member in data["members"]:
        sha = member["sha256"]
        try:
            if not re.fullmatch(r"[a-f0-9]{64}", sha) or sha in seen:
                raise ValueError("Invalid or duplicate model SHA-256")
            seen.add(sha)
            directory = root / sha
            if member["step"] != f"{sha}/source.step" or digest(directory/"source.step") != sha:
                raise ValueError("Incorrect source STEP")
            drawing = directory / "drawing"
            if (member["drawing"] != f"{sha}/drawing/manifest.json" or
                    digest(drawing/"manifest.json") != member["drawing_manifest_sha256"]):
                raise ValueError("Incorrect drawing manifest")
            check_drawing(drawing, sha, data["recipe"])
        except (OSError, ValueError, KeyError) as error:
            problems.append({"sha": sha, "error": str(error)})
    return {"models_checked": len(data["members"]), "issues": problems}
