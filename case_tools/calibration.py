"""Build and independently measure ten analytic fixtures through the production converter."""

import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from simplecadapi._cpp._native import _occt as occ

from cad_pipeline import PROJECT_URL, RECIPE
from cad_pipeline.batch import worker
from cad_pipeline.storage import atomic_json, digest, now
from cad_pipeline.workbench.inspection import inspect
from cad_pipeline.workbench.library import Revision, read


def cylinder(x, y, z, r, h):
    return occ.BRepPrimAPI_MakeCylinder(occ.gp_Ax2(occ.gp_Pnt(x, y, z), occ.gp_Dir(0, 0, 1)), r, h).Shape()


def slot(x1, x2, y, r, h):
    wire = occ.BRepBuilderAPI_MakeWire()

    def line(x, y, xx, yy):
        return occ.BRepBuilderAPI_MakeEdge(occ.gp_Pnt(x, y, 0), occ.gp_Pnt(xx, yy, 0)).Edge()

    def arc(x, angle):
        circle = occ.gp_Circ(occ.gp_Ax2(occ.gp_Pnt(x, y, 0), occ.gp_Dir(0, 0, 1), occ.gp_Dir(1, 0, 0)), r)
        return occ.BRepBuilderAPI_MakeEdge(circle, angle, angle + math.pi).Edge()

    for edge in (
        line(x1, y - r, x2, y - r),
        arc(x2, -math.pi / 2),
        line(x2, y + r, x1, y + r),
        arc(x1, math.pi / 2),
    ):
        wire.Add(edge)
    return occ.BRepPrimAPI_MakePrism(
        occ.BRepBuilderAPI_MakeFace(wire.Wire()).Face(), occ.gp_Vec(0, 0, h)
    ).Shape()


LABELS = {
    "through": "通孔板",
    "blind": "盲孔板",
    "slot": "长圆槽板",
    "shaft": "台阶轴",
    "bracket": "非对称支架",
}
FAMILY = {"through": "板件", "blind": "板件", "slot": "板件", "shaft": "回转件", "bracket": "支架"}


def fixture(kind, k):
    """Analytic expectations are in datum mm. They do not refer to B-rep face IDs."""
    w, d, h = 40 + 6 * k, 24 + 2 * k, 8 + k
    r, x, y = 2 + k, 8 + 2 * k, 9 + k
    bounds = [0, 0, 0, w, d, h]
    holes, features = [], []
    shape = occ.BRepPrimAPI_MakeBox(w, d, h).Shape()
    volume = w * d * h
    if kind in ("through", "blind"):
        depth = h if kind == "through" else 3 + k
        centres = [(x, y), (w - 9, d - 6)] if kind == "through" else [(x, y)]
        for u, v in centres:
            shape = occ.BRepAlgoAPI_Cut(shape, cylinder(u, v, h - depth, r, depth)).Shape()
            volume -= math.pi * r * r * depth
            holes.append(["Z", u, v, 2 * r, h - depth, h])
    elif kind == "slot":
        end = x + 15 + k
        shape = occ.BRepAlgoAPI_Cut(shape, slot(x, end, y, r, h)).Shape()
        volume -= (math.pi * r * r + 2 * r * (end - x)) * h
        features = [["slot", "Z", x, y, end, y, 2 * r, 0, h]]
    elif kind == "shaft":
        a, b, first, second = 5 + k, 8 + k, 12 + 2 * k, 7 + k
        shape = occ.BRepAlgoAPI_Fuse(cylinder(0, 0, 0, a, first), cylinder(0, 0, first, b, second)).Shape()
        bounds = [-b, -b, 0, b, b, first + second]
        volume = math.pi * (a * a * first + b * b * second)
        features = [
            ["outer cylinder", "Z", b, b, 2 * a, 0, first],
            ["outer cylinder", "Z", b, b, 2 * b, first, first + second],
        ]
    else:
        t, height, walls = 5 + k, 21 + k, d - 7
        upright = occ.BRepPrimAPI_MakeBox(occ.gp_Pnt(w - t, 0, h), t, walls, height - h).Shape()
        shape = occ.BRepAlgoAPI_Fuse(shape, upright).Shape()
        shape = occ.BRepAlgoAPI_Cut(shape, cylinder(x, y, 0, r, h)).Shape()
        bounds[-1] = height
        volume += t * walls * (height - h) - math.pi * r * r * h
        holes = [["Z", x, y, 2 * r, 0, h]]
        features = [["plane", "X", w - t], ["plane", "Y", walls], ["plane", "Z", h]]
    return shape, dict(bounds_mm=bounds, volume_mm3=volume, bores=holes, features=features)


