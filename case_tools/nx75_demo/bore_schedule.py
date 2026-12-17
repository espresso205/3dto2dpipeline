"""Cross-check circular walls, including walls split by STEP seams."""

from math import acos, dist, pi, radians, sumprod, tan


def checked_bottom(step, hole, end, matches):
    """Require the actual end face in addition to the recognizer's classification."""
    adjacent = {k for f in matches for k in f["neighbors"]}
    faces = [f for f in step["topology"]["faces"] if f["id"] in adjacent]
    axis, diameter = hole["axis"], hole["diameter"]
    if hole["bottom"] == "drill_point":
        tips = [
            f
            for f in faces
            if f["kind"] == "cone"
            and f["inward"]
            and abs(sumprod(f["axis"], axis)) > 1 - 1e-10
            and sumprod([x - y for x, y in zip(f["apex_mm"], end, strict=True)], axis)
            > 0
            and min(f["end_radii_mm"]) < 1e-5
            and any(
                dist(p, end) < 1e-5 and abs(2 * r - diameter) < 1e-5
                for p, r in zip(f["rim_centers_mm"], f["end_radii_mm"], strict=True)
            )
        ]
        if tips and abs(sum(t["span_rad"] for t in tips) - 2 * pi) < 1e-6:
            angle = round(2 * tips[0]["semi_angle_deg"], 3)
            if all(abs(2 * t["semi_angle_deg"] - angle) < 1e-5 for t in tips):
                return angle
    for f in faces:
        if (
            f["kind"] != "plane"
            or abs(sumprod(f["normal"], axis)) < 1 - 1e-10
            or abs(
                sumprod(
                    [x - y for x, y in zip(f["location_mm"], end, strict=True)], axis
                )
            )
            > 1e-5
        ):
            continue
        if (
            hole["bottom"] == "through"
            and sumprod(f["normal"], axis) > 0
            and f["inner_wire_count"]
        ):
            return "through"
        if (
            hole["bottom"] == "flat"
            and sumprod(f["normal"], axis) < 0
            and abs(f["area_mm2"] - pi * diameter**2 / 4) < 1e-5
            and dist(f["centroid_mm"], end) < 1e-5
        ):
            return "flat"
    return "wall"


def clipped_drill(step, hole, walls):
    """A circular entry opens into a rectangular recess before its drill point.

    Check both trimming planes, the surviving arc, the exact cylindrical area
    on either side of the step and the cone apex. Never infer a missing angle.
    """
    if hole["bottom"] != "drill_point" or hole.get("cbore"):
        return None
    axis, p = hole["axis"], hole["location"]
    radius, depth = hole["diameter"] / 2, hole["depth"]

    def at(t):
        return [x + t * v for x, v in zip(p, axis, strict=True)]

    def offset(f):
        return sumprod(
            [x - y for x, y in zip(f["location_mm"], p, strict=True)], f["normal"]
        )

    parts = [
        w
        for w in walls
        if abs(w["radius_mm"] - radius) < 1e-5
        and abs(sumprod(w["axis"], axis)) > 1 - 1e-10
        and min(dist(c, p) for c in w["rim_centers_mm"]) < 1e-5
    ]
    if len(parts) < 2 or abs(sum(w["span_rad"] for w in parts) - 2 * pi) > 1e-6:
        return None
    ids = {w["id"] for w in parts}
    adjacent = [
        f for f in step["topology"]["faces"] if ids.intersection(f["neighbors"])
    ]
    planes = [f for f in adjacent if f["kind"] == "plane"]
    if not any(
        sumprod(f["normal"], axis) < -1 + 1e-10
        and abs(offset(f)) < 1e-5
        and ids <= set(f["neighbors"])
        and f["inner_wire_count"]
        for f in planes
    ):
        return None
    entry = min(w["axial_length_mm"] for w in parts)
    if (
        not 0 < entry < depth
        or abs(max(w["axial_length_mm"] for w in parts) - depth) > 1e-5
    ):
        return None
    area = sum(w["area_mm2"] for w in parts)
    for end in planes:
        if sumprod(end["normal"], axis) < 1 - 1e-10 or abs(offset(end) - entry) > 1e-5:
            continue
        for side in planes:
            d = -offset(side)
            if (
                not 0 < d < radius
                or abs(sumprod(side["normal"], axis)) > 1e-10
                or side["id"] not in end["neighbors"]
            ):
                continue
            arc = 2 * acos(d / radius)
            expected = radius * (2 * pi * entry + arc * (depth - entry))
            if abs(expected - area) > 1e-4:
                continue
            tips = [
                f
                for f in adjacent
                if f["kind"] == "cone"
                and f["inward"]
                and side["id"] in f["neighbors"]
                and abs(sumprod(f["axis"], axis)) > 1 - 1e-10
                and any(
                    dist(a, at(depth)) < 1e-5 and abs(r - radius) < 1e-5
                    for a, r in zip(f["rim_centers_mm"], f["end_radii_mm"], strict=True)
                )
            ]
            if not tips or abs(sum(f["span_rad"] for f in tips) - arc) > 1e-5:
                continue
            angle = round(2 * tips[0]["semi_angle_deg"], 3)
            if not 0 < angle < 180:
                continue
            apex = at(depth + radius / tan(radians(angle / 2)))
            if all(
                abs(2 * f["semi_angle_deg"] - angle) < 1e-5
                and dist(f["apex_mm"], apex) < 1e-5
                for f in tips
            ):
                return angle
    return None


