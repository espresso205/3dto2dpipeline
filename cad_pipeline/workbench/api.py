"""HTTP API and local desktop workbench. Run with python pipeline.py serve."""

import sqlite3
import subprocess
import sys
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import RLock
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..storage import digest, now
from . import archive, fusion, nx, sampling
from .inspection import inspect, triangulation
from .library import ROOT, Library, read
from .metrics import weekly
from .releases import Conflict, freeze, preview, status
from .revisions import derive, reference_image


class Sync(BaseModel):
    request_id: str = Field(min_length=1, max_length=96)
    repo: str = "FreeCAD/FreeCAD-library"
    prefix: str = "Mechanical Parts/Mountings"
    ref: str = "HEAD"
    fetch_count: int = Field(10, ge=0)
    convert_count: int = Field(5, ge=0)
    workers: int = Field(2, gt=0)
    fill: bool = False
    retry_failed: bool = False


class Decision(BaseModel):
    binding: str
    action: Literal["approved", "returned", "withdrawn"]
    author: str = Field(min_length=1, max_length=100)
    note: str = Field("", max_length=2000)
    feature: str = ""
    page: int = Field(1, gt=0)


class Build(BaseModel):
    dataset: str = Field("mechanical", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    seed: int = 42
    ratios: list[int] = [80, 10, 10]
    family: str = ""
    source: str = ""
    license: str = ""
    max_pages: int = 0
    max_faces: int = Field(0, ge=0)
    revisions: list[str] = []
    input_profile: Literal["mixed", "png", "dxf"] = "mixed"


class RevisionRequest(BaseModel):
    binding: str
    note: str = Field(min_length=1, max_length=2000)
    dxf: str | None = Field(None, max_length=24 * 1024 * 1024)


class Release(BaseModel):
    plan_id: str
    plan_digest: str
    version: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,48}$")


class Evaluation(BaseModel):
    release: str
    mode: Literal["geometry", "strict"] = "geometry"
    split: Literal["all", "train", "validation", "test"] = "all"
    formal: bool = True


class Credit(BaseModel):
    author: str = Field(min_length=1, max_length=160)
    license: str = Field(min_length=1, max_length=100)
    evidence: str = Field(min_length=1, max_length=500)
    changes: str = Field("", max_length=500)
    distributable: bool


