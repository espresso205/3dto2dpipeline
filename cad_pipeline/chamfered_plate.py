"""Read and dimension a straight-sided plate with identical, double-chamfered through holes."""

import math

import numpy as np
from ezdxf.enums import TextEntityAlignment
from simplecadapi._cpp._native import _occt as occ

from case_tools import draw
from case_tools.model import indexed

from .drafting import bore_walls
from .sheets import ALONG, FRAMES, Drawing, fit, n, projection

TOL = 1e-5


def polygon(face, axes, base):
    """Ordered vertices of the actual outer wire, starting at the least (u, v)."""
    wire = occ.BRepTools_WireExplorer(occ.BRepTools.OuterWire_s(face))
    points = []
    while wire.More():
        if occ.BRepAdaptor_Curve(wire.Current()).GetType() != occ.GeomAbs_Line:
            return []
        xyz = occ.BRep_Tool.Pnt_s(wire.CurrentVertex()).Coord()
        points.append([round(xyz[i] - base[i], 6) for i in axes])
        wire.Next()
    if len(points) < 3:
        return []
    area2 = sum(
        a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1])
    )
    if area2 < 0:
        points.reverse()
    first = points.index(min(points))
    return points[first:] + points[:first]


def rings(face, edge_ids, axis):
    """Each ID is a full circular edge perpendicular to the hole axis."""
    result = {}
    for item in indexed(face, occ.TopAbs_EDGE):
        edge = occ.TopoDS.Edge_s(item)
        curve = occ.BRepAdaptor_Curve(edge)
        if curve.GetType() != occ.GeomAbs_Circle:
            continue
        circle = curve.Circle()
        if (
            abs(curve.LastParameter() - curve.FirstParameter() - math.tau) > TOL
            or abs(circle.Axis().Direction().Coord()[axis]) < 1 - 1e-9
        ):
            continue
        result[edge_ids.FindIndex(edge)] = (
            circle.Radius(),
            np.array(circle.Location().Coord()),
        )
    return result


