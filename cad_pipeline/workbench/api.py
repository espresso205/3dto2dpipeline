"""HTTP API and local desktop workbench. Run with python pipeline.py serve."""

import sqlite3
import subprocess
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from threading import RLock
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, Request, Form, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..storage import digest, now
from . import archive, fusion, nx, sampling, schedules, packs, catalogue, trash, purge
from .inspection import geometry_issues, inspect, triangulation
from . import design, bore_review
from .library import ROOT, Library, read
from .metrics import weekly
from .releases import Conflict, status
from .revisions import derive, reference_image


class AgentConfig(BaseModel):
    mode: Literal["custom", "local"]
    model: str = Field("", pattern=r"^[A-Za-z0-9._:-]{0,100}$")
    api_key: SecretStr = SecretStr("")


class Admission(BaseModel):
    minimum: int = Field(ge=1, le=100)


class RepairRequest(BaseModel):
    retry_of: str | None = None


class Sync(BaseModel):
    request_id: str = Field(min_length=1, max_length=96)
    repo: str = "FreeCAD/FreeCAD-library"
    prefix: str = "/"
    ref: str = "HEAD"
    fetch_count: int = Field(10, ge=0)
    convert_count: int = Field(5, ge=0)
    workers: int = Field(2, gt=0)
    fill: bool = False
    retry_failed: bool = False
    url: str = ""
    keywords: str = Field("", max_length=512)
    search: str = ""
    agent: bool = True
    source_license: str = ""
    source_author: str = ""
    license_url: str = ""


class Schedule(Sync):
    source: Literal["github", "browser", "examples"]
    daily_at: str = Field("09:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    every_minutes: int = Field(0, ge=0, le=1439)


class Decision(BaseModel):
    binding: str
    action: Literal["approved", "returned", "withdrawn"]
    author: str = Field(min_length=1, max_length=100)
    note: str = Field("", max_length=2000)
    feature: str = ""
    page: int = Field(1, gt=0)


class GeometryDecision(BaseModel):
    binding: str
    action: Literal["geometry_confirmed", "geometry_change"]
    author: str = Field(min_length=1, max_length=80)
    feature: str = Field(min_length=1, max_length=100)
    note: str = Field(min_length=1, max_length=1000)


class Build(BaseModel):
    dataset: str = Field("mechanical", pattern=r"^[A-Za-z0-9_\u3400-\u9fff-]{1,64}$")
    revisions: list[str] = Field(min_length=1, max_length=1000)
    format: Literal["pdf", "png", "jpeg"] = "pdf"
    include_dxf: bool = False


class RevisionRequest(BaseModel):
    binding: str
    number: str = ""
    note: str = Field(min_length=1, max_length=2000)
    dxf: str | None = Field(None, max_length=24 * 1024 * 1024)


class Release(BaseModel):
    plan_id: str
    plan_digest: str
    version: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,48}$")


class RuntimeSelection(BaseModel):
    provider: Literal["codex", "claude", "opencode"] | None = None
    model: str | None = Field(None, min_length=1, max_length=160)


