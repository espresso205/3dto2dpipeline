"""Geometry-bound orthographic views and component placement drawings."""

from collections import defaultdict
import math
import numpy as np

from simplecadapi._cpp._native import _occt as occ
from simplecadapi.dxf_engine.refs import project
from case_tools.model import indexed
from .sheets import ALONG, FRAMES, Drawing, fit, n, projection


def sphere_leader(face, surface, slot, patch):
    sphere = surface.Sphere()
    center, radius = np.array(sphere.Location().Coord()), sphere.Radius()
    normal, right, axes = FRAMES[slot]
    if not patch:
        return center + radius*np.array(right)
    # Intersect the actual trimmed face with the great circle seen edge-on.
    # Take the middle of the longest retained arc, away from common endpoints.
    ts = np.linspace(0, math.tau, 720, endpoint=False)
    points = center + radius*(np.cos(ts)[:, None]*right + np.sin(ts)[:, None]*np.cross(normal, right))
    classifier = occ.BRepClass_FaceClassifier()
    on_face = []
    frame = sphere.Position()
    dx, dy, dz = (np.array(v.Coord()) for v in (frame.XDirection(), frame.YDirection(), frame.Direction()))
    ulo, uhi = surface.FirstUParameter(), surface.LastUParameter()
    vlo, vhi = surface.FirstVParameter(), surface.LastVParameter()
    for point in points:
        direction = (point-center)/radius
        u = math.atan2(direction@dy, direction@dx)
        u += round(((uhi+ulo)/2-u)/math.tau)*math.tau
        v = math.asin(np.clip(direction@dz, -1., 1.))
        if not (ulo-1e-7 <= u <= uhi+1e-7 and vlo-1e-7 <= v <= vhi+1e-7):
            on_face.append(False)
            continue
        classifier.Perform(face, occ.gp_Pnt2d(u, v), 1e-7)
        on_face.append(classifier.State() in (occ.TopAbs_IN, occ.TopAbs_ON))
    starts = np.flatnonzero(on_face & ~np.roll(on_face, 1))
    if len(starts):
        stops = np.flatnonzero(~np.array(on_face) & np.roll(on_face, 1))
        lengths = [min((stops-start) % len(points)) for start in starts]
        best = int(np.argmax(lengths))
        if lengths[best] >= 3:
            return points[(starts[best] + lengths[best]//2) % len(points)]
    elif all(on_face):
        return points[0]
    # Interior patches have no silhouette arc in this view. Their longest
    # projected source edge provides a distinct, finite attachment.
    candidates = []
    for raw_edge in indexed(face, occ.TopAbs_EDGE):
        edge = occ.TopoDS.Edge_s(raw_edge)
        if occ.BRep_Tool.IsClosed_s(edge, face) or occ.BRep_Tool.Degenerated_s(edge):
            continue
        curve = occ.BRepAdaptor_Curve(edge)
        xyz = np.array([curve.Value(float(t)).Coord() for t in
                        np.linspace(curve.FirstParameter(), curve.LastParameter(), 17)])
        span = np.linalg.norm(np.diff(xyz[:, axes], axis=0), axis=1).sum()
        candidates.append((span, (xyz[8]-center) @ normal, xyz[8]))
    if candidates:
        longest = max(span for span, _, _ in candidates)
        return max((c for c in candidates if c[0] >= .95*longest), key=lambda c: c[1])[2]
    return np.array(surface.Value((surface.FirstUParameter()+surface.LastUParameter())/2,
                                  (surface.FirstVParameter()+surface.LastVParameter())/2).Coord())


def spherical_cylinder_trims(faces, start, axis, center, radius, station):
    """Join adjacent patches on one cylinder and take both sphere cuts at mid-thickness."""
    from scipy.optimize import brentq

    axes = [j for j in range(3) if j != axis]
    candidates, spheres = {}, {}
    for i, raw in enumerate(faces, 1):
        face = occ.TopoDS.Face_s(raw)
        sf = occ.BRepAdaptor_Surface(face)
        if sf.GetType() == occ.GeomAbs_Sphere:
            spheres[i] = indexed(face, occ.TopAbs_EDGE)
        if sf.GetType() != occ.GeomAbs_Cylinder:
            continue
        cyl = sf.Cylinder()
        if (abs(cyl.Axis().Direction().Coord()[axis]) > 1-1e-9 and abs(cyl.Radius()-radius) < 1e-7
                and np.linalg.norm(np.array(cyl.Location().Coord())[axes]-center) < 1e-7):
            candidates[i] = (sf, indexed(face, occ.TopAbs_EDGE))
    if start not in candidates:
        return
    members, pending = {start}, [start]
    while pending:
        edges = candidates[pending.pop()][1]
        for i, (_, other) in candidates.items():
            if i not in members and any(a.IsSame(b) for a in edges for b in other):
                members.add(i)
                pending.append(i)
    if len(members) == 1:
        return
    tips = []
    for face_id in sorted(members):
        for edge in candidates[face_id][1]:
            for sphere_id, edges in spheres.items():
                if not any(edge.IsSame(other) for other in edges):
                    continue
                curve = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(edge))
                lo, hi = curve.FirstParameter(), curve.LastParameter()
                def distance(t):
                    return curve.Value(t).Coord()[axis]-station
                if distance(lo)*distance(hi) <= 0:
                    tips.append((sphere_id, curve.Value(brentq(distance, lo, hi)).Coord()))
    if len(tips) != 2 or tips[0][0] == tips[1][0]:
        return
    major = max((candidates[j][0] for j in members), key=lambda s: s.LastUParameter()-s.FirstUParameter())
    middle = major.Value((major.FirstUParameter()+major.LastUParameter())/2,
                         (major.FirstVParameter()+major.LastVParameter())/2).Coord()
    return sorted(members), tips, middle


def feature_notes(shape, facts):
    from .drafting import bore_walls
    from .features import feature_schedule

    b = facts["bounds_mm"]
    walls, features = bore_walls(shape, b), feature_schedule(shape, b)
    faces = indexed(shape, occ.TopAbs_FACE)
    notes = defaultdict(list)
    from .trimmed_faces import socket_notes
    for slot, note in socket_notes(shape, b, features):
        notes[slot].append(note)
    for row in [
        dict(
            kind="bore",
            axis=w["axis"],
            faces=[w["face"]],
            values=[*w["center_uv_mm"], w["diameter_mm"], *w["axial_interval_mm"]],
            measurements=[
                *w["center_uv_mm"],
                w["diameter_mm"],
                w["axial_interval_mm"][1] - w["axial_interval_mm"][0],
            ],
        )
        for w in walls
    ] + features:
        axis, kind, values = row["axis"], row["kind"], row["values"]
        ai = "XYZ".index(axis)
        ui, vi = [i for i in range(3) if i != ai]
        slot = ALONG[axis]
        if kind == "plane":
            # A shoulder is dimensioned in a view that sees its station edge-on.
            slot = "front" if ai != 1 else "right"
            box = occ.Bnd_Box()
            occ.BRepBndLib.AddOptimal_s(faces[row["faces"][0] - 1], box, False, False)
            limits = box.Get()
            ix, iy = FRAMES[slot][2]
            point = [(limits[i] + limits[i + 3]) / 2 for i in (ix, iy)]
            lines = [f"{axis} 向台阶 {n(values[0])}"]
        else:
            u, v, diam, start, end = (values[0], values[1], *values[-3:])
            point = (b[ui] + u, b[vi] + v + diam / 2)
            location = f"中心 {'XYZ'[ui]} {n(u)}   {'XYZ'[vi]} {n(v)}"
            span = f"{axis} 向范围 {n(start)} 至 {n(end)}"
            through = abs(start) < 0.001 and abs(end - b[ai + 3] + b[ai]) < 0.001
            if kind == "slot":
                lines = [
                    f"长圆槽  宽 {n(diam)}   R {n(diam / 2)}",
                    location,
                    f"另一端 {'XYZ'[ui]} {n(values[2])}   {'XYZ'[vi]} {n(values[3])}",
                    "贯通" if through else span,
                ]
            else:
                label = "孔" if kind == "bore" else "外圆"
                lines = [f"{label}  Ø{n(diam)}", location]
                if kind == "bore" and not through:
                    lines += [f"深度 {n(end - start)}   {span}"]
                else:
                    lines += ["贯通" if kind == "bore" else span]
        notes[slot].append(
            dict(
                kind=kind,
                point=point,
                lines=lines,
                faces=row["faces"],
                values_mm=row.get("measurements", values),
            )
        )
    # Show the exact radii and centres of principal-axis rounded profile edges. Full holes already have callouts.
    seen = set()
    spherical_centers = []
    for raw in faces:
        surface = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(raw))
        if surface.GetType() == occ.GeomAbs_Sphere:
            center = np.asarray(surface.Sphere().Location().Coord()) - b[:3]
            if not any(np.linalg.norm(center - prior) < 1e-4 for prior in spherical_centers):
                spherical_centers.append(center)
    for i, raw in enumerate(faces, 1):
        face = occ.TopoDS.Face_s(raw)
        sf = occ.BRepAdaptor_Surface(face)
        if sf.GetType() == occ.GeomAbs_Sphere:
            sphere = sf.Sphere()
            center_world = np.asarray(sphere.Location().Coord())
            center = center_world - b[:3]
            radius = sphere.Radius()
            u_lo, u_hi = sf.FirstUParameter(), sf.LastUParameter()
            v_lo, v_hi = sf.FirstVParameter(), sf.LastVParameter()
            axis_frame = sphere.Position()
            u_axis = np.asarray(axis_frame.XDirection().Coord())
            v_axis = np.asarray(axis_frame.Direction().Coord())
            box = occ.Bnd_Box()
            occ.BRepBndLib.AddOptimal_s(face, box, False, False)
            low, high = np.asarray(box.Get()).reshape(2, 3) - b[:3]
            scores = []
            for candidate in ("front", "right", "top"):
                axes = FRAMES[candidate][2]
                area = np.prod(np.ptp(np.vstack((low, high))[:, axes], axis=0))
                separation = min(
                    (np.linalg.norm(center[list(axes)]-other[list(axes)])
                     for other in spherical_centers if np.linalg.norm(center-other) > 1e-4),
                    default=1.0,
                )
                scores.append((area*min(separation, 2*radius), candidate))
            slot = max(scores)[1]
            u, v = FRAMES[slot][2]
            # Label a real point on the visible rim. A surface parameter midpoint can
            # project into empty space, or be shared with the adjacent face at a corner.
            patch = (u_hi-u_lo < math.tau-1e-6 or v_hi-v_lo < math.pi-1e-6)
            midpoint = sphere_leader(face, sf, slot, patch)
            radial = (midpoint-center_world)/radius
            material = radial * (-1 if face.Orientation() == occ.TopAbs_FORWARD else 1)
            face_type = "球冠" if patch else "球面"
            u_degrees = np.degrees([u_lo, u_hi])
            v_degrees = np.degrees([v_lo, v_hi])
            values = [*([i] if patch else []), 2*radius, *center, *u_degrees, *v_degrees, *u_axis, *v_axis, *material]
            vector = lambda v: "/".join(n(x) for x in v)
            lines = [
                f"{face_type}{' F'+str(i) if patch else ''} Ø{n(2*radius)}　圆心XYZ {vector(center)}",
                f"U°{n(u_degrees[0])}–{n(u_degrees[1])}　V°{n(v_degrees[0])}–{n(v_degrees[1])}",
                "角度轴 XYZ  U" + vector(u_axis) + "  V" + vector(v_axis),
                "材料内法向XYZ " + vector(material),
            ]
            notes[slot].append(dict(kind="sphere", point=midpoint[[u, v]].tolist(),
                                    faces=[i], lines=lines, values_mm=values))

        if sf.GetType() != occ.GeomAbs_Cylinder:
            continue
        span = sf.LastUParameter() - sf.FirstUParameter()
        if span > math.pi + 0.0001 or any(i in r["faces"] for r in features if r["kind"] == "slot"):
            continue
        cyl = sf.Cylinder()
        direction = cyl.Axis().Direction().Coord()
        ai = max(range(3), key=lambda j: abs(direction[j]))
        if abs(direction[ai]) < 0.999999:
            continue
        c = cyl.Location().Coord()
        ui, vi = [j for j in range(3) if j != ai]
        key = (ai, round(c[ui], 3), round(c[vi], 3), round(cyl.Radius(), 3))
        if key in seen:
            continue
        seen.add(key)
        mid = sf.Value(
            (sf.FirstUParameter() + sf.LastUParameter()) / 2,
            (sf.FirstVParameter() + sf.LastVParameter()) / 2,
        ).Coord()
        ends = [
            sf.Value(t, (sf.FirstVParameter() + sf.LastVParameter()) / 2).Coord()
            for t in (sf.FirstUParameter(), sf.LastUParameter())
        ]
        members = [i]
        title = f"R {n(cyl.Radius())}"
        end_label = "端点 "
        cap_ids, section_values = [], []
        if spherical_centers:
            station = (b[ai] + b[ai+3])/2
            clipped = spherical_cylinder_trims(faces, i, ai, np.array(c)[[ui, vi]], cyl.Radius(), station)
            if clipped:
                members, cuts, mid = clipped
                cap_ids, ends = zip(*cuts)
                title += "　两端裁于球冠 " + "/".join(f"F{j}" for j in cap_ids)
                section_values = [station-b[ai]]
                end_label = f"中截 {'XYZ'[ai]}{n(section_values[0])} 端 "
        notes[ALONG["XYZ"[ai]]].append(
            dict(
                kind="radius",
                point=(mid[ui], mid[vi]),
                faces=members,
                radius=cyl.Radius(),
                center=[c[ui], c[vi]],
                span=span,
                lines=[
                    title,
                    f"圆心 {'XYZ'[ui]} {n(c[ui] - b[ui])}   {'XYZ'[vi]} {n(c[vi] - b[vi])}",
                    end_label + "   ".join("/".join(n(p[j] - b[j]) for j in (ui, vi)) for p in ends),
                ],
                values_mm=[
                    cyl.Radius(),
                    *cap_ids,
                    c[ui] - b[ui],
                    c[vi] - b[vi],
                    *section_values,
                    *(p[j] - b[j] for p in ends for j in (ui, vi)),
                ],
            )
        )
    for name, entries in notes.items():
        ui, vi = FRAMES[name][2]
        coax = next(
            (r for r in features if r["kind"] == "outer cylinder" and ALONG[r["axis"]] == name), None
        )
        if not coax:
            continue
        origin = np.array(coax["values"][:2]) + [b[ui], b[vi]]
        groups = defaultdict(list)
        for r in entries:
            if r["kind"] == "radius":
                vector = np.asarray(r["point"]) - origin
                r["angle"] = math.atan2(vector[1], vector[0])
                groups[round(r["radius"], 4), round(np.linalg.norm(vector), 3), round(r["span"], 4)].append(
                    r
                )
        remove = set()
        for group in groups.values():
            ordered = sorted(group, key=lambda r: r["angle"])
            # Opposing tooth flanks often form two interleaved uniform circular arrays.
            for stride in (1, 2):
                if len(ordered) % stride or len(ordered) // stride < 4:
                    continue
                subsets = [ordered[k::stride] for k in range(stride)]
                if not all(
                    np.allclose(
                        np.diff([r["angle"] for r in sub] + [sub[0]["angle"] + math.tau]),
                        math.tau / len(sub),
                        atol=1e-5,
                    )
                    for sub in subsets
                ):
                    continue
                for sub in subsets:
                    first = sub[0]
                    first["lines"].append(f"{len(sub)} 处均布，分度角 {n(360 / len(sub))}°")
                    first["lines"].append("轴心坐标 " + " / ".join(n(x) for x in coax["values"][:2]))
                    first["values_mm"].extend([len(sub), 360 / len(sub), *coax["values"][:2]])
                    first["faces"] = [i for r in sub for i in r["faces"]]
                    remove.update(id(r) for r in sub[1:])
                break
        notes[name] = [r for r in entries if id(r) not in remove]
    from . import drill_points
    tips = drill_points.measure(shape, b)
    if tips:
        facts["drill_points"] = tips
    cone_ids = {point["faces"][0] for point in tips}
    supported = {occ.GeomAbs_Plane, occ.GeomAbs_Cylinder, occ.GeomAbs_Sphere}
    unsupported = {
        occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f)).GetType().name
        for i, f in enumerate(faces, 1)
        if i not in cone_ids and occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f)).GetType() not in supported
    }
    facts["unbound_surfaces"] = sorted(unsupported)
    facts.update(bore_walls=walls, feature_schedule=features)
    return notes


