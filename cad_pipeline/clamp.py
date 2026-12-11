"""Section-based drawing of the dimension-priority 910506.1.2.3.0 reconstruction.

The reference model has two different, doubly formed strips.  Each cut below
intersects the actual trimmed STEP faces, including the offset and spline faces.
"""

import itertools
import math
import re
from collections import Counter

import numpy as np
from simplecadapi._cpp._native import _occt as occ

from case_tools import draw
from case_tools.model import indexed

from .sheets import Drawing, n

SOURCE = "9e10e88fc64ad7bc261707799884f12745641a0278e70a9c8334b78721a3563c"
NUMBER = "910506.1.2.3.0"


def section(shape, axis, station):
    p, direction = np.zeros(3), np.zeros(3)
    p[axis], direction[axis] = station, 1
    cut = occ.BRepAlgoAPI_Section(
        shape, occ.gp_Pln(occ.gp_Pnt(*p), occ.gp_Dir(*direction)), False
    )
    cut.Build()
    if not cut.IsDone():
        raise ValueError("管夹截面求交失败")
    result = []
    for edge in indexed(cut.Shape(), occ.TopAbs_EDGE):
        c = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(edge))
        params = (c.FirstParameter(), c.LastParameter())
        count = 2 if c.GetType() == occ.GeomAbs_Line else 41
        result.append(
            np.array([c.Value(float(t)).Coord() for t in np.linspace(*params, count)])
        )
    if not result:
        raise ValueError("切平面与管夹没有交线")
    return result


def circle(poly):
    """Least-squares circle on an entire trimmed STEP section edge, after centring."""
    if len(poly) < 4:
        return None
    origin = poly.mean(axis=0)
    points = poly - origin
    mat = np.column_stack([2 * points, np.ones(len(poly))])
    vals, _, rank, _ = np.linalg.lstsq(mat, (points * points).sum(axis=1), rcond=None)
    if rank != 3:
        return None
    center = vals[:2] + origin
    radii = np.linalg.norm(poly - center, axis=1)
    if radii.max() - radii.min() > 0.001:
        return None
    return center, float(radii.mean())


def extent(polys, axis):
    all_points = np.concatenate(polys)
    return float(np.ptp(all_points[:, axis]))


