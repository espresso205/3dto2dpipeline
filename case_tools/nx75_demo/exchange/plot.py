"""Preserve the plotted lines, cubic curves and lettering of the NX PDF in DXF."""

import itertools
from collections import Counter
from math import isclose

import ezdxf
import pymupdf

MM = 25.4 / 72


def primitives(page):
    def xy(p):
        return round(p.x * MM, 6), round((page.rect.height - p.y) * MM, 6)

    if (
        page.rotation
        or page.get_image_info()
        or any(
            t["type"] != 3 and any(chr(c[0]).strip() for c in t["chars"])
            for t in page.get_texttrace()
        )
    ):
        raise ValueError(
            "Expected unrotated vector outlines with invisible search text"
        )
    for path in page.get_drawings():
        weight = round(path["width"] * MM * 100)
        if (
            weight not in (25, 50)
            or path["type"] != "s"
            or path["closePath"]
            or path["dashes"] != "[] 0"
            or any(path["color"])
        ):
            raise ValueError("Unsupported NX plot style")
        for kind, *args in path["items"]:
            if kind in ("qu", "re"):
                box = args[0]
                if kind == "qu":
                    pts = list(map(xy, (box.ul, box.ur, box.lr, box.ll, box.ul)))
                else:
                    pts = list(map(xy, (box.tl, box.tr, box.br, box.bl, box.tl)))
                for a, b in itertools.pairwise(pts):
                    yield weight, (a, b)
            elif kind in ("l", "c"):
                yield weight, tuple(map(xy, args))
            else:
                raise ValueError(f"Unsupported PDF path {kind}")


def export_plot(pdf, directory, prefix="KP08"):
    rows = []
    with pymupdf.open(pdf) as source:
        for number, page in enumerate(source, 1):
            target = directory / f"{prefix}-{number:02d}.dxf"
            if target.exists():
                raise FileExistsError(target)
            size = tuple(round(v * MM) for v in (page.rect.width, page.rect.height))
            doc = ezdxf.new("R2007", units=ezdxf.units.MM)
            doc.header["$LWDISPLAY"] = 1
            model = doc.modelspace()
            model.reset_limits((0, 0), size)
            model.dxf_layout.dxf.paper_width, model.dxf_layout.dxf.paper_height = size
            model.dxf_layout.dxf.plot_paper_units = 1
            model.set_plot_type(2)
            doc.set_modelspace_vport(size[1] * 1.03, (size[0] / 2, size[1] / 2))
            for w in (25, 50):
                doc.layers.add(f"NX_{w}", lineweight=w)
            original = list(primitives(page))
            for weight, points in original:
                attrs = {"layer": f"NX_{weight}", "lineweight": weight}
                if len(points) == 2:
                    model.add_line(*points, dxfattribs=attrs)
                else:
                    model.add_open_spline(points, degree=3, dxfattribs=attrs)
            doc.saveas(target)
            check = ezdxf.readfile(target)
            audit = check.audit()
            if audit.errors or audit.fixes or check.units != ezdxf.units.MM:
                raise ValueError(f"DXF audit failed for {target}")
            entities = list(check.modelspace())
            for (weight, points), entity in zip(original, entities, strict=True):
                coords = (
                    (entity.dxf.start, entity.dxf.end)
                    if entity.dxftype() == "LINE"
                    else entity.control_points
                )
                if weight != entity.dxf.lineweight or any(
                    not isclose(x, y, abs_tol=1e-6)
                    for p, q in zip(points, coords, strict=True)
                    for x, y in zip(p, q)
                ):
                    raise ValueError("DXF differs from NX plot")
            rows.append(
                {
                    "file": target.name,
                    "size_mm": size,
                    "primitives": Counter(e.dxftype() for e in entities),
                    "lineweights_mm": [0.25, 0.50],
                    "audit_errors": 0,
                    "audit_fixes": 0,
                }
            )
    return rows
