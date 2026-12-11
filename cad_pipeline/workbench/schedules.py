"""Windows Task Scheduler starts the same standalone pipeline command used for manual batches."""

from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
import sys
from uuid import uuid4

from ..storage import now
from .library import ROOT, fingerprint


def batch_args(lib, source, req):
    args = [
        sys.executable,
        "-X",
        "utf8",
        str(ROOT / "pipeline.py"),
        "run",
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
        if proc.returncode:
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
