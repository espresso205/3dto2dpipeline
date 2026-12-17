"""Solid-local OCCT face graphs in model coordinates (millimetres).

IDs follow STEP occurrence order and the first visit to each located face.
Use them within the source digest and OCCT transfer that produced the graph.
Analytic axes and frames retain their original directions. On a torus,
``inward`` refers to the tube and V is the angle around its minor circle.
"""

from __future__ import annotations

from itertools import combinations
from math import cos, degrees, isfinite, sin

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.GeomAbs import (
    GeomAbs_BezierSurface,
    GeomAbs_BSplineSurface,
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Line,
    GeomAbs_OffsetSurface,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_SurfaceOfExtrusion,
    GeomAbs_SurfaceOfRevolution,
    GeomAbs_Torus,
)
from OCP.gp import gp_Vec
from OCP.GProp import GProp_GProps
from OCP.Precision import Precision
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_REVERSED,
    TopAbs_SOLID,
    TopAbs_WIRE,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import (
    TopTools_IndexedDataMapOfShapeListOfShape,
    TopTools_IndexedMapOfShape,
)


def explore(shape, kind):
    if shape is None or shape.IsNull():
        return
    it = TopExp_Explorer(shape, kind)
    while it.More():
        yield it.Current()
        it.Next()


def _finite(x):
    # OCCT also uses very large finite doubles as infinite parameter limits.
    if not isfinite(x) or Precision.IsInfinite_s(x):
        raise ValueError("Unbounded or non-finite OCCT measurement")
    return x


def _xyz(point):
    return [_finite(x) for x in point.Coord()]


def bounds(shape):
    box = Bnd_Box()
    if not shape.IsNull():
        BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid() or box.IsOpen():
        raise ValueError("Empty or unbounded STEP geometry")
    return [round(_finite(x), 7) for x in box.Get()]


def _adjacency(solid, faces):
    """Index by shared topological edge, ignoring seam repeats and poles."""
    owners = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndUniqueAncestors_s(solid, TopAbs_EDGE, TopAbs_FACE, owners)
    neighbors = [set() for _ in range(faces.Extent() + 1)]
    for i in range(1, owners.Extent() + 1):
        linked = owners.FindFromIndex(i)
        if linked.Extent() < 2 or BRep_Tool.Degenerated_s(
            TopoDS.Edge_s(owners.FindKey(i))
        ):
            continue
        # Avoid constructing an OCP list iterator per manifold edge. Keep
        # all pairs on non-manifold edges shared by three or more faces.
        if linked.Extent() == 2:
            linked = (linked.First(), linked.Last())
        for a, b in combinations(map(faces.FindIndex, linked), 2):
            neighbors[a].add(b)
            neighbors[b].add(a)
    return neighbors


def _outline(face):
    """Walk only the outer wire, adding midpoints on arcs and quarters on loops."""
    wire = BRepTools.OuterWire_s(face)
    if wire.IsNull():
        return [], False
    walk = BRepTools_WireExplorer(wire, face)
    points, linear = [], True
    while walk.More():
        edge = walk.Current()
        points.append(_xyz(BRep_Tool.Pnt_s(walk.CurrentVertex())))
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() != GeomAbs_Line:
            linear = False
            a, b = curve.FirstParameter(), curve.LastParameter()
            if edge.Orientation() == TopAbs_REVERSED:
                a, b = b, a
            steps = 4 if BRep_Tool.IsClosed_s(edge) else 2
            for i in range(1, steps):
                points.append(_xyz(curve.Value(a + (b - a) * i / steps)))
        walk.Next()
    return points, linear


def _inward(face, geometry):
    # Reversing either the face or the surface frame reverses the normal.
    return (face.Orientation() == TopAbs_REVERSED) ^ (not geometry.Direct())


def _sweep(surface):
    u0, u1 = _finite(surface.FirstUParameter()), _finite(surface.LastUParameter())
    return {"u_range_rad": [u0, u1], "span_rad": u1 - u0}


def _round_surface(face, surface, geometry):
    frame = geometry.Position()
    return {
        "axis": _xyz(frame.Direction()),
        "location_mm": _xyz(frame.Location()),
        "x_axis": _xyz(frame.XDirection()),
        "y_axis": _xyz(frame.YDirection()),
        "inward": _inward(face, geometry),
        **_sweep(surface),
    }


