"""Dimension prismatic sockets, cropped cylindrical seats and their finite planar faces."""

from collections import defaultdict
import numpy as np
from simplecadapi._cpp._native import _occt as occ
from case_tools.model import indexed
from .sheets import ALONG, FRAMES, fit, projection, n


def vertices(face):
    return np.array([occ.BRep_Tool.Pnt_s(occ.TopoDS.Vertex_s(v)).Coord()
                     for v in indexed(face, occ.TopAbs_VERTEX)])


def outward(face, plane):
    normal = np.array(plane.Axis().Direction().Coord())
    return -normal if face.Orientation() == occ.TopAbs_REVERSED else normal


def socket_notes(shape, bounds, features):
    """Find a six-sided floor joined to six straight walls up to a common open rim."""
    faces = [occ.TopoDS.Face_s(f) for f in indexed(shape, occ.TopAbs_FACE)]
    surfaces = [occ.BRepAdaptor_Surface(f) for f in faces]
    origin = np.asarray(bounds[:3])
    for floor_id, (floor, surface) in enumerate(zip(faces, surfaces), 1):
        if surface.GetType() != occ.GeomAbs_Plane:
            continue
        normal = outward(floor, surface.Plane())
        axis = int(np.argmax(np.abs(normal)))
        if abs(normal[axis]) < 1 - 1e-9:
            continue
        edges = indexed(floor, occ.TopAbs_EDGE)
        if len(edges) != 6 or any(occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(e)).GetType() != occ.GeomAbs_Line
                                  for e in edges):
            continue
        floor_pts = vertices(floor) - origin
        if len(floor_pts) != 6 or len(indexed(floor, occ.TopAbs_WIRE)) != 1:
            continue
        axes = [i for i in range(3) if i != axis]
        uv = floor_pts[:, axes]
        center = uv.mean(axis=0)
        order = np.argsort(np.arctan2(*(uv - center).T[::-1]))
        uv = uv[order]
        radii = np.linalg.norm(uv - center, axis=1)
        sides = np.linalg.norm(uv - np.roll(uv, 1, axis=0), axis=1)
        if radii.min() < .001 or max(np.ptp(radii), np.max(np.abs(sides - radii.mean()))) > 1e-5:
            continue
        # Every floor edge needs its own perpendicular rectangular side face, extending in
        # the outward direction from the floor. A raised hexagonal boss fails this test.
        wall_ids, rims = [], []
        for wall_id, (wall, surf) in enumerate(zip(faces, surfaces), 1):
            if (surf.GetType() != occ.GeomAbs_Plane or
                    abs(np.dot(normal, surf.Plane().Axis().Direction().Coord())) > 1e-8):
                continue
            wall_edges = indexed(wall, occ.TopAbs_EDGE)
            if len(wall_edges) != 4 or not any(e.IsSame(b) for e in wall_edges for b in edges):
                continue
            if any(occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(e)).GetType() != occ.GeomAbs_Line for e in wall_edges):
                continue
            pts = vertices(wall) - origin
            distance = (pts[:, axis] - floor_pts[0, axis]) * normal[axis]
            far = pts[distance > 1e-5]
            if (len(pts) != 4 or len(far) != 2 or np.ptp(far[:, axis]) > 1e-5 or
                    any(np.linalg.norm(uv - p[axes], axis=1).min() > 1e-5 for p in far)):
                continue
            wall_ids.append(wall_id)
            rims.extend(far[:, axis])
        if len(set(wall_ids)) != 6 or np.ptp(rims) > 1e-5:
            continue
        key = max(range(6), key=lambda j: (round(uv[j, 0], 7), round(uv[j, 1], 7)))
        vertex = uv[key]
        a, b = ("XYZ"[j] for j in axes)
        az = "XYZ"[axis]
        bottom, opening = floor_pts[0, axis], np.mean(rims)
        size, depth = np.sqrt(3) * radii.mean(), abs(opening - bottom)
        coax = any(r["kind"] == "outer cylinder" and r["axis"] == az and
                   np.linalg.norm(np.asarray(r["values"][:2]) - center) < 1e-5 for r in features)
        prefix = "与外圆同轴　" if coax else ""
        yield ALONG[az], dict(kind="hex_socket", faces=[floor_id, *sorted(wall_ids)],
                              point=(vertex + origin[axes]).tolist(),
                              lines=[f"正六角盲孔　对边 {n(size)}　深 {n(depth)}",
                                     f"{prefix}中心 {a} {n(center[0])}　{b} {n(center[1])}",
                                     f"顶点 {a} {n(vertex[0])}　{b} {n(vertex[1])}",
                                     f"孔底 {az} {n(bottom)}　孔口 {az} {n(opening)}"],
                              values_mm=[size, depth, *center, *vertex, bottom, opening])