def profile(shape, *, include_plan=True):
    parts = indexed(shape, occ.TopAbs_SOLID)
    if len(parts) != 2:
        raise ValueError("管夹图号需要两片独立实体")
    boxes = []
    for part in parts:
        box = occ.Bnd_Box()
        occ.BRepBndLib.AddOptimal_s(part, box, False, False)
        boxes.append(np.array(box.Get()))
    parts = [parts[i] for i in np.argsort([-(b[3] - b[0]) for b in boxes])]
    b = max(boxes, key=lambda a: a[3] - a[0])
    cx, z0 = (b[0] + b[3]) / 2, round(float(b[5]), 5)
    transverse = [section(s, 2, z0 - 50) for s in parts]
    # Locate a longitudinal slice on the flat side of both cross sections.
    # The central rib transitions to flat at the outside endpoint of its shoulder arc.
    arcs = [circle(e[:, :2]) for e in transverse[0] if len(e) > 2]
    arcs = [a for a in arcs if a]
    shoulder = max(abs(c[0] - cx) for c, _ in arcs)
    cut_x = cx + (shoulder + min(extent(s, 0) / 2 for s in transverse)) / 2
    longitudinal = [section(s, 0, cut_x) for s in parts]
    groove_arcs = [
        circle(np.c_[z0 - edge[:, 2], edge[:, 1]]) for edge in longitudinal[0]
    ]
    groove_arcs = [a for a in groove_arcs if a]
    counts = Counter(round(r, 3) for _, r in groove_arcs)
    seats = [r for r, count in counts.items() if count == 10]
    stations = sorted(
        c[0] for c, r in groove_arcs if seats and abs(r - min(seats)) < 0.001
    )
    if len(stations) != 10 or not np.allclose(
        np.diff(stations), np.mean(np.diff(stations)), atol=0.002
    ):
        raise ValueError("原始 STEP 纵剖未检出十个等距管座")
    first, pitch = float(stations[0]), float(np.mean(np.diff(stations)))
    sections = {
        offset: [section(s, 2, z0 - first - offset) for s in parts]
        for offset in (0, 15, 30, 45)
    }
    ed = np.concatenate(transverse[0])
    outer_side = ed[ed[:, 0] < ed[:, 0].min() + 0.001, 1]
    widths = [[extent(p, 0) for p in ps] for ps in sections.values()]
    narrowest = np.min(np.concatenate(transverse[1])[:, 1])
    highest = np.max(np.concatenate(transverse[0])[:, 1])
    aa_radii = sorted({round(r, 3) for _, r in arcs})
    length = b[5] - b[2]
    inner_arc = [
        c for c, r in arcs if abs(r - min(aa_radii)) < 0.001 and abs(c[0] - cx) < 0.001
    ]
    if len(inner_arc) != 1:
        raise ValueError("A—A 截形未找到宽片中央内圆弧")
    crown_height = float(highest - (inner_arc[0][1] - min(aa_radii)))
    measures = {
        "length": float(length),
        "count": len(stations),
        "first": first,
        "pitch": pitch,
        "last": float(length - stations[-1]),
        "seats": [float(x) for x in stations],
        "widths": widths,
        "between": [extent(p, 0) for p in transverse],
        "radii": sorted(seats),
        "shoulder_radius": min(counts),
        "aa_radii": aa_radii,
        "thickness": float(np.ptp(outer_side)),
        "gap": float(narrowest - highest),
        "rise": crown_height,
        "offset_x": float(cut_x - cx),
    }
    data = {
        "cx": cx,
        "z0": z0,
        "longitudinal": longitudinal,
        "transverse": transverse,
        "sections": sections,
        "measures": measures,
    }
    if include_plan:
        data["plan"] = [width_outline(part, cx, z0, float(length)) for part in parts]
    return data


def width_outline(part, cx, z0, length):
    """Frontmost strip is narrow. Project each true lateral edge into the width/length plane."""
    stations = np.linspace(0, length, round(length) + 1)
    low = np.full_like(stations, np.inf)
    high = np.full_like(stations, -np.inf)
    for edge in indexed(part, occ.TopAbs_EDGE):
        c = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(edge))
        start, end = c.FirstParameter(), c.LastParameter()
        count = 2 if c.GetType() == occ.GeomAbs_Line else 41
        p = np.array(
            [c.Value(float(t)).Coord() for t in np.linspace(start, end, count)]
        )
        zz, xx = z0 - p[:, 2], p[:, 0] - cx
        # Pipe-seat transitions, straight tails and end edges are monotone in length.
        if np.min(np.diff(zz)) < -1e-5 and np.max(np.diff(zz)) > 1e-5:
            continue
        order = np.argsort(zz)
        zz, xx = zz[order], xx[order]
        ids = np.flatnonzero((stations >= zz[0] - 1e-5) & (stations <= zz[-1] + 1e-5))
        if ids.size:
            vals = np.interp(stations[ids], zz, xx)
            low[ids] = np.minimum(low[ids], vals)
            high[ids] = np.maximum(high[ids], vals)
    if not np.isfinite(high).all() or not np.isfinite(low).all():
        raise ValueError("管夹俯视外缘存在未投影区间")
    outline = np.vstack(
        [np.c_[stations, low], np.c_[stations[::-1], high[::-1]], [[0, low[0]]]]
    )
    return [outline]


def paper_groups(data, mode, offset=0):
    if mode == "plan":
        return data["plan"]
    if mode == "long":
        return [
            [np.c_[data["z0"] - e[:, 2], e[:, 1]] for e in body]
            for body in data["longitudinal"]
        ]
    curves = data["transverse"] if mode == "between" else data["sections"][offset]
    return [[np.c_[e[:, 0] - data["cx"], e[:, 1]] for e in body] for body in curves]


