"""Windows Task Scheduler starts the same standalone pipeline command used for manual batches."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

from .. import ENGINE
from ..storage import now
from .library import ROOT, fingerprint


def job_results(job, report):
    """Keep the original batch's revision and issue, even after a later revision is approved."""
    outputs = {}
    progress = {}
    source_batch = (report.get("scope") == "source" or
                    job.get("source") in {"browser", "github", "examples", "upload"})
    owned = {row["sha"] for row in report.get("fetch", []) if row.get("sha")}
    if sha := job.get("result", {}).get("model_sha256"):
        owned.add(sha)
    for phase, entries, state_key in (
        ("fetch", report.get("fetch", []), "status"),
        ("convert", report.get("convert", []), "status"),
        ("review", report.get("reviews", []), "state"),
    ):
        if source_batch and phase != "fetch":
            entries = [row for row in entries if row.get("sha") in owned]
        progress[phase] = dict(Counter(entry[state_key] for entry in entries))
        for entry in entries:
            if not (sha := entry.get("sha")):
                continue
            row = outputs.setdefault(sha, dict(sha=sha, name=entry.get("filename") or Path(entry.get("path", sha[:12])).name))
            if phase == "fetch":
                row.update({k: entry[k] for k in ("source_page", "download_url", "archive_member", "source_sha256")
                            if entry.get(k)})
            elif phase == "convert" and entry.get("detail"):
                row["reason"] = entry["detail"]
            row["state"] = entry[state_key]
            row.update({k: entry[k] for k in ("revision", "reason", "repair_task") if phase == "review" and entry.get(k)})
    if sha := job.get("result", {}).get("model_sha256"):
        outputs.setdefault(sha, dict(sha=sha, name=job["request"].get("filename", sha[:12]), state="reused"))
    job.update(progress=progress, outputs=list(outputs.values()))
    if source_batch and (result := job.get("result")) is not None:
        result.update(convert=progress["convert"], converted=progress["convert"].get("converted", 0),
                      reviews=progress["review"])
        remaining = result.setdefault("remaining", {})
        consumed = result["converted"] if report.get("counting") == "success" else sum(progress["convert"].values())
        remaining["convert"] = max(0, report.get("convert_limit", 0) - consumed)
    if source := report.get("web_source"):
        job["detail"] = source["detail"]
        if result := job.get("result"):
            result["web_source"] = source
        if source["state"] not in {"acquired", "scanning"}:
            job["state"] = source["state"]
    elif job.get("source") == "browser" and not outputs and not report.get("errors"):
        job.update(state="no_valid_step", detail="这份历史批次报告没有记录来自该网页的有效 STEP")


def live_progress(log):
    progress = {name: Counter() for name in ("fetch", "convert", "review")}
    last = []
    stage = ""
    if log.exists():
        with log.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if line.startswith("[stage] "):
                    stage = line[8:].strip()
                    continue
                if event := re.match(r"^\[(fetch|convert|review) \d+/\d+\]\s+(\w+)", line):
                    progress[event[1]][event[2]] += 1
                if line.strip():
                    last = [line.strip()]
    return dict(progress=progress, last_event=last, active_stage=stage)


def batch_args(lib, source, req):
    args = [
        sys.executable,
        "-X",
        "utf8",
        str(ROOT / "pipeline.py"),
        "run",
        "--engine",
        ENGINE,
        "--work-dir",
        str(lib.work),
        "--fetch-count",
        str(req["fetch_count"]),
        "--convert-count",
        str(req["convert_count"]),
        "--workers",
        str(req["workers"]),
    ]
    if source == "examples":
        args += ["--local-dir", str(ROOT / "data/examples-v1")]
    elif source == "upload":
        args += ["--local-file", str(lib.work / "uploads" / req["upload_id"] / req["filename"])]
    elif source == "github":
        args += ["--repo", req["repo"], "--ref", req["ref"], "--prefix", req["prefix"]]
    elif source == "browser":
        from ..browser_source import origin

        origin(req["url"])
        args += ["--browser-url", req["url"], "--search", req.get("search", "")]
        if not req.get("agent", True):
            args.append("--links-only")
    else:
        raise ValueError("未知采集来源")
    for k in ("fill", "retry_failed"):
        if req.get(k):
            args.append("--" + k.replace("_", "-"))
    for k in ("keywords", "source_license", "source_author", "license_url"):
        if req.get(k):
            args += ["--" + k.replace("_", "-"), req[k]]
    return args