def feature_metrics(shape, group, origin):
    faces = [occ.TopoDS.Face_s(raw) for raw in indexed(shape, occ.TopAbs_FACE)]
    adjacent = defaultdict(list)
    for i, face in enumerate(faces, 1):
        for edge in indexed(face, occ.TopAbs_EDGE):
            adjacent[edge.HashCode()].append((edge, i))
    profile_axis = int(np.argmax(np.abs(group["normal"])))
    axes = FRAMES[ALONG["XYZ"[profile_axis]]][2]
    crops = []
    for face_id in group["faces"]:
        face = faces[face_id-1]
        box = occ.Bnd_Box()
        occ.BRepBndLib.AddOptimal_s(face, box, False, False)
        curves, loops = [], []
        for raw_wire in indexed(face, occ.TopAbs_WIRE):
            walk = occ.BRepTools_WireExplorer(occ.TopoDS.Wire_s(raw_wire), face)
            loop = []
            while walk.More():
                edge = walk.Current()
                curve = occ.BRepAdaptor_Curve(edge)
                line = curve.GetType() == occ.GeomAbs_Line
                points = np.array([curve.Value(float(t)).Coord() for t in np.linspace(
                    curve.FirstParameter(), curve.LastParameter(), 2 if line else 81)])-origin
                start = np.array(occ.BRep_Tool.Pnt_s(walk.CurrentVertex()).Coord())-origin
                if np.linalg.norm(points[-1]-start) < np.linalg.norm(points[0]-start):
                    points = points[::-1]
                edge_row = dict(start=points[0, list(axes)].tolist(), line=line)
                if not line:
                    for other, other_id in adjacent[edge.HashCode()]:
                        if other_id == face_id or not other.IsSame(edge):
                            continue
                        surf = occ.BRepAdaptor_Surface(faces[other_id-1])
                        if surf.GetType() != occ.GeomAbs_Cylinder:
                            continue
                        cylinder = surf.Cylinder()
                        if abs(cylinder.Axis().Direction().Coord()[profile_axis]) < 1-1e-9:
                            continue
                        center = (np.array(cylinder.Location().Coord())-origin)[list(axes)]
                        projected = points[:, axes]-center
                        angle = np.unwrap(np.arctan2(projected[:, 1], projected[:, 0]))
                        edge_row.update(face=other_id, center=center.tolist(), radius=cylinder.Radius(),
                                        ccw=bool(angle[-1]>angle[0]))
                        break
                loop.append(edge_row)
                curves.append(points)
                walk.Next()
            loops.append(loop)
        low, high = np.asarray(box.Get()).reshape(2, 3) - origin
        crops.append(dict(face=face_id, limits=np.r_[low, high].tolist(),
                          loops=loops, axes="".join("XYZ"[i] for i in axes),
                          curves=[curve.tolist() for curve in curves]))
    return crops


def trim_dimensions(trim):
    """Give the unscaled coordinates needed to reconstruct the finite plane boundary."""
    axes = ["XYZ".index(a) for a in trim["axes"]]
    limits = np.array(trim["limits"]).reshape(2, 3)[:, axes]
    pair = lambda xy: "/".join(n(v) for v in xy)
    lines = []
    for loop in trim["loops"]:
        if all(edge["line"] for edge in loop):
            # Each remaining vertex is an identifiable corner of the printed extent.
            extras = [pair(e["start"]) for e in loop
                      if np.any(np.min(abs(limits-e["start"]), axis=0) > .0001)]
            for i in range(0, len(extras), 4):
                lines.append(f"折点 {trim['axes']} " + "　".join(extras[i:i+4]))
            continue
        if not all(e["line"] or "radius" in e for e in loop) or len(loop) > 26:
            continue
        for i in range(0, len(loop), 3):
            lines.append("　".join(chr(65+k)+" "+pair(loop[k]["start"])
                                   for k in range(i, min(i+3, len(loop)))))
        for i, edge in enumerate(loop):
            if not edge["line"]:
                ends = chr(65+i)+chr(65+(i+1)%len(loop))
                turn = "逆" if edge["ccw"] else "顺"
                lines.append(f"{ends} {turn}弧 F{edge['face']} R{n(edge['radius'])} 心 {pair(edge['center'])}")
    return lines


def set_group_values(shape, group, origin):
    group["trims"] = feature_metrics(shape, group, np.asarray(origin))
    group["values"] = np.ravel(group["vertices"]).tolist()
    group["values"] += [-v for v in group["normal"]]
    group["values"] += [v for trim in group["trims"] for v in trim["limits"]]
    return group


