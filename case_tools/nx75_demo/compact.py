"""Integrate blind sections into the GB candidate solver before certification."""


def compact_plan(source):
    # Add a first pass over the same paper, scale and lane choices. Keep the
    # original separate sheets as a fallback for genuinely crowded parts.
    changes = [
        (
            "    total_h=th+vertical_gap+tz",
            """    extra=frame.get('inline_cuts', [])
    band=tz+36
    total_h=th+vertical_gap+tz+band*len(extra)""",
        ),
        (
            "    model_bounds=dict(FRONT=",
            """    y0+=band*len(extra)
    model_bounds=dict(FRONT=""",
        ),
        (
            "    return safe,title,guide,model_bounds",
            """    if extra:
        # NX adds a 6.35 mm border on all sides after view creation.
        for x,y,X,Y in model_bounds.values():
            if min(x-safe[0],y-low,safe[2]-X,safe[3]-Y)<6.36:
                return None
        if min(x0-safe[0],safe[2]-x0-tw)<38:
            return None
    return safe,title,guide,model_bounds""",
        ),
        (
            "    title=rect(safe[2]-title_w,safe[1],title_w,title_h)",
            """    for i,(key,_) in enumerate(extra,1):
        model_bounds['SEC_'+key]=rect(x0,y0-band*i,tw,tz)
    title=rect(safe[2]-title_w,safe[1],title_w,title_h)""",
        ),
        (
            "    selected=layout.solve(fixed_choices+groups)",
            """    for key,hole in frame.get('inline_cuts',[]):
        name='SEC_'+key
        x0,y0,x1,y1=bounds[name]
        px,sy=(x0+x1)/2,(y0+y1)/2
        rim=hole['rims'][hole['opening']]
        views[name]=dict(id=name,kind='section',parent='FRONT',cut_rim_model_mm=rim['center'],
                         cut_rim_radius_mm=hole['r'],cut_direction=[1,0,0],arrow_direction=[0,1,0],
                         section_caption=True,x_mm=px,y_mm=sy,scale_denominator=den)
        anchors=[bind_point(edge,edge['center'],'center') for edge in
                 (hole['rims']['low'],hole['rims']['high'])]
        row=dimension(key+'_DEPTH',name,'vertical',hole['hi']-hole['lo'],anchors,'blind hole depth',policy)
        points=[(x0+hole['u']/den,sy+(z-h/2)/den) for z in (hole['lo'],hole['hi'])]
        groups.append(list(linear_candidates(row,points,bounds[name],policy,1,name)))
    selected=layout.solve(fixed_choices+groups)""",
        ),
        (
            "    for family in (by_format[name] for name in formats):",
            """    blind=[(f'H{i:02}',hole) for i,hole in enumerate(frame.get('holes',[]),1) if not hole['through']]
    inline=[blind,[]] if len(blind)==1 and not frame.get('bevels') else [[]]
    for cuts,family in product(inline,(by_format[name] for name in formats)):
        frame['inline_cuts']=cuts""",
        ),
        (
            "sheets=[sheet,*section_sheets(sheet,frame,label,policy)]",
            "sheets=[sheet] if cuts else [sheet,*section_sheets(sheet,frame,label,policy)]",
        ),
    ]
    for before, after in changes:
        if source.count(before) != 1:
            raise ValueError(f"Unknown GB candidate rule {before}")
        source = source.replace(before, after)
    return source
