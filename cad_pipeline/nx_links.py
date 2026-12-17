"""Bind reopened NX dimensions and feature notes to STEP occurrence-local faces.

A measured span has two anchors. A repeated callout has one target per feature,
each of which may contain several faces (seams, diameter steps, drill points).
Unresolved matches are reported, never assigned to a nearest unrelated face.
"""

import re
from math import dist, hypot, isfinite, sumprod

from case_tools.nx75_demo import block, contour, on_view, plate_frame, reflow

EPS = 0.0001
LABELS = {
    "SIZE_X": "外形长度",
    "SIZE_Y": "外形宽度",
    "SIZE_Z": "外形高度",
    "LENGTH": "总长",
    "WIDTH": "总宽",
    "THICKNESS": "厚度",
    "DEPTH": "孔深",
    "OUTER_D": "外径",
    "BORE_D": "内径",
    "MOUTH_D": "孔口直径",
    "CHAMFER": "端部倒角",
    "EDGE": "轮廓定位",
    "HOLE": "孔位",
    "SLOT": "槽位",
    "DIA": "孔径",
    "U": "轮廓定位",
    "V": "轮廓定位",
    "X": "横向定位",
    "Y": "纵向定位",
}


def target(role, ids):
    return {"role": role, "faces": sorted(set(ids))}


def mark(sheet, page, bounds):
    w, h = sheet["width_mm"], sheet["height_mm"]
    x, y, u, v = bounds
    # NX gives a lower-left paper origin. Browser images start at the top left.
    left, top = max(0, (x - 0.8) / w), max(0, 1 - (v + 0.8) / h)
    right, bottom = min(1, (u + 0.8) / w), min(1, 1 - (y - 0.8) / h)
    if not (left < right and top < bottom):
        return []
    return [
        {"page": page, "kind": "DIM", "rect": [left, top, right - left, bottom - top]}
    ]


def _axis(frame, j):
    return frame["axes"][j]


def _projects(f, axis, point):
    # Exact axial coincidence is essential for opposing bores sharing a projection.
    if abs(sumprod(f["axis"], axis)) <= 1 - 1e-9:
        return False
    delta = [x - y for x, y in zip(point, f["location_mm"], strict=True)]
    along = sumprod(delta, axis)
    return dist(delta, [along * d for d in axis]) <= EPS


