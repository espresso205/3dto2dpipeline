"""Editable, exact longitudinal sections of the originally uploaded two-strip clamp."""

import math

import numpy as np
from ezdxf import bbox
from scipy.interpolate import BSpline, PPoly
from simplecadapi._cpp._native import _occt as occ

from case_tools import draw
from case_tools.model import indexed

from .clamp import NUMBER, note
from .sheets import Drawing, n

SOURCE = "851e647fc4f888a5aba0f242a07c3a9f0366c590f53ff3f9819d84c671d29fe3"
ORIGIN = (20.0, 171.0)
SCALE = 0.15
DETAIL_Z0 = 82.0
DETAIL_SCALE = 1.0
DETAIL_CENTERS = (199.0, 249.0)


def measure(shape):
    curves, widths = [], []
    for solid in indexed(shape, occ.TopAbs_SOLID):
        for face in indexed(solid, occ.TopAbs_FACE):
            surface = occ.BRepAdaptor_Surface(occ.TopoDS.Face_s(face))
            if surface.GetType() == occ.GeomAbs_Plane:
                continue
            if surface.GetType() != occ.GeomAbs_BSplineSurface:
                raise ValueError("夹片存在无法按直母线复建的面")
            spline = surface.BSpline()
            if spline.IsURational() or spline.IsVRational():
                raise ValueError("夹片截面出现非单位权重")
            rows = np.array(
                [
                    [spline.Pole(i, j).Coord() for j in range(1, spline.NbVPoles() + 1)]
                    for i in range(1, spline.NbUPoles() + 1)
                ]
            )
            if (
                np.abs(rows[:, :, (0, 2)] - rows[0:1, :, (0, 2)]).max() > 1e-6
                or np.ptp(rows[:, :, 1], axis=1).max() > 1e-6
            ):
                raise ValueError("夹片的换向截面不恒定")
            widths.append(float(np.ptp(rows[:, 0, 1])))
            knots = [
                spline.VKnot(i)
                for i in range(1, spline.NbVKnots() + 1)
                for _ in range(spline.VMultiplicity(i))
            ]
            curves.append(
                {
                    "degree": spline.VDegree(),
                    "knots": knots,
                    "poles": rows[0][:, [0, 2]].tolist(),
                }
            )
    if len(curves) != 4 or max(widths) - min(widths) > 1e-6:
        raise ValueError("原件没有四条等宽夹片的独立截面边")
    curves.sort(key=lambda c: c["poles"][0][1])
    for lower, upper in zip(curves[:2], reversed(curves[2:]), strict=True):
        if (
            lower["degree"] != upper["degree"]
            or not np.allclose(lower["knots"], upper["knots"], atol=1e-9, rtol=0)
            or not np.allclose(
                lower["poles"], np.array(upper["poles"]) * [1, -1], atol=1e-4, rtol=0
            )
        ):
            raise ValueError("上下夹片没有关于装配中面的镜像关系")
    first = [p["poles"][0] for p in curves]
    root = float(np.mean([p[0] for p in first]))
    for c in curves:
        c["poles"] = (np.array(c["poles"]) - [root, 0]).tolist()
    length = float(np.mean([p["poles"][-1][0] for p in curves]))
    return {
        "curves": curves,
        "start_x": root,
        "length": length,
        "width": widths[0],
        "thickness": first[-1][1] - first[-2][1],
        "gap": first[2][1] - first[1][1],
    }


def samples(curve):
    spline = BSpline(curve["knots"], curve["poles"], curve["degree"])
    return spline(np.linspace(curve["knots"][0], curve["knots"][-1], 32769))


def upper_extrema(data):
    # On each knot span z is polynomial. Its extrema are stationary points or span ends.
    candidates = []
    for curve in data["curves"][2:]:
        spline = BSpline(curve["knots"], curve["poles"], curve["degree"])
        z = BSpline(spline.t, spline.c[:, 1], spline.k)
        stationary = PPoly.from_spline(z.derivative()).roots(
            discontinuity=False, extrapolate=False
        )
        params = np.union1d(spline.t, stationary[np.isfinite(stationary)])
        candidates.extend(spline(params))
    return min(candidates, key=lambda p: p[1]), max(candidates, key=lambda p: p[1])


def detail_witnesses(extrema):
    return [
        (x, DETAIL_Z0 + point[1] * DETAIL_SCALE)
        for x, point in zip(DETAIL_CENTERS, extrema, strict=True)
    ]


