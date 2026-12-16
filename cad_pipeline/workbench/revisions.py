"""Generate reviewer projections from the source and stage a child drawing atomically."""

import base64
import json
import os
import re
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import ezdxf
from simplecadapi.dxf_engine import ViewDecl
from simplecadapi.dxf_engine.render import _draw_view_edges
from simplecadapi.dxf_engine.views import build_view

from case_tools import case_catalog, draw, sheet_format, upstream_review
from case_tools.compare_step import read_step

from ..batch import worker
from ..storage import atomic_bytes, atomic_json, check_drawing, digest, model_path, now
from .inspection import inspect, windows
from .library import NEMA, ROOT, read
from .releases import Conflict


def source_projection(rev):
    if rev.upstream_manifest:
        raise Conflict("此图版仅提供上游发布的图页")
    shape = read_step(rev.step)
    facts = read(rev.facts)
    template = facts.get("layout_template", rev.version)
    if rev.sha == NEMA:
        if facts.get("master"):
            from case_tools.model import measure
            _, facts = measure(rev.step)
        style = "02" if template == "02" else "03"
        doc = draw.document(style)
        sheet = draw.Sheet(doc, style)
        axes = (
            ("B", (1, 0, 0), (0, 1, 0), sheet.front, ("y0", "z0")),
            ("C", (0, 0, 1), (1, 0, 0), sheet.top, ("x0", "y0")),
            ("side", (0, -1, 0), (1, 0, 0), sheet.side, ("x0", "z0")),
            ("A-A", (0, -1, 0), (1, 0, 0), sheet.section, ("x0", "z0")),
        )
        for name, normal, right, center, keys in axes:
            offset = [p - facts[k] for p, k in zip(center, keys)]
            cut = (facts["x0"] + facts["depth"] / 2, facts["y0"] + facts["width"] / 2, facts["z0"])
            sheet.view(shape, name, normal, right, offset, section=cut if name == "A-A" else None)
        return doc, style, None
    doc = draw.document("02")
    for row in facts["views"]:
        view = build_view(ViewDecl(row["name"], shape, row["normal"], row["right"]))
        view["ox"], view["oy"] = row["offset_mm"]
        if row["name"] == "Isometric":
            view["edges"] = [e for e in view["edges"] if e[2]]
        _draw_view_edges(doc.modelspace(), SimpleNamespace(s=1), view)
    x, y, w, h = windows(rev, facts)[0]
    return doc, "03", [(x, y, x + w, y + h)]


def reference_image(lib, rev, page):
    if rev.upstream_manifest or not 1 <= page <= len(rev.pages):
        raise KeyError(page)
    if rev.benchmark:
        from .reference import image
        return image(lib,rev,page)
    # Schedule pages refer to the same four principal/isometric views.
    index = page if rev.sha == NEMA else 1
    target = lib.home / "projections" / rev.id
    image = target / f"sheet-{index}.png"
    if image.exists():
        return image
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp) / "render"
        folder.mkdir()
        doc, style, boxes = source_projection(rev)
        dxf = folder / "reference.dxf"
        doc.saveas(dxf)
        draw.render(dxf, folder, style, sheet_windows=boxes)
        folder.rename(target)
    return image


def generate_upstream(lib, parent, folder, version):
    """Keep the original job and source in place for absolute paths in stock receipts."""
    from .. import NX_RECIPE, RECIPE
    from ..auto_review import revision_id

    source = lib.work / model_path(parent.sha)
    if not source.exists():
        atomic_bytes(source, parent.step.read_bytes())
    if digest(source) != parent.sha:
        raise Conflict("原始 STEP 摘要已变化")
    recipe = RECIPE
    if not (folder / "manifest.json").is_file():
        result = worker([source, folder, 0, parent.name, version, parent.id],
                        900 if recipe == NX_RECIPE else 240, recipe=recipe)
        if result.returncode:
            raise ValueError(result.stderr.strip()[-1800:] or result.stdout.strip()[-1800:] or "上游出图失败")
    manifest = check_drawing(folder, parent.sha, recipe)
    if manifest.get("parent") != parent.id or manifest.get("version") != version:
        raise Conflict("上游回执与本次修订不匹配")
    return revision_id(folder), read(folder / "upstream-review.json")


def register_upstream(lib, parent, folder, key, version, note):
    row = dict(id=key, parent=parent.id, version=version, note=note, created=now(),
               folder=folder.relative_to(lib.home).as_posix(), manifest_sha256=digest(folder / "manifest.json"))
    with lib.db() as db:
        # A recovered repair may have registered the same immutable output before exiting.
        db.execute("INSERT OR IGNORE INTO records VALUES ('revision',?,?)", (key, json.dumps(row, ensure_ascii=False)))
    return lib.record("revision", key)