class Geometry:
    def __init__(self, step, spec):
        self.frame = contour.reference(step, spec)
        self.faces = step["topology"]["faces"]
        self.round = [f for f in self.faces if f["kind"] in ("cylinder", "cone")]
        self.flat = [f for f in self.faces if f["kind"] == "plane"]
        self.local_points = {}

    def walls(self, start, j, finish, diameter, *, inward=True, end_diameter=None):
        """Cylinders or frusta with the specified axis, side, radius and axial interval."""
        axis = _axis(self.frame, j)
        point = plate_frame.world(self.frame, *start)
        a = start[j]
        end_diameter = diameter if end_diameter is None else end_diameter
        kind = "cone" if diameter != end_diameter else "cylinder"
        matches = []
        for f in self.round:
            if (
                f["kind"] != kind
                or f["inward"] != inward
                or not _projects(f, axis, point)
            ):
                continue
            zs = [plate_frame.local(self.frame, c)[j] for c in f["rim_centers_mm"]]
            if min(max(zs), max(a, finish)) - max(min(zs), min(a, finish)) <= EPS:
                continue
            if kind == "cylinder":
                if abs(diameter - f["diameter_mm"]) > EPS:
                    continue
            elif any(
                abs(
                    diameter
                    + (end_diameter - diameter) * (z - a) / (finish - a)
                    - 2 * r
                )
                > EPS
                for z, r in zip(zs, f["end_radii_mm"], strict=True)
            ):
                continue
            matches.append(f["id"])
        return matches

    def bore(self, h):
        j = "XYZ".index(h["axis"][1])
        sign = 1 if h["axis"][0] == "+" else -1
        start = h["start"].copy()
        ids = []
        for dia, depth in h["stages"]:
            finish = start[j] + sign * depth
            section = self.walls(start, j, finish, dia)
            if not section:
                return []
            ids += section
            start[j] = finish
        if isinstance(h["bottom"], (float, int)):
            pt = plate_frame.world(self.frame, *start)
            ids.extend(
                f["id"]
                for f in self.round
                if f["kind"] == "cone"
                and f["inward"]
                and abs(2 * f["semi_angle_deg"] - h["bottom"]) < EPS
                and any(
                    dist(c, pt) < EPS and abs(2 * r - dia) < EPS
                    for c, r in zip(f["rim_centers_mm"], f["end_radii_mm"], strict=True)
                )
            )
        return ids

    def edge_faces(self, plane, line, lo=None, hi=None):
        """Find actual edge-break faces, using the projected plane and its trimmed extent."""
        a, b = line
        _, u, v = on_view.PLANE[plane]
        j = on_view.NORMAL.index(plane)
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = hypot(dx, dy)
        if length <= EPS:
            return []
        dx, dy = dx / length, dy / length
        ids = []
        for f in self.flat:
            normal = f["normal"]
            if abs(sumprod(normal, _axis(self.frame, j))) > 1e-7:
                continue
            if f["id"] not in self.local_points:
                self.local_points[f["id"]] = [
                    plate_frame.local(self.frame, p) for p in f["outer_points_mm"]
                ]
            points = self.local_points[f["id"]]
            if not points or any(
                abs((p[u] - a[0]) * dy - (p[v] - a[1]) * dx) > EPS for p in points
            ):
                continue
            if (
                lo is not None
                and min(hi, max(p[j] for p in points))
                - max(lo, min(p[j] for p in points))
                <= EPS
            ):
                continue
            t = [(p[u] - a[0]) * dx + (p[v] - a[1]) * dy for p in points]
            if min(max(t), length) - max(min(t), 0) > EPS:
                ids.append(f["id"])
        return ids

    def feature(self, plane, src):
        j = on_view.NORMAL.index(plane)
        if "face" in src:
            return [f["id"] for f in self.faces if f["id"] == src["face"]]
        if "lines" in src:
            groups = [self.edge_faces(plane, line) for line in src["lines"]]
            return [i for group in groups for i in group] if all(groups) else []
        if "operation" in src:
            j = "XYZ".index(src["axis"])
            return self.walls(
                src["start"],
                j,
                src["start"][j] + src["length"],
                src["d1"],
                inward=src["operation"] == "cut",
                end_diameter=src["d2"],
            )
        if "axis" in src and "radius" in src:
            j = "XYZ".index(src["axis"])
            center = plate_frame.world(self.frame, *src["center"])
            return [
                f["id"]
                for f in self.faces
                if f["kind"] == "torus"
                and abs(f["minor_radius_mm"] - src["radius"]) < EPS
                and abs(f["major_radius_mm"] - src["diameter"] / 2)
                <= src["radius"] + EPS
                and _projects(f, _axis(self.frame, j), center)
                and dist(center, f["location_mm"]) <= src["radius"] + EPS
            ]
        if "center" in src:
            return self.walls(src["center"], j, src["end"], 2 * src["radius"])
        path = src["path"]
        result = []
        for p, q in zip(path, path[1:] + path[:1], strict=True):
            if len(p) > 2:
                c = on_view.arc_center(p, q)
                if c is None:
                    return []
                c.insert(j, src["start"])
                arc = self.walls(c, j, src["end"], 2 * p[4])
                if not arc:
                    return []
                result.extend(arc)
            elif len(path) != 3 or (p[0] != q[0] and p[1] != q[1]):
                result.extend(self.edge_faces(plane, [p, q], src["start"], src["end"]))
        return result

    def witness(self, point, axis=None, diameter=None):
        if len(point) != 3 or not all(map(isfinite, point)):
            return []
        # A circular pick is a centre, usually in empty space.
        rims = []
        for f in self.round:
            for i, c in enumerate(f["rim_centers_mm"]):
                if dist(point, c) > EPS:
                    continue
                dia = (
                    f["diameter_mm"]
                    if f["kind"] == "cylinder"
                    else 2 * f["end_radii_mm"][i]
                )
                if diameter is None or abs(dia - diameter) <= EPS:
                    rims.append(f)
        if diameter is not None:
            return [f["id"] for f in rims if f["kind"] == "cylinder"] or [
                f["id"] for f in rims
            ]
        vertices = [
            f
            for f in self.flat
            if all(
                f["bounds_mm"][i] - EPS <= x <= f["bounds_mm"][i + 3] + EPS
                for i, x in enumerate(point)
            )
            and any(dist(p, point) < EPS for p in f["outer_points_mm"])
        ]
        if axis is not None:
            aligned = [
                f["id"] for f in vertices if abs(sumprod(f["normal"], axis)) > 1 - 1e-8
            ]
            if aligned:
                return aligned
        if rims:
            return [f["id"] for f in rims if f["kind"] == "cylinder"] or [
                f["id"] for f in rims
            ]
        return [f["id"] for f in vertices]

    def block_targets(self, spec, key):
        index, kind = key.split("_")
        groups = block.layout(spec)[2]
        (d, signed, bore, depth), points = list(groups.items())[int(index[1:]) - 1]
        z = spec["size"][2] if signed > 0 else 0
        sign = -1 if signed > 0 else 1
        if kind in ("CB", "STEP"):
            a, b, diameter = z, z + sign * depth, bore
        else:
            a, b, diameter = z + sign * (depth or 0), z + sign * abs(signed), d
        return [target("孔", self.walls([x, y, a], 2, b, diameter)) for x, y in points]