def datum(sheet, y=29):
    sheet.text(14, y, "基准 O 为外形最小 X/Y/Z。", 2.45)


def bore_section(walls, bounds):
    for wall in walls:
        ai = "XYZ".index(wall["axis"])
        start, end = wall["axial_interval_mm"]
        if abs(start) <= 0.001 and abs(end - bounds[ai + 3] + bounds[ai]) <= 0.001:
            continue
        center = list(bounds[:3])
        for i, value in zip([i for i in range(3) if i != ai], wall["center_uv_mm"]):
            center[i] += value
        return wall, center, 1 if ai != 1 else 0
    return None


def cut_markers(sheet, paper, bounds, center, axis):
    """Place section ends outside the top silhouette, with arrows looking into the retained half."""
    across = 1 - axis
    direction = np.zeros(2)
    direction[axis] = 1 if axis == 1 else -1
    for station, sign in ((bounds[across], -1), (bounds[across + 3], 1)):
        point = list(center[:2])
        point[across] = station
        tip = np.asarray(paper(*point))
        tip[across] += 2.5 * sign
        end = tip.copy()
        end[across] -= 4 * sign
        sheet.line(tip, end)
        tail = tip - 5 * direction
        sheet.line(tail, tip)
        back = tip - 1.8 * direction
        side = np.zeros(2)
        side[across] = 0.65
        sheet.m.add_solid([sheet.xy(tip), sheet.xy(back + side), sheet.xy(back - side)],
                          dxfattribs={"layer": "DIMENSIONS"})
        sheet.text(*(tail - 2.8 * direction - side), "A", 2.6)