def run_job(lib, job):
    key = job["id"]
    log = lib.home / "jobs" / (key + ".log")
    log.parent.mkdir(exist_ok=True)
    try:
        job.update(state="running")
        lib.save("job", key, job, replace=True)
        with log.open("w", encoding="utf-8") as stream:
            proc = subprocess.run(
                batch_args(lib, job["source"], job["request"]),
                cwd=ROOT,
                stderr=stream,
                stdout=subprocess.PIPE,
            )
            if proc.stdout.strip():
                job["result"] = json.loads(proc.stdout)
            job.update(state="completed" if proc.returncode == 0 else "failed")
        if source := job.get("result", {}).get("web_source"):
            job["detail"] = source["detail"]
            if source["state"] not in {"acquired", "scanning"}:
                job["state"] = source["state"]
        elif proc.returncode:
            job["detail"] = log.read_text(encoding="utf-8", errors="replace")[-600:]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        job.update(state="failed", detail=str(error))
    finally:
        if job["source"] == "upload" and job.get("state") == "completed":
            path = lib.work / "uploads" / job["request"]["upload_id"] / job["request"]["filename"]
            path.unlink(missing_ok=True)
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()
        job["finished"] = now()
        lib.save("job", key, job, replace=True)
    return job


def scheduler(args):
    if os.name != "nt":
        raise ValueError("本机后台采集需要 Windows 任务计划程序")
    proc = subprocess.run(["schtasks.exe", *args], capture_output=True, timeout=30)
    if proc.returncode:
        raise ValueError(proc.stderr.decode("oem", errors="replace").strip() or "任务计划程序返回错误")


def install(lib, req):
    batch_args(lib, req["source"], req)
    for row in lib.records("schedule"):
        if row["request"]["request_id"] == req["request_id"]:
            if row["request"] != req:
                raise ValueError("同一定时任务标识已绑定其他参数")
            return row
    key = "schedule-" + uuid4().hex[:16]
    task = "CAD-Pipeline-" + fingerprint(str(lib.work))[:10] + "-" + key
    command = subprocess.list2cmdline(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "pipeline.py"),
            "scheduled-run",
            "--engine",
            ENGINE,
            "--work-dir",
            str(lib.work),
            "--id",
            key,
        ]
    )
    if req["every_minutes"]:
        trigger = ["/SC", "MINUTE", "/MO", str(req["every_minutes"])]
    else:
        hour, minute = map(int, req["daily_at"].split(":"))
        shanghai = timezone(timedelta(hours=8))
        wall = datetime.now(shanghai).replace(hour=hour, minute=minute)
        trigger = ["/SC", "DAILY", "/ST", wall.astimezone().strftime("%H:%M")]
    row = dict(id=key, task=task, request=req, created=now(), active=True)
    lib.save("schedule", key, row)
    try:
        scheduler(["/Create", "/TN", task, "/TR", command, *trigger])
    except BaseException:
        with lib.db() as db:
            db.execute("DELETE FROM records WHERE kind='schedule' AND id=?", (key,))
        raise
    return row


def execute(lib, key):
    s = lib.record("schedule", key)
    if not s["active"]:
        raise ValueError("定时任务已停用")
    req = s["request"]
    job = dict(
        id="job-" + uuid4().hex[:20],
        created=now(),
        state="queued",
        schedule=key,
        source=req["source"],
        request=req,
    )
    return run_job(lib, job)
