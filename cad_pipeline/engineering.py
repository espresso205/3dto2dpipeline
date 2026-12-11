"""Geometry-bound orthographic views and component placement drawings."""

from collections import defaultdict
import math
import numpy as np

from simplecadapi._cpp._native import _occt as occ
from simplecadapi.dxf_engine.refs import project
from case_tools.model import indexed
from .sheets import ALONG, FRAMES, Drawing, fit, n, projection


def feature_notes(shape, facts):
    from .drafting import bore_walls
    from .features import feature_schedule

    b = facts["bounds_mm"]
    walls, features = bore_walls(shape, b), feature_schedule(shape, b)
    faces = indexed(shape, occ.TopAbs_FACE)
    notes = defaultdict(list)
    for row in [
        dict(
            kind="bore",
            axis=w["axis"],
            faces=[w["face"]],
            values=[*w["center_uv_mm"], w["diameter_mm"], *w["axial_interval_mm"]],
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
            lines = [f"{axis} {n(values[0])}"]
        else:
            u, v, diam, start, end = (values[0], values[1], *values[-3:])
            point = (b[ui] + u, b[vi] + v + diam / 2)
            location = f"Centre  {'XYZ'[ui]} {n(u)}   {'XYZ'[vi]} {n(v)}"
            span = f"{axis} {n(start)} to {n(end)}"
            through = abs(start) < 0.001 and abs(end - b[ai + 3] + b[ai]) < 0.001
            if kind == "slot":
                lines = [
                    f"SLOT  W {n(diam)}   R {n(diam / 2)}",
                    location,
                    f"End  {'XYZ'[ui]} {n(values[2])}   {'XYZ'[vi]} {n(values[3])}",
                    "THRU" if through else span,
                ]
            else:
                label = "BORE" if kind == "bore" else "OD"
                lines = [f"{label}  Ø{n(diam)}", location]
                if kind == "bore" and not through:
                    lines += [f"DEPTH {n(end - start)}   {span}"]
                else:
                    lines += ["THRU" if kind == "bore" else span]
        notes[slot].append(dict(kind=kind, point=point, lines=lines, faces=row["faces"]))
    # Show the exact radii and centres of principal-axis rounded profile edges. Full holes already have callouts.
    seen = set()
    for i, f in enumerate(faces, 1):
        sf = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f))
        if sf.GetType() == occ.GeomAbs_Sphere:
            sph = sf.Sphere()
            c = sph.Location().Coord()
            key = tuple(round(v, 4) for v in (*c, sph.Radius()))
            if key not in seen:
                seen.add(key)
                notes["front"].append(
                    dict(
                        kind="sphere",
                        point=(c[0] + sph.Radius(), c[2]),
                        faces=[i],
                        lines=[
                            f"SPHERE Ø{n(2 * sph.Radius())}",
                            "Centre XYZ  " + " / ".join(n(c[j] - b[j]) for j in range(3)),
                        ],
                    )
                )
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
        notes[ALONG["XYZ"[ai]]].append(
            dict(
                kind="radius",
                point=(mid[ui], mid[vi]),
                faces=[i],
                radius=cyl.Radius(),
                center=[c[ui], c[vi]],
                span=span,
                lines=[
                    f"R {n(cyl.Radius())}",
                    f"Centre  {'XYZ'[ui]} {n(c[ui] - b[ui])}   {'XYZ'[vi]} {n(c[vi] - b[vi])}",
                    "Ends " + "   ".join("/".join(n(p[j] - b[j]) for j in (ui, vi)) for p in ends),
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
                    first["lines"].append(f"{len(sub)}X circular pitch {n(360 / len(sub))} deg")
                    first["lines"].append("Axis centre " + " / ".join(n(x) for x in coax["values"][:2]))
                    first["faces"] = [i for r in sub for i in r["faces"]]
                    remove.update(id(r) for r in sub[1:])
                break
        notes[name] = [r for r in entries if id(r) not in remove]
    supported = {occ.GeomAbs_Plane, occ.GeomAbs_Cylinder, occ.GeomAbs_Sphere}
    unsupported = {
        occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f)).GetType().name
        for f in faces
        if occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f)).GetType() not in supported
    }
    facts["unbound_surfaces"] = sorted(unsupported)
    facts.update(bore_walls=walls, feature_schedule=features)
    return notes


def datum(sheet, y=29):
    sheet.text(
        14, y, "Datum O = minimum X, Y, Z of the envelope.    Front X/Z    Right Y/Z    Top X/Y", 2.45
    )


