"""Acquisition budgets, durable per-item outcomes and isolated drawing jobs."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

from . import INTERX_RECIPE, NX_RECIPE, PROJECT_URL, RECIPE
from .sources import DEFAULT_PREFIX, DEFAULT_REPO, GitHub, RateLimited, local_bytes, local_files
from .storage import (
    atomic_bytes,
    atomic_json,
    catalog,
    check_drawing,
    digest,
    drawing_path,
    model_path,
    now,
    pending,
)


ROOT = Path(__file__).resolve().parents[1]


def acquire(db, root, item, download, limit):
    if item.size < 1 or item.size > limit:
        return "skipped", None, f"File size {item.size} is outside 1..{limit} bytes"
    if item.blob:
        cached = db.execute(
            "SELECT sha FROM sources WHERE blob=? AND sha IS NOT NULL LIMIT 1", (item.blob,)
        ).fetchone()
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
    from .identity import bundled

    official = bundled()
    if sha in official and digest(official[sha]) == sha:
        atomic_bytes(path, data)
        return "reused", sha, "与配套模型字节相同"
    with TemporaryDirectory(dir=root) as tmp:
        source = Path(tmp) / "candidate.step"
        response = Path(tmp) / "identity.json"
        source.write_bytes(data)
        proc = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "cad_pipeline.identity",
                str(root),
                str(source),
                str(response),
            ],
            cwd=ROOT,
            capture_output=True,
            timeout=240,
        )
        if proc.returncode or not response.is_file():
            raise ValueError("STEP 几何查重进程未完成")
        result = json.loads(response.read_bytes())
        if "error" in result:
            return "skipped", None, "无有效闭合实体 · " + result["error"]
        if result:
            canonical = result["canonical"]
            target = root / model_path(canonical)
            if not target.is_file():
                atomic_bytes(target, official[canonical].read_bytes())
            if digest(target) != canonical:
                raise ValueError("重复模型的真值摘要无效")
            return "duplicate", canonical, json.dumps(result)
    atomic_bytes(path, data)
    return "fetched", sha, None


def fetch(db, root, args, report):
    from .discovery import terms, by_keyword, rotate, matches
    from .sources import Candidate, local_revision, SUFFIXES

    acknowledge = None
    browser = getattr(args, "browser_url", None)
    query = terms(getattr(args, "keywords", ""))
    single = getattr(args, "local_file", None)
    history = {t: 0 for t in query}
    if query:
        for origin, path in db.execute("SELECT origin,path FROM sources WHERE sha IS NOT NULL"):
            if origin in (browser, "https://github.com/" + (args.repo or DEFAULT_REPO)):
                for t in query:
                    history[t] += int(matches(t, path))
    if browser:
        from .browser_source import listing

        args.web_source.update(state="scanning", detail="")
        reconsider = set()
        if getattr(args, "convert_count", 0) or args.retry_failed:
            reconsider = {row[0] + ":" + row[1] for row in db.execute("""
                SELECT s.revision,s.path FROM sources s
                LEFT JOIN drawings d ON d.sha=s.sha AND d.recipe=?
                WHERE (s.sha IS NOT NULL AND ? AND d.status IS NULL)
                   OR (? AND (s.status IN ('skipped','failed','deferred') OR d.status IN ('rejected','failed')))
            """, (RECIPE, bool(getattr(args, "convert_count", 0)), args.retry_failed))}
        if args.retry_failed and getattr(args, "convert_count", 0):
            from .workbench.library import Library
            from .workbench.releases import status as review_status

            lib = Library(root)
            latest = {}
            for rev in lib.revisions().values():
                if rev.sha not in latest or int(rev.version) > int(latest[rev.sha].version):
                    latest[rev.sha] = rev
            args.review_retries = {
                sha for sha, rev in latest.items() if review_status(lib, rev) in ("pending", "returned")
            }
            reconsider.update(revision + ":" + path for sha, revision, path in
                              db.execute("SELECT sha,revision,path FROM sources WHERE sha IS NOT NULL")
                              if sha in args.review_retries)

        def pages(keyword):
            search = " ".join(s for s in [args.search, keyword] if s)
            return listing(
                browser, root / "browser-cursors", args.max_mib * 1024 * 1024, search, not args.links_only,
                summary=args.web_source, reconsider=reconsider
            )

        items = rotate((t, pages(t)) for t in sorted(query or [""], key=lambda t: history.get(t, 0)))
    elif single:
        path = single.resolve(strict=True)
        if not path.is_file() or path.suffix.lower() not in SUFFIXES:
            raise ValueError("请选择单个 STEP 或 STP 文件")
        stat = path.stat()
        items = [("", Candidate(path.parent.as_uri(), local_revision(stat), path.name, stat.st_size))]

        def download(item, limit):
            return local_bytes(path.parent, item, limit)
    elif args.local_dir:
        items = local_files(args.local_dir, root)
        items = by_keyword(items, query, history) if query else (("", row) for row in items)

        def download(item, limit):
            return local_bytes(args.local_dir, item, limit)
    else:
        repo = args.repo or DEFAULT_REPO
        prefix = (
            args.prefix if args.prefix is not None else (DEFAULT_PREFIX if repo == DEFAULT_REPO else "")
        )
        source = GitHub(repo, args.network_timeout, args.retries)
        items = source.files(args.ref, prefix, root / "trees")
        items = by_keyword(items, query, history) if query else (("", row) for row in items)
        download = source.download
    counted = 0
    for keyword, row in items:
        if browser:
            item, payload, acknowledge = row

            def download(item, limit):
                return payload
        else:
            item = row
        previous = db.execute(
            "SELECT status,sha FROM sources WHERE origin=? AND revision=? AND path=?", item.key
        ).fetchone()
        if (
            previous
            and previous[0] != "deferred"
            and not (args.retry_failed and previous[0] in {"failed", "skipped"})
        ):
            if single:
                args.target_sha = previous[1]
            # A repeated web download is evidence for this batch. Other scanners skip
            # known paths unless this run can convert that source's pending model.
            pending_source = (previous[1] and getattr(args, "convert_count", 0) and
                              not db.execute("SELECT 1 FROM drawings WHERE sha=? AND recipe=?",
                                             (previous[1], RECIPE)).fetchone())
            if not (browser and previous[1]) and not pending_source:
                if acknowledge:
                    acknowledge()
                continue
        stop = False
        try:
            status, sha, detail = acquire(db, root, item, download, args.max_mib * 1024 * 1024)
        except (OSError, ValueError, HTTPException, RateLimited, subprocess.TimeoutExpired) as error:
            stop = isinstance(error, RateLimited)
            status, sha, detail = "deferred" if stop else "failed", None, str(error)
        stamp = now()
        new = False
        with db:
            if sha:
                change = db.execute(
                    "INSERT OR IGNORE INTO models VALUES (?,?,?)",
                    (sha, (root / model_path(sha)).stat().st_size, stamp),
                )
                new = change.rowcount == 1 and status not in {"duplicate", "reused"}
            db.execute(
                "INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?,?,?,?,?)",
                (*item.key, item.size, item.blob, sha, status, detail, stamp),
            )
        if single:
            args.target_sha = sha
        source_info = {}
        if browser:
            source_info = {k: getattr(item, k) for k in
                           ("source_page", "download_url", "filename", "archive_member") if getattr(item, k)}
            if payload:
                source_info["source_sha256"] = hashlib.sha256(payload).hexdigest()
        report.append(
            dict(
                keyword=keyword,
                origin=item.origin,
                revision=item.revision,
                path=item.path,
                status=status,
                sha=sha,
                new_model=new,
                detail=detail,
                **source_info,
            )
        )
        if acknowledge and not stop:
            acknowledge()
        if (
            sha
            and status == "fetched"
            and getattr(args, "source_license", "")
            and getattr(args, "source_author", "")
        ):
            from .workbench.library import Library

            credit = dict(
                author=args.source_author,
                license=args.source_license,
                evidence=args.license_url or item.origin,
                distributable=True,
            )
            Library(root).save("credit", sha, dict(sha=sha, credit=credit, created=stamp), replace=True)
        counted += int(new) if args.fill else 1
        print(f"[fetch {counted}/{args.fetch_count}] {status}  {item.path}", file=sys.stderr)
        if stop or counted >= args.fetch_count:
            break
    if browser:
        if any(row.get("sha") for row in report):
            args.web_source.update(state="acquired", detail=f"本批次获得 {len({r['sha'] for r in report if r.get('sha')})} 个有效 STEP 模型")
        elif report:
            args.web_source.update(
                state="no_valid_step",
                detail=report[0].get("detail") or "下载的候选文件未通过 STEP 验证",
            )
        elif args.web_source["state"] == "scanning":
            args.web_source.update(state="no_step", detail="已检查此来源，未发现可下载的 STEP/STP 文件")


def worker(args, timeout, recipe=RECIPE):
    if recipe not in (INTERX_RECIPE, NX_RECIPE):
        raise ValueError(f"历史配方仅供复核，不能用于生成新图版 {recipe}")
    isolated = ROOT / ".pipeline/interx-python" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    module = "cad_pipeline.worker"
    if recipe == NX_RECIPE:
        isolated = Path(os.getenv("CAD_NX75_HOME", ROOT / ".pipeline/nx75")).resolve() / "active/Scripts/python.exe"
        if not isolated.is_file():
            raise ValueError("NX 7.5 尚未配置，请先运行 case_tools/nx75_demo/prepare.py --work .pipeline/nx75 --split")
        module = "cad_pipeline.nx75"
    return subprocess.run(
        [isolated if isolated.is_file() else sys.executable, "-X", "utf8", "-m", module,
         *map(str, args)],
        cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def convert_one(root, sha, timeout, part_name=None, version=None, parent=None):
    final = root / drawing_path(sha)
    try:
        if final.exists():
            check_drawing(final, sha)  # previous run may have exited just before DB commit
        else:
            final.parent.mkdir(parents=True, exist_ok=True)
            # Official receipts bind absolute paths. Each attempt keeps its own
            # permanent originals, including when a worker or publication fails.
            job = root / "upstream-jobs" / uuid4().hex
            with TemporaryDirectory(dir=final.parent, prefix=".job-") as temp:
                staging = Path(temp) / "drawing"
                args = [root / model_path(sha), staging, 0, part_name or sha[:12]]
                if version:
                    args.extend([version, parent or ""])
                result = worker([*args, "--upstream-job", job], timeout)
                if result.returncode:
                    detail = (
                        result.stderr.strip() or result.stdout.strip() or f"worker exit {result.returncode}"
                    )
                    return ("rejected" if result.returncode == 3 else "failed"), detail[-1600:]
                check_drawing(staging, sha)
                staging.rename(final)
        return "converted", None
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        return "failed", str(error)


def part_names(db):
    # Prefer a name for the actual source bytes over a rotated duplicate.
    rows = db.execute("""
        SELECT sha,path FROM sources WHERE sha IS NOT NULL
        ORDER BY status='duplicate' DESC,updated,path
    """)
    return {row["sha"]: Path(row["path"]).stem for row in rows}


def convert(db, root, args, report):
    if hasattr(args, "input_shas"):
        queue = []
        for sha in args.input_shas:
            row = db.execute("SELECT status FROM drawings WHERE sha=? AND recipe=?", (sha, RECIPE)).fetchone()
            if not row or (args.retry_failed and row[0] != "converted"):
                queue.append(sha)
    else:
        queue = pending(db, -1 if args.fill else args.convert_count, args.retry_failed)
    if not queue:
        return
    ready = worker(["--check"], 90)
    if ready.returncode:
        if RECIPE == NX_RECIPE:
            raise RuntimeError("NX 7.5 环境预检失败，请查阅 docs/nx75-pipeline-handoff.md\n" + ready.stderr.strip()[-1000:])
        raise RuntimeError(
            "Drawing dependencies unavailable. Install case_tools/requirements.txt.\n"
            + ready.stderr.strip()[-1000:]
        )
    remaining = args.convert_count
    offset = 0

    # Resolve titles on the inventory connection before submitting geometry workers.
    names = part_names(db)
    names.update(getattr(args, "input_names", {}))
    from .workbench.library import Library

    latest = {}
    for rev in Library(root).revisions().values():
        if rev.sha not in latest or int(rev.version) > int(latest[rev.sha].version):
            latest[rev.sha] = rev

    def timed(sha):
        started = time.monotonic()
        parent = latest.get(sha)
        name = parent.name if parent else names.get(sha)
        version = f"{int(parent.version) + 1:02d}" if parent else "01"
        status, detail = convert_one(root, sha, args.part_timeout, name, version, parent.id if parent else None)
        return status, detail, round(time.monotonic() - started, 3)

    workers = 1 if RECIPE == NX_RECIPE else args.workers
    with ThreadPoolExecutor(max_workers=min(workers, remaining, len(queue))) as pool:
        while remaining and offset < len(queue):
            group = queue[offset : offset + remaining]
            offset += len(group)
            jobs = {pool.submit(timed, sha): sha for sha in group}
            for job in as_completed(jobs):
                sha = jobs[job]
                status, detail, seconds = job.result()
                with db:
                    db.execute(
                        "INSERT OR REPLACE INTO drawings VALUES (?,?,?,?,?)",
                        (sha, RECIPE, status, detail, now()),
                    )
                report.append(dict(sha=sha, status=status, detail=detail, seconds=seconds))
                if not args.fill or status == "converted":
                    remaining -= 1
                print(
                    f"[convert {args.convert_count - remaining}/{args.convert_count}] {status}  {sha[:12]}"
                    + (f"  {detail.splitlines()[-1]}" if detail else ""),
                    file=sys.stderr,
                )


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
    models = [
        m
        for m in inventory["models"]
        if m["status"] == "converted" and (not selected or m["sha"] in selected)
    ]
    if not models or set(selected) - {m["sha"] for m in models}:
        raise ValueError("Select hashes of converted models. Use status --details to see the catalog.")
    if credits_path is None:
        bundled = ROOT / "data" / "attribution.json"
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
                destination_file = folder / name
                destination_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original / name, destination_file)
            manifest = check_drawing(folder, sha)
            refs = []
            for src in inventory["sources"]:
                if src["sha"] == sha:
                    ref = {k: src[k] for k in ("origin", "path", "revision", "blob", "updated")}
                    if ref["origin"].startswith("file:"):
                        ref["origin"] = "local"
                    elif ref["path"].startswith(("https://", "http://")):
                        ref["url"] = ref["path"]
                    else:
                        ref["url"] = f"{ref['origin']}/blob/{ref['revision']}/{quote(ref['path'])}"
                    refs.append(ref)
            members.append(
                dict(
                    sha256=sha,
                    step=f"{sha}/source.step",
                    sources=refs,
                    drawing=f"{sha}/drawing/manifest.json",
                    review=manifest["review"],
                    code_commit=manifest.get("code_commit"),
                    attribution=credits.get(sha),
                    drawing_manifest_sha256=digest(folder / "manifest.json"),
                )
            )
        atomic_json(
            stage / "dataset.json",
            dict(schema="step-drawing-dataset/1", recipe=RECIPE, repository=PROJECT_URL, members=members),
        )
        stage.rename(destination)
    return {"exported": len(members), "dataset": str(destination / "dataset.json")}


def verify_dataset(root):
    if (root / "snapshot.json").is_file():
        from .workbench.packs import check_directory

        snap = json.loads((root / "snapshot.json").read_bytes())
        if snap["schema"] != "step-benchmark/1":
            raise ValueError("未知的题包格式")
        list(check_directory(root, snap, True))
        return dict(models_checked=len(snap["members"]), issues=[])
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
            if member["step"] != f"{sha}/source.step" or digest(directory / "source.step") != sha:
                raise ValueError("Incorrect source STEP")
            drawing = directory / "drawing"
            if (
                member["drawing"] != f"{sha}/drawing/manifest.json"
                or digest(drawing / "manifest.json") != member["drawing_manifest_sha256"]
            ):
                raise ValueError("Incorrect drawing manifest")
            check_drawing(drawing, sha, data["recipe"])
        except (OSError, ValueError, KeyError) as error:
            problems.append({"sha": sha, "error": str(error)})
    return {"models_checked": len(data["members"]), "issues": problems}
