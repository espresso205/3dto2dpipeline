"""Produce and verify the drawing-number documents of one benchmark revision."""

import shutil
from pathlib import Path

from case_tools.model import SOURCE_SHA256

from .components import components
from .drawing_checks import check_documents
from .engineering import assembly_document, part_document
from .storage import atomic_json, digest
from .thumbnail import thumbnail
from .visual_review import render_pages

ROOT = Path(__file__).resolve().parents[1]


def build(source, folder, shape, facts, repair):
    from . import clamp, swept_clamp

    documents = []
    if facts["source_sha256"] == clamp.SOURCE:
        if digest(source) != clamp.SOURCE:
            raise ValueError("管夹原始 STEP 摘要冲突")
        data = clamp.profile(shape)
        documents.append(clamp.document(data, folder, facts.get("drawing_revision")))
        facts.update(
            clamp_drawing=clamp.NUMBER,
            part_name="省煤器管排管夹",
            clamp_measures=data["measures"],
        )
    elif facts["source_sha256"] == swept_clamp.SOURCE:
        if digest(source) != swept_clamp.SOURCE:
            raise ValueError("上传的等宽夹片 STEP 摘要冲突")
        data = swept_clamp.measure(shape)
        name = facts.get("part_name") or "管夹（等宽两片）"
        documents.append(
            swept_clamp.document(data, folder, facts.get("drawing_revision"), name)
        )
        facts.update(swept_clamp=data, part_name=name)
    elif facts["source_sha256"] == SOURCE_SHA256:
        # Use the actual checked NEMA master and its original readback reports.
        from .workbench.library import read

        case = ROOT / "cases/nema17-r03"
        shutil.copyfile(case / "public/Q01/drawing.dxf", folder / "drawing.dxf")
        shutil.copyfile(case / "evidence/drawing.pdf", folder / "drawing.pdf")
        for name in ("drawing-review.json", "format-review.json", "catalog.json"):
            shutil.copyfile(case / "evidence" / name, folder / name)
        if facts.get("drawing_revision"):
            import os
            from datetime import date

            import ezdxf

            from case_tools import draw, sheet_format, upstream_review

            dxf = folder / "drawing.dxf"
            doc = ezdxf.readfile(dxf)
            for block in doc.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'):
                block.get_attrib("REVISION").dxf.text = facts["drawing_revision"]
                block.get_attrib("DATE").dxf.text = date.today().isoformat()
            doc.saveas(dxf)
            draw.render(dxf, folder, "03")
            upstream = Path(
                os.getenv(
                    "CAD_DRAFTING_UPSTREAM", ROOT / ".pipeline/review-upstream.git"
                )
            )
            report = upstream_review.review(
                dxf=dxf,
                model=source,
                catalog=read(folder / "catalog.json"),
                upstream=upstream,
            )
            atomic_json(folder / "drawing-review.json", report)
            atomic_json(
                folder / "format-review.json",
                sheet_format.check_print_layout(dxf, facts["drawing_revision"]),
            )
        layout = read(folder / "format-review.json")
        documents.append(
            dict(
                number="Q01",
                pdf="drawing.pdf",
                dxf="drawing.dxf",
                sheets=layout["pages"],
                annotations=[],
                views=[],
            )
        )
        facts["master"] = "Q01-r03"
    elif facts["solids"] == 1:
        documents.append(part_document(shape, facts, "P001", folder, "drawing", repair, source=source))
    else:
        definitions, instances, solids = components(source, facts)
        facts["assembly"] = dict(definitions=definitions, instances=instances)
        documents.append(
            assembly_document(shape, facts, definitions, instances, folder)
        )
        for definition, solid in zip(definitions, solids, strict=True):
            number = definition["number"]
            definition["facts"]["drawing_revision"] = facts.get(
                "drawing_revision", "01"
            )
            documents.append(
                part_document(
                    solid, definition["facts"], number, folder, number, repair, source=source
                )
            )
    facts.update(
        template="benchmark-a4",
        drawing_format="a4-title-grid-cn/1"
        if not facts.get("master")
        else facts.get("drawing_format"),
        documents=documents,
        repair=repair,
        views=documents[0]["views"],
        paper_scale="1:1",
    )
    thumbnail(shape, folder / "model-preview.png")
    render_pages(folder, documents)
    audit = check_documents(folder, facts, source=source)
    if facts.get("drawing_format"):
        from .workbench.contours import benchmark_contours

        audit["contours"] = benchmark_contours(source, folder, facts)
        audit["issues"].extend(audit["contours"]["issues"])
    for body in [
        facts,
        *[d["facts"] for d in facts.get("assembly", {}).get("definitions", [])],
    ]:
        if body.get("unbound_surfaces"):
            audit["issues"].append(
                "源件存在尚缺少独立定形尺寸的曲面 · "
                + ", ".join(body["unbound_surfaces"])
            )
    if facts.get("master"):
        report = read(folder / "drawing-review.json")
        if (
            report["dxf_sha256"] != digest(folder / "drawing.dxf")
            or not report["dimensions_verified"]
            or report["model_sha256"] != facts["source_sha256"]
        ):
            audit["issues"].append("NEMA 尺寸依据不符")
        import ezdxf

        from .workbench.inspection import nema_rows

        boxes = [(310 * i, 0, 297, 210) for i in range(len(layout["pages"]))]
        rows = nema_rows(
            ezdxf.readfile(folder / "drawing.dxf"),
            read(folder / "catalog.json"),
            report,
            boxes,
        )
        audit.update(
            rows=rows, covered=sum(not r["issues"] for r in rows), total=len(rows)
        )
        audit["issues"].extend(layout.get("issues", []))
    atomic_json(folder / "model.json", facts)
    atomic_json(folder / "numeric-review.json", audit)
    return "benchmark-a4", "pending"