def measure(shape, facts):
    faces = {
        i: occ.TopoDS.Face_s(f)
        for i, f in enumerate(indexed(shape, occ.TopAbs_FACE), 1)
    }
    types = {i: occ.BRepAdaptor_Surface(f).GetType() for i, f in faces.items()}
    if set(types.values()) != {
        occ.GeomAbs_Plane,
        occ.GeomAbs_Cylinder,
        occ.GeomAbs_Cone,
    }:
        return None
    bounds = facts["bounds_mm"]
    walls = bore_walls(shape, bounds)
    if not walls or len({w["axis"] for w in walls}) != 1:
        return None
    axis_name = walls[0]["axis"]
    axis = "XYZ".index(axis_name)
    uv = [i for i in range(3) if i != axis]
    height = bounds[axis + 3] - bounds[axis]
    edge_ids = occ.TopTools_IndexedMapOfShape()
    occ.TopExp.MapShapes_s(shape, occ.TopAbs_EDGE, edge_ids)
    endplates, cones, side_ids = {}, {}, []
    for i, face in faces.items():
        surface = occ.BRepAdaptor_Surface(face)
        if types[i] == occ.GeomAbs_Cone:
            cone = surface.Cone()
            if (
                face.Orientation() != occ.TopAbs_REVERSED
                or len(indexed(face, occ.TopAbs_WIRE)) != 1
                or abs(cone.Axis().Direction().Coord()[axis]) < 1 - 1e-9
                or abs(surface.LastUParameter() - surface.FirstUParameter() - math.tau)
                > TOL
            ):
                return None
            boundaries = rings(face, edge_ids, axis)
            if len(boundaries) != 2:
                return None
            cones[i] = (boundaries, abs(math.degrees(cone.SemiAngle())))
        elif types[i] == occ.GeomAbs_Plane:
            plane = surface.Plane()
            normal = abs(plane.Axis().Direction().Coord()[axis])
            if normal < TOL:
                side_ids.append(i)
                continue
            if normal < 1 - 1e-9:
                return None
            level = plane.Location().Coord()[axis] - bounds[axis]
            side = 0 if abs(level) < TOL else 1 if abs(level - height) < TOL else None
            if (
                side is None
                or side in endplates
                or len(indexed(face, occ.TopAbs_WIRE)) != len(walls) + 1
            ):
                return None
            endplates[side] = (
                i,
                polygon(face, uv, bounds),
                rings(face, edge_ids, axis),
            )
    if len(endplates) != 2 or not endplates[0][1] or endplates[0][1] != endplates[1][1]:
        return None
    outline = endplates[0][1]
    if (
        len(side_ids) != len(outline)
        or len(cones) != 2 * len(walls)
        or sum(k == occ.GeomAbs_Cylinder for k in types.values()) != len(walls)
    ):
        return None
    # Each side must consist of exactly the same outline edge at both faces of the plate.
    perimeter = {
        frozenset(map(tuple, (p, q)))
        for p, q in zip(outline, outline[1:] + outline[:1])
    }
    for i in side_ids:
        edges = [
            occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(e))
            for e in indexed(faces[i], occ.TopAbs_EDGE)
        ]
        if len(edges) != 4 or any(e.GetType() != occ.GeomAbs_Line for e in edges):
            return None
        vertices = [
            occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(v)).Coord()
            for v in indexed(faces[i], occ.TopAbs_VERTEX)
        ]
        pairs = [
            frozenset(
                tuple(round(v[d] - bounds[d], 6) for d in uv)
                for v in vertices
                if abs(v[axis] - bounds[axis + 3 * side]) < TOL
            )
            for side in (0, 1)
        ]
        if pairs[0] != pairs[1] or pairs[0] not in perimeter:
            return None
        perimeter.remove(pairs[0])
    holes, used_cones = [], set()
    pattern = None
    for wall in walls:
        throat = rings(faces[wall["face"]], edge_ids, axis)
        if len(throat) != 2:
            return None
        found = {}
        for side in (0, 1):
            for i, (boundary, slope) in cones.items():
                inside = throat.keys() & boundary.keys()
                outside = endplates[side][2].keys() & boundary.keys()
                if len(inside) != 1 or len(outside) != 1:
                    continue
                r, inner = boundary[next(iter(inside))]
                radius, outer = boundary[next(iter(outside))]
                depth = (inner[axis] - outer[axis]) * (1 if side == 0 else -1)
                if (
                    side in found
                    or i in used_cones
                    or min(radius - r, depth) <= TOL
                    or np.linalg.norm((inner - outer)[uv]) > TOL
                    or abs(math.degrees(math.atan2(radius - r, depth)) - slope) > TOL
                ):
                    return None
                used_cones.add(i)
                found[side] = (i, (2 * r, 2 * radius, depth, slope))
        if len(found) != 2 or not np.allclose(
            found[0][1], found[1][1], atol=TOL, rtol=0
        ):
            return None
        values = found[0][1]
        if pattern is not None and not np.allclose(pattern, values, atol=TOL, rtol=0):
            return None
        pattern = values
        holes.append(
            {
                "faces": [wall["face"], found[0][0], found[1][0]],
                "center": [round(v, 6) for v in wall["center_uv_mm"]],
            }
        )
    diameter, mouth, depth, angle = pattern
    return {
        "axis": axis_name,
        "outline": outline,
        "holes": holes,
        "ends": [endplates[i][0] for i in (0, 1)],
        "diameter": round(diameter, 6),
        "mouth": round(mouth, 6),
        "depth": round(depth, 6),
        "angle": round(angle, 6),
        "straight": round(height - 2 * depth, 6),
        "thickness": round(height, 6),
    }


def detail_shape(shape, box):
    near, far = [occ.gp_Pnt(*corner) for corner in box]
    window = occ.BRepPrimAPI_MakeBox(near, far).Shape()
    return occ.BRepAlgoAPI_Common(shape, window).Shape()


