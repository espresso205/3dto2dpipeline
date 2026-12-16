"""Secondary details on orthographic review sheets, derived before NX import."""

from itertools import combinations
from math import pi

from . import block


def slots(step):
    """Two half cylinders must share both parallel flanks and both cap planes."""
    faces = {f["id"]: f for f in step["topology"]["faces"]}
    ends = [
        f
        for f in faces.values()
        if f["kind"] == "cylinder"
        and f["inward"]
        and block.near(f["span_rad"], pi)
        and block.near(abs(f["axis"][2]), 1)
    ]
    pairs = []
    ends.sort(key=lambda face: face["id"])
    for p, q in combinations(ends, 2):
        if not block.near(p["radius_mm"], q["radius_mm"]):
            continue
        common = sorted(set(p["neighbors"]) & set(q["neighbors"]))
        if len(common) != 4 or any(faces[i]["kind"] != "plane" for i in common):
            continue
        zplanes = [
            faces[i] for i in common if block.near(abs(faces[i]["normal"][2]), 1)
        ]
        if len(zplanes) != 2 or not all(f["inner_wire_count"] for f in zplanes):
            continue
        base, top = sorted(f["location_mm"][2] for f in zplanes)
        if any(not block.near(w["axial_length_mm"], top - base) for w in (p, q)):
            continue
        a, b = sorted([max(f["rim_centers_mm"], key=lambda x: x[2]) for f in (p, q)])
        direction = next(
            (
                j
                for j in (0, 1)
                if not block.near(a[j], b[j]) and block.near(a[1 - j], b[1 - j])
            ),
            None,
        )
        if direction is None:
            continue
        j = 1 - direction
        sides = [faces[i] for i in common if block.near(abs(faces[i]["normal"][j]), 1)]
        if len(sides) != 2 or any(
            not block.near(abs(f["location_mm"][j] - a[j]), p["radius_mm"])
            for f in sides
        ):
            continue
        pairs.append(
            {
                "faces": [p["id"], q["id"], *(f["id"] for f in sides)],
                "a": a,
                "b": b,
                "width": p["diameter_mm"],
                "base": base,
                "axis": direction,
            }
        )
    return sorted(pairs, key=lambda r: r["a"])


def candidates(step):
    if not step.get("closed_solid"):
        return []
    found = slots(step)
    box = step["bbox_mm"]
    groups = {}
    for r in found:
        # Unobstructed native anchors are checked separately against the NX edges.
        if r["axis"] == 0:
            groups.setdefault(
                tuple(
                    round(x, 5)
                    for x in (r["a"][0], r["b"][0], r["width"], r["a"][2], r["base"])
                ),
                [],
            ).append(r)
    entries = []

    def add(key, kind, v, a, b, px, py, view="TOP", count=1, radius=None):
        if not 0.001 < v or abs(v - round(v, 3)) > 1e-6:
            return
        entries.append(
            {
                "id": key,
                "kind": kind,
                "value": round(v, 3),
                "a": a,
                "b": b,
                "position": [px, py],
                "view": view,
                "count": count,
                "radius": radius,
            }
        )

    for items in groups.values():
        if len(items) > 6:
            continue
        items.sort(key=lambda r: r["a"][1])
        row = items[-1]
        a, b = row["a"], row["b"]
        count = len(items)
        width = row["width"]
        rad = width / 2
        left, right = box[0], box[3]
        if not left < a[0] < b[0] < right:
            continue
        add("SLOT_X", "horizontal", a[0] - left, None, a, "lead", "upper", radius=rad)
        add(
            "SLOT_PITCH",
            "horizontal",
            b[0] - a[0],
            a,
            b,
            "between",
            "upper",
            count=count,
            radius=rad,
        )
        add(
            "SLOT_WIDTH",
            "vertical",
            width,
            [b[0], b[1] - rad, b[2]],
            [b[0], b[1] + rad, b[2]],
            "right",
            "above",
            count=count,
        )
        prev = None
        for i, item in enumerate(items, 1):
            loc = item["a"]
            add(
                f"SLOT_Y{i}",
                "vertical",
                loc[1] - (prev[1] if prev else box[1]),
                prev,
                loc,
                "right",
                "between",
                radius=rad,
            )
            prev = loc
        if block.near(row["base"], box[2]):
            add(
                "BASE_WALL",
                "vertical",
                a[2] - row["base"],
                [left, None, row["base"]],
                [left, None, a[2]],
                "inside",
                "below",
                "FRONT",
            )
        break
    # A plane pair with through openings gives a directly measurable wall thickness.
    planes = [
        f
        for f in step["topology"]["faces"]
        if f["kind"] == "plane"
        and block.near(abs(f["normal"][0]), 1)
        and f["inner_wire_count"]
    ]
    if len(planes) == 2:
        p, q = sorted(planes, key=lambda f: f["location_mm"][0])
        a, b = p["location_mm"][0], q["location_mm"][0]
        if block.near(b, box[3]) and p["normal"][0] < 0 < q["normal"][0]:
            add(
                "SIDE_WALL",
                "horizontal",
                b - a,
                [a, None, box[5]],
                [b, None, box[5]],
                "outside",
                "low",
                "FRONT",
            )
    return entries


