"""Draft two coordinate-defined sheets from the inspected STEP. All DXF views are 1:1."""
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import ezdxf
from ezdxf.enums import TextEntityAlignment
from simplecadapi.dxf_engine import ViewDecl
from simplecadapi.dxf_engine.render import _draw_view_edges
from simplecadapi.dxf_engine.views import build_view
from simplecadapi._cpp.occt.BRepAdaptor import BRepAdaptor_Curve
from simplecadapi._cpp.occt.BRepAlgoAPI import BRepAlgoAPI_Section
from simplecadapi._cpp.occt.GeomAbs import GeomAbs_Circle, GeomAbs_Line
from simplecadapi._cpp.occt.TopAbs import TopAbs_EDGE
from simplecadapi._cpp.occt.TopoDS import TopoDS
from simplecadapi._cpp.occt.gp import gp_Dir, gp_Pln, gp_Pnt

if __package__:
    from .model import indexed, measure
    from . import sheet_format as paper
else:
    from model import indexed, measure
    import sheet_format as paper

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "cases/nema17-r02"
PAGE_WIDTH, PAGE_HEIGHT, PITCH = 216, 172, 225
FRONT, TOP, SIDE, SECTION = (41, 75), (132, 75), (267, 75), (355, 75)
INK, LIGHT, AUX = "01_THICK_SOLID", "CENTRE", "ANNOTATION"
DIM, TITLE, NOTES = "DIMENSIONS", "HEADING", "NOTES"
STYLE = "MM"


def add(p, q):
    return (p[0] + q[0], p[1] + q[1])


def line(m, a, b, layer=AUX):
    return m.add_line(a, b, dxfattribs={"layer": layer})


def label(m, at, value, size=2.2, layer=NOTES, centre=False):
    item = m.add_text(value, height=size, dxfattribs={"style": "SANS", "layer": layer})
    item.set_placement(at, align=TextEntityAlignment.MIDDLE_CENTER if centre else TextEntityAlignment.LEFT)
    return item


def locator(m, p, radius=1.5):
    line(m, (p[0]-radius, p[1]), (p[0]+radius, p[1]), LIGHT)
    line(m, (p[0], p[1]-radius), (p[0], p[1]+radius), LIGHT)