def schedule(step, q):
    if (
        not step.get("closed_solid")
        or len(q["solids"]) != 1
        or q["source_sha256"] != step["source_sha256"]
    ):
        return []
    # Multiple STEP faces can make up a single rim. Both centres, full sweep
    # and lateral area must agree before including any stage in the row.
    walls = [
        f for f in step["topology"]["faces"] if f["kind"] == "cylinder" and f["inward"]
    ]
    rows = []
    for hole in q["solids"][0]["holes"]:
        axis = hole["axis"]
        j = max(range(3), key=lambda k: abs(axis[k]))
        if abs(axis[j]) < 1 - 1e-10 or hole.get("csink") or hole.get("spotface"):
            continue
        stages = []
        clipped = None
        start = hole["location"]
        for segment in [s for s in (hole.get("cbore"), hole) if s]:
            d = segment["diameter"]
            end = [p + v * segment["depth"] for p, v in zip(start, axis, strict=True)]
            matches = [
                f
                for f in walls
                if abs(f["diameter_mm"] - d) < 1e-5
                and any(
                    dist(a, start) < 1e-5 and dist(b, end) < 1e-5
                    for a, b in (f["rim_centers_mm"], f["rim_centers_mm"][::-1])
                )
            ]
            if (
                abs(sum(f["span_rad"] for f in matches) - 2 * pi) > 1e-6
                or abs(sum(f["area_mm2"] for f in matches) - pi * d * segment["depth"])
                > 1e-4
            ):
                if step.get("clipped_drills"):
                    clipped = clipped_drill(step, hole, walls)
                if not clipped:
                    break
            stages.append([d, segment["depth"]])
            start = end
        else:
            values = [
                a - b
                for a, b in zip(hole["location"], step["bbox_mm"][:3], strict=True)
            ]
            if any(
                abs(round(v, 3) - v) > 1e-5
                for v in values + [v for pair in stages for v in pair]
            ):
                continue
            rows.append(
                {
                    "axis": ("+" if axis[j] > 0 else "-") + "XYZ"[j],
                    "start": [round(v, 3) for v in values],
                    "stages": stages,
                    **(
                        {"bottom": clipped or checked_bottom(step, hole, end, matches)}
                        if step.get("view_annotations", 1) >= 6
                        else {}
                    ),
                }
            )
    return sorted(rows, key=lambda r: (r["axis"], r["start"]))