def annotate(sheet, step, bodies, entries):
    box = step["bbox_mm"]
    den = sheet["scale_denominator"]
    dims = sheet["dimensions"]
    if not entries:
        return

    def anchor(p, axis, radius):
        if p and None not in p:
            return block.bind(bodies, p, radius)
        points = [
            e[k]
            for body in bodies
            for e in body["edges"]
            if e["kind"] == "Linear"
            for k in ("a", "b")
        ]
        if not p:
            points = [q for q in points if abs(q[axis] - box[axis]) < 0.0001]
        else:
            points = [
                q
                for q in points
                if all(x is None or abs(q[i] - x) < 0.0001 for i, x in enumerate(p))
            ]
        if not points:
            raise ValueError("Missing endpoint")
        return block.bind(
            bodies, max(points, key=lambda q: q[2] if axis == 0 else q[0])
        )

    for e in entries:
        i = int(e["kind"] == "vertical")
        try:
            a, b = [anchor(e[k], i, e["radius"]) for k in ("a", "b")]
        except ValueError:
            continue
        view = next(v for v in sheet["views"] if v["id"] == e["view"])
        z = 2 if e["view"] == "FRONT" else 1
        x = view["x_mm"] - (box[3] - box[0]) / (2 * den)
        y = view["y_mm"] - (box[z + 3] - box[z]) / (2 * den)
        endx = x + (box[3] - box[0]) / den
        endy = y + (box[z + 3] - box[z]) / den
        px, py = e["position"]
        tx = {
            "right": endx + (27 if e["id"] == "SLOT_WIDTH" else 12),
            "lead": x - 11,
            "between": x
            + ((a["model_point"][0] + b["model_point"][0]) / 2 - box[0]) / den,
            "inside": x + 12,
            "outside": endx + 12,
        }[px]
        ty = {
            "upper": endy + 11,
            "above": y + (b["model_point"][1] - box[1]) / den + 14,
            "below": y - 12,
            "low": endy - 12,
            "between": y
            + ((a["model_point"][z] + b["model_point"][z]) / 2 - box[z]) / den,
        }[py]
        if py == "between" and e["value"] / den < 15:
            ty = y - 11
        if not (33 < tx < 407 and 75 < ty < 284):
            continue
        extra = {"before_text": str(e["count"]) + "X "} if e["count"] > 1 else {}
        dims.append(
            block.dimension(
                e["id"], e["view"], e["kind"], e["value"], a, tx, ty, b, **extra
            )
        )
    if any(d["id"] == "SLOT_WIDTH" for d in dims):
        for r in slots(step):
            if r["axis"] != 0:
                continue
            for p in (r["a"], r["b"]):
                sheet["center_marks"].append(
                    {
                        "id": "SC" + str(len(sheet["center_marks"])),
                        "view_id": "TOP",
                        "center_model_mm": p,
                        "half_length_mm": r["width"] / den / 2 + 1.8,
                    }
                )