def check(facts, expected):
    def close(a, b):
        return len(a) == len(b) and all(math.isclose(x, y, abs_tol=0.001) for x, y in zip(a, b))

    if not close(facts["bounds_mm"], expected["bounds_mm"]):
        raise ValueError("源件 · 外形或单位与解析尺寸不符")
    if not math.isclose(facts["volume_mm3"], expected["volume_mm3"], rel_tol=1e-7):
        raise ValueError("源件 · 体积与解析尺寸不符")
    bores = [
        [r["axis"], *r["center_uv_mm"], r["diameter_mm"], *r["axial_interval_mm"]] for r in facts["bore_walls"]
    ]
    if len(bores) != len(expected["bores"]) or any(
        not any(b[0] == e[0] and close(b[1:], e[1:]) for b in bores) for e in expected["bores"]
    ):
        raise ValueError("孔表 · 孔位、孔径、数量或轴向深度不符")
    for kind, axis, *values in expected["features"]:
        alternatives = [values]
        if kind == "slot":
            alternatives.append(values[2:4] + values[:2] + values[4:])
        if not any(
            r["kind"] == kind and r["axis"] == axis and any(close(r["values"], v) for v in alternatives)
            for r in facts["feature_schedule"]
        ):
            raise ValueError(f"特征表 · {kind} {axis} 缺少 {values}")


def build(destination):
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        folder = Path(temp) / "dataset"
        folder.mkdir()
        members = []
        for kind in LABELS:
            for k in range(2):
                shape, spec = fixture(kind, k)
                step = Path(temp) / "source.step"
                writer = occ.STEPControl_Writer()
                if (
                    writer.Transfer(shape, occ.STEPControl_AsIs) != occ.IFSelect_RetDone
                    or writer.Write(str(step)) != occ.IFSelect_RetDone
                ):
                    raise ValueError("Failed to export analytic fixture")
                sha = digest(step)
                src = Path(temp) / (sha + ".step")
                step.rename(src)
                target = folder / sha
                drawing = target / "drawing"
                drawing.mkdir(parents=True)
                result = worker([src, drawing], 120)
                if result.returncode:
                    raise ValueError(result.stderr)
                step = target / "source.step"
                src.rename(step)
                name = LABELS[kind] + f" {k + 1:02d}"
                facts = read(drawing / "model.json")
                check(facts, spec)
                pages = sorted(drawing.glob("sheet-*.png"))
                path = f"calibration/{kind}-{k + 1:02d}.step"
                rev = Revision(
                    sha,
                    sha,
                    name,
                    "01",
                    step,
                    drawing / "drawing.dxf",
                    pages,
                    drawing / "drawing.pdf",
                    drawing / "model.json",
                    drawing / "manifest.json",
                    None,
                    PROJECT_URL,
                    path,
                    FAMILY[kind],
                    None,
                    benchmark=True,
                )
                audit = inspect(rev)
                if audit["issues"] or audit["covered"] != audit["total"]:
                    raise ValueError(f"{name}: {audit['issues']} {audit['covered']}/{audit['total']}")
                credit = dict(
                    author="3dto2dpipeline",
                    license="项目生成样件",
                    evidence=PROJECT_URL + "/blob/main/case_tools/calibration.py",
                )
                members.append(
                    dict(
                        name=name,
                        family=rev.family,
                        sha256=sha,
                        step=sha + "/source.step",
                        drawing=sha + "/drawing/manifest.json",
                        drawing_manifest_sha256=digest(rev.manifest),
                        sources=[dict(origin=PROJECT_URL, path=path, revision="analytic-v1", updated=now())],
                        attribution=credit,
                        nominals=spec,
                        checks=dict(
                            passed=True,
                            covered=audit["covered"],
                            total=audit["total"],
                            dxf_sha256=audit["dxf_sha256"],
                            review_binding=audit["binding"],
                        ),
                    )
                )
        atomic_json(
            folder / "dataset.json",
            dict(schema="step-drawing-dataset/1", recipe=RECIPE, repository=PROJECT_URL, members=members),
        )
        folder.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    build(parser.parse_args().out)
