"""Read a periodic mechanical drawing as circular sketch edges, a revolved crown and a hub."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import math

import pymupdf
from cad_pipeline.storage import digest, atomic_json
from cad_pipeline.visual_review import codex_json, schema_object


def observe(public, out):
    vector = {"type": "array", "items": {"type": "number"}}
    number = {"type": "number"}
    edge = schema_object(
        dict(label={"type": "integer"}, rotation=number, start=vector, end=vector, centre=vector)
    )
    crown = schema_object(dict(centre=vector, start=vector, end=vector))
    schema = schema_object(
        dict(
            count={"type": "integer"},
            edges={"type": "array", "items": edge},
            upper=crown,
            lower=crown,
            hub_radius=number,
            hub_z=vector,
            bore_radius=number,
            observations={"type": "string"},
        )
    )
    pdf = next(public.glob("*.pdf"))
    task = public / "TASK.md"
    prompt = (
        task.read_text(encoding="utf8")
        + "\nRead the dimensions from these public page images only. No tools. Encode every sketch edge in the pitch sector T1,T2,... by its actual local XY From/To/Centre. Empty centre for lines. Rotation=0 for base edges. For exceptions give replaced label, rotation in degrees, and the printed replacement XY in its absolute orientation. Upper/lower crown centre,start,end are r/Z pairs. Hub Z is its lower and upper extent. Give actual radius of hub and bore, not diameter."
    )
    with TemporaryDirectory() as tmp, pymupdf.open(pdf) as doc:
        images = []
        for i, page in enumerate(doc):
            img = Path(tmp) / f"public-page-{i + 1}.png"
            page.get_pixmap(dpi=200, alpha=False).save(img)
            images.append(img)
        result = codex_json(prompt, schema, images, timeout=300)
        atomic_json(
            out / "drawing-only.json",
            dict(
                engine="codex-cli",
                isolation="same-account, public page images only",
                inputs=[dict(name=p.name, sha256=digest(p)) for p in (pdf, task)],
                image_hashes=[digest(p) for p in images],
                prompt=prompt,
                model_output=result,
            ),
        )


def construct(result, out):
    import numpy as np
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeEdge
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol, BRepPrimAPI_MakePrism, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Pnt, gp_Vec, gp_Dir, gp_Ax1, gp_Ax2, gp_Trsf
    from OCP.GC import GC_MakeArcOfCircle
    from OCP.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopLoc import TopLoc_Location
    from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
    from OCP.IFSelect import IFSelect_RetDone
    from scipy.spatial import cKDTree

    def curve(a, b, c, radial=False):
        def point(v):
            x, y = v
            return gp_Pnt(x, 0, y) if radial else gp_Pnt(x, y, 0)

        if c is None:
            return BRepBuilderAPI_MakeEdge(point(a), point(b)).Edge()
        u, v = a - c, b - c
        mid = u / np.linalg.norm(u) + v / np.linalg.norm(v)
        mid = c + mid / np.linalg.norm(mid) * (np.linalg.norm(u) + np.linalg.norm(v)) / 2
        circ = GC_MakeArcOfCircle(point(a), point(mid), point(b)).Value()
        return BRepBuilderAPI_MakeEdge(circ).Edge()

    base = {e["label"]: e for e in result["edges"] if not e["rotation"]}
    overrides = {(round(e["rotation"], 2), e["label"]): e for e in result["edges"] if e["rotation"]}
    edges = []
    for k in range(result["count"]):
        angle = 360 * k / result["count"]
        t = math.radians(angle)
        rot = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
        for label, e in base.items():
            override = overrides.get((round(angle, 2), label))
            row = override or e
            edges.append(
                [
                    None if not row[key] else (np.asarray(row[key]) if override else rot @ row[key])
                    for key in ("start", "end", "centre")
                ]
            )
    # Printed coordinates are rounded independently. Join only endpoints within drawing precision.
    ends = np.array([p for a, b, c in edges for p in (a, b)])
    tree = cKDTree(ends)
    for i, j in tree.query_pairs(0.012):
        ends[i] = ends[j] = (ends[i] + ends[j]) / 2
    sequence = TopTools_ListOfShape()
    for i, (_, _, c) in enumerate(edges):
        sequence.Append(curve(ends[2 * i], ends[2 * i + 1], c))
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(sequence)
    if not wire.IsDone() or not wire.Wire().Closed():
        raise ValueError("Printed sketch edges do not close")
    top, bottom = (result[k] for k in ("upper", "lower"))
    outline = BRepBuilderAPI_MakeWire()
    low = sorted([bottom["start"], bottom["end"]])
    high = sorted([top["start"], top["end"]])
    coords = [[0, low[0][1]], *low, *reversed(high), [0, high[0][1]]]
    for i, a in enumerate(coords):
        b = coords[(i + 1) % len(coords)]
        c = bottom["centre"] if i == 1 else top["centre"] if i == 3 else None
        outline.Add(curve(np.array(a), np.array(b), np.array(c) if c else None, True))
    axis = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    envelope = BRepPrimAPI_MakeRevol(BRepBuilderAPI_MakeFace(outline.Wire()).Face(), axis).Shape()
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    thickness = high[0][1] - low[0][1]
    tr = gp_Trsf()
    tr.SetTranslation(gp_Vec(0, 0, low[0][1]))
    tooth = BRepPrimAPI_MakePrism(face.Moved(TopLoc_Location(tr)), gp_Vec(0, 0, thickness)).Shape()
    wheel = BRepAlgoAPI_Common(tooth, envelope).Shape()

    def cylinder(r, z0, z1):
        ax = gp_Ax2(gp_Pnt(0, 0, z0), gp_Dir(0, 0, 1))
        return BRepPrimAPI_MakeCylinder(ax, r, z1 - z0).Shape()

    z0, z1 = result["hub_z"]
    merged = BRepAlgoAPI_Fuse(wheel, cylinder(result["hub_radius"], z0, z1)).Shape()
    final = BRepAlgoAPI_Cut(
        merged, cylinder(result["bore_radius"], min(z0, low[0][1]) - 1, max(z1, high[0][1]) + 1)
    ).Shape()
    solids = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(final, TopAbs_SOLID, solids)
    if solids.Extent() != 1:
        raise ValueError("Expected one connected sprocket solid")
    writer = STEPControl_Writer()
    if (
        writer.Transfer(final, STEPControl_AsIs) != IFSelect_RetDone
        or writer.Write(str(out / "candidate.step")) != IFSelect_RetDone
    ):
        raise ValueError("Cannot write candidate STEP")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("public", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--replay", action="store_true")
    args = p.parse_args()
    if not args.replay:
        observe(args.public, args.out)
    construct(json.loads((args.out / "drawing-only.json").read_bytes())["model_output"], args.out)