def inclined_planes(shape, origin):
    """Group only trims on the same oriented plane. Preserve each separate trim and its limits."""
    planes = []
    for index, raw in enumerate(indexed(shape, occ.TopAbs_FACE), 1):
        face = occ.TopoDS.Face_s(raw)
        surf = occ.BRepAdaptor_Surface(face)
        if surf.GetType() != occ.GeomAbs_Plane:
            continue
        plane = surf.Plane()
        normal = outward(face, plane)
        dominant = int(np.argmax(np.abs(normal)))
        if abs(normal[dominant]) > 1 - 1e-9:
            continue
        level = np.dot(normal, np.asarray(plane.Location().Coord()) - origin)
        group = next((g for g in planes if len(g["faces"]) < 16 and np.linalg.norm(normal-g["normal"]) < 1e-8 and
                      abs(level-g["level"]) < 1e-6), None)
        if group is None:
            # With one zero normal component the plane projects edge-on, regardless of occlusion.
            axis = int(np.argmin(np.abs(normal))) if np.min(np.abs(normal)) < 1e-8 else dominant
            group = dict(code=f"S{len(planes)+1:02}", faces=[], normal=normal.tolist(), level=level,
                         view=ALONG["XYZ"[axis]], material=("−" if normal[dominant]>0 else "+")+"XYZ"[dominant],
                         trims=[], anchor=[], length=-1.)
            planes.append(group)
        group["faces"].append(index)
        axes = FRAMES[group["view"]][2]
        pts = vertices(face) - origin
        for edge in indexed(face, occ.TopAbs_EDGE):
            curve = occ.BRepAdaptor_Curve(occ.TopoDS.Edge_s(edge))
            low, high = curve.FirstParameter(), curve.LastParameter()
            xyz = np.asarray([curve.Value(float(t)).Coord() for t in np.linspace(low, high, 5)]) - origin
            length = np.linalg.norm(np.diff(xyz[:, axes], axis=0), axis=1).sum()
            if length > group["length"] + 1e-8:
                group.update(length=length, anchor=xyz[2].tolist())
            if len(pts) < 3:
                pts = np.concatenate((pts, xyz))
        if len(pts) < 3:
            raise ValueError(f"斜面 {index} 缺少不共线定形点")
        a, b = np.unravel_index(np.argmax(np.linalg.norm(pts[:, None]-pts, axis=2)), (len(pts), len(pts)))
        cross = np.cross(pts[b] - pts[a], pts - pts[a])
        c = int(np.argmax(np.linalg.norm(cross, axis=1)))
        area = np.linalg.norm(cross[c])
        if np.dot(cross[c], normal) < 0:
            b, c = c, b
        group["trims"].append(dict(face=index, vertices=pts[[a, b, c]].tolist(), area=area))
    for plane in planes:
        plane["vertices"] = plane["trims"][0]["vertices"]
        plane["faces"] = [trim["face"] for trim in plane["trims"]]
    return planes


def measure(shape, facts):
    faces = [occ.TopoDS.Face_s(f) for f in indexed(shape, occ.TopAbs_FACE)]
    surfaces = [occ.BRepAdaptor_Surface(f) for f in faces]
    bounds = np.array(facts["bounds_mm"][:3])
    bores = {wall["face"] for wall in facts["bore_walls"]}
    seats, planes = [], []
    for i, (face, surf) in enumerate(zip(faces, surfaces), 1):
        box = occ.Bnd_Box()
        occ.BRepBndLib.AddOptimal_s(face, box, False, False)
        lo, hi = np.array(box.Get()).reshape(2, 3) - bounds
        if surf.GetType() == occ.GeomAbs_Cylinder and i not in bores:
            cyl = surf.Cylinder()
            if (face.Orientation() != occ.TopAbs_REVERSED or
                    abs(surf.LastUParameter() - surf.FirstUParameter() - 2*np.pi) > 1e-6):
                continue
            direction = cyl.Axis().Direction().Coord()
            axis = int(np.argmax(np.abs(direction)))
            if abs(direction[axis]) < 1 - 1e-9:
                continue
            center = np.array(cyl.Location().Coord()) - bounds
            others = [j for j in range(3) if j != axis]
            seats.append(dict(kind="圆柱座面", axis="XYZ"[axis], faces=[i],
                              values=[2*cyl.Radius(), *center[others], lo[axis], hi[axis]]))
        elif surf.GetType() == occ.GeomAbs_Plane:
            direction = np.abs(surf.Plane().Axis().Direction().Coord())
            axis = int(np.argmax(direction))
            if direction[axis] > 1 - 1e-9:
                # Orthogonal shoulder stations already appear in the dimensioned ordinate views.
                continue
            planes.append((i, lo, hi, direction))
    if not seats:
        return []
    rows = list(seats)
    for i, lo, hi, direction in planes:
        rows.append(dict(kind="斜面边界", axis="", faces=[i], values=[*lo, *hi]))
    # Symmetric opposite ends share a row only when the measured extents are identical.
    rows.sort(key=lambda r: (r["kind"] != "圆柱座面", r["kind"], *np.round(r["values"], 4)))
    return rows