def draw_bore_section(sheet, section, data, bounds, scale, compact):
    wall, center, cut_axis = section
    slot = "front" if cut_axis == 1 else "right"
    x, y = (205, 155) if compact else (92, 128)
    left, top = (161, 191) if compact else (16, 189)
    p = sheet.view(data, slot, x, y, scale, (left, top), hidden=False)
    sheet.views[-1]["section"] = list(center)
    sheet.text(left, top - 7, f"A—A   {'XYZ'[cut_axis]} = {n(center[cut_axis] - bounds[cut_axis])}   （基准 O）", 2.8)
    i, j = FRAMES[slot][2]
    axis = "XYZ".index(wall["axis"])
    start, end = wall["axial_interval_mm"]
    points = []
    for station in (start, end):
        point = list(center)
        point[axis] = bounds[axis] + station
        points.append(p(point[i], point[j]))
    sx, sy, ex, ey = data["lbox"]
    base = (points[0][0], p(sx, sy)[1] - 6) if axis == i else (p(ex, ey)[0] + 6, points[0][1])
    sheet.dim("Bore depth", *points, base, 0 if axis == i else 90, scale, end - start, [wall["face"]])


def note_column(rows, top, bottom, gap, line_spacing=4, text_height=2.55):
    """Place complete multiline callouts inside one column in descending feature order."""
    used = []
    for row in rows:
        height = line_spacing * (len(row["lines"]) - 1) + text_height
        if top - height < bottom:
            break
        used.append((row, top))
        top -= height + gap
    return used


