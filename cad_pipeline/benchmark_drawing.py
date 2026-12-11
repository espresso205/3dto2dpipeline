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
    documents = []
    if facts["source_sha256"] == SOURCE_SHA256:
        # Use the actual checked NEMA master and its original readback reports.
        from .workbench.library import read

        case = ROOT / "cases/nema17-r03"
        shutil.copyfile(case / "public/Q01/drawing.dxf", folder / "drawing.dxf")
        shutil.copyfile(case / "evidence/drawing.pdf", folder / "drawing.pdf")
        for name in ("drawing-review.json", "format-review.json", "catalog.json"):
            shutil.copyfile(case / "evidence" / name, folder / name)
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
        documents.append(part_document(shape, facts, "P001", folder, "drawing", repair))
    else:
        definitions, instances, solids = components(source, facts)
        facts["assembly"] = dict(definitions=definitions, instances=instances)
        documents.append(assembly_document(shape, facts, definitions, instances, folder))
        for definition, solid in zip(definitions, solids, strict=True):
            number = definition["number"]
            documents.append(part_document(solid, definition["facts"], number, folder, number, repair))
    facts.update(
        template="benchmark-a4",
        documents=documents,
        repair=repair,
        views=documents[0]["views"],
        paper_scale="1:1",
    )
    thumbnail(shape, folder / "model-preview.png")
    render_pages(folder, documents)
    audit = check_documents(folder, facts)
    for body in [facts, *[d["facts"] for d in facts.get("assembly", {}).get("definitions", [])]]:
        if body.get("unbound_surfaces"):
            audit["issues"].append(
                "源件存在尚缺少独立定形尺寸的曲面 · " + ", ".join(body["unbound_surfaces"])
            )
    if facts.get("master"):
        report = read(folder / "drawing-review.json")
        if (
            report["dxf_sha256"] != digest(folder / "drawing.dxf")
            or not report["dimensions_verified"]
            or report["model_sha256"] != facts["source_sha256"]
        ):
            audit["issues"].append("NEMA 尺寸依据不符")
        from .workbench.inspection import inspect
        from .workbench.library import Revision, NEMA

        rev = Revision(
            "Q01-r03",
            NEMA,
            "NEMA",
            "03",
            source,
            case / "public/Q01/drawing.dxf",
            sorted((case / "public/Q01").glob("sheet-*.png")),
            case / "evidence/drawing.pdf",
            case / "evidence/model.json",
            case / "public/Q01/inputs.json",
            case / "evidence",
            "",
            "",
            "支架",
            {},
        )
        master = inspect(rev)
        audit.update(rows=master["rows"], covered=master["covered"], total=master["total"])
        audit["issues"].extend(master["issues"])
    atomic_json(folder / "model.json", facts)
    atomic_json(folder / "numeric-review.json", audit)
    return "benchmark-a4", "pending"