def endpoints(poly, low, high):
    """Clip the station detail at its axial limits; leave the actual section edges intact."""
    keep = []
    for a, b in itertools.pairwise(poly):
        if max(a[0], b[0]) < low or min(a[0], b[0]) > high:
            continue
        if abs(b[0] - a[0]) > 1e-12:
            clipped = np.clip([a[0], b[0]], low, high)
            v = a + np.outer((clipped - a[0]) / (b[0] - a[0]), b - a)
        else:
            v = (a, b)
        if not keep or not np.allclose(v[0], keep[-1]):
            keep.append(v[0])
        keep.append(v[1])
    return np.asarray(keep)


def outlines(target, data, plan, page_offset=0):
    group = paper_groups(data, plan["mode"], plan.get("station", 0))
    s = plan["scale"]
    ox, oy = plan["origin"]
    for body in group:
        for line in body:
            if "clip" in plan:
                line = endpoints(line, *plan["clip"])
            if len(line) < 2:
                continue
            target.add_lwpolyline(
                line * s + [page_offset + ox, oy], dxfattribs={"layer": draw.INK}
            )


def hatch_section(d, groups, position):
    for item, edges in enumerate(groups):
        rest = list(edges)
        ordered = list(rest.pop(0))
        while rest:
            best = min(
                (np.linalg.norm(ordered[-1] - e[i]), j, i)
                for j, e in enumerate(rest)
                for i in (0, -1)
            )
            if best[0] > 0.005:
                raise ValueError("截面材料边界未闭合")
            edge = rest.pop(best[1])
            ordered.extend((edge if best[2] == 0 else edge[::-1])[1:])
        if np.linalg.norm(ordered[0] - ordered[-1]) > 0.005:
            raise ValueError("截面材料边界未闭合")
        hatch = d.m.add_hatch(dxfattribs={"layer": "SECTION"})
        hatch.set_pattern_fill("ANSI31", scale=0.55, angle=0 if item else 90, color=7)
        hatch.paths.add_polyline_path(
            [d.xy(position(*point)) for point in ordered], is_closed=True
        )


def cut_arrows(d, x, y, tag):
    for ordinate, sign in ((y - 8, -1), (y + 8, 1)):
        d.line((x, ordinate), (x, ordinate - 2.2 * sign))
        d.line((x, ordinate), (x + 4, ordinate))
        d.m.add_solid(
            [
                d.xy((x, ordinate)),
                d.xy((x + 1.8, ordinate + 0.65)),
                d.xy((x + 1.8, ordinate - 0.65)),
            ],
            dxfattribs={"layer": draw.DIM},
        )
        d.text(x + 4.4, ordinate, tag, 2.5)


def view(d, data, plans, mode, x, y, scale, station=0, clip=None):
    plan = {
        "mode": mode,
        "origin": [x, y],
        "scale": scale,
        "station": station,
        "page": len(d.sheets),
    }
    if clip:
        plan["clip"] = clip
    plans.append(plan)
    outlines(d.m, data, plan, d.offset)
    return lambda x0, y0: (x + scale * x0, y + scale * y0)


def note(d, key, lines, x, y, anchor=None):
    if anchor is not None:
        d.callout(anchor, x, y, lines, key, kind="clamp_note")
    else:
        text = [d.text(x, y - i * 4.4, line, 2.6) for i, line in enumerate(lines)]
        d.record(key, text, " | ".join(lines), kind="clamp_note")


def dimensions(m):
    return {
        "总长": m["length"],
        "首端距": m["first"],
        "管位节距": m["pitch"],
        "尾端距": m["last"],
        "宽片端宽": m["between"][0],
        "窄片端宽": m["between"][1],
        "宽片座宽": m["widths"][0][0],
        "窄片座宽": m["widths"][0][1],
        "成形板厚": m["thickness"],
    }