def create_app(work):
    lib = Library(work)
    archive.install(lib)
    app = FastAPI(title="零件档案 · STEP 制图工作台", version="1.0")
    app.state.library = lib
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])
    lock = RLock()
    app.include_router(sampling.routes(lib, lock))
    app.include_router(nx.routes(lib, lock))
    queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workbench-queue")
    for job in lib.records("job"):
        if job["state"] in ("queued", "running"):
            job.update(state="interrupted", detail="服务重新启动；下次采集将复用已入库的资产")
            lib.save("job", job["id"], job, replace=True)

    @app.middleware("http")
    async def local_write(request: Request, call_next):
        origin = request.headers.get("origin")
        if (
            request.method not in {"GET", "HEAD", "OPTIONS"}
            and origin
            and urlsplit(origin).netloc != request.headers["host"]
        ):
            return JSONResponse({"detail": "工作台仅接受同源操作"}, 403)
        return await call_next(request)

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"detail": "未找到记录 " + str(error)}, 404)

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse({"detail": str(error)}, 409 if isinstance(error, Conflict) else 422)

    @app.exception_handler(sqlite3.IntegrityError)
    async def duplicate(request, error):
        return JSONResponse({"detail": "该记录已存在，请刷新"}, 409)

    def runs():
        return lib.records("evaluation") + fusion.historical()

    @app.get("/v1/metrics/weekly")
    def operations(start: date | None = None):
        return weekly(lib, runs(), start)

    def run_batch(source, req, job):
        log = lib.home / "jobs" / (job["id"] + ".log")
        log.parent.mkdir(exist_ok=True)
        try:
            job.update(state="running")
            lib.save("job", job["id"], job, replace=True)
            args = [
                sys.executable,
                "-X",
                "utf8",
                str(ROOT / "pipeline.py"),
                "run",
                "--work-dir",
                str(lib.work),
                "--fetch-count",
                str(req.fetch_count),
                "--convert-count",
                str(req.convert_count),
                "--workers",
                str(req.workers),
            ]
            if source == "examples":
                args += ["--local-dir", str(ROOT / "data/examples-v1")]
            else:
                args += ["--repo", req.repo, "--prefix", req.prefix, "--ref", req.ref]
            if req.fill:
                args.append("--fill")
            if req.retry_failed:
                args.append("--retry-failed")
            with log.open("w", encoding="utf-8") as out:
                proc = subprocess.run(args, cwd=ROOT, stderr=out, stdout=subprocess.PIPE)
            import json

            if proc.stdout:
                job["result"] = json.loads(proc.stdout)
            job["state"] = "completed" if proc.returncode == 0 else "failed"
        except Exception as error:
            job.update(state="failed", detail=str(error))
        finally:
            job["finished"] = now()
            lib.save("job", job["id"], job, replace=True)

    @app.post("/v1/sources/{source}/sync", status_code=202)
    def sync(source: Literal["github", "examples"], req: Sync):
        from .library import fingerprint

        key = "job-" + fingerprint([source, req.request_id])[:24]
        with lock:
            old = next((j for j in lib.records("job") if j["id"] == key), None)
            if old:
                if old["request"] != req.model_dump():
                    raise Conflict("同一批次标识已经绑定其他参数")
                return old
            job = dict(id=key, state="queued", source=source, request=req.model_dump(), created=now())
            lib.save("job", key, job)
            queue.submit(run_batch, source, req, job.copy())
        return job

    @app.get("/v1/jobs")
    def jobs():
        result = lib.records("job")
        for job in result:
            log = lib.home / "jobs" / (job["id"] + ".log")
            job["last_event"] = (
                log.read_text(encoding="utf-8", errors="replace").splitlines()[-1:] if log.exists() else []
            )
        import_paths = {Path(j["result"]["report"]).stem for j in result if j.get("result", {}).get("report")}
        for path in sorted((lib.work / "runs").glob("*.json"), reverse=True):
            if path.stem in import_paths:
                continue
            batch = read(path)
            result.append(
                dict(
                    id=path.stem,
                    state="failed" if batch["errors"] else "completed",
                    created=batch["started"],
                    source="CLI",
                    request=dict(fetch_count=batch["fetch_limit"], convert_count=batch["convert_limit"]),
                    result=dict(
                        new_models=batch["new_models"],
                        converted=batch["converted"],
                        remaining=batch["remaining"],
                        errors=batch["errors"],
                        fetch=dict(Counter(r["status"] for r in batch["fetch"])),
                        convert=dict(Counter(r["status"] for r in batch["convert"])),
                    ),
                )
            )
        return sorted(result, key=lambda j: j["created"], reverse=True)

    @app.get("/v1/library")
    def library():
        revisions = lib.revisions()
        stock = lib.inventory()
        releases = lib.records("release")
        versions = {}
        for rev in revisions.values():
            entry = dict(
                id=rev.id,
                version=rev.version,
                pages=len(rev.pages),
                review=status(lib, rev),
                parent=rev.parent,
                frozen=rev.id in ("Q01-r02", "Q01-r03")
                or any(any(m["revision"] == rev.id for m in snap["members"]) for snap in releases),
            )
            versions.setdefault(rev.sha, []).append(entry)
        sources = {s["sha"]: s for s in stock["sources"] if s["sha"]}
        parts = {}
        for rev in revisions.values():
            if rev.sha in parts:
                continue
            ordered = sorted(versions[rev.sha], key=lambda v: v["version"], reverse=True)
            parts[rev.sha] = dict(
                sha=rev.sha,
                name=rev.name,
                family=rev.family,
                origin=rev.origin,
                path=rev.source_path,
                license=(rev.credit or {}).get("license"),
                versions=ordered,
                status="converted",
                current=ordered[0],
                updated=max(revisions[v["id"]].updated for v in ordered),
            )
        for m in stock["models"]:
            if m["sha"] not in parts:
                s = sources[m["sha"]]
                parts[m["sha"]] = dict(
                    sha=m["sha"],
                    name=Path(s["path"]).stem,
                    family="待识别",
                    origin=s["origin"],
                    path=s["path"],
                    license=None,
                    versions=[],
                    status=m["status"],
                    current=None,
                    updated=s["updated"],
                    detail=m["detail"],
                )
        scored = {r.get("revision") for r in runs() if r.get("score") is not None}
        for part in parts.values():
            ids = {v["id"] for v in part["versions"]}
            part.update(
                evaluated=bool(scored & ids),
                snapshots=[s["id"] for s in releases if any(m["revision"] in ids for m in s["members"])],
            )
        return dict(
            parts=list(parts.values()),
            evaluations=len(runs()),
            releases=len(releases),
            sources=stock["sources"],
        )

    @app.post("/v1/models/{sha}/credit")
    def credit(sha: str, req: Credit):
        if sha not in {r.sha for r in lib.revisions().values()}:
            raise KeyError(sha)
        value = dict(sha=sha, credit=req.model_dump(), created=now())
        with lock:
            lib.save("credit", sha, value, replace=True)
        return value

    @app.get("/v1/drawings/{key}/review")
    def review(key: str):
        revisions = lib.revisions()
        rev = revisions[key]
        audit = inspect(rev)
        return dict(
            **audit,
            id=key,
            name=rev.name,
            sha=rev.sha,
            version=rev.version,
            source=rev.origin,
            source_path=rev.source_path,
            commit=rev.upstream,
            credit=rev.credit,
            family=rev.family,
            pages=len(rev.pages),
            files=list(rev.assets()),
            versions=[
                {
                    "id": r.id,
                    "version": r.version,
                    "parent": r.parent,
                    "note": (read(r.manifest).get("note", "") if r.manifest else ""),
                }
                for r in revisions.values()
                if r.sha == rev.sha
            ],
            status=status(lib, rev, audit),
            decisions=lib.decisions(key),
            runs=[r for r in runs() if r.get("revision") == key or key in r.get("revisions", [])],
            frozen=key in ("Q01-r02", "Q01-r03")
            or any(key in [m["revision"] for m in s["members"]] for s in lib.records("release")),
        )

    @app.get("/v1/drawings/{key}/assets/{asset}")
    def asset(key: str, asset: str):
        rev = lib.revisions()[key]
        if asset == "mesh.json":
            with lock:
                path = triangulation(lib, rev)
        elif asset.startswith("reference-") and asset.endswith(".png") and asset[10:-4].isdigit():
            with lock:
                path = reference_image(lib, rev, int(asset[10:-4]))
        elif asset == "source.step":
            path = rev.step
        elif asset == "normalized.step":
            sha = read(rev.facts).get("normalized", {}).get("sha256")
            path = rev.dxf.parent / asset
            if not sha or not path.is_file():
                raise KeyError(asset)
            if digest(path) != sha:
                raise Conflict("规范 STEP 摘要冲突")
        else:
            path = rev.assets()[asset]
        return FileResponse(path)

    @app.post("/v1/drawings/{key}/revisions", status_code=201)
    def new_revision(key: str, req: RevisionRequest):
        with lock:
            return derive(lib, lib.revisions()[key], req)

    @app.post("/v1/drawings/{key}/reviews", status_code=201)
    def decide(key: str, req: Decision):
        with lock:
            rev = lib.revisions()[key]
            audit = inspect(rev)
            if req.binding != audit["binding"]:
                raise Conflict("图纸或审图证据已更新")
            if req.page > len(rev.pages) or (
                req.feature and not any(r["id"] == req.feature for r in audit["rows"])
            ):
                raise ValueError("页号或特征与当前图版不符")
            if req.action == "approved" and (audit["issues"] or audit["covered"] != audit["total"]):
                raise Conflict("尺寸或版面检查尚有未通过项")
            if req.action == "approved":
                from .contours import compare

                if not compare(rev)["passed"]:
                    raise Conflict("STEP 重新投影发现图纸轮廓冲突")
            if req.action != "approved" and not req.note.strip():
                raise ValueError("请填写退回或撤回依据")
            with lib.db() as db:
                db.execute(
                    "INSERT INTO reviews(rev,binding,action,page,feature,note,author,created) VALUES (?,?,?,?,?,?,?,?)",
                    (key, req.binding, req.action, req.page, req.feature, req.note, req.author, now()),
                )
        return lib.decisions(key)[0]

    @app.post("/v1/dataset-builds/preview")
    def plan(req: Build):
        return preview(lib, req.model_dump())

    @app.get("/v1/dataset-builds/{key}/{case}/task")
    def task_preview(key: str, case: str):
        from .releases import public_manifest

        plan = lib.record("plan", key)
        member = next((m for m in plan["members"] if m["case"] == case), None)
        if not member:
            raise KeyError(case)
        text, manifest = public_manifest(
            lib.revisions()[member["revision"]], plan["settings"]["input_profile"], case
        )
        if manifest != member["inputs"]:
            raise Conflict("预览的题面已变化")
        return {"text": text.decode("utf-8-sig"), "inputs": manifest}

    @app.post("/v1/datasets/{name}/releases", status_code=201)
    def publish(name: str, req: Release):
        with lock:
            return freeze(lib, name, req.plan_id, req.plan_digest, req.version, fusion.make_annotations)

    @app.get("/v1/releases/{key}")
    def release_detail(key: str):
        return lib.record("release", key)

    @app.get("/v1/releases")
    def snapshots():
        return lib.records("release")

    @app.get("/v1/releases/{key}/public.zip")
    def public_zip(key: str):
        release = lib.record("release", key)
        revisions = lib.revisions()
        for m in release["members"]:
            rev = revisions[m["revision"]]
            if status(lib, rev) == "withdrawn" or (rev.credit or {}).get("distributable") is False:
                raise Conflict("该版本含已撤回图版或分发许可，已停止分发")
        base = lib.home / "releases" / key
        from tempfile import NamedTemporaryFile

        from starlette.background import BackgroundTask

        with NamedTemporaryFile(dir=lib.home, suffix=".zip", delete=False) as tmp:
            path = Path(tmp.name)
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
                if read(base / "attribution.json") != {m["case"]: m["credit"] for m in release["members"]}:
                    raise Conflict("快照署名表已变更")
                bundle.write(base / "attribution.json", "attribution.json")
                for m in release["members"]:
                    folder = base / "public" / m["case"]
                    manifest = read(folder / "inputs.json")
                    if manifest != m["inputs"] or digest(folder / "inputs.json") != m["inputs_sha256"]:
                        raise Conflict("冻结清单摘要不符")
                    for a in [manifest["task"], *manifest["attachments"]]:
                        if digest(folder / a["path"]) != a["sha256"]:
                            raise Conflict("冻结附件摘要不符 " + a["path"])
                        bundle.write(folder / a["path"], m["case"] + "/" + a["path"])
                    bundle.write(folder / "inputs.json", m["case"] + "/inputs.json")
            return FileResponse(path, filename=key + "-public.zip", background=BackgroundTask(path.unlink))
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    @app.get("/v1/evaluations")
    def evaluations():
        return runs()

    @app.post("/v1/evaluations", status_code=202)
    def start_evaluation(req: Evaluation):
        release = lib.record("release", req.release)
        with lock:
            run = dict(
                id="eval-" + uuid4().hex[:16],
                created=now(),
                state="preflight",
                title="Fusion 复原评测",
                release=req.release,
                mode=req.mode,
                formal=req.formal,
                score=None,
                revisions=[m["revision"] for m in release["members"] if req.split in ("all", m["split"])],
            )
            lib.save("evaluation", run["id"], run)
            try:
                revisions = lib.revisions()
                if any(
                    status(lib, revisions[k]) == "withdrawn"
                    or (revisions[k].credit or {}).get("distributable") is False
                    for k in run["revisions"]
                ):
                    raise Conflict("选中的图版或分发许可已撤回")
                fusion.start(lib, release, req.model_dump(), run)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                run.update(state="unknown" if run["state"] == "dispatching" else "blocked", detail=str(error))
            lib.save("evaluation", run["id"], run, replace=True)
            return run

    @app.get("/v1/evaluations/{key}")
    def evaluation(key: str):
        run = next((r for r in runs() if r["id"] == key), None)
        if not run:
            raise KeyError(key)
        if run.get("plugin_job_id"):
            config = lib.home / "evaluations" / key / "config.json"
            state = fusion.tool(config, "status", {"run_id": run["plugin_job_id"]})
            result = fusion.tool(config, "results", {"run_id": run["plugin_job_id"]})
            fusion.capture_evidence(lib, run, state)
            run["job_status"] = state
            run.update(state=result.get("state", run["state"]), result=result)
            if result.get("batch_mean") is not None:
                run["score"] = round(100 * result["batch_mean"], 3)
                run["metrics"] = result.get("scored_metrics", [])
            lib.save("evaluation", key, run, replace=True)
        return run

    @app.post("/v1/evaluations/{key}/cancel")
    def cancel(key: str):
        run = lib.record("evaluation", key)
        if not run.get("plugin_job_id"):
            raise Conflict("该记录没有已派发的任务")
        return fusion.tool(
            lib.home / "evaluations" / key / "config.json", "cancel", {"run_id": run["plugin_job_id"]}
        )

    @app.get("/v1/evaluations/{key}/files/{name}")
    def evidence(key: str, name: str):
        if key.startswith("eval-"):
            sha = lib.record("evaluation", key).get("artifacts", {})[name]
            path = lib.home / "objects" / sha[:2] / sha
            if digest(path) != sha:
                raise Conflict("评测归档摘要冲突")
            return FileResponse(path, filename=name)
        base = ROOT / "cases/nema17-r02/evidence"
        paths = {
            "r02-reopened": {
                "candidate.f3d": base / "fusion-roundtrip/candidate.f3d",
                "reopened.step": base / "fusion-roundtrip/reopened.step",
                "report.md": base / "fusion-roundtrip/evaluation/report.md",
            },
            "r02-candidate": {"report.md": base / "offline-v4/report.md"},
            "r03-probe": {"probe.json": ROOT / "cases/nema17-r03/evidence/fusion-connect/probe.json"},
        }
        return FileResponse(paths[key][name], filename=name)

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="frontend")
    return app