def table_row(drawing, label, tag, values, faces, x, y):
    fields = [tag, *(n(v) for v in values[1:])]
    cells = [drawing.text(col, y, text, 2.8) for col, text in zip(x, fields, strict=True)]
    drawing.record(
        label,
        cells,
        " | ".join(fields),
        faces=faces,
        values_mm=values,
        kind="plate-coordinate",
    )


def vertex_direction(outline, index):
    previous = np.asarray(outline[index - 1])
    point = np.asarray(outline[index])
    following = np.asarray(outline[(index + 1) % len(outline)])
    incoming, outgoing = point - previous, following - point
    tangent = incoming / np.linalg.norm(incoming) + outgoing / np.linalg.norm(outgoing)
    outward = np.array([tangent[1], -tangent[0]])
    if abs(outward[0]) > 0.3 * np.linalg.norm(outward):
        return np.array([math.copysign(1, outward[0]), 0])
    return np.array([0, math.copysign(1, outward[1])])


def point_label(drawing, tip, direction, tag, faces, datum=False):
    tip = np.asarray(tip)
    end = tip + 3 * direction
    at = tip + (9.4 if datum else 7) * direction
    leader = drawing.line(tip, end)
    text = tag + (" (O)" if datum else "")
    mark = drawing.text(*at, text, 2.55)
    mark.set_placement(drawing.xy(at), align=TextEntityAlignment.MIDDLE_CENTER)
    drawing.record(tag, [leader, mark], text, faces=faces,
                   points=[drawing.xy(tip), drawing.xy(end)], kind="plate-point-id")


def cut_line(drawing, paper, x, bottom, top, direction):
    for v, side in ((bottom, -1), (top, 1)):
        px, py = paper(x, v)
        py += side * 4
        drawing.line((px, py), (px, py - side * 5))
        drawing.line((px - direction * 7, py), (px, py))
        arrow = [
            (px, py),
            (px - direction * 2, py + 0.7),
            (px - direction * 2, py - 0.7),
        ]
        drawing.m.add_solid(
            [drawing.xy(point) for point in arrow], dxfattribs={"layer": "DIMENSIONS"}
        )
        drawing.text(px - direction * 7 - 1, py + side * 3, "A", 2.7)


def section_dimensions(data):
    """Axial stations and radial coordinates of H1's measured rings in the section."""
    thickness, depth = data["thickness"], data["depth"]
    bore, mouth = data["diameter"], data["mouth"]
    wall, near_cone, far_cone = data["holes"][0]["faces"]
    near_face, far_face = data["ends"]
    near_rim, near_throat = (0, -mouth / 2), (depth, -bore / 2)
    far_throat, far_rim = (thickness - depth, -bore / 2), (thickness, -mouth / 2)
    axial = [
        ("第一端倒角轴向深度", depth, [near_cone], (near_rim, near_throat)),
        ("直孔段轴向长度", data["straight"], [wall], (near_throat, far_throat)),
        ("第二端倒角轴向深度", depth, [far_cone], (far_throat, far_rim)),
        ("板厚", thickness, [near_face, far_face], (near_rim, far_rim)),
    ]
    # Project the mouth witnesses away from the solid. Measure the bore inside its walls.
    diameters = [
        ("第一端孔口直径", mouth, [near_face, near_cone], 0, -10),
        ("直孔直径", bore, [wall], thickness / 2, 0),
        ("第二端孔口直径", mouth, [far_face, far_cone], thickness, 10),
    ]
    return axial, diameters


def angle_points(data, horizontal):
    """Carry the near cone into the empty bore and measure against its straight wall."""
    throat = (data["depth"], data["diameter"] / 2)
    dx = min(data["depth"], data["straight"] / 2)
    station = data["depth"] + dx
    radial_drop = dx * (data["mouth"] - data["diameter"]) / (2 * data["depth"])
    legs = [(station, throat[1] - radial_drop), (station, throat[1])]
    return [*(legs if horizontal else reversed(legs)), throat]