def surface_sheet(d, data, plans):
    """Dimension-priority construction agreed for this STEP, including its unlabelled transitions."""
    m = data["measures"]
    flange = m["gap"] / 2
    crown = flange + m["rise"]
    d.sheet("成形内曲面与侧缘构造")
    d.text(17, 193, "成形内曲面    坐标与切点（mm）", 3.7)
    note(
        d,
        "曲面坐标",
        [
            "s 自首端向末端；x 自宽度中面起算（俯视向上为正）；z 自装配对称面向每片外侧。",
            "t = |x|，u 为点至最近管轴的纵向距离（取绝对值）。",
            "管轴 s = 180 + 160 k，k = 0…9。两片首尾切齐于 s = 0、1720。",
        ],
        17,
        183,
    )
    d.text(17, 163, "A—A  内表面至装配对称面的距离 h(t)", 3.2)
    note(
        d,
        "横截面定义",
        [
            "a = √231 = 15.199；中央圆弧与肩弧相切于 t = 0.4a。",
            "0 ≤ t ≤ 0.4a       h = √(64 - t²)",
            "0.4a ≤ t ≤ a       h = 13 - √(144 - (t - a)²)",
            "t ≥ a                    h = 1",
            f"拱顶 h(0) = {n(crown)}，翼缘 h = {n(flange)}，内拱高 {n(crown)} - {n(flange)} = {n(m['rise'])}。",
        ],
        17,
        154,
    )
    d.text(147, 163, "纵向管座与肩部（每一 t）", 3.2)
    note(
        d,
        "纵截面定义",
        [
            "取 c = h + 12，b = √(34² - c²)，q = 22b / 34。",
            "0 ≤ u ≤ q      z = √(22² - u²)",
            "q ≤ u ≤ b      z = c - √(12² - (u - b)²)",
            "u ≥ b             z = h，沿此直段连至相邻单元或端面。",
            "两切点 (u, z) = (q, 22c / 34)、(b, h)。",
        ],
        147,
        154,
    )
    d.text(17, 121, "两片沿上述内表面向外法向偏置 4，再裁侧缘。", 2.9)
    note(
        d,
        "侧缘定义",
        [
            "令 W 为管间半宽：宽片 W = 24，窄片 W = 19。保留 |x| ≤ w(u)。",
            "u ≤ 15 时 w = W + 6；u ≥ 45 时 w = W。",
            "15 < u < 45 时 w = W + 3 [1 + cos(π (u - 15) / 30)]。",
            "余弦两端对直边相切。自最外管位至端面沿同一公式，端面垂直于 s。",
        ],
        17,
        111,
    )
    d.text(17, 80, "D—D    管轴至剖面 u = 30    1:1", 2.9)
    pp = view(d, data, plans, "station", 55, 46, 1.0, station=30)
    hatch_section(d, paper_groups(data, "station", 30), pp)
    for body, label, h, width in zip(
        paper_groups(data, "station", 30),
        ("宽片过渡宽", "窄片过渡宽"),
        (24, 67),
        m["widths"][2],
        strict=True,
    ):
        pts = np.concatenate(body)
        left, right = pts[np.argmin(pts[:, 0])], pts[np.argmax(pts[:, 0])]
        d.dim(label, pp(*left), pp(*right), (55, h), 0, 1, width)
    d.text(153, 81, "宽片与窄片的 z 方向相反。", 2.7)
    d.text(153, 73, "保留两片独立实体，装配端面齐平。", 2.7)


