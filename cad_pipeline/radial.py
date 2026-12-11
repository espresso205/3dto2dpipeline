"""Detect a periodic mid-plane tooth profile and measure the two revolved crown boundaries."""

import math
import re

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
    sources = occ.TopTools_IndexedMapOfShape()
    face_ids = {}
    for i, face in enumerate(faces, 1):
        for edge in section.Generated(face):
            face_ids.setdefault(sources.Add(edge), []).append(i)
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
                faces=face_ids.get(sources.FindIndex(e), []),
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
    return dict(top=top, bottom=bot, axis=axis, z=z, count=count, curves=sector, exceptions=exceptions,
                pitch=roller_pitch(curves, count))


def roller_pitch(curves, count):
    """Measure adjacent roller-seat centres only when they form one equally spaced ring."""
    root = min(np.linalg.norm(c["points"], axis=1).min() for c in curves)
    centers, seats = [], []
    for c in curves:
        # A root arc is tangent to the dedendum circle on the inside of its own centre.
        if (not c["r"] or abs(np.linalg.norm(c["center"]) - c["r"] - root) > 0.003
                or np.linalg.norm(c["points"], axis=1).min() > root + 0.003):
            continue
        seats.extend(c["faces"])
        if not any(math.dist(p, c["center"]) < 0.003 for p in centers):
            centers.append(c["center"])
    if len(centers) != count:
        return None
    centers.sort(key=lambda p: math.atan2(p[1], p[0]))
    radii = [math.hypot(*p) for p in centers]
    chords = [math.dist(centers[i - 1], p) for i, p in enumerate(centers)]
    if max(chords) - min(chords) > 0.003 or max(radii) - min(radii) > 0.003:
        return None
    return dict(centers_xy_mm=centers, pitch_mm=sum(chords) / count, pitch_diameter_mm=2 * sum(radii) / count,
                faces=sorted(set(seats)), adjacent_chords_mm=chords)


def legacy_details(sheet, profile, facts):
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
        sheet.text(15, 191, f"T 局部详图   {count} 齿均布   分度角 {n(360 / count)}°", 3.3)
        sheet.text(15, 183, "俯视图。局部 X/Y 坐标以轴孔中心为基准。", 2.65)
        sheet.text(
            15,
            33,
            f"剖面位置 Z {n(profile['z'] - facts['bounds_mm'][2])}。完整齿形绕 Z 轴重复。",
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
                f"在 +{n(c['repeat'] * 360 / count)}° 处替换齿边 T{c['edge']}"
                if "repeat" in c
                else f"T{label}"
            )
            caption = label + "   " + (f"R{n(c['r'])}" if c["r"] else "直线")
            lines = [caption, "起点 " + fmt(c["points"][0]), "终点 " + fmt(c["points"][-1])]
            if c["r"]:
                lines.append("圆心 " + fmt(c["center"]))
            sheet.callout(pos(c["points"][8]), 174, 184 - i * 35, lines, "齿廓 " + str(label))
    sheet.sheet("Axial section / revolved tooth crown")
    sheet.text(15, 191, "C—C 轴向剖面   /   r 为至轴孔中心的径向距离", 3.3)
    sheet.text(15, 183, "冠部绕 Z 轴旋转。齿厚由上下两段圆弧限定。", 2.7)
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
            ("上部" if idx == 0 else "下部") + f"  R{n(c['minor'])}",
            "圆心 r/Z  " + fmt([c["radius"], c["center"][2] - z0]),
            "端点 r/Z  " + fmt([*arc[0, :1], arc[0, 1] - z0]),
            "端点 r/Z  " + fmt([*arc[-1, :1], arc[-1, 1] - z0]),
        ]
        sheet.callout(xy[20], 158, 152 - 54 * idx, lines, "冠部母线", c["faces"])
    sheet.text(
        15, 31, "r 向右增大，Z 向上增大。", 2.6
    )


def edge_key(c, index, count):
    return f"T{c['edge']}@{n(c['repeat'] * 360 / count)}°" if "repeat" in c else f"T{index}"


