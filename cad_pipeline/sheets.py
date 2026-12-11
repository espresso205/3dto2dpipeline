"""Dimensioned A4 sheets, editable drawing-number DXFs and native multipage vector PDFs."""

import math
from datetime import date
from types import SimpleNamespace

import ezdxf
from ezdxf import bbox
from ezdxf.addons.drawing import Frontend, RenderContext, layout
from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import BoundingBox2d
import pymupdf
from simplecadapi.dxf_engine import ViewDecl
from simplecadapi.dxf_engine.render import _draw_view_edges
from simplecadapi.dxf_engine.views import build_view

from case_tools import draw, sheet_format


FRAMES = {
    "front": ((0, -1, 0), (1, 0, 0), (0, 2)),
    "right": ((1, 0, 0), (0, 1, 0), (1, 2)),
    "top": ((0, 0, 1), (1, 0, 0), (0, 1)),
    "iso": ((1, -1, 1), (1, 1, 0), None),
}
ALONG = {"X": "right", "Y": "front", "Z": "top"}
VIEW_NAMES = {"front": "主视图", "right": "右视图", "top": "俯视图", "iso": "轴测图"}
VIEW_DIRECTIONS = {"front": "-Y 向 +Y", "right": "+X 向 -X", "top": "+Z 向 -Z"}
SHEET_SUBJECTS = {
    "General arrangement": "总览与主要尺寸",
    "Longitudinal section A-A": "A—A 纵向剖面",
    "Assembly overview / bill of materials": "装配总图与明细表",
    "Instance locations / assembly datum": "装配实例位置与基准",
    "Detail T / one tooth at mid-thickness": "齿形局部详图",
    "Axial section / revolved tooth crown": "冠部轴向剖面",
}


