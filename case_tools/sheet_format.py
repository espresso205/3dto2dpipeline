"""A4 landscape frame, editable drawing fields, and matching 1:1 paper layouts."""
import hashlib

import ezdxf
from ezdxf import bbox
from ezdxf.enums import TextEntityAlignment


WIDTH, HEIGHT, PITCH = 297, 210, 310
LEFT, BOTTOM, RIGHT, TOP = 20, 10, 287, 200
BLOCK_LEFT = 107
FRAME, RULE, FIELD = "SHEET_FRAME", "TITLE_RULE", "TITLE_FIELD"
TEXT_STYLE = "DRAWING_CN"
PAGES = ("安装面与底板", "加强筋与根部断面")


def text(m, point, value, height, layer=FIELD, *, center=False):
    item = m.add_text(value, dxfattribs={"layer": layer, "height": height, "style": TEXT_STYLE})
    align = TextEntityAlignment.MIDDLE_CENTER if center else TextEntityAlignment.MIDDLE_LEFT
    item.set_placement(point, align=align)
    return item


def add_title_grid(doc):
    block = doc.blocks.new("A4_TITLE_GRID")
    # Origin is the bottom-left corner. The sheet frame supplies the right and bottom edges.
    def rule(p, q, layer=RULE):
        block.add_line(p, q, dxfattribs={"layer": layer})

    rule((0, 0), (0, 56), FRAME)
    rule((0, 56), (180, 56), FRAME)
    for y in (9, 18, 27, 44):
        rule((0, y), (180, y))
    for x in (24, 110, 125):
        rule((x, 44), (x, 56))
    rule((24, 18), (24, 44))
    for x in (110, 125):
        rule((x, 18), (x, 27))
    for x in (15, 37, 51, 70, 85, 118, 131, 145, 158):
        rule((x, 9), (x, 18))
    for x in (15, 46, 61, 90, 106, 122, 138):
        rule((x, 0), (x, 9))
    for x, y, label in ((12,50,"零件名称"), (117.5,50,"图号"), (12,35.5,"设计说明"),
                        (12,22.5,"本页内容"), (117.5,22.5,"材料"), (7.5,13.5,"比例"),
                        (44,13.5,"单位"), (77.5,13.5,"投影"), (124.5,13.5,"版本"), (151.5,13.5,"页次"),
                        (7.5,4.5,"制图"), (53.5,4.5,"校核"), (98,4.5,"图幅"), (130,4.5,"日期")):
        text(block, (x, y), label, 2.5, center=True)

    # Native ATTRIB fields keep the description and identifiers editable with the grid.
    for tag, x, y, height, centered in (
        ("PART",27,50,4.4,False), ("NUMBER",128,50,4,False),
        ("DESC_1",27,39,2.65,False), ("DESC_2",27,32,2.65,False),
        ("SUBJECT",27,22.5,3,False), ("MATERIAL",128,22.5,2.65,False),
        ("SCALE",26,13.5,2.8,True), ("UNITS",60.5,13.5,2.8,True), ("PROJECTION",101.5,13.5,2.65,True),
        ("REVISION",138,13.5,2.8,True), ("SHEET",169,13.5,2.8,True),
        ("DRAWN_BY",30.5,4.5,2.65,True), ("CHECKED_BY",75.5,4.5,2.65,True),
        ("FORMAT",114,4.5,2.65,True), ("DATE",159,4.5,2.65,True),
    ):
        field = block.add_attdef(tag, (x, y), height=height, dxfattribs={"layer": FIELD, "style": TEXT_STYLE})
        align = TextEntityAlignment.MIDDLE_CENTER if centered else TextEntityAlignment.MIDDLE_LEFT
        field.set_placement((x, y), align=align)


def add_sheet(doc, page, description):
    m = doc.modelspace()
    offset = (page - 1) * PITCH
    m.add_lwpolyline([(offset+LEFT, BOTTOM), (offset+RIGHT, BOTTOM),
                      (offset+RIGHT, TOP), (offset+LEFT, TOP)], close=True, dxfattribs={"layer": FRAME})
    x, y = offset + BLOCK_LEFT, BOTTOM
    title = m.add_blockref("A4_TITLE_GRID", (x, y), dxfattribs={"layer": RULE})
    title.add_auto_attribs(dict(PART="电机安装支架", NUMBER="Q01-001", DESC_1=description[0],
                                DESC_2=description[1], SUBJECT=PAGES[page-1], MATERIAL="未指定",
                                SCALE="1:1", UNITS="mm", PROJECTION="正投影", REVISION="03",
                                SHEET=f"{page} / 2", FORMAT="A4", DATE="2026-12-11"))

    name = f"Q01-{page:02d}"
    if page == 1:
        doc.layouts.rename("Layout1", name)
        layout = doc.layouts.get(name)
    else:
        layout = doc.layouts.new(name)
    layout.page_setup(size=(WIDTH, HEIGHT), units="mm", scale=(1, 1), name="A4")
    # A non-plotting viewport shows this sheet only; the two pages remain editable in modelspace.
    vp = layout.add_viewport(center=(WIDTH/2, HEIGHT/2), size=(WIDTH-1, HEIGHT-1),
                             view_center_point=(offset+WIDTH/2, HEIGHT/2), view_height=HEIGHT-1,
                             dxfattribs={"layer": "VIEWPORTS"})
    vp.dxf.flags |= 16384  # Lock viewport magnification.