def build(step, native, intent):
    sha = step["source_sha256"]
    if sha != native["source_sha256"] or sha != intent["source_sha256"]:
        raise ValueError("Geometry links refer to another STEP")
    spec = step.get("coordinate_spec") or step.get("partial_bores")
    geo = Geometry(step, spec or intent.get("spec") or {})
    plan = (
        on_view.requirements(spec, revision=step.get("view_annotations", 1))
        if spec and (step.get("on_view") or step.get("partial_bores"))
        else {}
    )
    bores = {b["id"]: b for b in plan.get("bores", [])}
    spans = {s["id"]: s for s in plan.get("spans", [])}
    notes = {"R02_" + x["id"]: x for x in plan.get("calls", [])}
    sheets = native["sheets"]
    pages = {v["id"]: i for i, s in enumerate(sheets, 1) for v in s["views"]}
    rows = []
    missing = []

    def add(key, label, marks, targets, kind):
        linked = bool(marks and targets and all(t["faces"] for t in targets))
        if not linked:
            missing.append(key)
        rows.append(
            {
                "id": key,
                "label": label,
                "marks": marks,
                "kind": kind,
                "targets": targets,
                "faces": sorted({f for t in targets for f in t["faces"]})
                if linked
                else [],
                "linked": linked,
            }
        )

    for d in native["dimensions"]:
        key = d["id"]
        value = d["actual_mm"]
        ws = d.get("association_witnesses", [])
        page = pages.get(ws[0].get("view")) if ws else None
        if not page and len(sheets) == 1:
            page = 1
        marks = (
            mark(sheets[page - 1], page, reflow.bounds(d))
            if page and d.get("text_box_mm")
            else []
        )
        label = LABELS.get(key, LABELS.get(key.split("_")[0], "尺寸"))
        kind = "span"
        if key in bores:
            kind = "pattern"
            targets = [
                target("孔", geo.bore(spec["holes"][i])) for i in bores[key]["members"]
            ]
        elif native["certificate_kind"] == block.KIND and re.fullmatch(
            r"H\d+_(D|CB|STEP|DEPTH)", key
        ):
            kind = "pattern"
            label = {
                "D": "孔径",
                "CB": "沉孔直径",
                "STEP": "沉孔深度",
                "DEPTH": "孔深",
            }[key.split("_")[1]]
            targets = geo.block_targets(intent["spec"], key)
        elif key == "CHAMFER" and native["certificate_kind"] == "nx75-axial-section":
            targets = [
                target(
                    "倒角",
                    [
                        f["id"]
                        for f in geo.round
                        if f["kind"] == "cone" and not f["inward"]
                    ],
                )
            ]
            kind = "feature"
        else:
            targets = []
            j = spans.get(key, {}).get("axis")
            if key in contour.KEYS:
                j = contour.KEYS.index(key)
            axis = _axis(geo.frame, j) if j is not None else None
            if axis is None and len(ws) == 2 and all("pick_mm" in w for w in ws):
                diff = [
                    y - x
                    for x, y in zip(ws[0]["pick_mm"], ws[1]["pick_mm"], strict=True)
                ]
                matches = [
                    a
                    for a in geo.frame["axes"]
                    if abs(abs(sumprod(a, diff)) - value) < EPS
                ]
                if len(matches) == 1:
                    axis = matches[0]
            diameter = (
                value
                if d.get("dimension_type") in ("DiameterDimension", "HoleDimension")
                else None
            )
            if diameter is not None:
                kind = "feature"
            for i, w in enumerate(ws):
                p = w.get("pick_mm", [])
                ids = geo.witness(p, axis, diameter)
                if not ids and step.get("coil") and key == "SIZE_X":
                    ids = [
                        f["id"]
                        for f in geo.flat
                        if abs(f["centroid_mm"][0] - p[0])
                        <= step["coil"]["wire"] / 2 + EPS
                    ]
                targets.append(
                    target(
                        "直径" if diameter is not None else "起点" if not i else "终点",
                        ids,
                    )
                )
        display = contour.num(round(value, d.get("decimal_places", 6)))
        prefix = "".join(d.get("before_text", []))
        suffix = (
            "".join(d.get("after_text", []))
            .replace("<O>", "⌀")
            .replace("THRU", "通")
            .replace("REV", "反面")
            .replace("DP", "深")
            .replace(" DEG", "°")
            .replace("FLAT", "平底")
        )
        add(key, f"{label}  {prefix}{display}{suffix}", marks, targets, kind)
    for note in native.get("notes", []):
        key = note["id"]
        if key in notes:
            call = notes[key]
            targets = [
                target(call["kind"], geo.feature(call["plane"], source))
                for source in call["sources"]
            ]
        elif key in ("R02_ANGLE", "R02_BEVEL"):
            targets = [
                target("锥面", [f["id"] for f in geo.round if f["kind"] == "cone"])
            ]
        elif key in ("R02_COIL0", "R02_COIL1") and step.get("coil"):
            targets = [
                target("簧丝", [f["id"] for f in geo.faces if f["kind"] == "bspline"])
            ]
        else:
            continue
        label = " ".join(note["text"])
        x, y, h = note["x_mm"], note["y_mm"], note["height_mm"]
        marks = mark(
            sheets[0],
            1,
            [
                x,
                y - h * len(note["text"]),
                x + h * max(map(len, note["text"])),
                y + 0.5,
            ],
        )
        add(key, label, marks, targets, "note")
    return {
        "schema": "nx75-annotation-links/1",
        "source_sha256": sha,
        "rows": rows,
        "unresolved": missing,
    }