def _axial(surface, geometry, angle=0.0):
    """Local axial offsets from the reference section, even for a tilted axis.

    Cone V measures slant length. For trimmed walls these are the limiting
    sections of the UV domain, which need not be complete circular rims.
    """
    vs = [_finite(surface.FirstVParameter()), _finite(surface.LastVParameter())]
    zs = [v * cos(angle) for v in vs]
    origin = geometry.Location()
    axis = gp_Vec(geometry.Axis().Direction())
    result = {
        "axial_range_mm": zs,
        "axial_length_mm": zs[1] - zs[0],
        "rim_centers_mm": [_xyz(origin.Translated(axis * z)) for z in zs],
    }
    if angle:
        radius = _finite(geometry.RefRadius())
        result.update(
            reference_radius_mm=radius,
            end_radii_mm=[abs(radius + v * sin(angle)) for v in vs],
        )
    return result


def _parameters(face, surface):
    kind = surface.GetType()
    if kind == GeomAbs_Plane:
        plane = surface.Plane()
        normal = plane.Axis().Direction()
        if _inward(face, plane):
            normal.Reverse()
        points, linear = _outline(face)
        return {
            "kind": "plane",
            "normal": _xyz(normal),
            "location_mm": _xyz(plane.Location()),
            "outer_points_mm": points,
            "outer_linear": linear,
            "inner_wire_count": max(0, sum(1 for _ in explore(face, TopAbs_WIRE)) - 1),
        }
    if kind == GeomAbs_Cylinder:
        cylinder = surface.Cylinder()
        radius = _finite(cylinder.Radius())
        return {
            "kind": "cylinder",
            "radius_mm": radius,
            "diameter_mm": 2 * radius,
            **_round_surface(face, surface, cylinder),
            **_axial(surface, cylinder),
        }
    if kind == GeomAbs_Cone:
        cone = surface.Cone()
        angle = _finite(cone.SemiAngle())
        return {
            "kind": "cone",
            "semi_angle_deg": degrees(abs(angle)),
            "apex_mm": _xyz(cone.Apex()),
            **_round_surface(face, surface, cone),
            **_axial(surface, cone, angle),
        }
    if kind in (GeomAbs_Torus, GeomAbs_Sphere):
        if kind == GeomAbs_Torus:
            geom = surface.Torus()
            data = {
                "kind": "torus",
                "major_radius_mm": _finite(geom.MajorRadius()),
                "minor_radius_mm": _finite(geom.MinorRadius()),
            }
        else:
            geom = surface.Sphere()
            data = {"kind": "sphere", "radius_mm": _finite(geom.Radius())}
        data.update(
            v_range_rad=[
                _finite(surface.FirstVParameter()),
                _finite(surface.LastVParameter()),
            ],
            **_round_surface(face, surface, geom),
        )
        return data
    if kind in (GeomAbs_BSplineSurface, GeomAbs_BezierSurface):
        return {
            "kind": "bspline" if kind == GeomAbs_BSplineSurface else "bezier",
            "u_degree": surface.UDegree(),
            "v_degree": surface.VDegree(),
            "u_poles": surface.NbUPoles(),
            "v_poles": surface.NbVPoles(),
            "u_rational": surface.IsURational(),
            "v_rational": surface.IsVRational(),
            "u_periodic": surface.IsUPeriodic(),
            "v_periodic": surface.IsVPeriodic(),
        }
    if kind == GeomAbs_SurfaceOfRevolution:
        axis = surface.AxeOfRevolution()
        return {
            "kind": "revolution",
            "axis": _xyz(axis.Direction()),
            "location_mm": _xyz(axis.Location()),
            **_sweep(surface),
        }
    if kind == GeomAbs_SurfaceOfExtrusion:
        return {"kind": "extrusion", "axis": _xyz(surface.Direction())}
    if kind == GeomAbs_OffsetSurface:
        return {"kind": "offset", "offset_mm": _finite(surface.OffsetValue())}
    return {"kind": "other"}


def extract_topology(root):
    """Keep solid occurrences only. Loose shells and sheets have no material side."""
    rows = []
    body_count = 0
    for body_count, solid in enumerate(explore(root, TopAbs_SOLID), 1):
        faces = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(solid, TopAbs_FACE, faces)
        neighbors = _adjacency(solid, faces)
        prefix = f"B{body_count}.F"
        for i, item in enumerate(faces, 1):
            face = TopoDS.Face_s(item)
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props, 1e-8)
            rows.append(
                {
                    "id": f"{prefix}{i}",
                    "body": body_count,
                    "area_mm2": _finite(props.Mass()),
                    "centroid_mm": _xyz(props.CentreOfMass()),
                    "bounds_mm": bounds(face),
                    "neighbors": [f"{prefix}{j}" for j in sorted(neighbors[i])],
                    **_parameters(face, BRepAdaptor_Surface(face)),
                }
            )
    return {"body_count": body_count, "face_count": len(rows), "faces": rows}
