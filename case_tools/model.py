"""Measure the audited STEP revision. Face selectors below are scoped to its hash."""
import hashlib
import math
from pathlib import Path

from simplecadapi._cpp.occt.Bnd import Bnd_Box
from simplecadapi._cpp.occt.BRepBndLib import BRepBndLib
from simplecadapi._cpp.occt.BRepAdaptor import BRepAdaptor_Surface
from simplecadapi._cpp.occt.GeomAbs import GeomAbs_Cylinder
from simplecadapi._cpp.occt.TopAbs import TopAbs_FACE, TopAbs_SOLID, TopAbs_SHELL
from simplecadapi._cpp.occt.TopExp import TopExp
from simplecadapi._cpp.occt.TopoDS import TopoDS
from simplecadapi._cpp.occt.TopTools import TopTools_IndexedMapOfShape
from simplecadapi._cpp.occt.BRep import BRep_Tool
from simplecadapi.inspect.brep.io import load_step_rshape, measure_shape_mass_rtuple

SOURCE_SHA256 = "ee28ab7d424d166a28d2e92eabe38c1a5dab59d0ca169cd2e3516e0e8015af41"


def indexed(shape, kind):
    items = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, items)
    return [items.FindKey(i) for i in range(1, items.Extent() + 1)]


def bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return tuple(round(v, 7) + 0.0 for v in box.Get())


def measure(source):
    source = Path(source)
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise ValueError("This reviewed drawing plan is bound to a specific STEP revision.")
    shape = load_step_rshape(source)
    faces = {i: TopoDS.Face_s(f) for i, f in enumerate(indexed(shape, TopAbs_FACE), 1)}
    solids, shells = indexed(shape, TopAbs_SOLID), indexed(shape, TopAbs_SHELL)
    if len(solids) != 1 or not all(BRep_Tool.IsClosed_s(s) for s in shells):
        raise ValueError("Expected one valid closed solid")
    xmin, ymin, zmin, xmax, ymax, zmax = bounds(shape)
    cylinders = {}
    for i, face in faces.items():
        ad = BRepAdaptor_Surface(face)
        if ad.GetType() == GeomAbs_Cylinder:
            cylinder = ad.Cylinder()
            x, y, z = cylinder.Location().Coord()
            cylinders[i] = dict(center=[round(x-xmin, 7), round(y-ymin, 7), round(z-zmin, 7)],
                                axis=[round(a) for a in cylinder.Axis().Direction().Coord()],
                                radius=round(cylinder.Radius(), 7),
                                sweep=round(math.degrees(ad.LastUParameter()-ad.FirstUParameter()), 7),
                                bounds=bounds(face))
    bore_ids = [i for i,c in cylinders.items() if abs(c["axis"][0]) == 1 and c["sweep"] == 360]
    main_id = max(bore_ids, key=lambda i: cylinders[i]["radius"])
    bolt_ids = sorted(set(bore_ids)-{main_id})
    slot_ids = [i for i,c in cylinders.items() if abs(c["axis"][2]) == 1 and c["sweep"] == 180]
    if len(bolt_ids) != 4 or len(slot_ids) != 4:
        raise ValueError("Unexpected hole or slot pattern")
    bolts = sorted([cylinders[i]["center"][1:] for i in bolt_ids])
    slots = sorted([cylinders[i]["center"][:2] for i in slot_ids])
    _, cy, cz = cylinders[main_id]["center"]
    def chamfer_leg(face_id, axis):
        plane = BRepAdaptor_Surface(faces[face_id]).Plane()
        p, n = plane.Location().Coord(), plane.Axis().Direction().Coord()
        intercept = p[axis] + n[1] * (p[1] - ymin) / n[axis]
        return round(intercept-xmin if axis == 0 else zmax-intercept, 7)
    leg = chamfer_leg(11, 0)
    if not math.isclose(leg, chamfer_leg(34, 2), abs_tol=1e-6):
        raise ValueError("Top and toe corner treatments differ")
    ribs = sorted({(cylinders[i]["center"][0], cylinders[i]["center"][2]) for i in (21,25,27,33)})
    inner = cylinders[23]
    outer = cylinders[7]
    th_b = bounds(faces[5])[2] - zmin
    th_u = xmax - bounds(faces[29])[0]
    web_t = bounds(faces[24])[1] - ymin
    def through(ids, axis, thickness):
        return all(math.isclose(cylinders[i]["bounds"][axis+3] - cylinders[i]["bounds"][axis],
                                thickness, abs_tol=1e-6) for i in ids)
    if not through(bore_ids, 0, th_u) or not through(slot_ids, 2, th_b):
        raise ValueError("A hole no longer extends through its plate")
    facts = dict(source_sha256=SOURCE_SHA256, solid_count=1, closed_shell_count=len(shells),
                 face_count=len(faces), volume_mm3=measure_shape_mass_rtuple(shape, "volume")[0],
                 x0=xmin, y0=ymin, z0=zmin, depth=xmax-xmin, width=ymax-ymin, height=zmax-zmin,
                 bolt_centers=bolts, bolt_d=2*cylinders[bolt_ids[0]]["radius"], bore=[cy,cz],
                 bore_d=2*cylinders[main_id]["radius"], slot_centers=slots,
                 slot_r=cylinders[slot_ids[0]]["radius"], plate_t=th_u, base_t=th_b, web_t=web_t,
                 web_centers=ribs, web_r=cylinders[21]["radius"], inner_r=inner["radius"],
                 outer_r=outer["radius"], inner_center=[inner["center"][0],inner["center"][2]],
                 outer_center=[outer["center"][0],outer["center"][2]], corner_leg=leg,
                 corner_r=cylinders[3]["radius"], feature_faces=dict(
                     mount_holes=bolt_ids, main_bore=[main_id], slots=slot_ids, root=[7,23],
                     webs=[21,22,24,25,26,27,32,33], chamfers=[1,11,34,37],
                     corner_blends=[3,4,9,12,30,31,35,38]))
    return shape, facts