def detail_view(sheet, name, arrays, window):
    points = np.concatenate(arrays)
    lo, hi = points.min(axis=0), points.max(axis=0)
    x, y, width, height = window
    scale = min(width / max(hi[0] - lo[0], 0.001), height / max(hi[1] - lo[1], 0.001))
    origin = np.array([x, y]) - scale * (lo + hi) / 2
    sheet.sheets[-1].setdefault("detail_views", []).append(
        dict(name=name, scale=scale, offset_mm=(origin + [sheet.offset, 0]).tolist()))
    return lambda p: origin + scale * np.asarray(p), scale


def draw_edge(sheet, c, pos, scale):
    xy = [sheet.xy(pos(p)) for p in (c["points"][0], c["points"][8], c["points"][-1])]
    if not c["r"]:
        sheet.m.add_line(xy[0], xy[-1], dxfattribs={"layer": draw.INK})
        return
    center = sheet.xy(pos(c["center"]))
    a, mid, b = [math.degrees(math.atan2(y - center[1], x - center[0])) % 360 for x, y in xy]
    if (mid - a) % 360 > (b - a) % 360:
        a, b = b, a
    sheet.m.add_arc(center, c["r"] * scale, a, b, dxfattribs={"layer": draw.INK})


def edge_table(sheet, indexed_curves, outlines, window, top, count):
    pos, scale = detail_view(sheet, "齿廓", [c["points"] for c in outlines], window)
    for c in outlines:
        draw_edge(sheet, c, pos, scale)
    cols = (122, 147, 174, 211, 248)
    for x, title in zip(cols, ("齿边", "形状", "起点 X / Y", "终点 X / Y", "圆心 X / Y")):
        sheet.text(x, top, title, 2.55)
    sheet.line((121, top - 4), (284, top - 4))
    order = sorted(indexed_curves, key=lambda pair: -pair[1]["points"][8, 1])
    for i, (index, c) in enumerate(order):
        y = top - 10 - 10 * i
        key = edge_key(c, index, count)
        p = c["points"]
        fmt = lambda pt: " / ".join(n(v) for v in pt)
        text = [key, "R" + n(c["r"]) if c["r"] else "直线", fmt(p[0]), fmt(p[-1])]
        if c["r"]:
            text.append(fmt(c["center"]))
        tip = pos(p[8])
        elbow = (117, y)
        entities = [sheet.line(tip, elbow), sheet.line(elbow, (120, y))]
        entities.extend(sheet.text(x, y, value, 2.5) for x, value in zip(cols, text))
        sheet.record("齿廓 " + key, entities, " | ".join(text), faces=c["faces"],
                     points=[sheet.xy(tip), sheet.xy(elbow)], kind="tooth_edge")
        sheet.rows[-1]["feature_id"] = key


def pitch_note(sheet, profile, plan):
    pitch = profile["pitch"]
    if not pitch:
        return
    # Use the upper-right chord so its leader to the note clears both seat-centre marks.
    centers = pitch["centers_xy_mm"]
    index = min(range(len(centers)), key=lambda i: abs(math.atan2(*reversed(centers[i])) - math.pi / 2))
    seats = [index, (index - 1) % len(centers)]
    points = [plan(*(profile["axis"] + centers[i])) for i in seats]
    for x, y in points:
        draw.locator(sheet.m, sheet.xy((x, y)), 1.05)
    sheet.line(*points, layer=draw.LIGHT)
    center = np.mean(points, axis=0)
    lines = [f"节距 {n(pitch['pitch_mm'])}   （相邻齿根圆弧中心）",
             f"节圆 Ø{n(pitch['pitch_diameter_mm'])}   {profile['count']} 齿",
             f"分度角 {n(360 / profile['count'])}°"]
    sheet.callout(center, 95, 188, lines, "链轮节距", pitch["faces"], kind="chain_pitch")
    sheet.rows[-1]["seat_indices"] = seats


