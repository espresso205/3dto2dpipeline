"""Stage a new reviewable revision of a drawing-number package, including all sibling documents."""

import base64
from collections import Counter
from dataclasses import replace
from tempfile import TemporaryDirectory
import shutil
from uuid import uuid4

import ezdxf

from ..drawing_checks import check_documents
from ..sheets import render_native
from ..storage import atomic_json, digest, now
from ..visual_review import render_pages
from .inspection import inspect
from .library import read
from .releases import Conflict, public_check


def derive(lib, parent, req, queue):
    if inspect(parent)["binding"] != req.binding:
        raise Conflict("父图版依据已变化")
    from ..auto_review import review_revision
    from .contours import paths, signature

    versions = [int(r.version) for r in lib.revisions().values() if r.sha == parent.sha]
    version = f"{max(versions) + 1:02}"
    key = "P-" + parent.sha[:12] + "-r" + version + "-" + uuid4().hex[:8]
    target = lib.home / "revisions" / key
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        from pathlib import Path

        stage = Path(tmp) / "drawing"
        shutil.copytree(parent.dxf.parent, stage)
        facts = read(stage / "model.json")
        manifest = read(stage / "manifest.json")
        docs = facts["documents"]
        doc = next((d for d in docs if d["number"] == (req.number or docs[0]["number"])), None)
        if doc is None:
            raise ValueError("未找到待替换图号")
        issues = []
        if req.dxf:
            path = stage / doc["dxf"]
            prior = Counter(signature(p) for p, _ in paths(ezdxf.readfile(path)))
            path.write_bytes(base64.b64decode(req.dxf, validate=True))
            try:
                native = ezdxf.readfile(path)
                if native.units != 4 or [d.name for d in native.layouts if d.name != "Model"] != [
                    s["layout"] for s in doc["sheets"]
                ]:
                    raise ValueError("图号、布局或单位已变更")
                public_check(replace(parent, dxf=path))
                if Counter(signature(p) for p, _ in paths(native)) != prior:
                    issues.append("可见轮廓与源 STEP 的原始投影不符")
                render_native(path, stage / doc["pdf"], doc["sheets"])
            except ezdxf.DXFError as error:
                raise ValueError("替换文件不能作为 DXF 读取") from error
        render_pages(stage, docs)
        numeric = check_documents(stage, facts)
        numeric["issues"].extend(issues)
        for body in [facts, *[d["facts"] for d in facts.get("assembly", {}).get("definitions", [])]]:
            if body.get("unbound_surfaces"):
                numeric["issues"].append("曲面定形尺寸待核对 · " + ", ".join(body["unbound_surfaces"]))
        if facts.get("master"):
            from case_tools import case_catalog, sheet_format
            from case_tools.upstream_review import review
            import os
            from .library import ROOT

            layout = sheet_format.check_print_layout(stage / "drawing.dxf")
            catalog = case_catalog.build_catalog(parent.step, "03")
            r = review(
                dxf=stage / "drawing.dxf",
                catalog=catalog,
                model=parent.step,
                upstream=Path(os.getenv("CAD_DRAFTING_UPSTREAM", ROOT / ".pipeline/review-upstream.git")),
            )
            atomic_json(stage / "drawing-review.json", r)
            atomic_json(stage / "format-review.json", layout)
            old = inspect(parent)
            numeric.update(
                rows=old["rows"], covered=sum(not i["issues"] for i in r["items"]), total=len(r["items"])
            )
            if not r["dimensions_verified"]:
                numeric["issues"].append("专用图版尺寸回读未通过")
        atomic_json(stage / "model.json", facts)
        atomic_json(stage / "numeric-review.json", numeric)
        manifest.update(
            note=req.note,
            parent=parent.id,
            version=version,
            files={
                p.name: dict(bytes=p.stat().st_size, sha256=digest(p))
                for p in stage.iterdir()
                if p.name != "manifest.json"
            },
        )
        atomic_json(stage / "manifest.json", manifest)
        data = dict(
            id=key,
            parent=parent.id,
            version=version,
            note=req.note,
            created=now(),
            pages=[p for doc in docs for p in doc["pages"]],
            manifest_sha256=digest(stage / "manifest.json"),
        )
        stage.rename(target)
        try:
            lib.save("revision", key, data)
        except Exception:
            shutil.rmtree(target)
            raise
    queue.submit(review_revision, lib, target, key, parent.sha, 0)
    return data