class Sheet:
    def __init__(self, doc, revision):
        self.doc = doc
        self.m = doc.modelspace()
        self.dims = []
        self.has_title_block = revision == "03"
        if self.has_title_block:
            self.front, self.top = (68, 109), (191, 109)
            self.side, self.section = (paper.PITCH+71, 108), (paper.PITCH+192, 108)
        else:
            self.front, self.top, self.side, self.section = FRONT, TOP, SIDE, SECTION

    def linear(self, key, origin, a, b, base, axis):
        first, second = add(origin,a), add(origin,b)
        renderer = self.m.add_linear_dim(base=add(origin,base), p1=first, p2=second,
                                         angle=0 if axis=="x" else 90, dimstyle=STYLE,
                                         dxfattribs={"layer": DIM})
        value = abs(b[0]-a[0] if axis=="x" else b[1]-a[1])
        self.register(key, renderer, value)

    def radial(self, key, origin, center, radius, location, diameter=False, text="<>", angle=None):
        # The measured point must lie on the actual trimmed arc. The landing may be on either side.
        dx, dy = location[0]-center[0], location[1]-center[1]
        angle = math.degrees(math.atan2(dy,dx)) if angle is None else angle
        fn = self.m.add_diameter_dim if diameter else self.m.add_radius_dim
        renderer = fn(center=add(origin,center),radius=radius,angle=angle,
                      text=text, dimstyle=STYLE, dxfattribs={"layer":DIM})
        self.register(key, renderer, radius * (2 if diameter else 1))
        block=renderer.dimension.get_geometry_block()
        annotation=next(e for e in block if e.dxftype()=="MTEXT")
        for e in list(block):
            if e.dxftype() not in ("MTEXT","POINT"):
                block.delete_entity(e)
        elbow=add(origin,location)
        tip=tuple(renderer.dimension.dxf.defpoint4)[:2]
        if diameter:
            tip=min([tip,tuple(renderer.dimension.dxf.defpoint)[:2]], key=lambda v: math.dist(v,elbow))
        sign=1 if dx>=0 else -1
        line(block,tip,elbow,DIM)
        line(block,elbow,(elbow[0]+2.5*sign,elbow[1]),DIM)
        annotation.dxf.attachment_point=4 if sign==1 else 6
        annotation.dxf.insert=(elbow[0]+3*sign,elbow[1]+0.3)
        annotation.dxf.discard("text_direction")
        annotation.dxf.rotation=0
        length=math.dist(tip,elbow)
        ux,uy=(elbow[0]-tip[0])/length,(elbow[1]-tip[1])/length
        block.add_solid([tip,(tip[0]+1.65*ux-0.35*uy,tip[1]+1.65*uy+0.35*ux),
                         (tip[0]+1.65*ux+0.35*uy,tip[1]+1.65*uy-0.35*ux)],
                        dxfattribs={"layer":DIM})

    def register(self, key, renderer, value):
        renderer.render()
        e = renderer.dimension
        e.set_xdata("R02_DIM", [(1000,key)])
        if not math.isclose(e.get_measurement(),value,abs_tol=1e-6):
            raise ValueError(f"DXF geometry mismatch for {key}")
        self.dims.append({"id":key, "value":round(value,6),"handle":e.dxf.handle})

    def view(self, shape, name, n, xd, offset, section=None):
        view = build_view(ViewDecl(name,shape,n,xd,section=section))
        view["ox"],view["oy"] = offset
        view["edges"] = [row for row in view["edges"] if row[2]]
        if section is None:
            _draw_view_edges(self.m, SimpleNamespace(s=1.0),view)
        else:
            cut=BRepAlgoAPI_Section(shape,gp_Pln(gp_Pnt(*section),gp_Dir(*n)),True)
            if not cut.IsDone():
                raise ValueError("Centre X-Z section failed")
            for edge in indexed(cut.Shape(),TopAbs_EDGE):
                cv=BRepAdaptor_Curve(TopoDS.Edge_s(edge))
                lo,hi=cv.FirstParameter(),cv.LastParameter()
                def uv(point):
                    return add(offset,(point.X(),point.Z()))
                p,q=uv(cv.Value(lo)),uv(cv.Value(hi))
                if cv.GetType()==GeomAbs_Line:
                    line(self.m,p,q,INK)
                elif cv.GetType()==GeomAbs_Circle:
                    ctr=uv(cv.Circle().Location())
                    def az(v):
                        return math.degrees(math.atan2(v[1]-ctr[1],v[0]-ctr[0]))%360
                    a,b,mid=az(p),az(q),az(uv(cv.Value((lo+hi)/2)))
                    if (mid-a)%360 > (b-a)%360:
                        a,b=b,a
                    self.m.add_arc(ctr,cv.Circle().Radius(),a,b,dxfattribs={"layer":INK})
                else:
                    raise ValueError("Unexpected section curve in this drawing plan")
        for loop in view["hatch"]:
            hatch=self.m.add_hatch(dxfattribs={"layer":"SECTION"})
            hatch.set_pattern_fill("ANSI31",color=7,scale=0.42)
            hatch.paths.add_polyline_path([add(offset,p) for p in loop],is_closed=True)

    def frame(self, page, title, subtitle):
        x = (page-1)*PITCH
        pts=[(x+1,1),(x+PAGE_WIDTH-1,1),(x+PAGE_WIDTH-1,PAGE_HEIGHT-1),(x+1,PAGE_HEIGHT-1)]
        self.m.add_lwpolyline(pts,close=True,dxfattribs={"layer":"BORDER"})
        label(self.m,(x+8,159),title,4.0,TITLE)
        label(self.m,(x+8,151),subtitle,2.2)
        line(self.m,(x+8,146),(x+208,146),"BORDER")
        line(self.m,(x+8,10),(x+208,10),"BORDER")
        label(self.m,(x+8,5),f"Q01   /   REV 02       |       ORTHOGRAPHIC DETAILS       |       mm",1.8)
        label(self.m,(x+183,5),f"SHEET {page} / 2",1.8)

    def section_arrows(self, origin, depth, width):
        y = width / 2
        # Two heavy cutting-plane ends and sight arrows looking in the +Y direction.
        for x, inner in ((-4, 1.5), (depth+4, depth-1.5)):
            end = add(origin, (x, y))
            line(self.m, end, add(origin, (inner, y)), "CUTTING_PLANE")
            line(self.m, add(origin, (x,y-8)), end, AUX)
            self.m.add_solid([end, add(origin,(x-.65,y-2.6)), add(origin,(x+.65,y-2.6))],
                             dxfattribs={"layer": "CUTTING_PLANE"})
            paper.text(self.m, add(origin,(x,y-11)), "A", 2.8, TITLE, center=True)

    def sight_arrow(self, origin, tail, tip, mark, at):
        start, end = add(origin, tail), add(origin, tip)
        line(self.m, start, end, AUX)
        length = math.dist(start, end)
        ux, uy = (start[0]-end[0])/length, (start[1]-end[1])/length
        self.m.add_solid([end, (end[0]+2.6*ux-.65*uy, end[1]+2.6*uy+.65*ux),
                          (end[0]+2.6*ux+.65*uy, end[1]+2.6*uy-.65*ux)], dxfattribs={"layer": AUX})
        paper.text(self.m, add(origin, at), mark, 2.8, TITLE, center=True)