class Evaluation(RuntimeSelection):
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
    app = FastAPI(title="零件档案 STEP 制图工作台", version="1.0")
    app.state.library = lib
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"]
    )
    lock = RLock()
    app.include_router(sampling.routes(lib, lock))
    app.include_router(nx.routes(lib, lock))
    queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workbench-queue")
    app.state.repair_queue = queue
    from .submissions import routes
    from . import repair, review_jobs
    from ..auto_review import interrupted, review_batch

    app.include_router(routes(lib, ThreadPoolExecutor(max_workers=2, thread_name_prefix="step-score"), lock))
    repair.recover(lib, queue)
    review_jobs.recover(lib, queue)
    pending = interrupted(lib)
    if pending:
        queue.submit(review_batch, lib.work, pending, 2)
    for job in lib.records("job"):
        if job["state"] in ("queued", "running") and not job.get("schedule"):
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
        response = await call_next(request)
        # Older running workbenches may serve the same static files.
        if request.url.path.startswith("/v1/"):
            response.headers["X-Workbench-Purge"] = "1"
        return response

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"detail": "未找到记录 " + str(error)}, 404)

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        return JSONResponse({"detail": str(error)}, 409 if isinstance(error, Conflict) else 422)

    @app.exception_handler(sqlite3.IntegrityError)
    async def duplicate(request, error):
        return JSONResponse({"detail": "该记录已存在，请刷新"}, 409)

    from ..difficulty import policy

    from .. import agent_settings

    @app.get("/v1/settings/agent")
    def agent():
        return agent_settings.public(lib.work)

    @app.post("/v1/settings/agent")
    def configure_agent(req: AgentConfig):
        with lock:
            return agent_settings.configure(lib.work, req.mode, req.model, req.api_key.get_secret_value())

    @app.get("/v1/settings/admission")
    def admission():
        return policy(lib)

    @app.post("/v1/settings/admission")
    def change_admission(req: Admission):
        with lock:
            lib.save("settings", "admission", req.model_dump(), replace=True)
        return policy(lib)

    def runs():
        records = lib.records("connection-probe") + lib.records("evaluation") + fusion.historical()
        return sorted(trash.visible(lib, "evaluations", records), key=lambda row: datetime.fromisoformat(row["created"]).timestamp()
                      if row.get("created") else 0, reverse=True)

    @app.get("/v1/fusion/configuration")
    def fusion_configuration():
        return fusion.current_configuration()

    @app.post("/v1/fusion/connection-probes", status_code=201)
    def check_connection():
        return fusion.connection_probe(lib)

    @app.post("/v1/fusion/model-probes", status_code=201)
    def check_model(req: RuntimeSelection):
        return fusion.model_probe(lib, req.provider, req.model)

    @app.get("/v1/metrics/weekly")
    def operations(start: date | None = None):
        return weekly(lib, runs(), start)

    @app.post("/v1/sources/{source}/sync", status_code=202)
    def sync(source: Literal["github", "examples", "browser"], req: Sync):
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
            queue.submit(schedules.run_job, lib, job.copy())
        return job

    @app.post("/v1/imports", status_code=202)
    def import_step(
        file: UploadFile = File(), author: str = Form(""), license: str = Form(""), evidence: str = Form("")
    ):
        from ..storage import atomic_bytes
        from ..sources import SUFFIXES
        from pathlib import PureWindowsPath

        name = PureWindowsPath(file.filename or "").name
        if (
            Path(name).suffix.lower() not in SUFFIXES
            or PureWindowsPath(name).is_reserved()
            or any(c in name for c in '<>:"|?*')
            or len(name) > 180
        ):
            raise ValueError("请选择文件名有效的 STEP/STP")
        data = file.file.read(32 * 1024**2 + 1)
        if len(data) > 32 * 1024**2 or not data[:4096].lstrip(b"\xef\xbb\xbf \r\n\t").upper().startswith(
            b"ISO-10303-21;"
        ):
            raise ValueError("请上传有效的 STEP/STP，最大 32 MiB")
        key = "upload-" + uuid4().hex
        path = lib.work / "uploads" / key / name
        atomic_bytes(path, data)
        req = dict(
            upload_id=key,
            filename=name,
            workers=1,
            fetch_count=1,
            convert_count=1,
            source_author=author,
            source_license=license,
            license_url=evidence,
            retry_failed=True,
        )
        job = dict(id=key, state="queued", source="upload", request=req, created=now())
        lib.save("job", key, job)
        queue.submit(schedules.run_job, lib, job.copy())
        return job

    @app.post("/v1/schedules", status_code=201)
    def schedule(req: Schedule):
        with lock:
            return schedules.install(lib, req.model_dump())

    @app.get("/v1/schedules")
    def schedule_list():
        return lib.records("schedule")

    @app.post("/v1/schedules/{key}/{action}")
    def control_schedule(key: str, action: Literal["run", "remove"]):
        with lock:
            row = lib.record("schedule", key)
            if row["active"]:
                if action == "run":
                    schedules.scheduler(["/Run", "/TN", row["task"]])
                else:
                    schedules.scheduler(["/Delete", "/TN", row["task"], "/F"])
                    row["active"] = False
                    lib.save("schedule", key, row, replace=True)
            return row

    @app.get("/v1/jobs")
    def jobs():
        result = lib.records("job")
        reports = {}
        for job in result:
            if filename := job.get("result", {}).get("report"):
                reports[Path(filename).stem] = job
            else:
                job.update(schedules.live_progress(lib.home / "jobs" / (job["id"] + ".log")))
        for path in sorted((lib.work / "runs").glob("*.json"), reverse=True):
            batch = read(path)
            if path.stem in reports:
                schedules.job_results(reports[path.stem], batch)
                continue
            command = dict(fetch_count=batch["fetch_limit"], convert_count=batch["convert_limit"])
            if source := batch.get("web_source"):
                command["url"] = source["url"]
            result.append(
                dict(
                    id=path.stem,
                    state="failed" if batch["errors"] else "completed",
                    created=batch["started"],
                    source="CLI",
                    request=command,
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
            schedules.job_results(result[-1], batch)
        available = {r.sha for r in lib.revisions().values()} | {m["sha"] for m in lib.inventory()["models"]}
        for job in result:
            for output in job.get("outputs", []):
                if output["sha"] not in available:
                    output["removed"] = True
        return sorted(trash.visible(lib, "jobs", result), key=lambda j: j["created"], reverse=True)

    @app.get("/v1/library")
    def library(scope: Literal["approved", "processing"] = "approved"):
        revisions = lib.revisions()
        visual = {r["revision"]: r for r in lib.records("ai-review")}
        review_tasks = {j["revision"]: j for j in lib.records("ai-review-job")}
        stock = lib.inventory()
        releases = snapshots()
        versions = {}
        for rev in revisions.values():
            if rev.upstream_manifest and scope == "approved":
                continue
            try:
                review_state = status(lib, rev)
            except (OSError, KeyError, ValueError):
                if not rev.upstream_manifest:
                    raise
                review_state = "review_unavailable"
            if (review_state == "approved") != (scope == "approved"):
                continue
            entry = dict(
                id=rev.id,
                version=rev.version,
                pages=len(rev.pages),
                numbers=[d["number"] for d in catalogue.documents(rev)],
                review=review_state,
                recipe=rev.upstream_manifest["recipe"] if rev.upstream_manifest else None,
                ai_task=None if rev.upstream_manifest else review_tasks.get(rev.id),
                can_review=bool(rev.pdf) and not rev.upstream_manifest,
                parent=rev.parent,
                updated=visual.get(rev.id, {}).get("finished") or rev.updated,
                frozen=rev.id in ("Q01-r02", "Q01-r03")
                or any(any(m["revision"] == rev.id for m in snap["members"]) for snap in releases),
            )
            versions.setdefault(rev.sha, []).append(entry)
        sources = {s["sha"]: s for s in stock["sources"] if s["sha"]}
        parts = {}
        for rev in revisions.values():
            if rev.sha in parts or rev.sha not in versions:
                continue
            ordered = sorted(versions[rev.sha], key=lambda v: int(v["version"]), reverse=True)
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
                updated=max(v["updated"] for v in ordered),
            )
        for m in stock["models"]:
            if scope == "processing" and m["sha"] in parts:
                part=parts[m["sha"]]
                part.update(active_recipe=stock["recipe"], active_status=m["status"], active_detail=m["detail"])
            if scope == "processing" and m["sha"] not in parts and m["status"] != "converted":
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
            cur = part["current"]
            if cur:
                r = revisions[cur["id"]]
                classification = catalogue.classify(lib, r, r.model_facts())
                part.update(
                    classification,
                    family=r.family,
                    eligible=cur["review"] == "approved"
                    and classification["assessment"]["admitted"]
                    and (not r.benchmark or visual.get(r.id, {}).get("state") == "approved")
                    and bool(r.credit)
                    and r.credit.get("distributable") is not False,
                )
            else:
                part.update(
                    features=[], kind="unknown", difficulty=None, difficulty_reasons=[], eligible=False
                )
            part.update(
                evaluated=bool(scored & ids),
                snapshots=[s["id"] for s in releases if any(m["revision"] in ids for m in s["members"])],
            )
        return dict(
            admission=policy(lib),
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
        from .inspection import geometry_review, linked_nx

        if linked_nx(rev):
            audit = dict(audit, **geometry_review(rev))
        if rev.benchmark and audit["facts"].get("assembly"):
            from .assembly_faces import map_faces

            audit = dict(audit, rows=map_faces(lib, rev, audit["facts"], audit["rows"]))
        return dict(
            **audit,
            design=design.state(lib,rev),
            documents=catalogue.documents(rev),
            ai_review=None if rev.upstream_manifest else next((r for r in lib.records("ai-review") if r["revision"] == key), None),
            ai_task=None if rev.upstream_manifest else review_jobs.latest(lib, key),
            repair_tasks=[] if rev.upstream_manifest else repair.tasks_for(lib, key),
            classification=catalogue.classify(lib, rev, audit["facts"]),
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
                    "note": r.note,
                }
                for r in revisions.values()
                if r.sha == rev.sha
            ],
            status=status(lib, rev, audit),
            decisions=lib.decisions(key),
            runs=[r for r in runs() if r.get("revision") == key or key in r.get("revisions", [])],
            frozen=key in ("Q01-r02", "Q01-r03")
            or any(
                key in [m["revision"] for m in s["members"]]
                for s in lib.records("release") + lib.records("pack")
            ),
        )

    @app.post("/v1/drawings/{key}/geometry-review", status_code=201)
    def decide_geometry(key: str, req: GeometryDecision):
        """Append a design observation. It cannot override the checked NX report."""
        from .inspection import geometry_review, linked_nx, review_targets

        with lock:
            rev = lib.revisions()[key]
            if not linked_nx(rev) or inspect(rev)["binding"] != req.binding:
                raise Conflict("图版已更新，请重新核对")
            reverse = geometry_review(rev)["reverse"]
            if req.feature not in review_targets(reverse):
                raise ValueError("图版中未找到对应几何")
            if not req.note.strip() or not req.author.strip():
                raise ValueError("请填写复核人和几何依据")
            with lib.db() as db:
                db.execute(
                    "INSERT INTO reviews(rev,binding,action,page,feature,note,author,created) VALUES (?,?,?,?,?,?,?,?)",
                    (key,req.binding,req.action,1,req.feature,req.note.strip(),req.author.strip(),now()),
                )
            return lib.decisions(key)[0]

    @app.post("/v1/drawings/{key}/design")
    def save_design(key: str, req: design.Requirements):
        with lock:
            return design.save(lib,lib.revisions()[key],req)

    @app.post("/v1/drawings/{key}/design/sign")
    def sign_design(key: str, req: design.Signoff):
        with lock:
            return design.sign(lib,lib.revisions()[key],req)

    @app.get("/v1/drawings/{key}/bore-review.pdf")
    def bore_review_pdf(key: str):
        rev = lib.revisions()[key]
        if not rev.upstream_manifest or "intent.json" not in rev.upstream_manifest["files"]:
            raise KeyError(key)
        return Response(bore_review.pdf(rev),media_type="application/pdf")

    @app.get("/v1/drawings/{key}/design.pdf")
    def design_pdf(key: str, token: str):
        with lock:
            return Response(design.pdf(lib,lib.revisions()[key],token),
                            media_type="application/pdf",headers={"Cache-Control":"no-store"})

    @app.get("/v1/drawings/{key}/print.pdf")
    def print_drawing(key: str):
        rev = lib.resolve(key)
        if rev.upstream_manifest:
            return FileResponse(rev.upstream_asset("drawing.pdf"), media_type="application/pdf")
        docs = catalogue.documents(rev)
        if not docs:
            raise KeyError("此图版缺少 PDF")
        if len(docs) == 1:
            return FileResponse(rev.pdf, media_type="application/pdf")
        return Response(packs.combine_pdf(rev, docs), media_type="application/pdf")

    @app.get("/v1/drawings/{key}/assets/{asset:path}")
    def asset(key: str, asset: str):
        rev = lib.resolve(key)
        if rev.upstream_manifest and asset not in {"source.step", "mesh.json"}:
            if asset not in rev.assets():
                raise KeyError(asset)
            path = rev.upstream_asset(asset)
        elif asset == "model-preview.png" and not rev.benchmark:
            path = lib.home / "thumbnails" / (rev.sha + ".png")
            with lock:
                if not path.is_file():
                    from ..thumbnail import thumbnail
                    from case_tools.compare_step import read_step

                    path.parent.mkdir(exist_ok=True)
                    thumbnail(read_step(rev.step), path)
        elif asset == "mesh.json":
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
            parent = lib.revisions()[key]
            if parent.benchmark:
                from .edited import derive as edit

                return edit(lib, parent, req, queue)
            return derive(lib, parent, req)

    @app.post("/v1/drawings/{key}/auto-review", status_code=202)
    def retry_review(key: str):
        with lock:
            return review_jobs.request(lib, lib.resolve(key), queue)

    @app.get("/v1/drawings/{key}/auto-review")
    def review_progress(key: str):
        return review_jobs.latest(lib, lib.resolve(key).id)

    @app.post("/v1/drawings/{key}/repair-tasks", status_code=202)
    def repair_drawing(key: str, req: RepairRequest | None = None):
        with lock:
            return repair.request(lib, key, app.state.repair_queue, req.retry_of if req else None)

    @app.get("/v1/repair-tasks/{key}")
    def repair_task(key: str):
        return lib.record("repair", key)

    @app.get("/v1/repair-tasks/{key}/files/{name:path}")
    def repair_file(key: str, name: str):
        return FileResponse(repair.attempt_file(lib, key, name))

    @app.post("/v1/drawings/{key}/reviews", status_code=201)
    def decide(key: str, req: Decision):
        with lock:
            rev = lib.revisions()[key]
            if rev.upstream_manifest:
                raise Conflict("此图版的审查结论来自上游回执")
            audit = inspect(rev)
            if req.binding != audit["binding"]:
                raise Conflict("图纸或审图证据已更新")
            if req.page > len(rev.pages) or (
                req.feature and not any(r["id"] == req.feature for r in audit["rows"])
            ):
                raise ValueError("页号或特征与当前图版不符")
            if req.action == "approved" and (issues := geometry_issues(rev, audit)):
                raise Conflict("图纸核验未通过　" + "　".join(issues))
            if req.action != "approved" and not req.note.strip():
                raise ValueError("请填写退回或撤回依据")
            with lib.db() as db:
                db.execute(
                    "INSERT INTO reviews(rev,binding,action,page,feature,note,author,created) VALUES (?,?,?,?,?,?,?,?)",
                    (key, req.binding, req.action, req.page, req.feature, req.note, req.author, now()),
                )
            if req.action == "returned":
                repair.request(lib, key, app.state.repair_queue)
        return lib.decisions(key)[0]

    @app.post("/v1/dataset-builds/preview")
    def plan(req: Build):
        with lock:
            return packs.preview(lib, req.model_dump())

    @app.get("/v1/dataset-builds/{key}/{case}/task")
    def task_preview(key: str, case: str):
        from .releases import public_manifest

        if key.startswith("selection-"):
            plan = lib.record("selection", key)
            member = next((m for m in plan["members"] if m["case"] == case), None)
            if not member:
                raise KeyError(case)
            return dict(
                text=packs.TASK,
                documents=member["documents"],
                format=plan["settings"]["format"],
                include_dxf=plan["settings"]["include_dxf"],
            )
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
            trash.require_visible(lib, "releases", name + "-" + req.version)
            return packs.freeze(lib, name, req)

    @app.get("/v1/releases/{key}")
    def release_detail(key: str):
        trash.require_visible(lib, "releases", key)
        try:
            return lib.record("pack", key)
        except KeyError:
            return lib.record("release", key)

    @app.get("/v1/releases")
    def snapshots():
        return trash.visible(lib, "releases", lib.records("pack") + lib.records("release"))

    @app.delete("/v1/releases/{key}")
    def delete_release(key: str):
        with lock:
            return trash.remove(lib, "releases", release_detail(key))

    @app.delete("/v1/evaluations/{key}")
    def delete_evaluation(key: str):
        with lock:
            row = next((r for r in runs() if r["id"] == key), None)
            if row is None:
                raise KeyError(key)
            return trash.remove(lib, "evaluations", row)

    @app.delete("/v1/jobs/{key}")
    def delete_job(key: str):
        with lock:
            row = next((r for r in jobs() if r["id"] == key), None)
            if row is None:
                raise KeyError(key)
            return trash.remove(lib, "jobs", row)

    @app.get("/v1/trash/{section}")
    def deleted_records(section: Literal["releases", "evaluations", "jobs"]):
        return lib.records("trash-" + section)

    @app.delete("/v1/{section}/{key}/permanent")
    def delete_permanently(section: Literal["parts", "jobs", "releases", "evaluations"], key: str):
        with lock:
            return purge.permanent(lib, section, key)

    @app.post("/v1/trash/{section}/{key}/restore")
    def restore_record(section: Literal["releases", "evaluations", "jobs"], key: str):
        with lock:
            return trash.restore(lib, section, key)

    @app.get("/v1/releases/{key}/paired.zip")
    def paired_zip(key: str):
        trash.require_visible(lib, "releases", key)
        return packs.download(lib, key, True)

    @app.get("/v1/releases/{key}/public.zip")
    def public_zip(key: str):
        trash.require_visible(lib, "releases", key)
        if any(p["id"] == key for p in lib.records("pack")):
            return packs.download(lib, key, False)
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
        with lock:
            trash.require_visible(lib, "releases", req.release)
            if any(s["id"] == req.release for s in lib.records("pack")):
                raise Conflict("此题包使用 STEP 配对评分合同，请提交候选 STEP。Fusion 需要带私有探针标注的历史快照")
            release = lib.record("release", req.release)
            run = dict(
                id="eval-" + uuid4().hex[:16],
                created=now(),
                state="preflight",
                kind="formal" if req.formal else "same_account",
                title="Fusion 复原评测",
                release=req.release,
                protocol=release["protocol"],
                mode=req.mode,
                formal=req.formal,
                score=None,
                revisions=[m["revision"] for m in release["members"] if req.split in ("all", m["split"])],
            )
            if req.provider or req.model:
                run.update(provider=req.provider, requested_model=req.model, config_source="本次运行选择")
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
                run.update(
                    state="unknown" if run["state"] == "dispatching" else "blocked", detail=str(error)
                )
            lib.save("evaluation", run["id"], run, replace=True)
            return run

    @app.get("/v1/evaluations/{key}")
    def evaluation(key: str):
        with lock:
            return refresh_evaluation(key)

    def refresh_evaluation(key):
        run = next((r for r in runs() if r["id"] == key), None)
        if not run:
            raise KeyError(key)
        old_state, old_score = run.get("state"), run.get("score")
        old_artifacts = run.get("artifacts", {})
        old_invocations = run.get("invocations", [])
        fusion.describe_run(lib, run)
        if run.get("plugin_job_id"):
            config = lib.home / "evaluations" / key / "config.json"
            try:
                state = fusion.tool(config, "status", {"run_id": run["plugin_job_id"]})
                result = fusion.tool(config, "results", {"run_id": run["plugin_job_id"]})
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                return dict(run, refresh_error=str(error))
            fusion.capture_evidence(lib, run, state)
            run["job_status"] = state
            run.update(state=result.get("state", run["state"]), result=result)
            if result.get("batch_mean") is not None:
                run["score"] = round(100 * result["batch_mean"], 3)
                run["metrics"] = result.get("scored_metrics", [])
            if (old_state != run["state"] or old_score != run.get("score")
                    or old_artifacts != run.get("artifacts", {}) or old_invocations != run.get("invocations", [])):
                lib.save("evaluation", key, run, replace=True)
        return run

    @app.post("/v1/evaluations/{key}/cancel")
    def cancel(key: str):
        trash.require_visible(lib, "evaluations", key)
        run = lib.record("evaluation", key)
        if not run.get("plugin_job_id"):
            raise Conflict("该记录没有已派发的任务")
        return fusion.tool(
            lib.home / "evaluations" / key / "config.json", "cancel", {"run_id": run["plugin_job_id"]}
        )

    @app.get("/v1/evaluations/{key}/files/{name}")
    def evidence(key: str, name: str):
        trash.require_visible(lib, "evaluations", key)
        if key.startswith("probe-"):
            run = lib.record("connection-probe", key)
            expected = run.get("artifacts", {})[name]
            path = lib.home / "connection-probes" / key / name
            if not path.is_file() or digest(path) != expected:
                raise Conflict("连接回执摘要冲突")
            return FileResponse(path, filename=name)
        if key.startswith("eval-"):
            sha = lib.record("evaluation", key).get("artifacts", {})[name]
            path = lib.home / "objects" / sha[:2] / sha
            if digest(path) != sha:
                raise Conflict("评测归档摘要冲突")
            return FileResponse(path, filename=name)
        base = ROOT / "cases/nema17-r02/evidence"
        paths = {
            "r02-reopened": {
                "candidate.step": base.parent / "reconstruction/candidate.step",
                "candidate.f3d": base / "fusion-roundtrip/candidate.f3d",
                "reopened.step": base / "fusion-roundtrip/reopened.step",
                "report.md": base / "fusion-roundtrip/evaluation/report.md",
            },
            "r02-candidate": {"candidate.step": base.parent / "reconstruction/candidate.step",
                              "report.md": base / "offline-v4/report.md"},
            "r02-probe": {"probe.json": base / "fusion-connect/probe.json"},
            "r03-probe": {"probe.json": ROOT / "cases/nema17-r03/evidence/fusion-connect/probe.json"},
        }
        return FileResponse(paths[key][name], filename=name)

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="frontend")
    return app
