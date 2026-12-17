"""Lease-based interface between the coordinator and a separately installed NX worker."""

import base64
import hashlib
import time
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..storage import atomic_bytes, digest, now
from .library import fingerprint
from .releases import Conflict


class Station(BaseModel):
    worker: str = Field(min_length=1, max_length=96)
    models: list[str]
    views: list[str]
    exports: list[str]


class Plan(BaseModel):
    revision: str
    rule_version: str = Field(min_length=1, max_length=80)
    views: list[str] = Field(min_length=1)
    parameters: dict = {}


class Update(BaseModel):
    lease: str
    workflow_id: str = Field(min_length=1, max_length=256)


class Artifact(BaseModel):
    data: str = Field(max_length=90_000_000)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Completion(Update):
    native: Artifact
    exchange: Artifact
    reopen_receipt: dict


def routes(lib, lock):
    router = APIRouter(prefix="/v1/nx")

    @router.get("/jobs")
    def jobs():
        return [{k: v for k, v in j.items() if k != "lease"} for j in lib.records("nx")]

    @router.post("/jobs", status_code=202)
    def enqueue(plan: Plan):
        with lock:
            rev = lib.revisions()[plan.revision]
            body = plan.model_dump() | dict(model_sha256=rev.sha)
            key = "nx-" + fingerprint(body)[:32]
            try:
                row = lib.record("nx", key)
            except KeyError:
                row = dict(id=key, state="queued", created=now(), plan=body, workflow_id=None)
                lib.save("nx", key, row)
        return {k: v for k, v in row.items() if k != "lease"}

    @router.post("/claim")
    def claim(station: Station):
        with lock:
            lib.save("station", station.worker, station.model_dump() | dict(seen=now()), replace=True)
            for row in reversed(lib.records("nx")):
                if row["state"] == "complete" or (
                    row.get("expires", 0) > time.time() and row.get("worker") != station.worker
                ):
                    continue
                if row.get("workflow_id") and row["worker"] != station.worker:
                    continue
                if (
                    "step" not in station.models
                    or not {"prt", "dxf"}.issubset(station.exports)
                    or not set(row["plan"]["views"]).issubset(station.views)
                ):
                    continue
                lease = (
                    row["lease"]
                    if row.get("worker") == station.worker and row["expires"] > time.time()
                    else uuid4().hex
                )
                row.update(state="claimed", worker=station.worker, lease=lease, expires=time.time() + 300)
                lib.save("nx", row["id"], row, replace=True)
                return row | dict(source="/v1/drawings/" + row["plan"]["revision"] + "/assets/source.step")
        return None

    def owned(key, request):
        row = lib.record("nx", key)
        if row.get("lease") != request.lease or row.get("workflow_id") not in (None, request.workflow_id):
            raise Conflict("NX 租约或工作流 ID 已变更")
        if row["state"] != "complete" and row["expires"] < time.time():
            raise Conflict("NX 租约已到期，请重新领取")
        return row

    @router.post("/jobs/{key}/progress")
    def progress(key: str, request: Update):
        with lock:
            row = owned(key, request)
            if row["state"] != "complete":
                row.update(workflow_id=request.workflow_id, expires=time.time() + 300, state="running")
                lib.save("nx", key, row, replace=True)
            return dict(id=key, state=row["state"], workflow_id=request.workflow_id)

    @router.post("/jobs/{key}/complete")
    def complete(key: str, request: Completion):
        with lock:
            row = owned(key, request)
            files = {}
            receipt = request.reopen_receipt
            if (
                receipt.get("reopened") is not True
                or receipt.get("native_sha256") != request.native.sha256
                or receipt.get("exchange_sha256") != request.exchange.sha256
            ):
                raise Conflict("NX 重开回执与交付文件不符")
            for name, asset in (("drawing.prt", request.native), ("drawing.dxf", request.exchange)):
                data = base64.b64decode(asset.data, validate=True)
                if not data or hashlib.sha256(data).hexdigest() != asset.sha256:
                    raise Conflict(name + " 摘要冲突")
                path = lib.home / "objects" / asset.sha256[:2] / asset.sha256
                if not path.exists():
                    atomic_bytes(path, data)
                files[name] = asset.sha256
            if row["state"] == "complete" and (row["files"] != files or row["receipt"] != receipt):
                raise Conflict("NX 任务已冻结")
            row.update(state="complete", workflow_id=request.workflow_id, files=files, receipt=receipt)
            lib.save("nx", key, row, replace=True)
            return dict(id=key, state="complete", files=files)

    @router.get("/jobs/{key}/files/{name}")
    def artifact(key: str, name: str):
        sha = lib.record("nx", key)["files"][name]
        path = lib.home / "objects" / sha[:2] / sha
        if digest(path) != sha:
            raise Conflict("NX 产物摘要不符")
        return FileResponse(path, filename=name)

    return router


def advance_client(client, job, inputs, evidence=None):
    """Run on the NX host with the pinned integration.cad_client.CadClient."""
    workflow = job.get("workflow_id")
    if not workflow:
        return client.start_workflow(job["id"], **inputs)
    if evidence is not None:
        return client.advance_workflow(workflow, **evidence)
    return client.workflow(workflow)