def add_details(sheet, profile, facts):
    count = profile["count"]
    z0 = facts["bounds_mm"][2]
    basic = list(enumerate(profile["curves"], 1))
    variants = list(enumerate(profile["exceptions"], 1))
    for start in range(0, len(basic), 9):
        sheet.sheet("齿形局部详图")
        heading = sheet.text(24, 191, f"T 齿形局部详图   {count} 齿   分度角 {n(360 / count)}°", 3.5)
        datum = sheet.text(24, 182, f"中剖面 Z {n(profile['z'] - z0)}。坐标以轴孔中心为原点，X 向右，Y 向上。", 2.75)
        sheet.record("齿形剖面基准", [heading, datum], heading.dxf.text + " | " + datum.dxf.text,
                     kind="tooth_section")
        edge_table(sheet, basic[start:start + 9], profile["curves"], (68, 127, 78, 74), 170, count)
        sheet.text(24, 37, "按分度角绕 Z 轴重复基本齿形。", 2.55)
        sheet.sheets[-1]["pagination_reason"] = "局部放大后，分列给出每条齿边的起点、终点、形状和圆心。"

    while len(variants) > 3:
        page, variants = variants[:9], variants[9:]
        sheet.sheet("局部齿形修正")
        sheet.text(24, 191, "局部齿形修正", 3.5)
        sheet.text(24, 182, "按标示角度替换相应齿边，坐标已转到实际位置。", 2.75)
        edge_table(sheet, page, [c for _, c in page], (68, 127, 78, 74), 170, count)
        sheet.sheets[-1]["pagination_reason"] = "逐项给出非重复齿边的实际方位和坐标。"

    sheet.sheet("齿廓修正与冠部母线" if variants else "冠部轴向剖面")
    if variants:
        sheet.text(24, 191, "局部齿形修正", 3.5)
        sheet.text(24, 183, "按标示角度替换相应齿边。坐标沿用 T 详图基准，已转到实际位置。", 2.75)
        edge_table(sheet, variants, [c for _, c in variants], (71, 154, 68, 32), 172, count)
    head = 125 if variants else 190
    sheet.text(24, head, "冠部母线   r–Z 剖面", 3.5)
    sheet.text(24, head - 8, "圆弧绕轴孔中心线回转。平端面从内端点向轴心延伸。", 2.7)
    crowns = [profile["top"], profile["bottom"]]
    pos, _ = detail_view(sheet, "冠部", [c["arc"] for c in crowns],
                         (72, 81, 64, 54) if variants else (76, 122, 84, 98))
    for i, c in enumerate(crowns):
        arc = np.asarray(c["arc"])
        sheet.m.add_lwpolyline([sheet.xy(pos(p)) for p in arc], dxfattribs={"layer": draw.INK})
        fmt = lambda pt: n(pt[0]) + " / " + n(pt[1] - z0)
        lines = [("上冠" if i == 0 else "下冠") + "   R" + n(c["minor"]),
                 "圆心 r / Z   " + fmt((c["radius"], c["center"][2])),
                 "端点 r / Z   " + fmt(arc[0]) + "    至    " + fmt(arc[-1])]
        sheet.callout(pos(arc[20]), 134, (105 - 22 * i) if variants else (151 - 56 * i),
                      lines, "冠部母线", c["faces"], kind="crown")
    sheet.text(24, 34, "r 向右增大，Z 向上增大。", 2.55)
    sheet.sheets[-1]["pagination_reason"] = "单列冠部轴向截面以区分 r/Z 与齿廓 X/Y 两套坐标。"


def printed_edge_key(caption):
    tooth = re.search(r"T\d+", caption)
    if not tooth:
        return None
    rotation = re.search(r"[@+]([\d.]+)\s*(?:°|deg)", caption)
    return tooth[0] + ("@" + n(float(rotation[1])) + "°" if rotation else "")