def clear_leader_targets(column, paper, elbow_x, bottom, line_spacing, text_height):
    """Slide the label bank clear of neighbouring feature markers on the same view."""
    if len(column) < 2:
        return column
    last, baseline = column[-1]
    slack = baseline - (len(last["lines"]) - 1) * line_spacing - text_height - bottom
    points = np.array([paper(*row["point"]) for row, _ in column])
    best_clearance, best_shift = -1.0, 0
    for shift in range(max(0, math.floor(slack)) + 1):
        clearance = math.inf
        for i, (_, y) in enumerate(column):
            direction = np.array([elbow_x, y - shift - 0.8]) - points[i]
            others = np.delete(points, i, axis=0) - points[i]
            t = np.clip(others @ direction / max(direction @ direction, 1e-10), 0, 1)
            clearance = min(clearance, np.linalg.norm(others - t[:, None] * direction, axis=1).min())
        if clearance > best_clearance:
            best_clearance, best_shift = clearance, shift
        if clearance >= 2.2:
            break
    return [(row, y - best_shift) for row, y in column]


def ordinate_sheet(sheet, view, name, rows):
    """Give dense steps separate horizontal and vertical ordinate banks on the same projection."""
    u, v = FRAMES[name][2]
    horizontal = sorted((r for r in rows if r["lines"][0][0] == "XYZ"[u]), key=lambda r: r["point"][0])
    vertical = sorted((r for r in rows if r["lines"][0][0] == "XYZ"[v]), key=lambda r: r["point"][1])
    while horizontal or vertical:
        sheet.sheet("台阶坐标与定位")
        p = sheet.view(view, name, 111, 138, fit(view, 146, 76), (16, 188), hidden=True)
        datum(sheet)
        sheet.text(16, 181, "台阶坐标以基准 O 为零，单位 mm。", 2.7)
        groups = [(horizontal[:12], True), (vertical[:12], False)]
        for group, horizontal_axis in groups:
            for j, row in enumerate(group):
                tip = p(*row["point"])
                if horizontal_axis:
                    x = 20 + (j + 0.5) * 204 / len(group)
                    bend, end, label = (tip[0], 95), (x, 81), (x - 5, 76)
                else:
                    y = 97 + (j + 0.5) * 77 / len(group)
                    bend, end, label = (192, tip[1]), (219, y), (222, y)
                value = row["lines"][0][0] + " " + n(row["values_mm"][0])
                entities = [sheet.line(tip, bend), sheet.line(bend, end), sheet.text(*label, value)]
                sheet.m.add_circle(sheet.xy(tip), radius=0.48, dxfattribs={"layer": "DIMENSIONS"})
                sheet.record("plane", entities, value, faces=row["faces"],
                             points=[sheet.xy(tip), sheet.xy(bend)], values_mm=row["values_mm"], kind="plane")
        horizontal, vertical = horizontal[12:], vertical[12:]