def section_angle(drawing, data, section_point, horizontal):
    model = angle_points(data, horizontal)
    p1, p2, center = (np.asarray(section_point(*p)) for p in model)
    directions = [p - center for p in (p1, p2)]
    bisector = sum(d / np.linalg.norm(d) for d in directions)
    base = center + 10 * bisector / np.linalg.norm(bisector)
    angle = drawing.m.add_angular_dim_3p(
        base=drawing.xy(base), center=drawing.xy(center), p1=drawing.xy(p1), p2=drawing.xy(p2),
        dimstyle=draw.STYLE, override={"dimpost": "(<>)", "dimadec": 3, "dimazin": 2, "dimtix": 1},
        dxfattribs={"layer": draw.DIM},
    )
    angle.render()
    extension = drawing.line(center, p1 if horizontal else p2, draw.DIM)
    drawing.record("孔口倒角参考角", [angle.dimension, extension], f"({n(data['angle'])}°)",
                   data["angle"], [data["holes"][0]["faces"][1]], [drawing.xy(p) for p in (p1, p2, center)],
                   kind="reference-angle")


def diameter_dimension(drawing, name, value, faces, rims, axial_direction, clearance):
    """Draw the diameter witness, its two arrows and the Ø value as editable DXF entities."""
    rims = np.asarray(rims)
    p, q = rims + clearance * axial_direction
    direction = (q - p) / np.linalg.norm(q - p)
    entities = [drawing.line(p, q, draw.DIM)]
    if clearance:
        reach = (clearance + math.copysign(1, clearance)) * axial_direction
        entities.extend(drawing.line(rim, rim + reach, draw.DIM) for rim in rims)
    for tip, inward in ((p, direction), (q, -direction)):
        back = tip + 2.1 * inward
        arrow = [tip, back + 0.52 * axial_direction, back - 0.52 * axial_direction]
        entities.append(
            drawing.m.add_solid(
                [drawing.xy(point) for point in arrow], dxfattribs={"layer": draw.DIM}
            )
        )
    display = f"Ø{n(value)}"
    center = (p + q) / 2 + 0.17 * (q - p) + np.array([-direction[1], direction[0]]) * 3.0
    label = drawing.text(*center, display)
    label.dxf.rotation = math.degrees(math.atan2(direction[1], direction[0]))
    label.set_placement(drawing.xy(center), align=TextEntityAlignment.MIDDLE_CENTER)
    entities.append(label)
    drawing.record(
        name,
        entities,
        display,
        faces=faces,
        points=[drawing.xy(p), drawing.xy(q)],
        values_mm=[value],
        kind="section-diameter",
    )