def document(data, folder, revision):
    m = data["measures"]
    dim = dimensions(m)
    d = Drawing(NUMBER, "管夹装配图", "省煤器管排管夹", revision or "01")
    plans = []
    s = 0.15
    flange = m["gap"] / 2
    crown = flange + m["rise"]
    plane = "切面 x = +" + n(m["offset_x"])
    d.sheet("装配纵向断面与夹片截形")
    d.text(17, 193, f"纵向断面 B—B    {plane}（自宽度中面量取）    0.15:1", 3.1)
    p = view(d, data, plans, "long", 20, 172, s)
    stations = m["seats"]
    for t in stations:
        px, _ = p(t, 0)
        d.line((px, 165), (px, 179), draw.LIGHT)
    for label, lo, hi, h in [
        ("总长", 0, m["length"], 186),
        ("首端距", 0, stations[0], 153),
        ("管位节距", stations[0], stations[1], 153),
        ("尾端距", stations[-1], m["length"], 153),
    ]:
        d.dim(label, p(lo, 0), p(hi, 0), (50, h), 0, s, dim[label])
    note(
        d,
        "管位阵列",
        [
            f"{m['count']} 个管位    {m['count'] - 1} × {n(m['pitch'])} = {n(stations[-1] - stations[0])}"
        ],
        95,
        151,
    )
    d.text(155, 145, "俯视外缘    由窄片侧观察    0.15:1", 2.85)
    pp = view(d, data, plans, "plan", 20, 136, s)
    start, finish = pp(0, 0)[0], pp(m["length"], 0)[0]
    baseline, cutting = pp(0, 0)[1], pp(0, m["offset_x"])[1]
    d.line((start - 4, baseline), (finish + 4, baseline), draw.LIGHT)
    d.text(248, 145, "x = 0 宽度中面", 2.4)
    d.line((247, 144), (242, baseline), draw.LIGHT)
    for at, direction in ((start - 4, 1), (finish + 4, -1)):
        d.line((at, cutting), (at + 8 * direction, cutting), draw.DIM)
        d.line((at, cutting), (at, cutting - 5), draw.DIM)
        d.m.add_solid(
            [
                d.xy((at, cutting)),
                d.xy((at - 0.65, cutting - 1.8)),
                d.xy((at + 0.65, cutting - 1.8)),
            ],
            dxfattribs={"layer": draw.DIM},
        )
        d.text(at - 1.25, cutting - 7.2, "B", 2.5)
    for t, tag in ((50, "A"), (m["first"], "C")):
        cut_arrows(d, p(t, 0)[0], 136, tag)
    d.text(17, 122, "A—A  管间横断面    s = 50    1.3:1", 3.0)
    pa = view(d, data, plans, "between", 62, 94, 1.3)
    d.text(155, 124.5, "C—C  管座中心断面    0.8:1", 3)
    pc = view(d, data, plans, "station", 212, 94, 0.8)
    hatch_section(d, paper_groups(data, "between"), pa)
    hatch_section(d, paper_groups(data, "station"), pc)
    d.line(pa(-27, 0), pa(28, 0), draw.LIGHT)
    d.text(104, 102, "对称面 z = 0", 2.5)
    d.line(pa(28, 0), (103, 101), draw.LIGHT)
    note(
        d,
        "横断面拱高",
        [f"内拱高 {n(crown)} - {n(flange)} = {n(m['rise'])}", "自翼缘内面至拱顶内面"],
        106,
        95,
        pa(0, -crown),
    )
    for group, position, scale, heights, labels in (
        (paper_groups(data, "between"), pa, 1.3, (73, 113), ("宽片端宽", "窄片端宽")),
        (paper_groups(data, "station"), pc, 0.8, (69, 117), ("宽片座宽", "窄片座宽")),
    ):
        for body, h, label in zip(group, heights, labels):
            pts = np.concatenate(body)
            left, right = pts[np.argmin(pts[:, 0])], pts[np.argmax(pts[:, 0])]
            d.dim(
                label, position(*left), position(*right), (100, h), 0, scale, dim[label]
            )
    d.text(17, 61, "明细表", 3)
    note(d, "宽片", [f"1   宽片  {NUMBER}-(1)   1 件"], 17, 52)
    note(d, "窄片", [f"2   窄片  {NUMBER}-(2)   1 件"], 17, 43)
    note(
        d,
        "首末基准",
        [
            f"首端（图左）s = 0，首管轴 s = {n(stations[0])}。",
            f"由左向右至末轴 s = {n(stations[-1])}、末端 s = {n(m['length'])}。",
            "两片首末端面齐平，宽度中面重合。",
        ],
        17,
        32,
    )
    d.sheet("单管位成形轮廓与过渡尺寸")
    d.text(17, 194, f"B—B  单管位纵向断面    {plane}    1.5:1", 3.15)
    center = m["first"]
    pp = view(
        d,
        data,
        plans,
        "long",
        103 - 1.5 * center,
        140,
        1.5,
        clip=[center - 45, center + 45],
    )
    d.line((103, 97), (103, 183), draw.LIGHT)
    d.text(171, 193, "纵剖形状对称，两片全宽见下表", 3.1)
    note(
        d,
        "管座",
        [f"管座内 R{n(m['radii'][0])}    外 R{n(m['radii'][-1])}"],
        174,
        171,
        pp(center, m["radii"][0]),
    )
    note(
        d,
        "纵向肩圆角",
        [
            f"反向过渡   外 R{n(m['shoulder_radius'])}    内 R{n(m['shoulder_radius'] + m['thickness'])}"
        ],
        174,
        153,
        pp(center + math.sqrt(34**2 - 13**2), 5),
    )
    # The flat portion of this exact longitudinal cut has parallel inner and outer surfaces.
    fl = center - 44
    pos = sorted(
        {
            round(float(u[0, 1]), 3)
            for u in paper_groups(data, "long")[1]
            if min(u[:, 0]) <= fl <= max(u[:, 0]) and np.ptp(u[:, 1]) < 0.001
        }
    )
    neg = sorted(
        {
            round(float(u[0, 1]), 3)
            for u in paper_groups(data, "long")[0]
            if min(u[:, 0]) <= fl <= max(u[:, 0]) and np.ptp(u[:, 1]) < 0.001
        }
    )
    d.dim(
        "成形板厚", pp(fl, pos[0]), pp(fl, pos[-1]), (18, 139), 90, 1.5, dim["成形板厚"]
    )
    note(d, "片间隙", [f"翼缘内面净距 {n(m['gap'])}"], 19, 108, pp(fl, neg[-1]))
    note(
        d,
        "横向圆角",
        [
            f"A—A 中央内 R{n(m['aa_radii'][0])}，肩部外 R{n(m['aa_radii'][0])}。",
            f"等厚法向偏置 {n(m['thickness'])}，配对半径 R{n(m['aa_radii'][-1])}。",
        ],
        174,
        126,
    )
    d.text(171, 102, "距管轴 u     宽片全宽 2w     窄片全宽 2w", 2.8)
    for i, (offset, widths) in enumerate(zip((0, 15, 30, 45), m["widths"])):
        note(
            d,
            f"站宽 {offset}",
            [
                f"{offset:>2} mm                 {n(widths[0])}                 {n(widths[1])}"
            ],
            174,
            94 - 6 * i,
        )
    note(
        d,
        "过渡",
        ["两侧对称；15 至 45 以半余弦收宽。", "45 以后延用 A—A 截面至下一管位。"],
        17,
        77,
    )
    d.text(17, 61, "横向成形基准", 3.0)
    note(
        d,
        "曲面构造",
        [
            "由 A—A 内轮廓沿长度扫掠。",
            "各宽度位置以 R12 反弧相切接入",
            "管轴 R22 内圆柱；外表面法向等厚。",
        ],
        17,
        52,
    )
    d.text(17, 30, "各切点与端部按第 3 页构造。", 2.6)
    surface_sheet(d, data, plans)
    doc = d.save(folder, "drawing")
    doc.update(clamp_sections=plans, clamp_profile=m, clamp_datums=True)
    return doc


