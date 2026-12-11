"""Reconstruction acceptance for analytic parts and assemblies. The model receives public page pixels only."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from simplecadapi._cpp._native import _occt as occ

from cad_pipeline.storage import atomic_json, digest
from cad_pipeline.visual_review import codex_json, schema_object


def build(public, out):
    vector = {"type": "array", "items": {"type": "number"}}
    primitive = schema_object(
        {
            "kind": {"type": "string", "enum": ["box", "cylinder"]},
            "operation": {"type": "string", "enum": ["new", "cut", "fuse"]},
            "origin": vector,
            "size": vector,
            "axis": vector,
            "radius": {"type": "number"},
            "height": {"type": "number"},
        }
    )
    schema = schema_object(
        {"operations": {"type": "array", "items": primitive}, "observations": {"type": "string"}}
    )
    inputs = []
    with TemporaryDirectory() as tmp:
        images = []
        for p in sorted(public.glob("*.pdf")):
            inputs.append(dict(name=p.name, sha256=digest(p)))
            with pymupdf.open(p) as pdf:
                for i, page in enumerate(pdf):
                    img = Path(tmp) / (p.stem + f"-{i + 1}.png")
                    page.get_pixmap(dpi=175, alpha=False).save(img)
                    images.append(img)
        if not images:
            raise ValueError("Public drawing folder needs per-drawing PDFs")
        task = (public / "TASK.md").read_text(encoding="utf-8")
        inputs.append(dict(name="TASK.md", sha256=digest(public / "TASK.md")))
        prompt = (
            task + "\nInfer all nominal geometry solely from the attached public pages. Do not use tools. "
            "Describe the geometry with box/cylinder primitives in assembly coordinates. A box origin is its "
            "lower XYZ corner and size its positive XYZ lengths. Cylinder origin is the axis start (centre), "
            "unit axis and height define extrusion. Use new for each distinct solid. A cut/fuse alters the most "
            "recent solid. Emit one new for every assembly instance including repeats. Use zeroes for unused fields."
        )
        result = codex_json(prompt, schema, images, timeout=180)
    solids = []
    for row in result["operations"]:
        p = occ.gp_Pnt(*row["origin"])
        shape = (
            occ.BRepPrimAPI_MakeBox(p, *row["size"]).Shape()
            if row["kind"] == "box"
            else occ.BRepPrimAPI_MakeCylinder(
                occ.gp_Ax2(p, occ.gp_Dir(*row["axis"])), row["radius"], row["height"]
            ).Shape()
        )
        if row["operation"] == "new":
            solids.append(shape)
        else:
            operator = occ.BRepAlgoAPI_Cut if row["operation"] == "cut" else occ.BRepAlgoAPI_Fuse
            solids[-1] = operator(solids[-1], shape).Shape()
    compound = occ.TopoDS_Compound()
    builder = occ.BRep_Builder()
    builder.MakeCompound(compound)
    for solid in solids:
        builder.Add(compound, solid)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "candidate.step"
    writer = occ.STEPControl_Writer()
    if (
        writer.Transfer(compound, occ.STEPControl_AsIs) != occ.IFSelect_RetDone
        or writer.Write(str(path)) != occ.IFSelect_RetDone
    ):
        raise ValueError("Candidate STEP export failed")
    atomic_json(
        out / "drawing-only.json",
        dict(
            inputs=inputs,
            engine="codex-cli",
            tool_free_prompt=prompt,
            isolation="same-account, public images provided",
            model_output=result,
            candidate_sha256=digest(path),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("public", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    build(args.public, args.out)