def check_print_layout(path, revision="03"):
    """Reopen the delivered drawing and measure the paper, frame and description cells."""
    doc = ezdxf.readfile(path)
    m = doc.modelspace()
    blocks = sorted(m.query('INSERT[name=="A4_TITLE_GRID"]'), key=lambda r: r.dxf.insert.x)
    frames = sorted(m.query('LWPOLYLINE[layer=="SHEET_FRAME"]'), key=lambda e: bbox.extents([e]).extmin.x)
    if len(blocks) != 2 or len(frames) != 2 or doc.audit().has_errors:
        raise ValueError("Expected two valid, framed drawing sheets")
    grid = doc.blocks.get("A4_TITLE_GRID")
    edges = {(tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]) for e in grid.query("LINE")}
    sides = {((24,18),(24,44)), ((0,27),(180,27)), ((0,44),(180,44))}
    if not sides.issubset(edges):
        raise ValueError("Missing ruled edge of description cell")
    for loose in m.query("TEXT MTEXT"):
        if bbox.extents([loose]).extmin.y < BOTTOM + 56:
            raise ValueError(f"Loose text below drawing views: {loose.plain_text()}")
    pages = []
    for page, (ref, frame) in enumerate(zip(blocks, frames), start=1):
        dx = (page - 1) * PITCH
        layout = doc.layouts.get(f"Q01-{page:02d}")
        viewports = [vp for vp in layout.query("VIEWPORT") if vp.dxf.id > 1 and vp.dxf.status > 0]
        settings = layout.dxf
        if (settings.paper_width, settings.paper_height, settings.plot_paper_units,
                settings.scale_numerator, settings.scale_denominator) != (WIDTH, HEIGHT, 1, 1, 1) or len(viewports) != 1:
            raise ValueError(f"Sheet {page}: incorrect paper or print scale")
        vp = viewports[0].dxf
        if (vp.view_height != vp.height or tuple(vp.view_center_point)[:2] != (dx + WIDTH/2, HEIGHT/2)
                or vp.width < RIGHT-LEFT or vp.height < TOP-BOTTOM):
            raise ValueError(f"Sheet {page}: viewport does not fit its sheet at 1:1")
        corners = [(dx+LEFT, BOTTOM),(dx+RIGHT, BOTTOM),(dx+RIGHT, TOP),(dx+LEFT, TOP)]
        if not frame.closed or set(map(tuple, frame.get_points("xy"))) != set(corners):
            raise ValueError(f"Sheet {page}: incorrect frame")
        if tuple(ref.dxf.insert)[:2] != (dx+BLOCK_LEFT, BOTTOM):
            raise ValueError(f"Sheet {page}: title block does not meet the bottom-right frame")
        fields = {a.dxf.tag: a.dxf.text for a in ref.attribs}
        if (fields["SCALE"], fields["SHEET"], fields["FORMAT"], fields["NUMBER"], fields["REVISION"]) != (
                "1:1", f"{page} / 2", "A4", "Q01-001", revision):
            raise ValueError(f"Sheet {page}: incorrect title fields")
        boxes = []
        for tag in ("DESC_1", "DESC_2"):
            field = ref.get_attrib(tag)
            box = bbox.extents([field])
            if not field.dxf.text or field.is_invisible or not box.has_data:
                raise ValueError(f"Sheet {page}: empty or hidden design description")
            bounds = [box.extmin.x-dx-BLOCK_LEFT, box.extmin.y-BOTTOM,
                      box.extmax.x-dx-BLOCK_LEFT, box.extmax.y-BOTTOM]
            if not (24.5 <= bounds[0] < bounds[2] <= 179.5 and 27.5 <= bounds[1] < bounds[3] <= 43.5):
                raise ValueError(f"Sheet {page}: {tag} outside its ruled cell")
            boxes.append([round(n,3) for n in bounds])
        if boxes[0][1] <= boxes[1][3]:
            raise ValueError(f"Sheet {page}: design description lines overlap")
        pages.append(dict(layout=layout.name, fields=fields, description_bounds_in_block_mm=boxes))
    return dict(dxf_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), paper_mm=[WIDTH,HEIGHT],
                scale="1:1", title_block_mm=[180,56], pages=pages)