def outside_dimension(d, label, points, base, text_pos, scale, value):
    dimension = d.m.add_linear_dim(
        base=d.xy(base),
        p1=d.xy(points[0]),
        p2=d.xy(points[1]),
        angle=90,
        dimstyle=draw.STYLE,
        override={"dimlfac": 1 / scale, "dimdec": 3, "dimgap": 0.9},
        dxfattribs={"layer": draw.DIM},
    )
    dimension.set_location(d.xy(text_pos), leader=True)
    dimension.render()
    d.record(
        label, [dimension.dimension], n(value), value, points=[d.xy(p) for p in points]
    )


def sketch(target, data, page, offset, extrema=None):
    curves = data["curves"]
    if page == 0:
        for curve in curves:
            points = np.array(curve["poles"]) * SCALE + [ORIGIN[0] + offset, ORIGIN[1]]
            poles = np.column_stack([points, np.zeros(len(points))])
            target.add_open_spline(
                poles,
                curve["degree"],
                knots=curve["knots"],
                dxfattribs={"layer": draw.INK},
            )
        for pair in (curves[:2], curves[2:]):
            for i in (0, -1):
                p, q = [
                    np.array(c["poles"][i]) * SCALE + [ORIGIN[0] + offset, ORIGIN[1]]
                    for c in pair
                ]
                target.add_line(p, q, dxfattribs={"layer": draw.INK})
        w, length = data["width"] * SCALE, data["length"] * SCALE
        x = ORIGIN[0] + offset
        target.add_lwpolyline(
            [
                (x, 131 - w / 2),
                (x + length, 131 - w / 2),
                (x + length, 131 + w / 2),
                (x, 131 + w / 2),
            ],
            close=True,
            dxfattribs={"layer": draw.INK},
        )
        if extrema is not None:
            upper = [samples(c) for c in curves[2:]]
            for i, ((s, z), (cx, _)) in enumerate(
                zip(extrema, detail_witnesses(extrema), strict=True)
            ):
                delta = np.linspace(-9, 9, 73)
                for side, points in enumerate(upper):
                    heights = np.interp(s + delta, points[:, 0], points[:, 1])
                    if side == i:
                        heights[len(delta) // 2] = z
                    strip = np.column_stack([delta, heights]) * DETAIL_SCALE
                    target.add_lwpolyline(
                        strip + [cx + offset, DETAIL_Z0], dxfattribs={"layer": draw.INK}
                    )
        return
    for c in curves:
        pts = samples(c)
        x = np.linspace(120, 240, 481)
        strip = np.column_stack((x, np.interp(x, pts[:, 0], pts[:, 1]))) - [180, 0]
        target.add_lwpolyline(
            strip * 1.22 + [94 + offset, 140], dxfattribs={"layer": draw.INK}
        )
    for pair in (curves[:2], curves[2:]):
        z = [np.interp(180, pts[:, 0], pts[:, 1]) for pts in map(samples, pair)]
        p, q = np.array(z) * 0.85 + 138
        left, right = (
            226 + offset - 0.85 * data["width"] / 2,
            226 + offset + 0.85 * data["width"] / 2,
        )
        target.add_lwpolyline(
            [(left, p), (right, p), (right, q), (left, q)],
            close=True,
            dxfattribs={"layer": draw.INK},
        )


def reproject(shape, doc, page):
    native = draw.document("02")
    data = measure(shape)
    extrema = (
        upper_extrema(data) if page == 0 and doc.get("strip_height_detail") else None
    )
    sketch(native.modelspace(), data, page, 0, extrema)
    return native


def document(data, folder, revision, part_name=None):
    d = Drawing(
        NUMBER, "管夹装配与成形截面", part_name or "管夹（等宽两片）", revision or "01"
    )
    d.sheet("装配、单片总高与纵剖")
    d.text(17, 194, "纵断面 A—A    y = 0，朝 +y 观察    0.15:1", 3.25)
    extrema = upper_extrema(data)
    sketch(d.m, data, 0, 0, extrema)
    x0, y0 = ORIGIN
    length, width = data["length"], data["width"]
    for s in range(180, 1621, 160):
        x = x0 + s * SCALE
        d.line((x, 164), (x, 178), draw.LIGHT)
    for label, a, b, y, value in (
        ("总长", 0, length, 186, length),
        ("首端距", 0, 180, 154, 180),
        ("管位节距", 180, 340, 154, 160),
        ("尾端距", 1620, length, 154, length - 1620),
    ):
        d.dim(
            label, (x0 + SCALE * a, y0), (x0 + SCALE * b, y0), (60, y), 0, SCALE, value
        )
    note(
        d,
        "管位阵列",
        ["10 个管位，首轴 s = 180，末轴 s = 1620；相邻间隔 160。"],
        92,
        153,
    )
    d.text(17, 145, "俯视    从 +z 向装配中面观察    0.15:1", 2.85)
    d.line((x0 - 3, 131), (x0 + length * SCALE + 2, 131), draw.LIGHT)
    for x, label_x in (
        (x0 - 3, x0 - 4),
        (x0 + length * SCALE + 2, x0 + length * SCALE + 1),
    ):
        d.line((x, 127.5), (x, 131), draw.DIM)
        d.m.add_solid(
            [d.xy((x, 131)), d.xy((x - 0.7, 128.7)), d.xy((x + 0.7, 128.7))],
            dxfattribs={"layer": draw.DIM},
        )
        d.text(label_x, 123, "A", 2.4)
    width_x = x0 + length * SCALE
    corners = [(width_x, 131 - SCALE * width / 2), (width_x, 131 + SCALE * width / 2)]
    outside_dimension(
        d, "夹片全宽", corners, (width_x + 6, 131), (width_x - 6, 143), SCALE, width
    )
    d.text(17, 111, "装配位置", 3)
    note(
        d,
        "装配基准",
        [
            "s 自图左首端向右，y 自宽度中面向上（俯视），z 自装配中面向上（纵剖）。",
            "两片共用首端 s = 0、末端 s = 1720，宽度范围 y = -30 至 +30。",
            "上片为件 1，下片为件 2。下片由上片关于 z = 0 镜像，保持独立实体。",
        ],
        17,
        102,
    )
    d.text(17, 84, "明细表", 3)
    note(
        d,
        "件数",
        [f"1  上夹片  {NUMBER}-(1)  1 件", f"2  下夹片  {NUMBER}-(2)  1 件"],
        17,
        77,
    )
    note(
        d,
        "原图对应",
        [f"原 A001 总装 → {NUMBER}", "原 P001 共用详图 → 上、下夹片"],
        17,
        62,
    )

    d.text(176, 119, "单片总高    上片 A—A 局部    1:1", 2.95)
    d.text(176, 108, "共用 z 基准，沿 s 断开。", 2.55)
    witnesses = detail_witnesses(extrema)
    for i, ((s, z), (x, y)) in enumerate(zip(extrema, witnesses, strict=True)):
        d.m.add_circle((x, y), radius=0.65, dxfattribs={"layer": draw.DIM})
        name, feature, label_x = (("L", "内面最低点", 185), ("H", "外面最高点", 238))[i]
        d.text(x - 4, y - 5 if i == 0 else y + 4, name, 2.5)
        note(
            d,
            f"单片极值 {name}",
            [f"{name}  {feature}  s = {n(s)}", f"    z = {n(z)}"],
            label_x,
            73,
        )
    outside_dimension(
        d,
        "单片总高",
        witnesses,
        (225, 92),
        (214, 114),
        DETAIL_SCALE,
        extrema[1][1] - extrema[0][1],
    )
    d.text(17, 118, "上下两片侧边均平直且重合，沿全长等宽。", 2.55)
    note(
        d,
        "曲线使用",
        [
            "本页 DXF 纵剖含四条原生三次样条。",
            "上片内外曲线用端线闭合，沿 y 拉伸全宽 60。",
            "纵剖纸面原点 (20, 171) 对应 (s, z) = (0, 0)。",
            "以该点恢复模型尺寸，放大倍率 1 / 0.15。",
        ],
        17,
        49,
    )
    d.sheet("管位截形与曲线构造")
    sketch(d.m, data, 1, d.offset)
    d.text(17, 194, "A—A    第一管位纵剖（局部）    1.22:1", 3.1)
    d.text(178, 194, "B—B    s = 180，向首端看    0.85:1", 2.95)
    half = math.pi * math.sqrt(24 * 22 / 2)
    d.dim(
        "中线成形宽",
        (94 - half * 1.22, 142.501),
        (94 + half * 1.22, 142.501),
        (70, 183),
        0,
        1.22,
        half * 2,
    )
    d.text(49, 177, "中线成形区 2a", 2.45)
    d.line((94, 105), (94, 174), draw.LIGHT)
    d.text(96, 175, "B", 2.45)
    d.text(96, 105, "B", 2.45)
    d.line((188, 138), (265, 138), draw.LIGHT)
    d.text(210, 145, "z = 0", 2.4)
    d.line((210, 144), (202, 138), draw.LIGHT)
    section = [
        np.interp(180, pts[:, 0], pts[:, 1]) for pts in map(samples, data["curves"])
    ]
    for i, pair in enumerate((section[:2], section[2:])):
        left, right = 226 - 0.85 * width / 2, 226 + 0.85 * width / 2
        p, q = 138 + 0.85 * pair[0], 138 + 0.85 * pair[1]
        hatch = d.m.add_hatch(dxfattribs={"layer": "SECTION"})
        hatch.set_pattern_fill("ANSI31", scale=0.60, angle=90 * i, color=7)
        hatch.paths.add_polyline_path(
            [d.xy(point) for point in ((left, p), (right, p), (right, q), (left, q))],
            is_closed=True,
        )
    d.dim(
        "管座内面位置",
        (204, 138),
        (204, 138 + 0.85 * section[-2]),
        (186, 150),
        90,
        0.85,
        section[-2],
    )
    d.dim(
        "管座全高",
        (248, 138 + 0.85 * section[0]),
        (248, 138 + 0.85 * section[-1]),
        (272, 150),
        90,
        0.85,
        section[-1] - section[0],
    )
    note(
        d,
        "管顶单片厚",
        [f"上片截面实测厚 {n(section[-1] - section[-2])}（s = 180）。"],
        178,
        178,
        (235, 138 + 0.85 * (section[-2] + section[-1]) / 2),
    )
    note(
        d,
        "端部",
        [
            f"首端 s = 0：平端厚 {n(data['thickness'])}，装配端净隙 {n(data['gap'])}；两片各离 z = 0 面 0.05。"
        ],
        17,
        95,
    )
    note(
        d,
        "中线构造",
        [
            "上片中线取 s = 0, 5, …, 1720 的点作平滑拟合。管轴位置 S = 180 + 160 k，k = 0…9。",
            f"u = |s - S| 取最近管轴；a = π√(24 × 22 / 2) = {half:.3f}。",
            "u ≤ a 时 z = 2.05 + 11 [1 + cos(π u / a)]，u > a 时 z = 2.05。",
            "沿中线法向两侧各偏置 2；横向沿 y 直线成形。上下片截形关于 z = 0 对称。",
        ],
        17,
        84,
    )
    d.text(178, 103, "首管位上片实测（s = 180 + u）", 2.9)
    d.text(178, 97, "u           内面 z          外面 z", 2.6)
    upper = [samples(curve) for curve in data["curves"][2:]]
    for index, u in enumerate((0, 10, 20, 30, 40, 50)):
        inner, outer = [np.interp(180 + u, curve[:, 0], curve[:, 1]) for curve in upper]
        note(
            d,
            f"首管实测 {u}",
            [f"{u:2}            {inner:.3f}            {outer:.3f}"],
            178,
            91.5 - 4.6 * index,
        )
    note(
        d,
        "样条依据",
        [
            "实物截形采用第 1 页原生样条。",
            "内、外曲线各 350、349 个控制点。",
            "原始节点和权重保存在 DXF 曲线内。",
            "坐标与曲线尺寸均为 mm。",
        ],
        17,
        52,
    )
    doc = d.save(folder, "drawing")
    doc["swept_clamp"] = True
    doc["strip_height_detail"] = True
    return doc


def verify(native, doc, data):
    issues = []
    splines = sorted(
        native.modelspace().query("SPLINE"), key=lambda e: e.control_points[0][1]
    )
    if len(splines) != len(data["curves"]):
        return ["纵剖的原生样条数量与上传 STEP 不符"]
    for curve, entity in zip(data["curves"], splines, strict=True):
        poles = (np.array(entity.control_points)[:, :2] - ORIGIN) / SCALE
        layer = native.layers.get(entity.dxf.layer)
        if (
            entity.dxf.degree != curve["degree"]
            or len(entity.knots) != len(curve["knots"])
            or len(poles) != len(curve["poles"])
            or entity.dxf.layer != draw.INK
            or layer.is_off()
            or layer.is_frozen()
            or entity.dxf.get("invisible", 0)
            or (
                len(entity.weights)
                and not np.allclose(entity.weights, 1, atol=1e-12, rtol=0)
            )
            or not np.allclose(entity.knots, curve["knots"], atol=1e-12, rtol=0)
            or not np.allclose(poles, curve["poles"], atol=1e-6, rtol=0)
        ):
            issues.append("纵剖样条的可见性、控制点、权重、次数或节点与上传 STEP 不符")
            break
    if len(doc["sheets"]) != 2:
        issues.append("管夹缺少截面或装配图页")
    dimensions = {
        a["label"]: native.entitydb.get(a["handles"][0])
        for a in doc["annotations"]
        if a["label"] in ("夹片全宽", "单片总高") and a["handles"]
    }
    for name, dim in dimensions.items():
        if dim is None or dim.dxftype() != "DIMENSION":
            continue
        block = dim.get_geometry_block()
        box = bbox.extents(block.query("MTEXT")) if block is not None else None
        if box is None or not box.has_data:
            issues.append(name + "缺少可见尺寸文字")
        elif name == "单片总高":
            if box.extmin.y < max(dim.dxf.defpoint2.y, dim.dxf.defpoint3.y) + 1:
                issues.append("单片总高文字未避开上尺寸界线")
        else:
            x0, x1 = ORIGIN[0], ORIGIN[0] + SCALE * data["length"]
            half_width = SCALE * data["width"] / 2
            obstacles = [
                (x0, 131 - half_width, x1, 131 + half_width),
                (x0 - 3, 131, x1 + 2, 131),
            ]
            if any(
                box.extmax.x > left - 1
                and box.extmin.x < right + 1
                and box.extmax.y > bottom - 1
                and box.extmin.y < top + 1
                for left, bottom, right, top in obstacles
            ):
                issues.append("夹片全宽文字与俯视轮廓或 A—A 剖切线相交")
    return issues


def verify_rows(rows, data):
    sections = [samples(c) for c in data["curves"]]
    heights = [np.interp(180, pts[:, 0], pts[:, 1]) for pts in sections]
    low, high = upper_extrema(data)
    expected = {
        "总长": data["length"],
        "首端距": 180,
        "管位节距": 160,
        "尾端距": data["length"] - 1620,
        "夹片全宽": data["width"],
        "单片总高": high[1] - low[1],
        "中线成形宽": 2 * math.pi * math.sqrt(24 * 22 / 2),
        "管座内面位置": heights[-2],
        "管座全高": heights[-1] - heights[0],
    }
    issues = []
    for label, value in expected.items():
        actual = [r for r in rows if r["label"] == label]
        if (
            len(actual) != 1
            or actual[0]["measured"] is None
            or abs(actual[0]["measured"] - value) > 0.001
        ):
            issues.append("等宽夹片尺寸与 STEP 不符 · " + label)
        else:
            row = actual[0]
            row.update(source_values=[value], tolerance_mm=0.001)
            if label == "单片总高":
                points = row.get("actual_points")
                row["source_points_sz_mm"] = [low.tolist(), high.tolist()]
                if (
                    row["page"] != 1
                    or not points
                    or not np.allclose(
                        points, detail_witnesses((low, high)), atol=0.001, rtol=0
                    )
                ):
                    issues.append("单片总高定义点偏离上片内面最低点或外面最高点")
    text_values = {
        "管顶单片厚": [f"上片截面实测厚 {n(heights[-1] - heights[-2])}", "s = 180"],
        "端部": [f"平端厚 {n(data['thickness'])}", f"装配端净隙 {n(data['gap'])}"],
        "件数": [f"上夹片  {NUMBER}-(1)  1 件", f"下夹片  {NUMBER}-(2)  1 件"],
        "原图对应": [f"A001 总装 → {NUMBER}", "P001 共用详图 → 上、下夹片"],
        "单片极值 L": ["内面最低点", f"s = {n(low[0])}", f"z = {n(low[1])}"],
        "单片极值 H": ["外面最高点", f"s = {n(high[0])}", f"z = {n(high[1])}"],
        "中线构造": [
            "s = 0, 5, …, 1720",
            "π√(24 × 22 / 2)",
            "2.05 + 11 [1 + cos(π u / a)]",
            "各偏置 2",
        ],
        "装配基准": ["宽度范围 y = -30 至 +30", "关于 z = 0 镜像"],
        "曲线使用": ["(20, 171)", "1 / 0.15"],
        "样条依据": ["350、349 个控制点"],
    }
    for u in (0, 10, 20, 30, 40, 50):
        text_values[f"首管实测 {u}"] = [
            f"{np.interp(180 + u, pts[:, 0], pts[:, 1]):.3f}" for pts in sections[2:]
        ]
    for label, terms in text_values.items():
        text = [r["display"] for r in rows if r["label"] == label]
        if len(text) != 1 or any(item not in text[0] for item in terms):
            issues.append("等宽夹片构造或装配关系缺失 · " + label)
    return issues