def part_document(shape, facts, number, folder, stem, repair=0, part_name=None, *, source=None):
    from . import chamfered_plate
    plate = chamfered_plate.measure(shape, facts)
    if plate:
        from .drafting import bore_walls
        facts.update(chamfered_plate=plate, unbound_surfaces=[], feature_schedule=[],
                     bore_walls=bore_walls(shape, facts["bounds_mm"]))
        return chamfered_plate.document(shape, facts, number, folder, stem, plate, part_name)
    from . import turned
    meridian = turned.measure(shape, facts, source)
    if meridian:
        facts.update(unbound_surfaces=[], turned_profile=meridian)
        return turned.document(shape, facts, number, folder, stem, meridian)
    d = Drawing(
        number,
        "零件详图",
        part_name or facts.get("part_name") or number,
        facts.get("drawing_revision", "01"),
    )
    notes = feature_notes(shape, facts)
    from . import radial

    profile = radial.measure(shape, facts)
    if profile is not None:
        notes["top"] = [r for r in notes["top"] if r["kind"] != "radius"]
        facts.update(unbound_surfaces=[], tooth_count=profile["count"])
        if profile["pitch"]:
            facts["roller_seats"] = profile["pitch"]
    b = facts["bounds_mm"]
    section = bore_section(facts["bore_walls"], b)
    compact_section = False
    if section:
        wall, center, cut_axis = section
        section_data = projection(shape, "front" if cut_axis == 1 else "right", center)
        section_scale = fit(section_data, 84, 38)
        compact_section = (not profile and all(len(items) <= 2 for items in notes.values())
                           and section_scale * (wall["axial_interval_mm"][1] - wall["axial_interval_mm"][0]) >= 5)
    views = {name: projection(shape, name) for name in FRAMES}
    ordinates = {}
    for name, group in notes.items():
        planes = [row for row in group if row["kind"] == "plane"]
        if len(planes) > 6:
            ordinates[name] = planes
            notes[name] = [row for row in group if row["kind"] != "plane"]
    d.sheet("General arrangement")
    datum(d)
    scale = min(fit(v, 60 - 3 * repair, 46) for v in views.values())
    centers = dict(front=(53, 103), right=(186, 103), top=(53, 157), iso=(202, 157))
    remaining = {}
    for name, view in views.items():
        if name == "iso" and compact_section:
            draw_bore_section(d, section, section_data, b, section_scale, True)
            continue
        x, y = centers[name]
        if name in ("front", "right"):
            other = "top" if name == "front" else "iso"
            lower_box, upper_box = view["lbox"], views[other]["lbox"]
            lower_edge = y + scale * (lower_box[3] - lower_box[1]) / 2
            upper_edge = centers[other][1] - scale * (upper_box[3] - upper_box[1]) / 2
            label_y = (lower_edge + upper_edge) / 2
        else:
            label_y = y + 34
        p = d.view(view, name, x, y, scale, (x - 31, label_y), hidden=name != "iso")
        if name == "top" and section:
            cut_markers(d, p, b, section[1], section[2])
        if name == "top" and profile is not None:
            radial.pitch_note(d, profile, p)
        if name in ("front", "right"):
            u, v = FRAMES[name][2]
            low, high = p(b[u], b[v]), p(b[u + 3], b[v + 3])
            d.dim(
                "Envelope " + "XYZ"[u], low, (high[0], low[1]), (x, low[1] - 5), 0, scale, b[u + 3] - b[u]
            )
            if name == "front":
                d.dim("Envelope Z", low, (low[0], high[1]), (low[0] - 6, y), 90, scale, b[5] - b[2])
        if name in notes:
            notes[name].sort(key=lambda row: -row["point"][1])
            label_x = x + 37 + repair * 2
            if name == "right" and any(row["kind"] == "sphere" for row in notes[name]):
                label_x = min(label_x, 222)
            if name == "top":
                # Keep hub and bore leaders below the marked roller-seat chord.
                top = y + 8 if profile and profile["pitch"] else 183
                column = note_column(notes[name], top, 126.5, 1.5 + .25*repair)
            else:
                column = note_column(notes[name], y + 24, 66, 0.6 + .1*repair,
                                     line_spacing=2.8, text_height=2.0)
                column = clear_leader_targets(column, p, label_x - 5, 66, 2.8, 2.0)
            if len(column) == len(notes[name]):
                remaining[name] = []
            else:
                column = []
                remaining[name] = list(notes[name])
            for row, ordinate in column:
                target = p(*row["point"])
                d.callout(
                    target,
                    label_x,
                    ordinate,
                    row["lines"],
                    row["kind"],
                    row["faces"],
                    row["values_mm"],
                    row["kind"],
                    text_height=2.0 if name in ("front", "right") else 2.55,
                    line_spacing=2.8 if name in ("front", "right") else 4.0,
                )
    for name, rows in ordinates.items():
        ordinate_sheet(d, views[name], name, rows)
    for name, items in remaining.items():
        view = views[name]
        while items:
            column = note_column(items, 183, 70, 5 + 2 * repair)
            d.sheet(name.title() + " view / feature dimensions")
            datum(d)
            scale = fit(view, 134 + 8 * repair, 104)
            p = d.view(view, name, 92, 129, scale, (17, 190), hidden=True)
            for row, y in column:
                d.callout(
                    p(*row["point"]),
                    184,
                    y,
                    row["lines"],
                    row["kind"],
                    row["faces"],
                    row["values_mm"],
                    row["kind"],
                )
            items = items[len(column):]
    # A longitudinal section gives blind-bore termination and material side at actual scale.
    if profile is not None:
        radial.add_details(d, profile, facts)
    if section and not compact_section:
        d.sheet("Longitudinal section A-A")
        datum(d)
        draw_bore_section(d, section, section_data, b, fit(section_data, 156, 110), False)
        d.sheets[-1]["pagination_reason"] = "放大轴向剖面，显示孔底材料侧和可量取的深度。"
    from . import trimmed_faces
    limits = trimmed_faces.measure(shape, facts)
    inclines = trimmed_faces.inclined_planes(shape, b[:3]) if limits else []
    if limits:
        trimmed_faces.sheets(d, shape, facts, limits, inclines, bool(section and not compact_section))
    if limits:
        facts["surface_limits"] = limits
        facts["inclined_planes"] = inclines
    if tips := facts.get("drill_points"):
        from . import drill_points
        drill_points.sheets(d, shape, b, tips)
    document = d.save(folder, stem)
    if limits:
        document["surface_limits"] = True
        document["trim_dimensions"] = True
    if profile is not None:
        document["radial_layout"] = "tooth-table/1"
    return document