def verify_details(body, doc, rows):
    from .feature_readback import check_anchor, equal, numbers, view_for, TOL
    from .sheets import Drawing

    profile, bounds = body["profile"], body["bounds_mm"]
    count = profile["count"]
    modern = doc.get("radial_layout") == "tooth-table/1"
    issues = []
    legacy_points = {}
    if not modern:
        # Reconstruct the frozen pre-table drawing's per-sheet transforms from the original profile.
        legacy = Drawing(doc["number"], "参考")
        legacy_details(legacy, profile, body)
        first = min((r["page"] for r in rows if r["label"].startswith(("Tooth edge", "齿廓 "))), default=2)
        for r in legacy.rows:
            handle = printed_edge_key(r["display"].split(" | ")[0]) or tuple(r["faces"])
            xy = r["points"][0]
            legacy_points[handle] = [xy[0] + (first - 1) * 310, xy[1]]

    def anchor(row, kind, key, uv):
        if modern:
            views = doc["sheets"][row["page"] - 1].get("detail_views", [])
            check_anchor(row, next((v for v in views if v["name"] == kind), None), uv)
        elif key in legacy_points:
            check_anchor(row, dict(name=kind, scale=1, offset_mm=legacy_points[key]), [0, 0])

    for index, c in enumerate(profile["curves"] + profile["exceptions"], 1):
        key = edge_key(c, index, count)
        candidates = [r for r in rows if (r.get("kind") == "tooth_edge" or
                      r["label"].startswith(("Tooth edge", "齿廓 "))) and
                      printed_edge_key(r["display"].split(" | ")[0]) == key]
        for row in candidates:
            lines = row["display"].split(" | ")
            geometry = lines[1] if modern and len(lines) > 1 else lines[0]
            radius = re.search(r"R\s*(" + r"[\d.]+" + ")", geometry)
            shape_ok = (bool(radius) and equal([float(radius[1])], [c["r"]]) if c["r"]
                        else bool(re.search(r"直线|straight", geometry, re.I)))
            coords = [n for line in lines[2 if modern else 1:] for n in numbers(line)]
            src = [*c["points"][0], *c["points"][-1], *c["center"]]
            row.update(source_reference=key, source_faces=c["faces"], source_values=[c["r"], *src],
                       readback=dict(radius_mm=float(radius[1]) if radius else 0, coordinates_mm=coords),
                       tolerance_mm=TOL)
            if not shape_ok or not equal(coords, src) or (modern and c["faces"] != row["faces"]):
                row["issues"].append("齿边形状、起终点、圆心或圆弧半径与 STEP 不符")
            anchor(row, "齿廓", key, c["points"][8])
        if len(candidates) != 1 or candidates[0]["issues"]:
            issues.append(doc["number"] + " 齿边 " + key + " 缺少有效标注")
    for c in (profile["top"], profile["bottom"]):
        candidates = [r for r in rows if r["label"] in ("Crown meridian", "冠部母线") and r["faces"] == c["faces"]]
        src = [c["minor"], c["radius"], c["center"][2] - bounds[2]]
        for r, z in (c["arc"][0], c["arc"][-1]):
            src += [r, z - bounds[2]]
        for row in candidates:
            values = numbers(row["display"])
            row.update(source_values=src, tolerance_mm=TOL, readback=dict(rz_dimensions_mm=values))
            if not equal(values, src):
                row["issues"].append("冠部圆弧或 r/Z 坐标与 STEP 不符")
            anchor(row, "冠部", tuple(c["faces"]), c["arc"][20])
        if len(candidates) != 1 or candidates[0]["issues"]:
            issues.append(f"{doc['number']} 冠部 F{c['faces'][0]} 缺少有效标注")
    if modern:
        sections = [r for r in rows if r.get("kind") == "tooth_section"]
        expected = [count, 360 / count, profile["z"] - bounds[2]]
        for r in sections:
            values = numbers(r["display"])
            r.update(source_values=expected, tolerance_mm=TOL, readback=dict(count_angle_z=values), view="齿廓")
            if not equal(values, expected):
                r["issues"].append("齿形基准剖面与分度角不符")
        if not sections or any(r["issues"] for r in sections):
            issues.append(doc["number"] + " 齿形中剖面基准或分度角错误")
    pitch = profile["pitch"]
    if modern and pitch:
        notes = [r for r in rows if r.get("kind") == "chain_pitch"]
        for row in notes:
            expect = [pitch["pitch_mm"], pitch["pitch_diameter_mm"], count, 360 / count]
            values = numbers(row["display"])
            row.update(source_values=expect, tolerance_mm=TOL,
                       readback=dict(zip(("pitch_mm", "pitch_diameter_mm", "count", "angle_deg"), values)))
            if not equal(values, expect):
                row["issues"].append("节距、节圆直径或齿数与 STEP 齿根圆弧中心不符")
            indices = row.get("seat_indices", [])
            if (len(indices) == 2 and all(isinstance(i, int) and 0 <= i < count for i in indices) and
                    (indices[0] - indices[1]) % count in (1, count - 1)):
                midpoint = np.mean([pitch["centers_xy_mm"][i] for i in indices], axis=0) + profile["axis"]
                check_anchor(row, view_for(doc, row["page"], "top"), midpoint)
            else:
                row["issues"].append("节距未绑定相邻齿根圆弧")
        if len(notes) != 1 or notes[0]["issues"]:
            issues.append(doc["number"] + " 链轮节距缺少有效标注")
    return issues