def document(revision):
    doc=ezdxf.new("R2010",setup=True)
    doc.units=4
    doc.header["$MEASUREMENT"]=1
    for name,lw in [(INK,35),("08_DASHED",18),(LIGHT,13),(DIM,18),(AUX,18),(TITLE,30),
                    (NOTES,18),("SECTION",13),("BORDER",18)]:
        doc.layers.new(name,dxfattribs={"color":7,"lineweight":lw})
    doc.styles.new("SANS",dxfattribs={"font":"arial.ttf"})
    if revision == "03":
        for layer, weight in ((paper.FRAME,50), (paper.RULE,25), (paper.FIELD,18), ("CUTTING_PLANE",50)):
            doc.layers.new(layer,dxfattribs={"color":7,"lineweight":weight})
        doc.layers.new("VIEWPORTS",dxfattribs={"plot":0})
        doc.styles.new(paper.TEXT_STYLE,dxfattribs={"font":"Deng.ttf"})
        paper.add_title_grid(doc)
    st=doc.dimstyles.new(STYLE)
    for key,value in dict(dimlfac=1.0,dimscale=1.0,dimtxt=2.0,dimasz=1.35,dimexe=0.8,
                          dimexo=0.65,dimgap=0.45,dimdec=2,dimzin=8,dimtad=1,
                          dimtih=0,dimtoh=1,dimdsep=46,dimtxsty="SANS").items():
        setattr(st.dxf,key,value)
    doc.appids.new("R02_DIM")
    if revision == "03":
        st.dxf.dimtxt = 2.5
        st.dxf.dimasz = 1.8
        st.dxf.dimtxsty = paper.TEXT_STYLE
        doc.layers.get(INK).dxf.lineweight = 50
    return doc