def regenerate(lib, parent, version, note):
    folder = lib.home / "upstream-jobs" / uuid4().hex
    key, _ = generate_upstream(lib, parent, folder, version)
    return register_upstream(lib, parent, folder, key, version, note)


def derive(lib, parent, request):
    from .. import NX_RECIPE, NX_RECIPES, RECIPE

    if parent.upstream_manifest and (
        request.dxf or RECIPE != NX_RECIPE or parent.upstream_manifest["recipe"] not in NX_RECIPES
    ):
        raise Conflict("此图版的修订需要通过上游制图流程发布")
    if request.binding != inspect(parent)["binding"]:
        raise Conflict("父图版或依据摘要已变化")
    versions = [int(v.version) for v in lib.revisions().values() if v.sha == parent.sha]
    version = f"{max(versions) + 1:02d}"
    if not request.dxf:
        return regenerate(lib, parent, version, request.note)
    key = ("Q01" if parent.sha == NEMA else "P-" + parent.sha[:12]) + "-r" + version + "-" + uuid4().hex[:8]
    target = lib.home / "revisions" / key
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp) / "revision"
        folder.mkdir()
        dxf = folder / "drawing.dxf"
        facts = read(parent.facts)
        dxf.write_bytes(base64.b64decode(request.dxf, validate=True))
        try:
            doc = ezdxf.readfile(dxf)
        except (OSError, ezdxf.DXFError) as error:
            raise ValueError("无法读取替换的 DXF") from error
        if doc.units != 4:
            raise ValueError("图纸单位必须为毫米")
        grid = list(doc.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'))
        style = "02" if parent.sha == NEMA and not grid else "03"
        if parent.sha == NEMA:
            for item in grid:
                item.get_attrib("REVISION").dxf.text = version
                item.get_attrib("DATE").dxf.text = date.today().isoformat()
            if not grid:
                for label in doc.modelspace().query("TEXT"):
                    label.dxf.text = re.sub(r"REV \d+", "REV " + version, label.dxf.text)
            facts["layout_template"] = style
            task = ROOT / "cases" / ("nema17-r" + style) / "public/Q01/TASK.md"
            shutil.copyfile(task, folder / "TASK.md")
        else:
            for label in doc.modelspace().query("TEXT"):
                if label.dxf.text.startswith("Part  " + parent.sha[:12]):
                    label.dxf.text = "Drawing revision " + version
        doc.saveas(dxf)
        if parent.sha == NEMA:
            catalog = case_catalog.build_catalog(parent.step, style)
            upstream = Path(os.getenv("CAD_DRAFTING_UPSTREAM", ROOT / ".pipeline/review-upstream.git"))
            if not upstream.is_dir():
                raise ValueError("请按 README 安装固定版本审图仓库，或设置 CAD_DRAFTING_UPSTREAM")
            report = upstream_review.review(dxf=dxf, catalog=catalog, model=parent.step, upstream=upstream)
            atomic_json(folder / "catalog.json", catalog)
            atomic_json(folder / "drawing-review.json", report)
            if grid:
                try:
                    layout = sheet_format.check_print_layout(dxf, version)
                except (KeyError, ValueError, ezdxf.DXFError) as error:
                    layout = dict(dxf_sha256=digest(dxf), pages=[], issues=[str(error)])
                atomic_json(folder / "format-review.json", layout)
            boxes = None
        else:
            boxes = [(x, y, x + w, y + h) for x, y, w, h in windows(parent, facts)]
        atomic_json(folder / "model.json", facts)
        draw.render(dxf, folder, style, sheet_windows=boxes)
        pages = sorted(folder.glob("sheet-*.png"), key=lambda p: int(p.stem.split("-")[1]))
        metadata = dict(
            id=key,
            parent=parent.id,
            version=version,
            created=now(),
            note=request.note,
            pages=[p.name for p in pages],
            parent_binding=request.binding,
        )

        def manifest():
            files = {
                p.name: dict(sha256=digest(p), bytes=p.stat().st_size)
                for p in folder.iterdir()
                if p.name != "manifest.json"
            }
            atomic_json(folder / "manifest.json", dict(**metadata, source_sha256=parent.sha, files=files))

        manifest()
        rev = replace(
            parent,
            id=key,
            version=version,
            parent=parent.id,
            dxf=dxf,
            pages=pages,
            pdf=folder / "drawing.pdf",
            facts=folder / "model.json",
            manifest=folder / "manifest.json",
            evidence=folder,
        )
        audit = inspect(rev)
        if parent.sha != NEMA:
            atomic_json(folder / "drawing-review.json", audit["geometry_report"])
            atomic_json(folder / "format-review.json", audit["format_report"])
            manifest()
        metadata["manifest_sha256"] = digest(folder / "manifest.json")
        folder.rename(target)
        try:
            lib.save("revision", key, metadata)
        except Exception:
            shutil.rmtree(target)
            raise
    return metadata