def validate(step, native, intent, links):
    if build(step, native, intent) != links:
        raise ValueError("Annotation and STEP geometry links differ")


def paper_anchors(step, native):
    """Optional overlay of model picks and all annotated rims, in page coordinates."""
    spec = step.get("coordinate_spec") or step.get("partial_bores")
    if not spec or not (step.get("on_view") or step.get("partial_bores")):
        return {}
    fmt = on_view.format_for(spec)
    _, width, height, _, den = fmt
    if len(native["sheets"]) != 1 or (width, height) != (
        native["sheets"][0]["width_mm"],
        native["sheets"][0]["height_mm"],
    ):
        return {}
    views = contour.view_origins(spec, fmt)
    planes = {"IX75_" + v[0]: k for k, v in on_view.PLANE.items()}
    frame = contour.reference(step, spec)
    plan = on_view.requirements(spec, revision=step.get("view_annotations", 1))
    bores = {b["id"]: b for b in plan["bores"]}
    result = {}
    for dim in native["dimensions"]:
        key = dim["id"]
        ws = dim["association_witnesses"]
        if not ws or ws[0]["view"] not in planes:
            continue
        plane = planes[ws[0]["view"]]
        view, u, v = on_view.PLANE[plane]
        diameter = 0
        if key in bores:
            b = bores[key]
            points = [spec["holes"][i]["start"] for i in b["members"]]
            diameter = b["diameter"] / den
        else:
            points = [plate_frame.local(frame, w["pick_mm"]) for w in ws]
        result[key] = []
        for point in points:
            x, y = on_view.project_point(
                plane, [point[u], point[v]], views[view], spec["size"], den
            )
            result[key].append([x / width, 1 - y / height, diameter / width])
    for n in native.get("notes", []):
        if n.get("leader_paper_mm"):
            x, y = n["leader_paper_mm"][0]
            result[n["id"]] = [[x / width, 1 - y / height, 0]]
    return result