def sheets(drawing, shape, facts, rows, inclines, share_section=False):
    if not rows:
        return
    b = np.array(facts["bounds_mm"][:3])
    seats = [row for row in rows if row["kind"] == "圆柱座面"]
    seat = seats[0]
    axis = "XYZ".index(seat["axis"])
    others = [i for i in range(3) if i != axis]
    center = b.copy()
    center[others] += seat["values"][1:3]
    slot = "front" if axis != 1 else "right"
    data = projection(shape, slot, center.tolist())
    compact = share_section and len(seats) <= 3
    for start in range(0, len(seats), 16):
        if not compact:
            drawing.sheet("座孔轴向剖面与分段尺寸")
        x, width = (232, 92) if compact else (80, 115)
        drawing.view(data, slot, x, 132, fit(data, width, 77), (x-width/2, 190))
        drawing.views[-1]["section"] = center.tolist()
        drawing.text(x-width/2, 182, "过座孔轴线剖面　分段尺寸自基准 O 起", 2.65)
        for j, row in enumerate(seats[start:start+16]):
            a = row["values"]
            az = row["axis"]
            transverse = "".join(i for i in "XYZ" if i != az)
            line = f"Ø{n(a[0])}  心 {transverse} {n(a[1])}/{n(a[2])}   {az} {n(a[3])} 至 {n(a[4])}"
            cell = drawing.text(182 if compact else 150, (85 if compact else 174)-6*j, line, 2.5)
            drawing.record(row["kind"], [cell], line, faces=row["faces"], values_mm=a, kind="surface_limits")
    slope_sheets(drawing, shape, facts["bounds_mm"][:3], inclines)


