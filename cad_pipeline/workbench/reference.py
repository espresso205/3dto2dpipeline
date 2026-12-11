"""Reproject a benchmark page from STEP in its frozen page coordinate system."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pymupdf
from simplecadapi.dxf_engine import ViewDecl
from simplecadapi.dxf_engine.render import _draw_view_edges
from simplecadapi.dxf_engine.views import build_view

from case_tools import draw
from case_tools.compare_step import read_step

from ..components import components
from ..sheets import render_native
from .library import read


def image(lib, rev, page):
    facts = read(rev.facts)
    if facts.get("master"):
        from .revisions import reference_image

        return reference_image(lib, lib.resolve(facts["master"]), page)
    target = lib.home / "projections" / rev.id / f"sheet-{page}.png"
    if target.exists():
        return target
    doc = next(d for d in facts["documents"] if f"sheet-{page}.png" in d["pages"])
    idx = doc["pages"].index(f"sheet-{page}.png")
    shape = read_step(rev.step)
    body = facts
    if facts.get("assembly") and doc["number"] != "A001":
        definitions, _, shapes = components(rev.step, facts)
        i = next(i for i, d in enumerate(definitions) if d["number"] == doc["number"])
        shape = shapes[i]
        body = facts["assembly"]["definitions"][i]["facts"]
    native = page_projection(shape, body, doc, idx)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        dxf = Path(tmp) / "reference.dxf"
        pdf = dxf.with_suffix(".pdf")
        native.saveas(dxf)
        render_native(dxf, pdf, [{}])
        with pymupdf.open(pdf) as file:
            file[0].get_pixmap(dpi=160, alpha=False).save(dxf.with_suffix(".png"))
        dxf.with_suffix(".png").replace(target)
    return target


def page_projection(shape, body, doc, idx):
    if doc.get("swept_clamp"):
        from .. import swept_clamp

        return swept_clamp.reproject(shape, doc, idx)
    if doc.get("clamp_sections"):
        from .. import clamp

        return clamp.reproject(clamp.profile(shape), doc, idx)
    native = draw.document("02")
    m = native.modelspace()
    views = [v for v in doc["views"] if v["page"] == idx + 1]
    if not views:
        from .. import radial
        from ..sheets import Drawing

        profile = radial.measure(shape, dict(body, unbound_surfaces=["GeomAbs_Torus"]))
        if not profile:
            raise ValueError("无法从源件复现本页的局部剖切")
        draft = Drawing(doc["number"], "Detail")
        if doc.get("radial_layout") == "tooth-table/1":
            radial.add_details(draft, profile, body)
        else:
            radial.legacy_details(draft, profile, body)
        first = min(
            i
            for i in range(len(doc["pages"]))
            if all(v["page"] != i + 1 for v in doc["views"])
        )
        from ezdxf import bbox
        from ezdxf.math import Matrix44

        for entity in draft.m.query('*[layer=="01_THICK_SOLID"]'):
            if int(bbox.extents([entity]).center.x // 310) == idx - first:
                copy = entity.copy()
                copy.transform(Matrix44.translate(-310 * (idx - first), 0, 0))
                m.add_entity(copy)
    for plan in views:
        cut = plan.get("section")
        if (
            not any(v.get("section") for v in views)
            and cut is None
            and any(
                a["label"] == "Bore depth" and a["page"] == idx + 1
                for a in doc["annotations"]
            )
        ):
            b = body["bounds_mm"]
            for w in body["bore_walls"]:
                axis = "XYZ".index(w["axis"])
                start, end = w["axial_interval_mm"]
                if abs(start) > 0.001 or abs(end - (b[axis + 3] - b[axis])) > 0.001:
                    cut = list(b[:3])
                    for j, value in zip(
                        [k for k in range(3) if k != axis], w["center_uv_mm"]
                    ):
                        cut[j] += value
                    break
        projected_shape = shape
        if box := plan.get("plate_detail_box"):
            from ..chamfered_plate import detail_shape

            projected_shape = detail_shape(shape, box)
        v = build_view(
            ViewDecl(
                plan["name"],
                projected_shape,
                plan["normal"],
                plan["right"],
                section=cut,
            )
        )
        v["edges"] = [e for e in v["edges"] if e[2]]
        v["ox"] = plan["offset_mm"][0] - 310 * idx
        v["oy"] = plan["offset_mm"][1]
        _draw_view_edges(m, SimpleNamespace(s=plan["scale"]), v)
    return native