def document(shape, facts, number, folder, stem, data, part_name):
    drawing = Drawing(
        number,
        "板件零件详图",
        part_name or facts.get("part_name") or number,
        facts.get("drawing_revision", "01"),
    )
    bounds = facts["bounds_mm"]
    axis = "XYZ".index(data["axis"])
    u, v = [j for j in range(3) if j != axis]
    axes = ["XYZ"[u], "XYZ"[v]]
    main_slot = ALONG[data["axis"]]
    section_slot = ALONG["XYZ"[u]]
    main = projection(shape, main_slot)
    holes, outline = data["holes"], data["outline"]
    center = list(bounds[:3])
    center[u] += holes[0]["center"][0]
    center[v] += holes[0]["center"][1]
    center[axis] += data["thickness"] / 2
    for first in range(0, max(len(outline), len(holes)), 12):
        drawing.sheet("板件轮廓与孔位坐标")
        paper = drawing.view(main, main_slot, 77, 129, fit(main, 101, 82), (15, 190))
        cut_line(
            drawing,
            paper,
            center[u],
            bounds[v],
            bounds[v + 3],
            -FRAMES[section_slot][0][u],
        )
        drawing.text(
            15, 73, f"剖切 A—A  过 H1 孔轴，{axes[0]} = {n(holes[0]['center'][0])}。"
        )
        drawing.text(
            15, 61, f"基准 O 为外形最小 {axes[0]}、{axes[1]}。坐标单位 mm。", 2.5
        )
        drawing.text(15, 53, "外轮廓按点号顺序以直线连接并闭合。", 2.5)
        drawing.text(
            15, 45, f"沿 {data['axis']} 轴等厚拉伸。孔心均以同一基准定位。", 2.5
        )
        drawing.text(15, 37, "H1 的剖面及全部孔口尺寸见剖面图。", 2.5)
        for x, title, values, label in (
            (149, "外轮廓顶点", outline, "轮廓顶点"),
            (217, "贯通孔中心", holes, "孔心坐标"),
        ):
            drawing.text(x, 188, title, 3.4)
            for col, head in zip(
                (x, x + 17, x + 39), ("点号" if label == "轮廓顶点" else "孔号", *axes)
            ):
                drawing.text(col, 179, head, 2.8)
            drawing.line((x, 175), (x + 56, 175))
            for j, val in enumerate(values[first : first + 12], first + 1):
                y = 169 - (j - first - 1) * 7
                coords = val if label == "轮廓顶点" else val["center"]
                faces = data["ends"] if label == "轮廓顶点" else val["faces"]
                point = np.array(coords) + np.array(bounds[:3])[[u, v]]
                if label == "轮廓顶点":
                    tag = f"V{j}"
                    direction = vertex_direction(outline, j - 1)
                else:
                    tag = f"H{j}"
                    sign = 1 if point[0] <= (bounds[u] + bounds[u + 3]) / 2 + TOL else -1
                    direction = np.array([0.6 * sign, 0.8])
                    point += direction * (data["mouth"] / 2)
                point_label(drawing, paper(*point), direction, tag, faces,
                            datum=label == "轮廓顶点" and all(abs(c) < TOL for c in coords))
                table_row(
                    drawing, label, tag, [j, *coords], faces, (x + 1, x + 17, x + 39), y
                )
    drawing.sheet("A—A 全剖与双面孔口详图")
    full = projection(shape, section_slot, center)
    drawing.view(full, section_slot, 53, 129, fit(full, 63, 88), (15, 188))
    drawing.views[-1]["section"] = center
    drawing.text(15, 180, f"A—A   {axes[0]} = {n(holes[0]['center'][0])}，过 H1 孔轴")
    # Crop the source solid itself so that the chamfer is legible even on a long, thin plate.
    near, far = np.array(bounds[:3]) - 1, np.array(bounds[3:]) + 1
    half_window = data["mouth"] * 0.59
    for j in (u, v):
        near[j], far[j] = center[j] - half_window, center[j] + half_window
    box = [near.tolist(), far.tolist()]
    local = projection(detail_shape(shape, box), section_slot, center)
    scale = fit(local, 86, 78)
    paper = drawing.view(local, section_slot, 145, 125, scale, (105, 188))
    drawing.views[-1].update(section=center, plate_detail_box=box)
    drawing.text(105, 180, "H1 孔口局部放大　截取边界", 2.8)
    drawing.text(207, 183, "所有孔均采用此截面", 3.3)
    su, sv = FRAMES[section_slot][2]

    def section_point(station, radial):
        point = list(center)
        point[axis] = bounds[axis] + station
        point[v] += radial
        return paper(point[su], point[sv])

    count = len(holes)
    diameter, mouth, depth = (data[k] for k in ("diameter", "mouth", "depth"))
    lines = [
        f"{count} 孔  Ø{n(diameter)} 贯通",
        f"两面孔口直径  Ø{n(mouth)}",
        f"每面倒角轴向深度  {n(depth)}",
        f"斜面与孔轴夹角  ({n(data['angle'])}°)",
        f"中间直孔段长  ({n(data['straight'])})",
    ]
    drawing.callout(
        section_point(data["thickness"] - depth / 2, (diameter + mouth) / 4),
        207,
        171,
        lines,
        "双面孔口倒角",
        [i for hole in holes for i in hole["faces"]],
        [count, diameter, mouth, depth, data["angle"], data["straight"]],
        "hole-chamfer",
        line_spacing=5.2,
    )
    drawing.text(207, 122, "两端相同。轴向尺寸沿 " + data["axis"] + " 测量。", 2.5)
    drawing.text(207, 115, "括号内为参考尺寸。", 2.5)
    horizontal = axis == su
    axial_direction = np.array((1, 0) if horizontal else (0, 1))
    radial_direction = axial_direction[::-1]
    near_axis = section_point(0, 0) - 4 * axial_direction
    far_axis = section_point(data["thickness"], 0) + 4 * axial_direction
    centerline = drawing.line(near_axis, far_axis, draw.LIGHT)
    centerline.dxf.linetype = "CENTER"
    centerline.dxf.ltscale = 5
    drawing.record("H1 孔轴中心线", [centerline], "", faces=[holes[0]["faces"][0]],
                   points=[drawing.xy(near_axis), drawing.xy(far_axis)], kind="section-axis")
    section_angle(drawing, data, section_point, horizontal)
    edge = np.array(paper(*local["lbox"][:2]))
    axial, diameters = section_dimensions(data)
    for name, value, faces, anchors in axial:
        p, q = (section_point(*point) for point in anchors)
        base = edge - radial_direction * (14 if name == "板厚" else 6)
        # Keep each value centered over its own interval, including the two short chamfers.
        p, q = drawing.xy(p), drawing.xy(q)
        reference = name == "直孔段轴向长度"
        override = {"dimlfac": 1 / scale, "dimdec": 3, "dimtix": 1}
        if reference:
            override["dimpost"] = "(<>)"
        dim = drawing.m.add_linear_dim(
            base=drawing.xy(base),
            p1=p,
            p2=q,
            angle=0 if horizontal else 90,
            dimstyle=draw.STYLE,
            override=override,
            dxfattribs={"layer": draw.DIM},
        )
        dim.render()
        drawing.record(name, [dim.dimension], f"({n(value)})" if reference else n(value),
                       value, faces, [p, q], kind="reference-length" if reference else "")
    for name, value, faces, station, clearance in diameters:
        rims = [section_point(station, r) for r in (-value / 2, value / 2)]
        diameter_dimension(
            drawing, name, value, faces, rims, axial_direction, clearance
        )
    doc = drawing.save(folder, stem)
    doc["chamfered_plate"] = 2
    return doc