def slope_sheets(drawing, shape, origin, groups):
    origin = np.asarray(origin)
    for group in groups:
        set_group_values(shape, group, origin)
        for trim in group["trims"]:
            trim["dimension_lines"] = trim_dimensions(trim)
    by_view = defaultdict(list)
    for group in groups:
        by_view[group["view"]].append(group)
    for view, entries in by_view.items():
        data = projection(shape, view)
        axes = FRAMES[view][2]
        while entries:
            batch, trim_count = [], 0
            while entries and len(batch) < 8 and trim_count + len(entries[0]["faces"]) <= 16:
                g = entries.pop(0)
                batch.append(g)
                trim_count += len(g["faces"])
            drawing.sheet("端部斜面定位与实际裁边")
            paper = drawing.view(data, view, 60, 146, fit(data, 65, 66), (15, 191), hidden=True)
            drawing.text(15, 184, "引线标识斜面所在的投影棱边。", 2.6)
            drawing.text(111, 194, "斜面定形与裁边范围　基准 O 为零件最小 XYZ，单位 mm", 2.85)
            curves_present = any(any(not e["line"] for loop in t["loops"] for e in loop)
                                 for g in batch for t in g["trims"])
            if curves_present:
                drawing.text(111, 188.5, "按左图投影轴取点，按字母闭合。除所列圆柱投影弧外，各点直连。", 2.45)
            elif any(t["dimension_lines"] for g in batch for t in g["trims"]):
                drawing.text(111, 188.5, "折点按左图投影轴列出，其余端点由范围角点确定，沿轮廓直连。", 2.45)
            columns = (111, 127, 166, 206, 246)
            headings = ["编号", "A XYZ", "B XYZ", "C XYZ", "内法向 XYZ"]
            headers = [drawing.text(x, 183, title, 2.6) for x, title in zip(columns, headings)]
            drawing.line((111, 178.5), (283, 178.5))
            drawing.text(15, 98, "源面实际裁边　面号 / 投影轴 / 比例", 2.65)
            tips = {g["code"]: paper(*(np.array(g["anchor"])+origin)[list(axes)]) for g in batch}
            ordered = sorted(batch, key=lambda g: tips[g["code"]][0])
            leaders = {}
            for half, side in ((ordered[:(len(ordered)+1)//2], -1), (ordered[(len(ordered)+1)//2:], 1)):
                half = sorted(half, key=lambda g: tips[g["code"]][1])
                for j, g in enumerate(half):
                    target = tips[g["code"]]
                    y = (119 + 49*(j+.5)/len(half)) if len(half) > 1 else target[1]+6
                    tag_x, tail_x = (13, 21) if side == -1 else (99, 98)
                    end = (tail_x, y)
                    arrow = drawing.line(target, end)
                    delta = np.array(target)-end
                    delta /= max(np.linalg.norm(delta), 1e-12)
                    cross = np.array([-delta[1], delta[0]])*.68
                    back = np.array(target)-2.7*delta
                    drawing.m.add_solid([drawing.xy(target), drawing.xy(back+cross), drawing.xy(back-cross)],
                                        dxfattribs={"layer": "DIMENSIONS"})
                    tag = drawing.text(tag_x, y, g["code"], 2.6)
                    leaders[g["code"]] = (arrow, tag, end)
            row_heights = [4.6+sum(3.7*max(1+len(t["dimension_lines"]) for t in g["trims"][i:i+2])
                                  for i in range(0, len(g["trims"]), 2)) for g in batch]
            row_gap = min(7., max(0., (104-sum(row_heights))/len(batch)))
            y, tile = 173., 0
            tile_cols = min(4, max(1, int(np.ceil(np.sqrt(trim_count)))))
            tile_rows = int(np.ceil(trim_count/tile_cols))
            tw, th = 92/tile_cols, min(30., 79/tile_rows)
            for g, row_height in zip(batch, row_heights):
                arrow, tag, end = leaders[g["code"]]
                labels = [g["code"],
                          *("/".join(n(v) for v in p) for p in g["vertices"]),
                          "/".join(n(v) for v in -np.asarray(g["normal"]))]
                cells = [drawing.text(x, y, s, 2.35) for x, s in zip(columns, labels)]
                crops, crop_cells, outlines = [], [], []
                profile_axis = int(np.argmax(np.abs(g["normal"])))
                profile_axes = FRAMES[ALONG["XYZ"[profile_axis]]][2]
                sub_y = y-4.1
                for index, trim in enumerate(g["trims"]):
                    values = trim["limits"]
                    crop = (f"F{trim['face']} XYZ " + "/".join(n(v) for v in values[:3])
                            + "–" + "/".join(n(v) for v in values[3:]))
                    col = index % 2
                    tx = 112 + 87*col
                    crop_cell = drawing.text(tx, sub_y, crop, 2.25)
                    crops.append(crop)
                    crop_cells.append(crop_cell)
                    drawing.record("斜面边界", [cells[0], crop_cell], g["code"]+" | "+crop,
                                   faces=[trim["face"]], values_mm=values, kind="surface_limits")
                    extra = trim["dimension_lines"]
                    if extra:
                        details = [drawing.text(tx, sub_y-(k+1)*3.7, value, 2.3) for k, value in enumerate(extra)]
                        drawing.record("实际裁边尺寸", [crop_cell, *details], " | ".join([crop, *extra]),
                                       faces=[trim["face"]], kind="trim_profile")
                    if col:
                        sub_y -= 3.7*(1+max(len(extra), len(g["trims"][index-1]["dimension_lines"])))
                    outline = [np.asarray(curve)[:, profile_axes] for curve in trim["curves"]]
                    pts = np.vstack(outline)
                    low, high = pts.min(axis=0), pts.max(axis=0)
                    scale = fit({"lbox": [*low, *high]}, tw-3, th-7.5)
                    center = (low+high)/2
                    cx, top = 13+(tile%tile_cols+.5)*tw, 92-(tile//tile_cols)*th
                    ax = "".join("XYZ"[i] for i in profile_axes)
                    drawing.text(cx-tw/2+1, top, f"F{trim['face']} {ax} {n(scale)}:1", 2.0)
                    for curve in outline:
                        trace = (curve-center)*scale + [cx, top-th/2-1.5]
                        outlines.append(drawing.m.add_lwpolyline([drawing.xy(p) for p in trace],
                                                dxfattribs={"layer":"DIMENSIONS", "lineweight":25}))
                    tile += 1
                drawing.record("斜面定形", [arrow, tag, *headers, *cells, *crop_cells, *outlines],
                               " | ".join([g["code"], *headings, *labels, *crops]),
                               faces=g["faces"], points=[drawing.xy(tips[g["code"]]), drawing.xy(end)],
                               values_mm=g["values"], kind="inclined_plane")
                y -= row_height+row_gap