def assembly_document(shape, facts, defs, instances, folder):
    d = Drawing("A001", "装配总图", facts.get("part_name") or "装配体", facts.get("drawing_revision", "01"))
    iso = projection(shape, "iso")
    b = facts["bounds_mm"]
    compact = len(defs) <= 3 and len(instances) <= 4
    def bom(definitions, x, y, width):
        d.text(x, y, "零件明细表", 3.4)
        d.text(x, y - 8, "件号 / 详图", 2.55)
        d.text(x + width - 13, y - 8, "数量", 2.55)
        d.line((x, y - 11), (x + width, y - 11))
        for i, part in enumerate(definitions):
            ordinate = y - 16 - 7 * i
            cells = [d.text(x, ordinate, part["number"]), d.text(x + width - 11, ordinate, str(part["quantity"]))]
            d.record("BOM " + part["number"], cells, part["number"] + " | " + str(part["quantity"]),
                     part["quantity"], kind="bom")

    shared_bom = len(instances) > 12 and len(defs) <= 10
    for start in range(0, 0 if compact or shared_bom else len(defs), 12):
        d.sheet("Assembly overview / bill of materials")
        d.view(iso, "iso", 87, 113, fit(iso, 131, 117), (15, 188))
        bom(defs[start:start + 12], 169, 184, 100)
        d.text(
            15,
            32,
            "装配基准 O = 世界坐标最小点。",
            2.55,
        )
    if len(instances) > 12:
        end_view = projection(shape, "right")
        for start in range(0, len(instances), 19):
            shared = shared_bom and not start
            d.sheet("装配总图、明细与实例定位" if shared else "装配实例定位表")
            if shared:
                d.view(iso, "iso", 57, 145, fit(iso, 78, 74), (16, 190))
                bom(defs, 16, 99, 78)
                d.text(16, 15, "装配基准 O 为世界坐标最小点。", 2.5)
            else:
                d.view(end_view, "right", 58, 35, fit(end_view, 80, 32), (16, 59))
            left = 108 if shared else 16
            d.text(left, 192, "装配实例定位　单位 mm", 3.5)
            d.text(left, 185, "O 为详图基准在装配坐标中的位置。X、Y 为局部单位轴，Z = X × Y。", 2.6)
            columns = (108, 133, 191, 239) if shared else (17, 66, 152, 222)
            for x, title in zip(columns, ("实例 / 详图", "原点 (X, Y, Z)", "局部 X 方向", "局部 Y 方向")):
                d.text(x, 175, title)
            d.line((left, 171), (283, 171))
            for i, instance in enumerate(instances[start:start+19]):
                item = instance["item"]
                rot = np.array(instance["rotation"])
                texts = [f"{item:02}   {instance['number']}"]
                texts.extend(k + "  " + "/".join(n(x) for x in values)
                             for k, values in zip("OXY", (instance["origin"], rot[:,0], rot[:,1])))
                cells = [d.text(x, 166 - i * 5.2, value, 2.55) for x, value in zip(columns, texts)]
                d.record(f"装配实例 {item}", cells, " | ".join(texts), kind="instance_table")
        return d.save(folder, "drawing")
    sizes = {
        part["number"]: np.asarray(part["facts"]["centroid_mm"]) - part["facts"]["bounds_mm"][:3]
        for part in defs
    }
    per_sheet = 4 if compact else 6
    for start in range(0, len(instances), per_sheet):
        rows = instances[start : start + per_sheet]
        d.sheet("装配明细与实例定位" if compact else "Instance locations / assembly datum")
        if compact:
            bom(defs, 20, 65, 77)
            d.text(20, 24, "装配基准 O 为世界坐标最小点。", 2.55)
        else:
            d.sheets[-1]["pagination_reason"] = "位姿按四行一组排列，末行位于标题栏上方。"
        p = d.view(iso, "iso", 76, 128, fit(iso, 112, 100), (15, 188))
        d.text(143, 188, "相对零件基准 O 的位姿", 3.3)
        d.text(143, 181, "X、Y 为装配坐标系中的局部单位轴。", 2.4)
        d.text(143, 176, "Z = X × Y。原点坐标单位为 mm。", 2.4)
        placements = []
        for row in rows:
            r = np.array(row["rotation"])
            o = np.array(row["origin"])
            c = (r @ sizes[row["number"]] + o + b[:3]).tolist()
            uv = project(c, iso["frame"])
            placements.append((p(*uv), row, r, o))
        for idx, (tip, row, r, o) in enumerate(sorted(placements, key=lambda place: -place[0][1])):
            fmt = lambda v: " / ".join(n(x) for x in v)
            lines = [
                f"装配实例 {row['item']:02}   {row['number']}",
                "O   " + fmt(o),
                "X   " + fmt(r[:, 0]),
                "Y   " + fmt(r[:, 1]),
            ]
            d.callout(tip, 151, (163 - 26 * idx) if compact else (166 - 17 * idx),
                      lines, f"装配实例 {row['item']}", kind="instance")
    return d.save(folder, "drawing")