def n(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") if abs(value) >= 0.0005 else "0"


def projection(shape, slot, section=None):
    normal, right, _ = FRAMES[slot]
    return build_view(ViewDecl(slot, shape, normal, right, section=section))


def fit(view, width, height):
    a, b, c, d = view["lbox"]
    raw = min(width / max(c - a, 0.001), height / max(d - b, 0.001))
    power = 10 ** math.floor(math.log10(raw))
    return max(
        v * power for v in (1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if v * power <= raw * (1 + 1e-10)
    )


class Drawing:
    def __init__(self, number, title, part_name=None, revision="01"):
        self.number, self.title = number, title
        self.part_name = part_name or title
        self.revision = revision
        self.doc = draw.document("02")
        self.doc.layers.new("VIEWPORTS", dxfattribs={"plot": 0})
        self.doc.layers.get("08_DASHED").dxf.linetype = "DASHED"
        self.doc.header["$LTSCALE"] = 0.22
        for layer, weight in ((sheet_format.FRAME, 50), (sheet_format.RULE, 25), (sheet_format.FIELD, 18)):
            self.doc.layers.new(layer, dxfattribs={"color": 7, "lineweight": weight})
        self.doc.styles.new(sheet_format.TEXT_STYLE, dxfattribs={"font": "Deng.ttf"})
        sheet_format.add_title_grid(self.doc)
        self.m = self.doc.modelspace()
        self.sheets, self.rows, self.views, self.title_blocks = [], [], [], []
        self.offset = 0

    def sheet(self, subtitle):
        i = len(self.sheets)
        self.offset = 310 * i
        name = f"{self.number}-{i + 1:02}"
        if not i:
            self.doc.layouts.rename("Layout1", name)
        lay = self.doc.layouts.get(name) if not i else self.doc.layouts.new(name)
        lay.page_setup(size=(297, 210), margins=(0, 0, 0, 0), units="mm", name="A4")
        vp = lay.add_viewport(
            center=(148.5, 105),
            size=(296, 209),
            view_height=209,
            view_center_point=(self.offset + 148.5, 105),
            dxfattribs={"layer": "VIEWPORTS"},
        )
        vp.dxf.flags |= 16384
        subject = SHEET_SUBJECTS.get(subtitle)
        if subject is None and subtitle.endswith("view / feature dimensions"):
            slot = subtitle.split(" ", 1)[0].lower()
            subject = VIEW_NAMES.get(slot, "视图") + "与特征尺寸"
        if subject is None:
            subject = subtitle
        self.sheets.append(dict(layout=name, paper_mm=[297, 210], subject=subject))
        self.m.add_lwpolyline(
            [self.xy(p) for p in [(9, 9), (288, 9), (288, 201), (9, 201)]],
            close=True,
            dxfattribs={"layer": sheet_format.FRAME},
        )
        title = self.m.add_blockref(
            "A4_TITLE_GRID", (self.offset + 108, 9), dxfattribs={"layer": sheet_format.RULE}
        )
        title.add_auto_attribs(
            dict(
                PART=self.part_name,
                NUMBER=self.number,
                DESC_1="按源 STEP 特征生成并核对名义尺寸。",
                DESC_2="尺寸单位 mm；未提供材料资料时标为未指定。",
                SUBJECT=subject,
                MATERIAL="未指定",
                SCALE="按视图",
                UNITS="mm",
                PROJECTION="第三角法",
                REVISION=self.revision,
                SHEET=f"{i + 1} / 1",
                DRAWN_BY="",
                CHECKED_BY="",
                FORMAT="A4",
                DATE=date.today().isoformat(),
            )
        )
        name = title.get_attrib("PART")
        width = bbox.extents([name]).size.x
        if width > 80:
            name.dxf.height *= 80 / width
        self.title_blocks.append(title)

    def xy(self, p):
        return (p[0] + self.offset, p[1])

    def line(self, p, q, layer=draw.AUX):
        return draw.line(self.m, self.xy(p), self.xy(q), layer)

    def text(self, x, y, value, height=2.7):
        item = self.m.add_text(
            value,
            dxfattribs={"layer": draw.NOTES, "height": height, "style": sheet_format.TEXT_STYLE},
        )
        item.set_placement(self.xy((x, y)), align=TextEntityAlignment.MIDDLE_LEFT)
        return item

    def record(self, feature, entities, text, value=None, faces=(), points=None, values_mm=(), kind=""):
        self.rows.append(
            dict(
                id=f"{self.number}-{len(self.rows) + 1}",
                label=feature,
                document=self.number,
                page=len(self.sheets),
                handles=[e.dxf.handle for e in entities],
                display=text,
                expected=value,
                faces=list(faces),
                points=points,
                values_mm=list(values_mm),
                kind=kind,
            )
        )

    def view(self, data, slot, x, y, scale, label, hidden=False):
        a, b, c, d = data["lbox"]
        ox, oy = x - scale * (a + c) / 2, y - scale * (b + d) / 2
        view = dict(data, ox=self.offset + ox, oy=oy)
        if not hidden:
            view["edges"] = [e for e in view["edges"] if e[2]]
        _draw_view_edges(self.m, SimpleNamespace(s=scale), view)
        if view["hatch"]:
            hatch = self.m.add_hatch(dxfattribs={"layer": "SECTION"})
            hatch.set_pattern_fill("ANSI31", scale=0.8, color=7)
            for loop in view["hatch"]:
                hatch.paths.add_polyline_path(
                    [(self.offset + ox + scale * u, oy + scale * v) for u, v in loop], is_closed=True
                )
        direction = f" 自 {VIEW_DIRECTIONS[slot]}" if slot in VIEW_DIRECTIONS else ""
        title = self.text(*label, f"{VIEW_NAMES[slot]}{direction}   {n(scale)}:1", 2.5)
        self.views.append(
            dict(
                name=slot,
                title_handle=title.dxf.handle,
                page=len(self.sheets),
                scale=scale,
                normal=data["frame"][2],
                right=data["frame"][0],
                offset_mm=[self.offset + ox, oy],
            )
        )
        return lambda u, v: (ox + u * scale, oy + v * scale)

    def dim(self, name, p, q, base, angle, scale, value, faces=()):
        if abs(value) < 0.0005:
            return
        dim = self.m.add_linear_dim(
            base=self.xy(base),
            p1=self.xy(p),
            p2=self.xy(q),
            angle=angle,
            dimstyle=draw.STYLE,
            override={"dimlfac": 1 / scale, "dimdec": 3},
            dxfattribs={"layer": draw.DIM},
        )
        paper_length = abs(value * scale)
        if paper_length < 2.1 * len(n(value)) + 4.5:
            # Outside text has its own landing beyond the two closely spaced witnesses.
            if angle == 0:
                point = (max(p[0], q[0]) + 5 + len(n(value)), base[1] + 2.5)
            else:
                point = (base[0] - 2.5, max(p[1], q[1]) + 5 + len(n(value)))
            dim.set_location(self.xy(point), leader=False)
        dim.render()
        self.record(name, [dim.dimension], n(value), value, faces, [self.xy(p), self.xy(q)])

    def callout(self, target, x, y, lines, name, faces=(), values_mm=(), kind="",
                text_height=2.55, line_spacing=4.0):
        # Draw the leader all the way to the named feature and retain both endpoints for audit.
        end = (x - 1, y - 0.8)
        elbow = (x - 5, y - 0.8)
        entities = [self.line(target, elbow), self.line(elbow, end)]
        self.m.add_circle(self.xy(target), radius=0.55, dxfattribs={"layer": draw.DIM})
        for index, line in enumerate(lines):
            entities.append(self.text(x, y - index * line_spacing, line, text_height))
        self.record(
            name,
            entities,
            " | ".join(lines),
            faces=faces,
            points=[self.xy(target), self.xy(elbow)],
            values_mm=values_mm,
            kind=kind,
        )

    def save(self, folder, stem):
        # Read modelspace back before rendering. Each PDF page is generated from exactly its own entities.
        for page, title in enumerate(self.title_blocks, 1):
            title.get_attrib("SHEET").dxf.text = f"{page} / {len(self.title_blocks)}"
        self.doc.layouts.set_active_layout(self.sheets[0]["layout"])
        self.doc.header["$TILEMODE"] = 0
        dxf = folder / (stem + ".dxf")
        self.doc.saveas(dxf)
        render_native(dxf, folder / (stem + ".pdf"), self.sheets)
        return dict(
            number=self.number,
            part_name=self.part_name,
            revision=self.revision,
            pdf=stem + ".pdf",
            dxf=dxf.name,
            sheets=self.sheets,
            views=self.views,
            annotations=self.rows,
        )


def render_native(dxf, output, sheets):
    saved = ezdxf.readfile(dxf)
    if saved.audit().has_errors:
        raise ValueError("Native drawing failed DXF readback")
    ctx = RenderContext(saved)
    config = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK)
    groups = [[] for _ in sheets]
    for e in saved.modelspace():
        box = bbox.extents([e], fast=True)
        if box.has_data:
            index = int(box.center.x // 310)
            if not 0 <= index < len(groups):
                raise ValueError(f"Drawing entity outside sheet: {e.dxf.handle}")
            groups[index].append(e)
    with pymupdf.open() as pdf:
        for i, entities in enumerate(groups):
            backend = PyMuPdfBackend()
            handles = {e.dxf.handle for e in entities}
            Frontend(ctx, backend, config=config).draw_layout(
                saved.modelspace(), filter_func=lambda e: e.dxf.handle in handles
            )
            region = BoundingBox2d([(310 * i, 0), (310 * i + 297, 210)])
            data = backend.get_pdf_bytes(
                layout.Page(297, 210),
                render_box=region,
                settings=layout.Settings(fit_page=False, output_layers=False),
            )
            with pymupdf.open(stream=data, filetype="pdf") as page:
                page[0].set_mediabox(pymupdf.Rect(0, 0, 297 * 72 / 25.4, 210 * 72 / 25.4))
                pdf.insert_pdf(page)
            sheets[i].pop("handles", None)
        pdf.save(output, deflate=True, garbage=3)
