"""Bind direct STEP submissions and results to the frozen public inputs and coordinator truth."""

import subprocess
import sys
from pathlib import PureWindowsPath
from uuid import uuid4

from fastapi import APIRouter, File, Form, UploadFile
from ..storage import atomic_bytes, digest, now
from .library import ROOT, read
from .releases import Conflict
from .trash import require_visible


def routes(lib, queue, lock):
    router = APIRouter()

    def retain(p):
        sha = digest(p)
        target = lib.home / "objects" / sha[:2] / sha
        if not target.exists():
            atomic_bytes(target, p.read_bytes())
        return sha

    def evaluate(row):
        key = row["id"]
        snap = lib.record("pack", row["release"])
        case = row["case"]
        member = next(m for m in snap["members"] if m["case"] == case)
        root = lib.home / "packs" / row["release"]
        folder = lib.home / "evaluations" / key
        path = folder / "candidate.step"
        result_path = folder / "score.json"
        row["state"] = "running"
        lib.save("evaluation", key, row, replace=True)
        try:
            p = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    str(ROOT / "pipeline.py"),
                    "score-step",
                    str(root / "gt" / case / "gt.step"),
                    str(path),
                    "--output",
                    str(result_path),
                ],
                capture_output=True,
                timeout=1200,
            )
            if p.returncode:
                raise ValueError(p.stderr.decode("utf-8", errors="replace")[-900:])
            result = read(result_path)
            if (
                result["gt_sha256"] != member["sha"]
                or result["candidate_sha256"] != row["artifacts"]["candidate.step"]
            ):
                raise Conflict("STEP 评分输入摘要冲突")
            row.update(
                state="completed",
                score=result["score"],
                result=result,
                files=["candidate.step", "score.json"],
            )
            row["artifacts"]["score.json"] = retain(result_path)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            row.update(state="failed", detail=str(error))
        row["finished"] = now()
        lib.save("evaluation", key, row, replace=True)

    for old in lib.records("evaluation"):
        if old.get("protocol") == "step-reconstruction/1" and old["state"] in {"queued", "running"}:
            queue.submit(evaluate, old)

    @router.post("/v1/step-submissions", status_code=202)
    def submit(release: str = Form(), case: str = Form(), candidate: UploadFile = File()):
        with lock:
            return start_submission(release, case, candidate)

    def start_submission(release, case, candidate):
        require_visible(lib, "releases", release)
        snap = lib.record("pack", release)
        member = next((m for m in snap["members"] if m["case"] == case), None)
        if member is None:
            raise KeyError(case)
        from .packs import checked_files

        list(checked_files(lib, snap, True))
        content = candidate.file.read(128 * 1024**2 + 1)
        if len(content) > 128 * 1024**2 or b"ISO-10303-21;" not in content[:256].upper():
            raise ValueError("候选文件须为 STEP/STP，最大 128 MiB")
        key = "eval-" + uuid4().hex[:20]
        folder = lib.home / "evaluations" / key
        path = folder / "candidate.step"
        atomic_bytes(path, content)
        run = dict(
            id=key,
            state="queued",
            kind="step_submission",
            title="STEP 复原评分",
            created=now(),
            release=release,
            case=case,
            case_name=member["name"],
            candidate_name=PureWindowsPath(candidate.filename or "candidate.step").name,
            gt_sha256=member["sha"],
            revision=member["revision"],
            score=None,
            protocol="step-reconstruction/1",
            inputs=member["inputs"],
            inputs_sha256=member["inputs_sha256"],
            artifacts={"candidate.step": retain(path)},
            files=["candidate.step"],
        )
        lib.save("evaluation", key, run)
        queue.submit(evaluate, run.copy())
        return run

    return router
