"""Exact longitudinal XZ profiles and a DXF-only rebuild of the two-strip clamp."""

from pathlib import Path

import ezdxf
import numpy as np
from scipy.interpolate import BSpline, PPoly

LAYERS = ("LOWER_OUT", "LOWER_IN", "UPPER_IN", "UPPER_OUT")


def extrema(curve):
    spline = BSpline(curve["knots"], curve["poles"], curve["degree"])
    z = BSpline(spline.t, spline.c[:, 1], spline.k)
    t = PPoly.from_spline(z.derivative()).roots(extrapolate=False)
    t = t[np.isfinite(t)]
    high = z(t) > (z(t).min() + z(t).max()) / 2
    return spline(t[high & (z.derivative(2)(t) < 0)]), spline(t[np.argmin(z(t))])


def extract(source, target):
    from cad_pipeline.swept_clamp import measure
    from case_tools.compare_step import read_step

    from .clamp_sheet import fits

    data = measure(read_step(source))
    curves = data.pop("curves")
    inner, low = extrema(curves[2])
    outer, _ = extrema(curves[3])
    if (
        not len(inner)
        or len(inner) != len(outer)
        or any(c["degree"] != 3 for c in curves)
    ):
        raise ValueError("Incomplete clamp seat array")
    data.update(
        stations=np.column_stack((inner, outer)).tolist(),
        min_gap=2 * float(low[1]),
        min_x=float(low[0]),
        height=2 * float(outer[:, 1].max()),
        first=float(inner[0, 0]),
        last=data["length"] - float(inner[-1, 0]),
    )
    if not fits(data) or any(
        abs(c["poles"][-1][1] - c["poles"][0][1]) > 0.0001
        or abs(c["poles"][0][0]) > 0.0001
        or abs(c["poles"][-1][0] - data["length"]) > 0.0001
        for c in curves
    ):
        raise ValueError("Profile outside the verified sheet layout")
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    space = doc.modelspace()
    for name, curve in zip(LAYERS, curves, strict=True):
        doc.layers.add(name)
        space.add_open_spline(
            curve["poles"],
            degree=curve["degree"],
            knots=curve["knots"],
            dxfattribs={"layer": name},
        )
    for i in (0, 2):
        for end in (0, -1):
            space.add_line(curves[i]["poles"][end], curves[i + 1]["poles"][end])
    doc.set_modelspace_vport(720, (data["length"] / 2, 0))
    doc.saveas(target)
    # Check every control point, multiplicity and knot after DXF serialization.
    back = read_profiles(target)
    for c, e in zip(curves, back, strict=True):
        if (
            e.dxf.degree != c["degree"]
            or list(e.knots) != c["knots"]
            or not np.array_equal(np.asarray(e.control_points)[:, :2], c["poles"])
        ):
            raise ValueError("DXF spline differs from STEP")
    data["control_points"] = [len(e.control_points) for e in back]
    return data


def read_profiles(path):
    doc = ezdxf.readfile(path)
    if doc.units != ezdxf.units.MM or doc.audit().has_errors:
        raise ValueError("Invalid profile DXF")
    edges = doc.modelspace().query("SPLINE")
    found = {e.dxf.layer: e for e in edges}
    if len(edges) != 4 or set(found) != set(LAYERS):
        raise ValueError("Expected four distinct profile splines")
    return [found[k] for k in LAYERS]