def verify(data, rows, doc, bounds):
    from .feature_readback import (
        PAPER_TOL,
        check_anchor,
        equal,
        numbers,
        on_paper,
        view_for,
    )

    if data is None:
        return ["原始 STEP 未复现多边形板及两端相同的贯通孔倒角"]
    problems = []
    expected = [
        ("轮廓顶点", data["ends"], [i, *point])
        for i, point in enumerate(data["outline"], 1)
    ]
    expected += [
        ("孔心坐标", hole["faces"], [i, *hole["center"]])
        for i, hole in enumerate(data["holes"], 1)
    ]
    expected.append(
        (
            "双面孔口倒角",
            [f for hole in data["holes"] for f in hole["faces"]],
            [
                len(data["holes"]),
                *(data[k] for k in ("diameter", "mouth", "depth", "angle", "straight")),
            ],
        )
    )
    axial, diameters = section_dimensions(data)
    points = {
        "双面孔口倒角": [
            (
                data["thickness"] - data["depth"] / 2,
                (data["diameter"] + data["mouth"]) / 4,
            )
        ]
    }
    for label, value, faces, anchors in axial:
        expected.append((label, faces, [value]))
        points[label] = anchors
    clearances = {}
    for label, value, faces, station, clearance in diameters:
        expected.append((label, faces, [value]))
        points[label] = [(station, -value / 2), (station, value / 2)]
        clearances[label] = clearance

    a = "XYZ".index(data["axis"])
    u, v = [i for i in range(3) if i != a]
    section_name = ALONG["XYZ"[u]]
    axes = FRAMES[section_name][2]
    detailed = doc["chamfered_plate"] == 2
    locators = {}
    if detailed:
        for label, faces, values in expected.copy():
            if label in ("轮廓顶点", "孔心坐标"):
                vertex = label == "轮廓顶点"
                tag = ("V" if vertex else "H") + str(values[0])
                expected.append((tag, faces, values[:1]))
                locators[tag] = (values[1:], 0 if vertex else data["mouth"] / 2)
        expected.append(("H1 孔轴中心线", [data["holes"][0]["faces"][0]], []))
        points["H1 孔轴中心线"] = [(0, 0), (data["thickness"], 0)]
        expected.append(("孔口倒角参考角", [data["holes"][0]["faces"][1]], [data["angle"]]))
        points["孔口倒角参考角"] = angle_points(data, axes[0] == a)
    origin = np.array(bounds[:3], dtype=float)
    origin[[u, v]] += data["holes"][0]["center"]
    origin[a] += data["thickness"] / 2
    if len(rows) != len(expected):
        problems.append("板件轮廓、孔表或剖面尺寸行数不符")
    for label, faces, values in expected:
        matches = [
            r
            for r in rows
            if r["label"] == label
            and r["faces"] == faces
            and (label != "轮廓顶点" or numbers(r["display"])[:1] == values[:1])
        ]
        if len(matches) != 1:
            problems.append("缺少或重复板件尺寸：" + label)
            continue
        row = matches[0]
        row.update(source_values=values, tolerance_mm=0.001)
        if not equal(numbers(row["display"]), values):
            row["issues"].append("板件坐标或孔口尺寸与原始 STEP 不符")
        if detailed and label in ("轮廓顶点", "孔心坐标"):
            prefix = "V" if label == "轮廓顶点" else "H"
            if row["display"].split(" | ")[0] != f"{prefix}{values[0]}":
                row["issues"].append("坐标表与视图点号不符")
        if label in locators:
            coords, radius = locators[label]
            view = view_for(doc, row["page"], ALONG[data["axis"]])
            check_anchor(row, view, np.asarray(bounds[:3])[[u, v]] + coords, radius)
            expected_tag = label + (" (O)" if not radius and all(abs(c) < TOL for c in coords) else "")
            if row["display"] != expected_tag:
                row["issues"].append("投影视图点号或基准标识不符")
        if detailed and label in ("直孔段轴向长度", "孔口倒角参考角"):
            angular = label == "孔口倒角参考角"
            display = f"({n(values[0])}{'°' if angular else ''})"
            if row["display"] != display or row.get("kind") != ("reference-angle" if angular else "reference-length"):
                row["issues"].append("剖面参考尺寸格式错误")
        if label == "H1 孔轴中心线" and row.get("linetype") != "CENTER":
            row["issues"].append("剖面孔轴中心线线型错误")
        if label == "双面孔口倒角" and not all(
            s in row["display"]
            for s in (
                "贯通",
                "两面孔口直径",
                "每面倒角轴向深度",
                "斜面与孔轴夹角",
                "°",
                "中间直孔段长",
            )
        ):
            row["issues"].append("双面贯通孔的定义不完整")
        if label not in points:
            continue
        view = next(
            (
                q
                for q in doc["views"]
                if q["page"] == row["page"]
                and q["name"] == section_name
                and q.get("plate_detail_box")
            ),
            None,
        )
        if not view or abs(view["section"][u] - origin[u]) > TOL:
            row["issues"].append("剖切平面偏离原始孔轴")
            continue
        actual = row.get("actual_points") or []
        if label in clearances:
            if len(actual) == 2:
                row["measured"] = math.dist(*actual) / view["scale"]
            if (
                not row["display"].startswith("Ø")
                or row["measured"] is None
                or not equal([row["measured"]], values)
            ):
                row["issues"].append("剖面直径标注或实测跨距与 STEP 不符")
        for i, (s, r) in enumerate(points[label]):
            point = origin.copy()
            point[a] = bounds[a] + s
            point[v] += r
            projected = on_paper(view, point[list(axes)])
            projected[axes.index(a)] += clearances.get(label, 0)
            if label == "H1 孔轴中心线":
                projected[axes.index(a)] += -4 if i == 0 else 4
            if len(actual) <= i or math.dist(projected, actual[i]) > PAPER_TOL:
                row["issues"].append("标注落点偏离原始 STEP 剖面")
                break
    problems.extend(
        f"{row['label']}：{'、'.join(row['issues'])}" for row in rows if row["issues"]
    )
    return problems