def holes_and_slots(s,shape,f):
    m=s.m
    front, top = s.front, s.top
    w,h,d=f["width"],f["height"],f["depth"]
    sy0,sz0=f["bolt_centers"][0]
    sy1,sz1=f["bolt_centers"][-1]
    cy,cz=f["bore"]
    (sx0,vy0),(sx1,vy1)=f["slot_centers"][0],f["slot_centers"][-1]
    r=f["slot_r"]
    if s.has_title_block:
        paper.add_sheet(s.doc, 1, ("立板有一个中心通孔和四个安装通孔。",
                                  "底板设两处等宽贯通长圆槽，槽端以圆心定位。"))
    else:
        s.frame(1,"Mounting face and base","Orthographic details    /    side profile and centre section on sheet 2")
    s.view(shape,"front",(1,0,0),(0,1,0),add(front,(-f["y0"],-f["z0"])))
    s.view(shape,"top",(0,0,1),(1,0,0),add(top,(-f["x0"],-f["y0"])))
    if s.has_title_block:
        paper.text(m, add(front,(w/2,72)), "B 向　安装面（Y–Z）", 3.2, TITLE, center=True)
        paper.text(m, add(top,(d/2,72)), "C 向　底板（X–Y）", 3.2, TITLE, center=True)
        s.section_arrows(top, d, w)
    else:
        label(m,add(front,(w/2,65)),"MOUNTING FACE   /   Y-Z",2.5,TITLE,True)
        label(m,add(top,(d/2,65)),"BASE   /   X-Y",2.5,TITLE,True)
    for y,z in [*f["bolt_centers"],f["bore"]]:
        locator(m,add(front,(y,z)),2.9 if (y,z)!=(cy,cz) else 3.3)
    for x,y in f["slot_centers"]:
        locator(m,add(top,(x,y)),2.8)
    s.linear("width",front,(0,0),(w,0),(0,-20),"x")
    s.linear("height",front,(0,0),(4.5,h),(-26,0),"y")
    s.linear("bolt_y0",front,(0,4),(sy0,sz0),(0,-8),"x")
    s.linear("bolt_pitch_y",front,(sy0,sz0),(sy1,sz0),(0,-8),"x")
    s.linear("bolt_z0",front,(0,0),(sy0,sz0),(-8,0),"y")
    s.linear("bolt_pitch_z",front,(sy0,sz0),(sy0,sz1),(-8,0),"y")
    s.linear("bore_y",front,(0,46),(cy,cz),(0,57),"x")
    s.linear("bore_z",front,(w,0),(cy,cz),(61,0),"y")
    s.radial("bolt_d",front,(sy1,sz1),f["bolt_d"]/2,(53,51),True,
             "4×<> 通孔" if s.has_title_block else "4x <> THRU")
    if s.has_title_block:
        s.radial("bore_d",front,(cy,cz),f["bore_d"]/2,(55,38),True,"<> 通孔",angle=35)
    else:
        s.radial("bore_d",front,(cy,cz),f["bore_d"]/2,(21,17),True,"<> THRU",angle=-114)
    s.linear("depth",top,(0,5),(d,0),(0,-19),"x")
    s.linear("slot_x0",top,(0,5),(sx0,vy0),(0,-8),"x")
    s.linear("slot_pitch_x",top,(sx0,vy0),(sx1,vy0),(0,-8),"x")
    s.linear("slot_y0",top,(0,0),(sx0,vy0),(-8,0),"y")
    s.linear("slot_pitch_y",top,(sx0,vy0),(sx0,vy1),(-8,0),"y")
    s.linear("slot_width",top,(sx1,vy1-r),(sx1,vy1+r),(62,0),"y")
    # Keep the slot end-radius leader on the semicircle itself, away from the shank.
    s.radial("slot_end_r",top,(sx0,vy1),r,(12,33),False,"4×<>" if s.has_title_block else "4x <>",angle=225)
    if s.has_title_block:
        return
    label(m,(10,43),"Front    Y increases right, Z increases up.  Bottom face is Z = 0.",2.25)
    label(m,(10,36),"Four equal small holes on a rectangular pattern.  All five bores pass through the upright.",2.25)
    label(m,(10,27),"Base     X starts at the free toe and runs toward the mounting face.  Y starts at the near side.",2.25)
    label(m,(10,20),"Two equal through-slots.  Horizontal slot dimension is the distance between semicircle centres.",2.25)