def reproject(data, doc, index):
    native = draw.document("02")
    for plan in doc["clamp_sections"]:
        if plan["page"] == index + 1:
            outlines(native.modelspace(), data, plan)
    return native


def verify(data, rows, doc):
    m = data["measures"]
    required = dimensions(m)
    if doc.get("clamp_datums"):
        required.update(zip(("宽片过渡宽", "窄片过渡宽"), m["widths"][2], strict=True))
    issues = []
    for label, expected in required.items():
        matches = [r for r in rows if r["label"] == label]
        if (
            len(matches) != 1
            or matches[0]["measured"] is None
            or abs(matches[0]["measured"] - expected) > 0.001
        ):
            issues.append("管夹源 STEP 尺寸缺失或错误 · " + label)
        else:
            matches[0].update(source_values=[expected], tolerance_mm=0.001)
    numeric_notes = {
        "管座": m["radii"],
        "纵向肩圆角": [m["shoulder_radius"], m["shoulder_radius"] + m["thickness"]],
        "管位阵列": [
            m["count"],
            m["count"] - 1,
            m["pitch"],
            m["seats"][-1] - m["seats"][0],
        ],
        "横向圆角": [
            m["aa_radii"][0],
            m["aa_radii"][0],
            m["thickness"],
            m["aa_radii"][-1],
        ],
        "过渡": [15, 45, 45],
        "曲面构造": [12, 22],
        "横断面拱高": [m["rise"]],
        "片间隙": [m["gap"]],
    }
    if doc.get("clamp_datums"):
        flange = m["gap"] / 2
        numeric_notes["横断面拱高"] = [flange + m["rise"], flange, m["rise"]]
        numeric_notes["首末基准"] = [0, m["first"], m["seats"][-1], m["length"]]
    for offset, widths in zip((0, 15, 30, 45), m["widths"]):
        numeric_notes[f"站宽 {offset}"] = [offset, *widths]
    for label, expected in numeric_notes.items():
        matches = [r for r in rows if r["label"] == label]
        values = (
            [float(s) for s in re.findall(r"\d+(?:\.\d+)?", matches[0]["display"])]
            if matches
            else []
        )
        if (
            len(matches) != 1
            or len(values) != len(expected)
            or not np.allclose(values, expected, atol=0.001, rtol=0)
        ):
            issues.append("管夹截面标注与 STEP 不符 · " + label)
        elif matches:
            matches[0].update(source_values=expected, tolerance_mm=0.001)
    for item, name in enumerate(("宽片", "窄片"), 1):
        if not any(
            r["label"] == name
            and r["display"] == f"{item}   {name}  {NUMBER}-({item})   1 件"
            for r in rows
        ):
            issues.append("管夹明细遗漏 · " + name)
    formulae = {
        "曲面坐标": ["s = 180 + 160 k", "k = 0…9", "s = 0、1720"],
        "横截面定义": [
            "a = √231",
            "t = 0.4a",
            "√(64 - t²)",
            "13 - √(144 - (t - a)²)",
            "h = 1",
        ],
        "纵截面定义": [
            "c = h + 12",
            "b = √(34² - c²)",
            "q = 22b / 34",
            "√(22² - u²)",
            "c - √(12² - (u - b)²)",
            "(q, 22c / 34)、(b, h)",
        ],
        "侧缘定义": [
            "W = 24",
            "W = 19",
            "|x| ≤ w(u)",
            "W + 6",
            "π (u - 15) / 30",
            "余弦两端对直边相切",
        ],
    }
    if len(doc["sheets"]) >= 3:
        if doc.get("clamp_datums"):
            formulae["横截面定义"].extend(
                ["拱顶 h(0) = 8", "翼缘 h = 1", "内拱高 8 - 1 = 7"]
            )
        for label, terms in formulae.items():
            found = [row["display"] for row in rows if row["label"] == label]
            if len(found) != 1 or any(term not in found[0] for term in terms):
                issues.append("管夹曲面或侧缘定义缺漏 · " + label)
    modes = Counter(plan["mode"] for plan in doc["clamp_sections"])
    if modes != {
        "long": 2,
        "plan": 1,
        "between": 1,
        "station": 2 if len(doc["sheets"]) >= 3 else 1,
    }:
        issues.append("管夹缺少整件正投影、断面或单管位放大图")
    return issues
