"""Detect a periodic mid-plane tooth profile and measure the two revolved crown boundaries."""

import math

import numpy as np
from scipy.spatial import cKDTree
from simplecadapi._cpp._native import _occt as occ

from case_tools import draw
from case_tools.model import indexed
from .sheets import n


def measure(shape, facts):
    if facts.get("unbound_surfaces") != ["GeomAbs_Torus"]:
        return None
    faces = indexed(shape, occ.TopAbs_FACE)
    crowns = {}
    for i, f in enumerate(faces, 1):
        sf = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(f))
        if sf.GetType() != occ.GeomAbs_Torus:
            continue
        torus = sf.Torus()
        if abs(torus.Axis().Direction().Z()) < 0.999999:
            return None
        center = np.array(torus.Location().Coord())
        radius = torus.MajorRadius()
        minor = torus.MinorRadius()
        arc = []
        for t in np.linspace(sf.FirstVParameter(), sf.LastVParameter(), 41):
            x, y, z = sf.Value(sf.FirstUParameter(), float(t)).Coord()
            arc.append([math.hypot(x - center[0], y - center[1]), z])
        key = tuple(round(v, 4) for v in (*center, radius, minor, *arc[0], *arc[-1]))
        crowns.setdefault(key, dict(center=center.tolist(), radius=radius, minor=minor, arc=arc, faces=[]))[
            "faces"
        ].append(i)
    if len(crowns) != 2:
        return None
    top, bot = sorted(crowns.values(), key=lambda c: -np.mean(np.asarray(c["arc"])[:, 1]))
    axis = np.array(top["center"][:2])
    if np.linalg.norm(axis - bot["center"][:2]) > 1e-4:
        return None
    flat_top = max(p[1] for p in top["arc"])
    flat_base = min(p[1] for p in bot["arc"])
    z = (flat_top + flat_base) / 2
    section = occ.BRepAlgoAPI_Section(shape, occ.gp_Pln(occ.gp_Pnt(0, 0, z), occ.gp_Dir(0, 0, 1)), False)
    section.Build()
    if not section.IsDone():
        return None
    curves = []
    for e in indexed(section.Shape(), occ.TopAbs_EDGE):
        c = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(e))
        start, end = c.FirstParameter(), c.LastParameter()
        uv = np.array([c.Value(float(t)).Coord()[:2] for t in np.linspace(start, end, 17)]) - axis
        if np.linalg.norm(uv[0] - uv[-1]) < 1e-5:
            continue  # complete coaxial bores are annotated separately
        if c.GetType() not in (occ.GeomAbs_Circle, occ.GeomAbs_Line):
            return None
        is_arc = c.GetType() == occ.GeomAbs_Circle
        center = (np.array(c.Circle().Location().Coord()[:2]) - axis).tolist() if is_arc else []
        curves.append(
            dict(
                points=uv,
                center=center,
                r=c.Circle().Radius() if is_arc else 0,
                angle=math.atan2(uv[8, 1], uv[8, 0]),
                length=end - start,
            )
        )
    if len(curves) < 12:
        return None
    # A valid pitch permutes real sampled edges bijectively, including both handed flanks and straight segments.
    middle = np.array([c["points"][8] for c in curves])
    tree = cKDTree(middle)

    def symmetry(count):
        angle = math.tau / count
        rotate = np.array([[math.cos(angle), math.sin(angle)], [-math.sin(angle), math.cos(angle)]])
        delta, indices = tree.query(middle @ rotate)
        if np.percentile(delta, 88) > 0.003 or len(set(indices)) != len(curves):
            return False
        matches = 0
        for c, j in zip(curves, indices):
            p = c["points"] @ rotate
            q = curves[j]["points"]
            matches += min(np.abs(p - q).max(), np.abs(p - q[::-1]).max()) <= 0.003
        return matches >= 0.85 * len(curves)

    count = next(
        (k for k in range(min(160, len(curves) // 2), 3, -1) if len(curves) % k == 0 and symmetry(k)), None
    )
    if not count:
        return None
    ends = np.array([c["points"][0] for c in curves] + [c["points"][-1] for c in curves])
    closest = ends[np.argmin(np.linalg.norm(ends, axis=1))]
    angle = math.atan2(closest[1], closest[0]) - 0.000001
    sector = sorted(
        [c for c in curves if (c["angle"] - angle) % math.tau < math.tau / count],
        key=lambda c: (c["angle"] - angle) % math.tau,
    )
    if len(sector) * count != len(curves):
        return None
    exceptions = []
    visited = set()
    for k in range(count):
        a = k * math.tau / count
        rot = np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
        for index, c in enumerate(sector):
            projected = c["points"] @ rot
            _, j = tree.query(projected[8])
            if j in visited:
                return None
            visited.add(j)
            actual = curves[j]
            delta = min(
                np.abs(projected - actual["points"]).max(), np.abs(projected - actual["points"][::-1]).max()
            )
            if delta > 0.003:
                exceptions.append(dict(actual, repeat=k, edge=index + 1))
    if len(exceptions) > len(curves) / 3:
        return None
    return dict(top=top, bottom=bot, axis=axis, z=z, count=count, curves=sector, exceptions=exceptions)


def add_details(sheet, profile, facts):
    sector = profile["curves"]
    points = np.concatenate([c["points"] for c in sector])
    lo, hi = points.min(axis=0), points.max(axis=0)
    scale = min(125 / max(hi[0] - lo[0], 1), 95 / max(hi[1] - lo[1], 1))

    def pos(p):
        return (np.array([86, 109]) + scale * (p - (lo + hi) / 2)).tolist()

    count = profile["count"]
    fmt = lambda p: " / ".join(n(v) for v in p)
    # Keep variant flanks in the same template. Their coordinates explicitly replace the rotated edge.
    detail = sector + profile["exceptions"]
    for start in range(0, len(detail), 4):
        sheet.sheet("Detail T / one tooth at mid-thickness")
        sheet.text(15, 191, f"DETAIL T   {count}X equally spaced   Pitch {n(360 / count)} deg", 3.3)
        sheet.text(15, 183, "Top view. Local X/Y coordinates are measured from the bore axis.", 2.65)
        sheet.text(
            15,
            33,
            f"Section Z {n(profile['z'] - facts['bounds_mm'][2])}. Repeat the complete sector about Z.",
            2.7,
        )
        subset = list(enumerate(detail[start : start + 4], start + 1))
        exceptional = any("repeat" in c for _, c in subset)
        if exceptional:
            all_points = np.concatenate([c["points"] for _, c in subset])
            lo, hi = all_points.min(axis=0), all_points.max(axis=0)
            scale = min(125 / max(hi[0] - lo[0], 1), 95 / max(hi[1] - lo[1], 1))
        for c in [c for _, c in subset] if exceptional else sector:
            xy = [sheet.xy(pos(p)) for p in c["points"]]
            if c["r"]:
                center = sheet.xy(pos(np.array(c["center"])))
                a, b = xy[0], xy[-1]

                def angle(p):
                    return math.degrees(math.atan2(p[1] - center[1], p[0] - center[0])) % 360

                if (angle(xy[8]) - angle(a)) % 360 > (angle(b) - angle(a)) % 360:
                    a, b = b, a
                sheet.m.add_arc(center, c["r"] * scale, angle(a), angle(b), dxfattribs={"layer": draw.INK})
            else:
                draw.line(sheet.m, xy[0], xy[-1], draw.INK)
        subset.sort(key=lambda pair: -pair[1]["points"][8, 1])
        for i, (label, c) in enumerate(subset):
            label = (
                f"Replace T{c['edge']} at +{n(c['repeat'] * 360 / count)} deg"
                if "repeat" in c
                else f"T{label}"
            )
            caption = label + "   " + (f"R{n(c['r'])}" if c["r"] else "Straight")
            lines = [caption, "From  " + fmt(c["points"][0]), "To      " + fmt(c["points"][-1])]
            if c["r"]:
                lines.append("Centre  " + fmt(c["center"]))
            sheet.callout(pos(c["points"][8]), 174, 159 - i * 32, lines, "Tooth edge " + str(label))
    sheet.sheet("Axial section / revolved tooth crown")
    sheet.text(15, 191, "SECTION C-C   /   radial distance r from bore axis", 3.3)
    sheet.text(15, 183, "Revolve the crown about Z. Trim the extruded tooth between the two arcs.", 2.7)
    curves = [profile["top"], profile["bottom"]]
    points = np.concatenate([c["arc"] for c in curves])
    lo, hi = points.min(axis=0), points.max(axis=0)
    scale = min(106 / max(hi[0] - lo[0], 1), 108 / max(hi[1] - lo[1], 1))
    z0 = facts["bounds_mm"][2]
    for idx, c in enumerate(curves):
        arc = np.array(c["arc"])
        xy = np.array([79, 113]) + scale * (arc - (lo + hi) / 2)
        sheet.m.add_lwpolyline([sheet.xy(p) for p in xy], dxfattribs={"layer": draw.INK})
        lines = [
            ("Upper" if idx == 0 else "Lower") + f"  R{n(c['minor'])}",
            "Centre r/Z  " + fmt([c["radius"], c["center"][2] - z0]),
            "End r/Z  " + fmt([*arc[0, :1], arc[0, 1] - z0]),
            "End r/Z  " + fmt([*arc[-1, :1], arc[-1, 1] - z0]),
        ]
        sheet.callout(xy[20], 158, 152 - 74 * idx, lines, "Crown meridian", c["faces"])
    sheet.text(
        15, 31, "r increases to the right. Z increases upward. Continue the planar faces inward.", 2.6
    )
