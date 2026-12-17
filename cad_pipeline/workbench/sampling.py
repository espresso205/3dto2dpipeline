"""Blind sheet review packages and append-only, byte-bound human observations."""

import json
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..storage import digest, now
from .inspection import inspect
from .library import fingerprint, read
from .releases import Conflict


class Sample(BaseModel):
    count: int = Field(20, ge=1, le=100)
    seed: int = 42
    run: str = Field("", pattern=r"^(?:[a-f0-9]{32})?$")


class Observation(BaseModel):
    sheet: str
    png_sha256: str
    verdict: Literal["pass", "return", "critical"]
    note: str = Field("", max_length=2000)


class ReviewForm(BaseModel):
    pack: str
    reviewer: str = Field(min_length=1, max_length=100)
    observations: list[Observation] = Field(min_length=1, max_length=100)


def build_sample(lib, req):
    latest = {}
    stock = {m["sha"] for m in lib.inventory()["models"]}
    if req.run:
        path = lib.work / "runs" / (req.run + ".json")
        if not path.is_file():
            raise KeyError(req.run)
        stock = {m["sha"] for m in read(path)["convert"] if m["status"] == "converted"}
    for r in lib.revisions().values():
        if (stock or req.run) and r.sha not in stock:
            continue
        if r.sha not in latest or int(r.version) > int(latest[r.sha].version):
            latest[r.sha] = r
    candidates = []
    for rev in latest.values():
        pages = sorted(range(len(rev.pages)), key=lambda i: fingerprint([req.seed, rev.sha, i]))
        for order, index in enumerate(pages):
            candidates.append((order, fingerprint([req.seed, rev.id, index]), rev, index))
    selected = []
    for _, _, rev, index in sorted(candidates, key=lambda v: v[:2])[: req.count]:
        selected.append(
            dict(
                sheet=f"S{len(selected) + 1:03d}",
                revision=rev.id,
                page=index + 1,
                png_sha256=digest(rev.pages[index]),
                dxf_sha256=digest(rev.dxf),
            )
        )
    if not selected:
        raise ValueError("所选库存中尚无图页")
    key = "sample-" + fingerprint([req.model_dump(), selected])[:16]
    record = dict(id=key, created=now(), request=req.model_dump(), sheets=selected)
    try:
        return lib.record("sample", key)
    except KeyError:
        lib.save("sample", key, record)
    return record


def routes(lib, lock):
    router = APIRouter()

    @router.get("/v1/blind-reviews")
    def samples():
        responses = lib.records("observations")
        return [
            s
            | dict(
                reviewed=len(
                    {o["sheet"] for r in responses if r["pack"] == s["id"] for o in r["observations"]}
                ),
                reports=[r for r in responses if r["pack"] == s["id"]],
            )
            for s in lib.records("sample")
        ]

    @router.post("/v1/blind-reviews", status_code=201)
    def create(req: Sample):
        with lock:
            return build_sample(lib, req)

    @router.get("/v1/blind-reviews/{key}/sheets.zip")
    def download(key: str):
        sample = lib.record("sample", key)
        revisions = lib.revisions()
        sheets = []
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for entry in sample["sheets"]:
                rev = revisions[entry["revision"]]
                image = rev.pages[entry["page"] - 1]
                if digest(image) != entry["png_sha256"]:
                    raise Conflict("抽样图页摘要冲突 " + entry["sheet"])
                z.write(image, entry["sheet"] + ".png")
                sheets.append(dict(sheet=entry["sheet"], png_sha256=entry["png_sha256"]))
            html = (Path(__file__).parent / "static/blind-form.html").read_text(encoding="utf-8")
            z.writestr("review.html", html.replace("__SAMPLE__", json.dumps(dict(pack=key, sheets=sheets))))
        return Response(
            buf.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{key}.zip"'},
        )

    @router.post("/v1/blind-reviews/{key}/responses", status_code=201)
    def submit(key: str, req: ReviewForm):
        if (
            req.pack != key
            or len({o.sheet for o in req.observations}) != len(req.observations)
            or not req.reviewer.strip()
        ):
            raise Conflict("盲审表身份或审图人不符")
        body = req.model_dump()
        token = fingerprint(body)
        with lock:
            sample = lib.record("sample", key)
            allowed = {s["sheet"]: s for s in sample["sheets"]}
            prior = lib.records("observations")
            if any(r["id"] == token for r in prior):
                return lib.record("observations", token)
            revisions = lib.revisions()
            returns = []
            for obs in req.observations:
                sheet = allowed.get(obs.sheet)
                if not sheet or obs.png_sha256 != sheet["png_sha256"]:
                    raise Conflict("图页与抽样时的摘要不符")
                if obs.verdict != "pass":
                    if not obs.note.strip():
                        raise ValueError("请填写问题所在的尺寸、特征或图框位置")
                    rev = revisions[sheet["revision"]]
                    if (
                        digest(rev.dxf) != sheet["dxf_sha256"]
                        or digest(rev.pages[sheet["page"] - 1]) != obs.png_sha256
                    ):
                        raise Conflict("抽样后图版已变化")
                    returns.append(
                        (
                            rev.id,
                            inspect(rev)["binding"],
                            "returned",
                            sheet["page"],
                            "",
                            obs.verdict + " · " + obs.note,
                            req.reviewer,
                            now(),
                        )
                    )
            body.update(id=token, created=now())
            with lib.db() as db:
                db.execute(
                    "INSERT INTO records VALUES ('observations',?,?)",
                    (token, json.dumps(body, ensure_ascii=False)),
                )
                db.executemany(
                    "INSERT INTO reviews(rev,binding,action,page,feature,note,author,created) VALUES(?,?,?,?,?,?,?,?)",
                    returns,
                )
        return body

    return router