def part_document(shape, facts, number, folder, stem, repair=0):
    d = Drawing(number, "Component detail" if number != "P001" else "Part detail")
    notes = feature_notes(shape, facts)
    from . import radial

    profile = radial.measure(shape, facts)
    if profile is not None:
        notes["top"] = [r for r in notes["top"] if r["kind"] != "radius"]
        facts.update(unbound_surfaces=[], tooth_count=profile["count"])
    b = facts["bounds_mm"]
    views = {name: projection(shape, name) for name in FRAMES}
    d.sheet("General arrangement")
    datum(d)
    scale = min(fit(v, 60 - 3 * repair, 46) for v in views.values())
    centers = dict(front=(53, 73), right=(186, 73), top=(53, 152), iso=(202, 152))
    for name, view in views.items():
        x, y = centers[name]
        p = d.view(view, name, x, y, scale, (x - 31, y + 34), hidden=name != "iso")
        if name in ("front", "right"):
            u, v = FRAMES[name][2]
            low, high = p(b[u], b[v]), p(b[u + 3], b[v + 3])
            d.dim(
                "Envelope " + "XYZ"[u], low, (high[0], low[1]), (x, low[1] - 5), 0, scale, b[u + 3] - b[u]
            )
            if name == "front":
                d.dim("Envelope Z", low, (low[0], high[1]), (low[0] - 6, y), 90, scale, b[5] - b[2])
        # Attach a representative feature directly on the overview. Extra views preserve room for dimension text.
        if name in notes:
            notes[name].sort(key=lambda row: -row["point"][1])
            for index, row in enumerate(notes[name][:2]):
                target = p(*row["point"])
                d.callout(
                    target,
                    x + 37 + repair * 2,
                    y + 17 - 29 * index,
                    row["lines"],
                    row["kind"],
                    row["faces"],
                )
    for name, items in notes.items():
        view = views[name]
        # With one annotation per lane, a repair increases the view size and separates dense features.
        capacity = (6, 4, 2)[repair]
        for start in range(2, len(items), capacity):
            page = sorted(items[start : start + capacity], key=lambda r: -r["point"][1])
            d.sheet(name.title() + " view / feature dimensions")
            datum(d)
            scale = fit(view, 134 + 8 * repair, 112)
            p = d.view(view, name, 95, 114, scale, (17, 190), hidden=True)
            for index, row in enumerate(page):
                y = 173 - index * (132 / max(len(page) - 1, 1)) if len(page) > 1 else 146
                d.callout(p(*row["point"]), 183, y, row["lines"], row["kind"], row["faces"])
    # A longitudinal section gives blind-bore termination and material side at actual scale.
    blind = next(
        (
            w
            for w in facts["bore_walls"]
            if abs(w["axial_interval_mm"][0]) > 0.001
            or abs(w["axial_interval_mm"][1] - (b["XYZ".index(w["axis"]) + 3] - b["XYZ".index(w["axis"])]))
            > 0.001
        ),
        None,
    )
    if profile is not None:
        radial.add_details(d, profile, facts)
    if blind:
        ai = "XYZ".index(blind["axis"])
        ui, vi = [j for j in range(3) if j != ai]
        center = list(b[:3])
        center[ui] += blind["center_uv_mm"][0]
        center[vi] += blind["center_uv_mm"][1]
        axis = 1 if ai != 1 else 0
        name = "front" if axis == 1 else "right"
        data = projection(shape, name, center)
        d.sheet("Longitudinal section A-A")
        datum(d)
        scale = fit(data, 156, 110)
        p = d.view(data, name, 109, 115, scale, (16, 189), hidden=False)
        d.text(16, 180, f"A-A   {'XYZ'[axis]} = {n(center[axis] - b[axis])}   (datum O)", 3)
        i, j = FRAMES[name][2]
        start, end = blind["axial_interval_mm"]
        center[ai] = b[ai] + start
        a = p(center[i], center[j])
        center[ai] = b[ai] + end
        z = p(center[i], center[j])
        horizontal = ai == i
        sx, sy, ex, ey = data["lbox"]
        base = (a[0], p(sx, sy)[1] - 8) if horizontal else (p(ex, ey)[0] + 8, a[1])
        d.dim("Bore depth", a, z, base, 0 if horizontal else 90, scale, end - start, [blind["face"]])
    return d.save(folder, stem)


def assembly_document(shape, facts, defs, instances, folder):
    d = Drawing("A001", "Assembly")
    iso = projection(shape, "iso")
    b = facts["bounds_mm"]
    for start in range(0, len(defs), 12):
        d.sheet("Assembly overview / bill of materials")
        d.view(iso, "iso", 87, 113, fit(iso, 131, 117), (15, 188))
        d.text(169, 184, "Bill of materials", 4)
        d.text(169, 173, "Drawing", 2.7)
        d.text(255, 173, "Quantity", 2.7)
        for idx, part in enumerate(defs[start : start + 12]):
            y = 161 - 9 * idx
            es = [d.text(169, y, part["number"]), d.text(259, y, str(part["quantity"]))]
            d.record(
                "BOM " + part["number"],
                es,
                part["number"] + " | " + str(part["quantity"]),
                part["quantity"],
            )
        d.text(
            15,
            32,
            "Assembly datum O = minimum world X, Y, Z. See component drawing numbers listed at right.",
            2.55,
        )
    sizes = {
        part["number"]: np.asarray(part["facts"]["centroid_mm"]) - part["facts"]["bounds_mm"][:3]
        for part in defs
    }
    for start in range(0, len(instances), 5):
        rows = instances[start : start + 5]
        d.sheet("Instance locations / assembly datum")
        p = d.view(iso, "iso", 76, 110, fit(iso, 112, 114), (15, 188))
        d.text(143, 188, "Placement from component datum O", 3.3)
        d.text(143, 181, "X and Y are local unit axes in the assembly frame.", 2.4)
        d.text(143, 176, "Z = X cross Y. Origin coordinates are in mm.", 2.4)
        for idx, row in enumerate(rows):
            r = np.array(row["rotation"])
            o = np.array(row["origin"])
            c = (r @ sizes[row["number"]] + o + b[:3]).tolist()
            uv = project(c, iso["frame"])
            fmt = lambda v: " / ".join(n(x) for x in v)
            lines = [
                f"{row['item']:02}   {row['number']}",
                "O   " + fmt(o),
                "X   " + fmt(r[:, 0]),
                "Y   " + fmt(r[:, 1]),
            ]
            d.callout(p(*uv), 150, 164 - 28 * idx, lines, f"Instance {row['item']}")
    return d.save(folder, "drawing")