def rebuild(path, width, output, *, start=0):
    """Use the dimensioned width and DXF profiles, without loading original geometry."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeWire,
    )
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.Geom import Geom_BSplineCurve
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
    from OCP.TopoDS import TopoDS, TopoDS_Compound

    if width <= 0 or output.exists():
        raise ValueError("Expected a positive width and a new STEP file")
    splines = []
    for e in read_profiles(path):
        poles = TColgp_Array1OfPnt(1, len(e.control_points))
        for i, (x, z, _) in enumerate(e.control_points, 1):
            poles.SetValue(i, gp_Pnt(x + start, -width / 2, z))
        k, m = np.unique(e.knots, return_counts=True)
        knots, mults = (
            TColStd_Array1OfReal(1, len(k)),
            TColStd_Array1OfInteger(1, len(k)),
        )
        for i, (value, count) in enumerate(zip(k, m, strict=True), 1):
            knots.SetValue(i, float(value))
            mults.SetValue(i, int(count))
        splines.append(Geom_BSplineCurve(poles, knots, mults, e.dxf.degree))
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for a, b in (splines[:2], splines[2:]):
        wire = BRepBuilderAPI_MakeWire()
        wire.Add(BRepBuilderAPI_MakeEdge(a).Edge())
        wire.Add(BRepBuilderAPI_MakeEdge(a.EndPoint(), b.EndPoint()).Edge())
        wire.Add(TopoDS.Edge_s(BRepBuilderAPI_MakeEdge(b).Edge().Reversed()))
        wire.Add(BRepBuilderAPI_MakeEdge(b.StartPoint(), a.StartPoint()).Edge())
        face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
        solid = BRepPrimAPI_MakePrism(face, gp_Vec(0, width, 0)).Shape()
        if not BRepCheck_Analyzer(solid).IsValid():
            raise ValueError("Invalid reconstructed strip")
        builder.Add(compound, solid)
    writer = STEPControl_Writer()
    if (
        writer.Transfer(compound, STEPControl_AsIs) != IFSelect_RetDone
        or writer.Write(str(output)) != IFSelect_RetDone
    ):
        raise RuntimeError("STEP rebuild failed")


def verify(original, rebuilt):
    """Compare both sides of every strip after STEP export and fresh transfer."""
    from OCP.GeomAbs import GeomAbs_BSplineCurve
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from .measure import (
        BRepAdaptor_Curve,
        BRepGProp,
        GProp_GProps,
        IFSelect_RetDone,
        STEPControl_Reader,
        TopAbs_EDGE,
        TopAbs_SOLID,
        TopoDS,
        closed_solid,
        explore,
    )

    def inspect(path):
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.TransferRoots():
            raise ValueError("STEP transfer failed")
        shape = reader.OneShape()
        solids = list(explore(shape, TopAbs_SOLID))
        if len(solids) != 2 or not all(closed_solid(s) for s in solids):
            raise ValueError("Expected two closed solids")
        props = GProp_GProps()
        # Integrate across knot intervals. Single-span quadrature is unreliable on long splines.
        BRepGProp.VolumePropertiesGK_s(shape, props, 1e-9, True, True)
        edges = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, TopAbs_EDGE, edges)
        profiles = {}
        for edge in edges:
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
            if curve.GetType() != GeomAbs_BSplineCurve:
                continue
            samples = np.array(
                [
                    curve.Value(t).Coord()
                    for t in np.linspace(
                        curve.FirstParameter(), curve.LastParameter(), 4097
                    )
                ]
            )
            if samples[0, 0] > samples[-1, 0]:
                samples = samples[::-1]
            profiles[tuple(samples[0, 1:].round(3))] = samples
        return profiles, props.Mass()

    a, v = inspect(original)
    b, w = inspect(rebuilt)
    if len(a) != 8 or a.keys() != b.keys():
        raise ValueError("Incomplete longitudinal section coverage")
    deviation = max(float(np.linalg.norm(a[k] - b[k], axis=1).max()) for k in a)
    if not deviation <= 0.001 or not abs(v - w) <= v * 1e-5:
        raise ValueError(f"Reconstruction differs from STEP: {deviation}, {v}, {w}")
    return {
        "closed_solids": 2,
        "samples": 8 * 4097,
        "max_deviation_mm": deviation,
        "source_volume_mm3": v,
        "rebuilt_volume_mm3": w,
    }


def prepare(source, folder):
    from .prepare import save, sha

    profile = folder / "profile.dxf"
    model = folder / "rebuilt.step"
    facts = extract(source, profile)
    rebuild(profile, facts["width"], model, start=facts["start_x"])
    facts["reconstruction"] = verify(source, model)
    facts["artifacts"] = {p.name: sha(p) for p in (profile, model)}
    facts["source_sha256"] = sha(source)
    save(folder / "profiles.json", facts)


def probe(source, folder):
    """Only promote a geometric candidate after the exact profile rebuild."""
    from .clamp_sheet import SOURCE
    from .prepare import sha

    try:
        prepare(source, folder)
    except ValueError as exc:
        if sha(source) == SOURCE:
            raise
        print(f"Not a verified two-strip clamp: {exc}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("width", type=float)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=float, default=0)
    args = parser.parse_args()
    rebuild(args.profile, args.width, args.output, start=args.start)
