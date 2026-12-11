"""Create an immutable drawing revision and retain every document of the parent assembly."""

import base64
import os
import shutil
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import ezdxf

from ..batch import worker
from ..drawing_checks import check_documents
from ..sheets import render_native
from ..storage import atomic_json, check_drawing, digest, now
from ..visual_review import render_pages
from .contours import benchmark_contours, compare, paths, signature
from .inspection import inspect, nema_rows
from .library import ROOT, read
from .releases import Conflict, public_check


def _stamp(dxf, drawing, version, grid_required):
    native = ezdxf.readfile(dxf)
    space = native.modelspace()
    blocks = list(space.query('INSERT[name=="A4_TITLE_GRID"]'))
    today = date.today().isoformat()
    if blocks or grid_required:
        if len(blocks) != len(drawing["sheets"]):
            raise ValueError(drawing["number"] + " 标题栏数量与图页不符")
        for block in blocks:
            for tag, value in (("REVISION", version), ("DATE", today)):
                attr = block.get_attrib(tag)
                if attr is None:
                    raise ValueError(drawing["number"] + " 标题栏缺少 " + tag)
                attr.dxf.text = value
    else:
        # Retain the historical strip and the editor's geometry; the wide part-name cell has room on its right.
        for page, sheet in enumerate(drawing["sheets"]):
            note = native.entitydb.get(sheet.get("revision_label", ""))
            if note is None or not note.is_alive:
                note = space.add_text(
                    "", dxfattribs={"insert": (310 * page + 78, 18), "height": 2.35, "layer": "NOTES"}
                )
                sheet["revision_label"] = note.dxf.handle
            note.dxf.text = f"REV {version}    {today}"
    native.saveas(dxf)


def _read_edited(parent, stage, selected, payload, version):
    from case_tools import case_catalog, draw, sheet_format, upstream_review

    facts = read(stage / "model.json")
    facts["drawing_revision"] = version
    facts.setdefault("part_name", parent.name)
    documents = facts["documents"]
    for definition in facts.get("assembly", {}).get("definitions", []):
        definition["facts"]["drawing_revision"] = version
    path = stage / selected["dxf"]
    prior = Counter(signature(p) for p, _ in paths(ezdxf.readfile(path)))
    path.write_bytes(base64.b64decode(payload, validate=True))
    try:
        native = ezdxf.readfile(path)
        if native.units != 4 or [layout.name for layout in native.layouts if layout.name != "Model"] != [
            sheet["layout"] for sheet in selected["sheets"]
        ]:
            raise ValueError("图号、布局或单位已变更")
        public_check(replace(parent, dxf=path))
        changed_contours = Counter(signature(p) for p, _ in paths(native)) != prior
    except ezdxf.DXFError as error:
        raise ValueError("替换文件不能作为 DXF 读取") from error

    master = facts.get("master")
    for drawing in documents:
        dxf = stage / drawing["dxf"]
        _stamp(dxf, drawing, version, master or facts.get("drawing_format"))
        if master:
            draw.render(dxf, stage, "03")
            layout = sheet_format.check_print_layout(dxf, version)
            drawing["sheets"] = layout["pages"]
            atomic_json(stage / "format-review.json", layout)
        else:
            render_native(dxf, stage / drawing["pdf"], drawing["sheets"])
    render_pages(stage, documents)
    numeric = check_documents(stage, facts, source=parent.step)
    if master:
        dxf = stage / "drawing.dxf"
        catalog = case_catalog.build_catalog(parent.step, "03")
        report = upstream_review.review(
            dxf=dxf,
            catalog=catalog,
            model=parent.step,
            upstream=Path(os.getenv("CAD_DRAFTING_UPSTREAM", ROOT / ".pipeline/review-upstream.git")),
        )
        atomic_json(stage / "catalog.json", catalog)
        atomic_json(stage / "drawing-review.json", report)
        boxes = [(310 * p, 0, 297, 210) for p in range(len(documents[0]["pages"]))]
        rows = nema_rows(ezdxf.readfile(dxf), catalog, report, boxes)
        numeric.update(rows=rows, covered=sum(not row["issues"] for row in rows), total=len(rows))
        if (
            not report["dimensions_verified"]
            or report["dxf_sha256"] != digest(dxf)
            or report["model_sha256"] != parent.sha
        ):
            numeric["issues"].append("Q01 尺寸回读或源 STEP 摘要未通过")
        atomic_json(stage / "model.json", facts)
        contour = compare(replace(parent, facts=stage / "model.json", dxf=dxf, version=version))
    else:
        contour = benchmark_contours(parent.step, stage, facts)
    numeric["contours"] = contour
    numeric["issues"].extend(contour.get("issues", []))
    if changed_contours or not contour["passed"]:
        numeric["issues"].append("可见轮廓与源 STEP 的原始投影不符")
    for body in [facts, *[d["facts"] for d in facts.get("assembly", {}).get("definitions", [])]]:
        if body.get("unbound_surfaces"):
            numeric["issues"].append("曲面定形尺寸待核对　" + ", ".join(body["unbound_surfaces"]))
    atomic_json(stage / "model.json", facts)
    atomic_json(stage / "numeric-review.json", numeric)


def derive(lib, parent, req, queue):
    if inspect(parent)["binding"] != req.binding or digest(parent.step) != parent.sha:
        raise Conflict("父图版或源 STEP 依据已变化")
    from . import review_jobs

    docs = read(parent.facts)["documents"]
    selected = next((d for d in docs if d["number"] == (req.number or docs[0]["number"])), None)
    if selected is None:
        raise ValueError("未找到待替换图号")
    versions = [int(v.version) for v in lib.revisions().values() if v.sha == parent.sha]
    reserved = [
        int(t["version"])
        for t in lib.records("repair")
        if t["step_sha256"] == parent.sha and t.get("version")
    ]
    version = f"{max(versions + reserved) + 1:02d}"
    key = f"P-{parent.sha[:12]}-r{version}-{uuid4().hex[:8]}"
    target = lib.home / "revisions" / key
    target.parent.mkdir(exist_ok=True)

    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "drawing"
        if req.dxf:
            shutil.copytree(parent.dxf.parent, stage)
            _read_edited(parent, stage, selected, req.dxf, version)
        else:
            stage.mkdir()
            source = Path(tmp) / (parent.sha + ".step")
            shutil.copyfile(parent.step, source)
            output = worker([source, stage, 0, parent.name, version], 240)
            if output.returncode:
                raise ValueError(output.stderr.strip()[-1800:] or "修订出图失败")
        facts = read(stage / "model.json")
        manifest = read(stage / "manifest.json")
        manifest.update(
            note=req.note,
            parent=parent.id,
            parent_binding=req.binding,
            version=version,
            files={
                p.name: {"bytes": p.stat().st_size, "sha256": digest(p)}
                for p in stage.iterdir()
                if p.name != "manifest.json"
            },
        )
        atomic_json(stage / "manifest.json", manifest)
        check_drawing(stage, parent.sha, manifest["recipe"])
        row = {
            "id": key,
            "parent": parent.id,
            "version": version,
            "note": req.note,
            "parent_binding": req.binding,
            "benchmark": True,
            "created": now(),
            "pages": [p for d in facts["documents"] for p in d["pages"]],
            "manifest_sha256": digest(stage / "manifest.json"),
        }
        stage.rename(target)
        try:
            lib.save("revision", key, row)
        except Exception:
            shutil.rmtree(target)
            raise
    review_jobs.request(lib, lib.resolve(key), queue)
    return row