def profiles(s,shape,f):
    m=s.m
    top, side, section = s.top, s.side, s.section
    d,w,h=f["depth"],f["width"],f["height"]
    t,b,wt=f["plate_t"],f["base_t"],f["web_t"]
    (cx1,cz1),(cx2,cz2)=f["web_centers"]
    if s.has_title_block:
        paper.add_sheet(s.doc, 2, ("两侧加强筋与外侧面齐平，斜边与两端圆弧相切。",
                                  f"立板上端与底板前端共四处 {f['corner_leg']:g} × 45° 倒角，两端均以 R{f['corner_r']:g} 圆弧相切连接。"))
    else:
        s.frame(2,"Side profiles and corner treatments","Both views use X-Z coordinates    /    section location measured across the base")
    s.view(shape,"side",(0,-1,0),(1,0,0),add(side,(-f["x0"],-f["z0"])))
    s.view(shape,"section",(0,-1,0),(1,0,0),add(section,(-f["x0"],-f["z0"])),
           section=(f["x0"]+d/2,f["y0"]+w/2,f["z0"]))
    if s.has_title_block:
        paper.text(m, add(side,(25,72)), "主视图（X–Z）", 3.2, TITLE, center=True)
        paper.text(m, add(section,(25,72)), f"A—A 断面（Y = {w/2:g}）", 3.2, TITLE, center=True)
        s.sight_arrow(side, (d+15,35), (d+3,35), "B", (d+18,35))
        s.sight_arrow(side, (15,13), (15,5.5), "C", (15,16.5))
    else:
        label(m,add(side,(25,62)),"SIDE   /   Y = 0",2.5,TITLE,True)
        label(m,add(section,(25,62)),"CENTRE SECTION   /   Y = 25",2.5,TITLE,True)
    for x,z in f["web_centers"]:
        locator(m,add(side,(x,z)),1.4)
    # The slope is the common external tangent of the two measured blends.
    s.linear("web_lower_x",side,(0,2),(cx1,cz1),(0,-10),"x")
    s.linear("web_upper_x_delta",side,(cx1,cz1),(cx2,cz2),(0,-10),"x")
    s.linear("web_lower_z",side,(0,0),(cx1,cz1),(-7,0),"y")
    s.linear("web_upper_z",side,(0,0),(cx2,cz2),(-17,0),"y")
    s.radial("web_blend_r",side,(cx2,cz2),f["web_r"],(36,34),False,"4×<>" if s.has_title_block else "4x <>")
    s.linear("base_t",section,(0,0),(0,b),(-7,0),"y")
    s.linear("upright_t",section,(d-t,h),(d,h),(0,55),"x")
    s.radial("inner_r",section,f["inner_center"],f["inner_r"],(30,14),angle=-45)
    s.radial("outer_r",section,f["outer_center"],f["outer_r"],(57,-7))
    # A slice on the upright is parallel to Y, so rib thickness is dimensioned on the base view.
    s.linear("web_t",top,(d-10,0),(d-10,wt),(61,0),"y")
    # Chained corner treatment: the sharp theoretical diagonal is dimensioned from the free end.
    s.linear("chamfer_leg",top,(0,w-4),(f["corner_leg"],w),(0,56),"x")
    cx=f["corner_leg"]+f["corner_r"]*(math.sqrt(2)-1)
    s.radial("corner_r",top,(cx,w-f["corner_r"]),f["corner_r"],(12,57),False,"8×<>" if s.has_title_block else "8x <>",angle=112.5)
    if s.has_title_block:
        return
    label(m,(235,48),"Two side webs, flush with the outside faces. Same X-Z profile at both sides.",2.25)
    label(m,(235,41),"Web centre marks locate the two R1 blends. The straight sloping edge is tangent to both.",2.25)
    label(m,(235,34),"The lower blend meets the top of the base. The upper blend meets the inside of the upright.",2.25)
    label(m,(235,24),f"Four free corners: {f['corner_leg']:g} x 45 deg at the two top and two toe corners (theoretical intersection).",2.25)
    label(m,(235,17),f"Blend both ends of each diagonal tangent to the adjacent edges: 8x R{f['corner_r']:g}.",2.25)


def render(dxf_path,output,revision, *, sheet_windows=None):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend, to_matplotlib_path
    from matplotlib.patches import PathPatch
    from ezdxf.addons.drawing.config import Configuration, BackgroundPolicy, ColorPolicy
    doc=ezdxf.readfile(dxf_path)
    width, height, pitch = (paper.WIDTH, paper.HEIGHT, paper.PITCH) if revision == "03" else (PAGE_WIDTH, PAGE_HEIGHT, PITCH)
    config=Configuration(background_policy=BackgroundPolicy.WHITE,color_policy=ColorPolicy.BLACK,
                         min_lineweight=0.16, lineweight_scaling=72/25.4 if revision == "03" else 1)

    class DrawingBackend(MatplotlibBackend):
        def draw_filled_paths(self, paths, properties):
            # TrueType gives each counter its winding. Re-inferring holes from bounding
            # boxes fills half of the diameter glyph in the PDF and PNG.
            if properties.layer not in {DIM, TITLE, paper.FIELD}:
                return super().draw_filled_paths(paths, properties)
            path = to_matplotlib_path(paths, detect_holes=False)
            self.ax.add_patch(PathPatch(path, facecolor=properties.color, linewidth=0, zorder=self._get_z()))

    backend = DrawingBackend if revision == "03" else MatplotlibBackend
    if sheet_windows is None:
        sheet_windows = [(page*pitch, 0, page*pitch+width, height) for page in (0, 1)]
    with PdfPages(output/"drawing.pdf") as pdf:
        for page, (left, bottom, right, top) in enumerate(sheet_windows):
            fig=plt.figure(figsize=(width/25.4,height/25.4))
            ax=fig.add_axes([0,0,1,1])
            Frontend(RenderContext(doc),backend(ax),config=config).draw_layout(doc.modelspace(),finalize=True)
            fig.set_size_inches(width/25.4,height/25.4,forward=True)
            ax.set_position([0,0,1,1])
            ax.set_aspect("equal",adjustable="box")
            ax.set_xlim(left,right)
            ax.set_ylim(bottom,top)
            ax.set_axis_off()
            pdf.savefig(fig,facecolor="white",bbox_inches=None)
            fig.savefig(dxf_path.parent/f"sheet-{page+1}.png",dpi=200,facecolor="white",bbox_inches=None)
            plt.close(fig)


def write_artifacts(source, out, revision):
    public=out/"public/Q01"
    review=out/"evidence"
    for p in [public,review]:
        p.mkdir(parents=True,exist_ok=True)
    shape,facts=measure(source)
    doc=document(revision)
    s=Sheet(doc, revision)
    holes_and_slots(s,shape,facts)
    profiles(s,shape,facts)
    if revision == "03":
        doc.set_modelspace_vport(height=paper.HEIGHT*1.05, center=(paper.WIDTH/2,paper.HEIGHT/2))
        doc.layouts.set_active_layout("Q01-01")
        doc.header["$TILEMODE"] = 0
    dxf=public/"drawing.dxf"
    doc.saveas(dxf)
    if revision == "03":
        layout_report = paper.check_print_layout(dxf)
        (review/"format-review.json").write_text(json.dumps(layout_report,ensure_ascii=False,indent=2),encoding="utf-8")
    render(dxf,review,revision)
    (review/"model.json").write_text(json.dumps(facts,indent=2),encoding="utf-8")
    (review/"dimension-map.json").write_text(json.dumps(s.dims,indent=2),encoding="utf-8")
    (public/"TASK.md").write_bytes((CASE/"public/Q01/TASK.md").read_bytes())
    return len(s.dims)


def build(source, out, revision="03"):
    out = out.resolve()
    if out.exists():
        raise FileExistsError(f"Choose a new --out directory. Existing revision: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        staged = Path(tmp) / "revision"
        count = write_artifacts(source, staged, revision)
        staged.rename(out)
    print(f"{count} dimensions, {out / 'public/Q01/drawing.dxf'}")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,default=ROOT/"docs/sample/nema17.step")
    parser.add_argument("--out",type=Path,required=True,help="New output folder for this reproduction")
    parser.add_argument("--revision",choices=("02","03"),default="03")
    args=parser.parse_args()
    build(args.source,args.out,args.revision)

