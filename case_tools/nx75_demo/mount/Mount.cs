using System;
using System.Globalization;
using System.IO;
using System.Linq;
using NXOpen;
using NXOpen.Annotations;
using NXOpen.Drawings;
using NXOpen.UF;
using NXOpen.Utilities;

public static class Mount
{
    static Session session;
    static UFSession uf;
    static StreamWriter log;
    static int font;

    static Point3d P(double x, double y, double z = 0) { return new Point3d(x, y, z); }
    static double[] XYZ(Point3d p) { return new[] { p.X, p.Y, p.Z }; }
    static string Vec(params double[] p) { return String.Join(",", p.Select(x => x.ToString("0.####", CultureInfo.InvariantCulture))); }
    static void Check(bool condition, string message) { if (!condition) throw new InvalidOperationException(message); }

    public static int Main(string[] args)
    {

        using (log = new StreamWriter("nx-readback.txt", false, System.Text.Encoding.UTF8))
        {
            log.AutoFlush = true;
            try
            {
                session = Session.GetSession();
                uf = UFSession.GetUFSession();
                log.WriteLine("NX release " + session.GetEnvironmentVariableValue("UGII_VERSION"));
                string file = Path.GetFullPath("KP08-02.prt");
                Part part = Open(file);
                if (args.Length == 0 || args[0] != "read")
                {
                    Build(part);
                    part.Save(BasePart.SaveComponents.False, BasePart.CloseAfterSave.False).Dispose();
                    part.Close(BasePart.CloseWholeTree.True, BasePart.CloseModified.CloseModified, null);
                    part = Open(file);
                }
                DrawingSheet sheet = ReadBack(part);
                Export(part, sheet);
                part.Close(BasePart.CloseWholeTree.True, BasePart.CloseModified.CloseModified, null);
                log.WriteLine("SUCCESS");
                return 0;
            }
            catch (Exception e)
            {
                log.WriteLine(e);
                return 1;
            }
        }
    }

    static Part Open(string file)
    {
        PartLoadStatus status;
        Part part = (Part)session.Parts.OpenBaseDisplay(file, out status);
        using (status) Check(status.NumberUnloadedParts == 0, "Incomplete part load.");
        return part;
    }

    static DrawingSheet MakeSheet(Part part)
    {
        DrawingSheetBuilder b = part.DrawingSheets.DrawingSheetBuilder(null);
        try
        {
            b.Option = DrawingSheetBuilder.SheetOption.CustomSize;
            b.Units = DrawingSheetBuilder.SheetUnits.Metric;
            b.Length = 420;
            b.Height = 297;
            b.Name = "KP08-02";
            b.ProjectionAngle = DrawingSheetBuilder.SheetProjectionAngle.First;
            b.ScaleNumerator = 2;
            b.ScaleDenominator = 1;
            b.AutoStartViewCreation = false;
            DrawingSheet sheet = (DrawingSheet)b.Commit();
            sheet.Open();
            uf.Draw.SetDisplayState(2);
            return sheet;
        }
        finally { b.Destroy(); }
    }

    static void Style(ViewStyleBuilder style)
    {
        style.ViewStyleGeneral.AutomaticUpdate = true;
        style.ViewStyleGeneral.Reference = false;
        style.ViewStyleGeneral.Centerlines = false;
        style.ViewStyleGeneral.ExtractedEdges = NXOpen.Preferences.GeneralExtractedEdgesOption.Associative;
        style.ViewStyleVisibleLines.VisibleWidth = NXOpen.Preferences.Width.Thick;
        style.ViewStyleVisibleLines.VisibleFont = NXOpen.Preferences.Font.Solid;
    }

    static BaseView Base(Part part, string name, Vector3d normal, Point3d placement)
    {
        BaseViewBuilder b = part.DraftingViews.CreateBaseViewBuilder(null);
        try
        {
            b.SelectModelView.SelectedView = part.ModelingViews.ToArray().First();
            OvtBuilder o = b.Style.ViewStyleOrientation.Ovt;
            o.AssociativeOrientation = true;
            o.NormalDirection = part.Directions.CreateDirection(P(0, 0), normal, SmartObject.UpdateOption.WithinModeling);
            o.XDirection = part.Directions.CreateDirection(P(0, 0), new Vector3d(0, 1, 0), SmartObject.UpdateOption.WithinModeling);
            b.Scale.Numerator = 2;
            b.Scale.Denominator = 1;
            Style(b.Style);
            b.Placement.Placement.SetValue(null, null, placement);
            BaseView v = (BaseView)b.Commit();
            v.SetName(name);
            v.Update();
            return v;
        }
        finally { b.Destroy(); }
    }

    static double[] Paper(DraftingView v, Point3d p)
    {
        double[] xy = new double[2];
        uf.View.MapModelToDrawing(v.Tag, XYZ(p), xy);
        return xy;
    }

    static UFDrf.Object ArcCenter(Edge edge, DraftingView view)
    {
        return new UFDrf.Object
        {
            object_tag = edge.Tag, object_view_tag = view.Tag,
            object_assoc_type = UFDrf.AssocType.ArcCenter, assoc_dwg_pos = new double[2]
        };
    }

    static Edge Hole(Edge[] edges, double y, double z)
    {
        foreach (Edge e in edges.Where(e => e.SolidEdgeType == Edge.EdgeType.Circular))
        {
            IntPtr ev;
            uf.Eval.Initialize(e.Tag, out ev);
            try
            {
                UFEval.Arc a;
                uf.Eval.AskArc(ev, out a);
                if (Math.Abs(a.center[0]) < .001 && Math.Abs(a.center[1] - y) < .001 &&
                    Math.Abs(a.center[2] - z) < .001 && Math.Abs(a.radius - 2.5) < .001)
                    return e;
            }
            finally { uf.Eval.Free(ev); }
        }
        throw new InvalidOperationException("Hole rim at " + Vec(0, y, z) + " missing.");
    }

    static DraftingView Section(Part part, DrawingSheet sheet, DraftingView parent, Edge hole)
    {
        UFDrf.Object cut = ArcCenter(hole, parent);
        Tag tag;
        uf.Draw.CreateSimpleSxview(sheet.Tag, 3, new double[] { 1, 0, 0 }, new double[] { 0, -1, 0 },
            parent.Tag, ref cut, new double[] { 139, 108 }, out tag);
        DraftingView view = (DraftingView)NXObjectManager.Get(tag);
        view.SetName("SECTION_BB");
        Tag line;
        uf.Draw.AskSxlineOfSxview(tag, out line);
        SectionLineStyleBuilder style = part.Drafting.SectionLines.CreateSectionLineStyleBuilder((SectionLine)NXObjectManager.Get(line));
        try
        {
            style.Standard = SectionLineStyleBuilder.StandardStyle.GbStandard;
            style.Letter = "B";
            style.DisplayLabel = false;
            style.LabelLocation = SectionLineStyleBuilder.LabelLocationStyle.OnArrow;
            style.ArrowLength = 10;
            style.BorderToArrowDistance = 8;
            style.ArrowheadLength = 3;
            style.Commit();
        }
        finally { style.Destroy(); }
        view.Style.VisibleLines.VisibleWidth = NXOpen.Preferences.Width.Thick;
        uf.Draw.SetViewScale(tag, 3);
        NativeLabel(view, UFDraw.ViewLabelParmType.ViewLabelSectionView, "B");
        view.Update();
        return view;
    }

    static DraftingView Detail(Part part, DraftingView parent)
    {
        double[] c = Paper(parent, P(0, 20, -15));
        double[] e = Paper(parent, P(0, 28, -15));
        Point center = part.Points.CreatePoint(P(c[0], c[1]));
        Point rim = part.Points.CreatePoint(P(e[0], e[1]));
        center.Blank();
        rim.Blank();
        DetailViewBuilder b = part.DraftingViews.CreateDetailViewBuilder(null);
        try
        {
            b.Parent.View.Value = parent;
            b.Type = DetailViewBuilder.Types.Circular;
            b.LabelOnParent = DetailViewBuilder.LabelOnParentType.Circle;
            b.Associative = true;
            b.BoundaryPoint1 = center;
            b.BoundaryPoint2 = rim;
            b.Scale.Numerator = 5;
            b.Scale.Denominator = 1;
            Style(b.Style);
            b.Origin.Placement.SetValue(null, null, P(314, 220));
            DraftingView view = (DraftingView)b.Commit();
            view.SetName("DETAIL_C");
            NativeLabel(view, UFDraw.ViewLabelParmType.ViewLabelDetailView, "C");
            view.Update();
            return view;
        }
        finally { b.Destroy(); }
    }

    static void LineOnSheet(Part part, DrawingSheet sheet, double x1, double y1, double x2, double y2, bool thick)
    {
        Line line = part.Curves.CreateLine(P(x1, y1), P(x2, y2));
        line.Color = 1;
        line.LineWidth = thick ? DisplayableObject.ObjectWidth.Thick : DisplayableObject.ObjectWidth.Thin;
        int dependent;
        string owner;
        uf.View.AskViewDependentStatus(line.Tag, out dependent, out owner);
        if (dependent == 0) uf.View.ConvertToView(sheet.View.Tag, line.Tag);
    }

    static void Note(Part part, string name, string text, double x, double y)
    {
        DraftingNoteBuilder b = part.Annotations.CreateDraftingNoteBuilder(null);
        try
        {
            b.Text.TextBlock.SetText(new[] { text });
            b.Origin.Anchor = OriginBuilder.AlignmentPosition.TopLeft;
            b.Style.LetteringStyle.GeneralTextSize = 3.5;
            b.Style.LetteringStyle.GeneralTextFont = font;
            b.Style.LetteringStyle.GeneralTextColor = part.Colors.Find(1);
            b.Style.LetteringStyle.GeneralTextAspectRatio = 1.0;
            b.Style.LetteringStyle.GeneralTextLineWidth = LineWidth.Thin;
            b.Origin.Origin.SetValue(null, null, P(x, y));
            b.Commit().SetName(name);
        }
        finally { b.Destroy(); }
    }

    static void Frame(Part part, DrawingSheet sheet)
    {
        LineOnSheet(part, sheet, 25, 5, 415, 5, true);
        LineOnSheet(part, sheet, 415, 5, 415, 292, true);
        LineOnSheet(part, sheet, 415, 292, 25, 292, true);
        LineOnSheet(part, sheet, 25, 292, 25, 5, true);
        LineOnSheet(part, sheet, 275 - 1.5, 10 + 1.5, 410 - 1.5, 10 + 1.5, true);
        LineOnSheet(part, sheet, 410 - 1.5, 10 + 1.5, 410 - 1.5, 54 + 1.5, true);
        LineOnSheet(part, sheet, 410 - 1.5, 54 + 1.5, 275 - 1.5, 54 + 1.5, true);
        LineOnSheet(part, sheet, 275 - 1.5, 54 + 1.5, 275 - 1.5, 10 + 1.5, true);
        LineOnSheet(part, sheet, 275 - 1.5, 35 + 1.5, 410 - 1.5, 35 + 1.5, false);
        LineOnSheet(part, sheet, 275 - 1.5, 22 + 1.5, 410 - 1.5, 22 + 1.5, false);
        LineOnSheet(part, sheet, 364 - 1.5, 35 + 1.5, 364 - 1.5, 54 + 1.5, false);
        foreach (double x in new[] { 307d, 340d, 374d })
            LineOnSheet(part, sheet, x - 1.5, 10 + 1.5, x - 1.5, 35 + 1.5, false);
        Note(part, "TITLE", "安装接口详图", 280 - 1.5, 51.5 + 1.5);
        Note(part, "PRODUCT", "KP08 带座轴承", 280 - 1.5, 44.5 + 1.5);
        Note(part, "DRAWING_NUMBER", "KP08-02", 370 - 1.5, 47 + 1.5);
        Note(part, "PROJECTION", "第一角法", 347, 283);
        Note(part, "SCALE", "比例  2:1", 280 - 1.5, 31 + 1.5);
        Note(part, "FORMAT", "幅面  A3", 311 - 1.5, 31 + 1.5);
        Note(part, "UNITS", "单位  mm", 344 - 1.5, 31 + 1.5);
        Note(part, "PAGE", "第2页  共2页", 376 - 1.5, 31 + 1.5);
        Note(part, "DESIGNED", "设计", 280 - 1.5, 18.5 + 1.5);
        Note(part, "REVIEW", "校核", 311 - 1.5, 18.5 + 1.5);
        Note(part, "APPROVED", "批准", 344 - 1.5, 18.5 + 1.5);
        Note(part, "DATE", "日期留签", 378 - 1.5, 18.5 + 1.5);
    }

    static bool Near(Point3d a, Point3d b)
    {
        return Math.Abs(a.X-b.X) < .001 && Math.Abs(a.Y-b.Y) < .001 && Math.Abs(a.Z-b.Z) < .001;
    }

    static Edge Segment(Edge[] edges, Point3d start, Point3d finish)
    {
        foreach (Edge e in edges.Where(e => e.SolidEdgeType == Edge.EdgeType.Linear))
        {
            Point3d a, b;
            e.GetVertices(out a, out b);
            if ((Near(a, start) && Near(b, finish)) || (Near(b, start) && Near(a, finish))) return e;
        }
        throw new InvalidOperationException("Linear edge missing: " + Vec(XYZ(start)) + " to " + Vec(XYZ(finish)));
    }

    static UFDrf.Object End(Edge edge, DraftingView view, Point3d vertex)
    {
        Point3d a, b;
        edge.GetVertices(out a, out b);
        Check(Near(a, vertex) || Near(b, vertex), "Dimension vertex is not on the selected edge.");
        return new UFDrf.Object
        {
            object_tag = edge.Tag, object_view_tag = view.Tag,
            object_assoc_type = UFDrf.AssocType.EndPoint,
            object_assoc_modifier = Near(a, vertex) ? 1 : 2, assoc_dwg_pos = new double[2]
        };
    }

    static void FormatDim(Part part, Dimension dim, string name, double value, int decimals, string prefix = "")
    {
        dim.SetName(name);
        dim.ToleranceType = ToleranceType.None;
        dim.NominalDecimalPlaces = decimals;
        bool shortDepth = name == "ROUND_DEPTH" || name == "RECESS_DEPTH" || name == "WEB_GAP" ||
            name == "SIDE_SLOT_HEIGHT" || name == "SIDE_SLOT_DEPTH" || name == "SIDE_SLOT_BASE_MARGIN";
        bool offset = name == "RECESS_OFFSET";
        bool outerSlotArrows = name == "SIDE_SLOT_END_MARGIN" || name == "SIDE_SLOT_LENGTH";
        using (DimensionPreferences preferences = dim.GetDimensionPreferences())
        {
            preferences.TextOrientation = shortDepth || dim is HoleDimension || name == "CHAMFER_SIZE" ? TextOrientation.Horizontal : TextOrientation.Aligned;
            if (offset || shortDepth || outerSlotArrows) preferences.TextPlacement = TextPlacement.ManualArrowsOut;
            if (dim is ChamferDimension)
            {
                using (ChamferDimensionPreferences chamfer = preferences.GetChamferDimensionPreferences())
                {
                    chamfer.Form = ChamferForm.SizeAngle;
                    chamfer.Separator = ChamferSeparatorType.UppercaseX;
                    preferences.SetChamferDimensionPreferences(chamfer);
                }
            }
            using (UnitsFormatPreferences units = preferences.GetUnitsFormatPreferences())
            {
                units.DecimalPointCharacter = DecimalPointCharacter.Period;
                preferences.SetUnitsFormatPreferences(units);
            }
            dim.SetDimensionPreferences(preferences);
        }
        using (LetteringPreferences preferences = dim.GetLetteringPreferences())
        {
            Lettering letters = preferences.GetDimensionText();
            letters.Size = 3.5;
            letters.AspectRatio = 1;
            TextCfw style = letters.Cfw;
            style.Font = font;
            style.Width = LineWidth.Thin;
            letters.Cfw = style;
            preferences.SetDimensionText(letters);
            dim.SetLetteringPreferences(preferences);
        }
        using (LineAndArrowPreferences preferences = dim.GetLineAndArrowPreferences())
        {
            preferences.ArrowheadLength = shortDepth || outerSlotArrows ? 1.8 : 2.6;
            LineCfw thin = new LineCfw(1, DisplayableObject.ObjectFont.Solid, LineWidth.Thin);
            preferences.SetFirstArrowLineCfw(thin);
            preferences.SetSecondArrowLineCfw(thin);
            LineCfw extension = offset
                ? new LineCfw(1, DisplayableObject.ObjectFont.Centerline, LineWidth.Thin) : thin;
            preferences.SetFirstExtensionLineCfw(extension);
            preferences.SetSecondExtensionLineCfw(extension);
            dim.SetLineAndArrowPreferences(preferences);
        }
        if (prefix.Length > 0)
        {
            using (AppendedText text = part.Annotations.NewAppendedText())
            {
                text.SetBeforeText(new[] { prefix });
                dim.SetAppendedText(text);
            }
        }
        log.WriteLine("CREATED dim=" + name + " value=" + Vec(dim.ComputedSize));
        Check(Math.Abs(value - dim.ComputedSize) < .001, "Incorrect computed dimension: " + name);
    }

    static void LinearDim(Part part, string name, UFDrf.Object a, UFDrf.Object b, Point3d at,
                          double value, int decimals, bool vertical = false, string prefix = "")
    {
        UFDrf.Text text = new UFDrf.Text { user_dim_text = "", appended_text = "" };
        Tag tag;
        if (vertical) uf.Drf.CreateVerticalDim(ref a, ref b, ref text, XYZ(at), out tag);
        else uf.Drf.CreateHorizontalDim(ref a, ref b, ref text, XYZ(at), out tag);
        FormatDim(part, (Dimension)NXObjectManager.Get(tag), name, value, decimals, prefix);
    }

    static void Diameter(Part part, DraftingView view, Edge hole, string name, double value, Point3d pick, Point3d at, string prefix)
    {
        using (DimensionData data = part.Annotations.NewDimensionData())
        using (Associativity assoc = part.Annotations.NewAssociativity())
        {
            assoc.FirstObject = hole;
            assoc.ObjectView = view;
            assoc.PointOption = AssociativityPointOption.OnCurve;
            assoc.PickPoint = pick;
            data.MeasurementDirectionView = view;
            data.SetAssociativity(1, new[] { assoc });
            Dimension dim = part.Dimensions.CreateHoleDimension(data, at);
            FormatDim(part, dim, name, value, 0, prefix);
        }
    }

    static void Dimensions(Part part, Edge[] edges, DraftingView bottom, DraftingView section,
                           DraftingView detail, Edge left, Edge right, Point midpoint)
    {
        LinearDim(part, "HOLE_PITCH", ArcCenter(left, bottom), ArcCenter(right, bottom), P(139, 257), 42.4, 1);
        Diameter(part, bottom, left, "HOLE_DIA", 5, P(1.767766953, -19.432233047, -12.7), P(126, 244), "2X ");

        Point3d a = P(4.15, 14.9, -15), b = P(4.15, 24.9, -15), c = P(-4.15, 24.9, -15);
        Edge recessLong = Segment(edges, a, b);
        Edge recessShort = Segment(edges, b, c);
        LinearDim(part, "RECESS_LENGTH", End(recessLong, detail, a), End(recessLong, detail, b), P(314, 267), 10, 0);
        LinearDim(part, "RECESS_WIDTH", End(recessShort, detail, b), End(recessShort, detail, c), P(366, 220), 8.3, 1, true);
        UFDrf.Object recessCenter = new UFDrf.Object
        {
            object_tag = midpoint.Tag, object_view_tag = detail.Tag,
            object_assoc_type = UFDrf.AssocType.EndPoint, object_assoc_modifier = 1, assoc_dwg_pos = new double[2]
        };
        LinearDim(part, "RECESS_OFFSET", recessCenter, ArcCenter(right, detail), P(296, 173), 1.3, 1);

        Point3d leftTop = P(-4.5, -27.5, -10), leftBase = P(-4.5, -27.5, -15);
        Edge leftSide = Segment(edges, leftTop, leftBase);
        LinearDim(part, "FOOT_THICKNESS", End(leftSide, section, leftTop), End(leftSide, section, leftBase), P(43, 72.75), 5, 0, true);
        Point3d rightTop = P(-4.5, 27.5, -10), rightBase = P(-4.5, 27.5, -15);
        Edge rightSide = Segment(edges, rightTop, rightBase);
        Point3d shoulder = P(4.15, 24.9, -12.7);
        Edge wall = Segment(edges, b, shoulder);
        LinearDim(part, "ROUND_DEPTH", End(rightSide, section, rightTop), End(wall, section, shoulder), P(240, 88), 2.7, 1, true);
        LinearDim(part, "RECESS_DEPTH", End(wall, section, shoulder), End(rightSide, section, rightBase), P(252, 56), 2.3, 1, true);
    }

    static DraftingView SlotSection(Part part, DrawingSheet sheet, DraftingView parent, Point cutPoint)
    {
        var cut = new UFDrf.Object
        {
            object_tag = cutPoint.Tag, object_view_tag = parent.Tag,
            object_assoc_type = UFDrf.AssocType.SmartPoint, assoc_dwg_pos = new double[2]
        };
        Tag tag;
        uf.Draw.CreateSimpleSxview(sheet.Tag, 5, new double[] { 1, 0, 0 }, new double[] { 0, -1, 0 },
            parent.Tag, ref cut, new double[] { 83, 36 }, out tag);
        var view = (SectionView)NXObjectManager.Get(tag);
        view.SetName("SECTION_DD_SLOT");
        Tag line;
        uf.Draw.AskSxlineOfSxview(tag, out line);
        SectionLineStyleBuilder style = part.Drafting.SectionLines.CreateSectionLineStyleBuilder((SectionLine)NXObjectManager.Get(line));
        try
        {
            style.Standard = SectionLineStyleBuilder.StandardStyle.GbStandard;
            style.Letter = "D";
            style.DisplayLabel = false;
            style.BorderToArrowDistance = 4;
            style.ArrowLength = 5;
            style.ArrowheadLength = 2.3;
            style.Commit();
        }
        finally { style.Destroy(); }
        uf.Draw.SetViewScale(tag, 5);
        NativeLabel(view, UFDraw.ViewLabelParmType.ViewLabelSectionView, "D");
        view.Update();

        double[] modelCenter = Paper(view, P(5.0, 19.5, -12.5));
        Point3d origin = view.GetDrawingReferencePoint();
        view.MoveView(P(origin.X + 83 - modelCenter[0], origin.Y + 33 - modelCenter[1]));
        // Crop to the +X lip and floor of the +Y slot, using the actual section view.
        double[] a = Paper(view, P(4.0, 12.8, -12.5));
        double[] b = Paper(view, P(7.1, 27.7, -12.5));

        uf.Draw.DefineViewManualRect(tag, new[] { a[0], a[1], b[0], b[1] });
        view.Update();
        return view;
    }

    static Edge SeatRim(Edge[] edges)
    {
        foreach (Edge edge in edges.Where(e => e.SolidEdgeType == Edge.EdgeType.Circular))
        {
            IntPtr handle;
            uf.Eval.Initialize(edge.Tag, out handle);
            try
            {
                UFEval.Arc arc;
                uf.Eval.AskArc(handle, out arc);
                if (Near(P(arc.center[0], arc.center[1], arc.center[2]), P(3.75, 0, 0))
                    && Math.Abs(arc.radius - 11) < .001)
                    return edge;
            }
            finally { uf.Eval.Free(handle); }
        }
        throw new InvalidOperationException("The +X edge of the bearing seat is missing.");
    }

    static void ExtraDimensions(Part part, Edge[] edges, DraftingView bottom, DraftingView section, DraftingView front)
    {
        Point3d nearSide = P(6.5, 25.5, -15), farSide = P(-6.5, 25.5, -15);
        Edge outerNear = Segment(edges, P(6.5, 12.3, -15), nearSide);
        Edge outerFar = Segment(edges, P(-6.5, 12.3, -15), farSide);
        LinearDim(part, "FOOT_WIDTH", End(outerNear, bottom, nearSide), End(outerFar, bottom, farSide),
            P(228, 216), 13, 0, true);

        for (int xSign = -1; xSign <= 1; xSign += 2)
            for (int ySign = -1; ySign <= 1; ySign += 2)
                Segment(edges, P(xSign * 6.5, ySign * 25.5, -15), P(xSign * 4.5, ySign * 27.5, -15));

        Point3d chamferStart = P(-6.5, -25.5, -15);
        Edge chamferEdge = Segment(edges, chamferStart, P(-4.5, -27.5, -15));
        Edge adjacentEdge = Segment(edges, chamferStart, P(-6.5, -12.3, -15));
        UFDrf.Object chamfer = End(chamferEdge, bottom, chamferStart);
        UFDrf.Object adjacent = End(adjacentEdge, bottom, chamferStart);
        UFDrf.Text chamferText = new UFDrf.Text { user_dim_text = "", appended_text = "" };
        Tag chamferTag;
        uf.Drf.CreateChamferDim(ref chamfer, ref adjacent, ref chamferText, XYZ(P(131, 186)), out chamferTag);
        FormatDim(part, (Dimension)NXObjectManager.Get(chamferTag), "CHAMFER_SIZE", 2, 0, "4X ");

        Diameter(part, front, SeatRim(edges), "SEAT_DIA", 22, P(3.75, 7.778174593, 7.778174593), P(360, 131), "");

        Point3d webEnd = P(1.25, -12.1995, -13.5), baseEnd = P(1.25, -12.3, -15);
        Edge webStep = Segment(edges, webEnd, baseEnd);
        LinearDim(part, "WEB_GAP", End(webStep, section, webEnd), End(webStep, section, baseEnd),
            P(101, 48), 1.5, 1, true);

        Point3d slotLeft = P(6.5, 14.2, -13.7), slotRight = P(6.5, 24.6, -13.7), slotTop = P(6.5, 24.6, -11.3);
        Edge slotLong = Segment(edges, slotLeft, slotRight);
        Edge slotShort = Segment(edges, slotRight, slotTop);
        LinearDim(part, "SIDE_SLOT_LENGTH", End(slotLong, front, slotLeft), End(slotLong, front, slotRight),
            P(393, 68), 10.4, 1);
        LinearDim(part, "SIDE_SLOT_HEIGHT", End(slotShort, front, slotRight), End(slotShort, front, slotTop),
            P(399, 106), 2.4, 1, true);

        Segment(edges, slotRight, P(6.1, 24.6, -13.7));
        Segment(edges, P(6.5, -14.2, -13.7), P(6.5, -24.6, -13.7));
        Point3d leftSlotCorner = P(6.5, -24.6, -13.7);
        Edge leftSlotEnd = Segment(edges, leftSlotCorner, P(6.5, -24.6, -11.3));
        Segment(edges, leftSlotCorner, P(6.1, -24.6, -13.7));

        Point3d leftFootCorner = P(4.5, -27.5, -15);
        Edge leftFootEnd = Segment(edges, leftFootCorner, P(4.5, -27.5, -10));
        Segment(edges, P(4.5, 27.5, -15), P(4.5, 27.5, -10));
        UFDrf.Object footCorner = End(leftFootEnd, front, leftFootCorner);
        UFDrf.Object slotCorner = End(leftSlotEnd, front, leftSlotCorner);
        LinearDim(part, "SIDE_SLOT_END_MARGIN", footCorner, slotCorner, P(288, 64), 2.9, 1);
        LinearDim(part, "SIDE_SLOT_BASE_MARGIN", footCorner, slotCorner, P(261, 72), 1.3, 1, true);
    }

    static void NativeLabel(DraftingView view, UFDraw.ViewLabelParmType kind, string letter)
    {
        Tag label;
        uf.Draw.AskViewLabel(view.Tag, out label);
        UFDraw.ViewLabelParms p = new UFDraw.ViewLabelParms { view_label_parm_type = kind };
        uf.Draw.AskViewLabelParms(label, ref p);
        p.view_label = false;
        p.scale_label = false;
        p.view_label_prefix = "";
        p.view_letter = letter;
        p.letter_size_factor = 0.66;
        if (label == Tag.Null) uf.Draw.CreateViewLabel(view.Tag, ref p, out label);
        else uf.Draw.SetViewLabelParms(label, ref p);
    }

    static void Build(Part part)
    {
        int units;
        uf.Part.AskUnits(part.Tag, out units);
        Check(units == 1, "Expected millimetres.");
        Body[] bodies = part.Bodies.ToArray().Where(b => b.IsSolidBody).ToArray();
        Check(bodies.Length == 1, "Expected one housing solid.");
        Edge[] edges = bodies[0].GetEdges();
        Edge right = Hole(edges, 21.2, -12.7);
        Edge left = Hole(edges, -21.2, -12.7);
        Hole(edges, 21.2, -10);
        Hole(edges, -21.2, -10);
        Segment(edges, P(-4.15, -24.9, -15), P(-4.15, -14.9, -15));
        Segment(edges, P(-4.15, -24.9, -15), P(4.15, -24.9, -15));
        Segment(edges, P(-4.15, -24.9, -15), P(-4.15, -24.9, -12.7));
        Edge recessLong = Segment(edges, P(-4.15, 14.9, -15), P(-4.15, 24.9, -15));
        Scalar half = part.Scalars.CreateScalar(.5, Scalar.DimensionalityType.None, SmartObject.UpdateOption.WithinModeling);
        Point midpoint = part.Points.CreatePoint(recessLong, half, SmartObject.UpdateOption.WithinModeling);
        midpoint.Blank();
        Check(Near(midpoint.Coordinates, P(-4.15, 19.9, -15)), "Unexpected recess edge center.");
        Edge slotOpening = Segment(edges, P(6.5, 24.6, -13.7), P(6.5, 24.6, -11.3));
        Point slotCut = part.Points.CreatePoint(slotOpening, half, SmartObject.UpdateOption.WithinModeling);
        slotCut.Blank();
        Check(Near(slotCut.Coordinates, P(6.5, 24.6, -12.5)), "Wrong slot cut location.");
        part.WCS.Visibility = false;
        Check(part.DrawingSheets.ToArray().Length == 0, "Source must be a model-only PRT.");
        foreach (DatumAxis axis in part.Datums.ToArray().OfType<DatumAxis>()) axis.Blank();
        foreach (DatumPlane plane in part.Datums.ToArray().OfType<DatumPlane>()) plane.Blank();
        foreach (Point point in part.Points.ToArray()) point.Blank();
        foreach (CartesianCoordinateSystem csys in part.CoordinateSystems.ToArray().OfType<CartesianCoordinateSystem>())
        {
            if (csys.IsBlanked) continue;
            log.WriteLine("Blanking model coordinate system " + csys.JournalIdentifier);
            csys.Blank();
        }
        font = part.Fonts.AddFont("chinesef", FontCollection.Type.Nx);
        DrawingSheet sheet = MakeSheet(part);
        DraftingView bottom = Base(part, "KP08_BOTTOM", new Vector3d(0, 0, -1), P(139, 216));
        DraftingView section = Section(part, sheet, bottom, right);
        DraftingView detail = Detail(part, bottom);
        foreach (DraftingView view in new[] { bottom, section, detail })
        {
            log.WriteLine(view.Name + " plus " + Vec(Paper(view, P(0, 21.2, -15))) +
                " minus " + Vec(Paper(view, P(0, -21.2, -15))) +
                " plus-top " + Vec(Paper(view, P(0, 21.2, -10))) +
                " plus-shoulder " + Vec(Paper(view, P(0, 21.2, -12.7))));
        }
        DraftingView front = Base(part, "KP08_SIDE_SLOTS", new Vector3d(1, 0, 0), P(323, 110));
        DraftingView slotSection = SlotSection(part, sheet, front, slotCut);
        Frame(part, sheet);
        Dimensions(part, edges, bottom, section, detail, left, right, midpoint);
        ExtraDimensions(part, edges, bottom, section, front);
        Note(part, "SECTION_LEFT_LETTER", "B", 74, 236);
        Note(part, "SECTION_RIGHT_LETTER", "B", 200, 236);
        Note(part, "DETAIL_PARENT_LETTER", "C", 196, 224);
        Note(part, "BOTTOM_CAPTION", "仰视图", 132, 176);
        Note(part, "SIDE_SLOT_CAPTION", "座脚侧槽视图   2:1", 296, 63);
        Point3d lip = P(6.5, 24.6, -13.7), floor = P(6.1, 24.6, -13.7);
        Edge depth = Segment(edges, lip, floor);
        // The real transverse lip edge measures the same X span projected through the mid-height cut.
        double[] depthAnchor = Paper(slotSection, lip);

        LinearDim(part, "SIDE_SLOT_DEPTH", End(depth, slotSection, floor), End(depth, slotSection, lip),
            P(depthAnchor[0] + 30, depthAnchor[1] + 15), .4, 1, true);
        Note(part, "SLOT_SECTION_CAPTION", "D-D  侧槽局部剖视   5:1", 46, 20);
        Note(part, "SLOT_CUT_LEFT", "D", 255, 100);
        Note(part, "SLOT_CUT_RIGHT", "D", 379, 100);
        Note(part, "SIDE_SLOT_NOTE", "两侧槽对称", 365, 124);
        Note(part, "SECTION_CAPTION", "B-B  剖视图   3:1", 116, 59);
        Note(part, "DETAIL_CAPTION", "C  局部放大   5:1", 290, 153);
        Note(part, "DETAIL_NOTE", "两侧凹腔相对圆孔向座体中心偏置。", 272, 146);
    }

    static void ReadDimensions(Part part)
    {
        string[] names = { "HOLE_PITCH", "HOLE_DIA", "RECESS_LENGTH", "RECESS_WIDTH",
            "RECESS_OFFSET", "FOOT_THICKNESS", "ROUND_DEPTH", "RECESS_DEPTH", "FOOT_WIDTH",
            "CHAMFER_SIZE", "SEAT_DIA", "WEB_GAP", "SIDE_SLOT_LENGTH", "SIDE_SLOT_HEIGHT",
            "SIDE_SLOT_DEPTH", "SIDE_SLOT_END_MARGIN", "SIDE_SLOT_BASE_MARGIN" };
        double[] values = { 42.4, 5, 10, 8.3, 1.3, 5, 2.7, 2.3, 13, 2, 22, 1.5, 10.4, 2.4, .4, 2.9, 1.3 };
        Dimension[] dims = part.Dimensions.ToArray();
        Check(dims.Length == names.Length, "Unexpected reopened dimension count.");
        for (int i = 0; i < names.Length; ++i)
        {
            Dimension dim = dims.Single(item => item.Name == names[i]);
            Check(Math.Abs(dim.ComputedSize - values[i]) < .001, "Wrong reopened value: " + dim.Name);
            int count = dim.NumberOfAssociativities;
            Check(count == (dim is HoleDimension ? 1 : 2), "Missing reopened associations: " + dim.Name);
            for (int j = 1; j <= count; ++j)
            {
                using (Associativity assoc = dim.GetAssociativity(j))
                {
                    Check(assoc.FirstObject != null && assoc.ObjectView != null, "Broken association: " + dim.Name);
                    log.WriteLine("  association=" + assoc.FirstObject.JournalIdentifier + " view=" + assoc.ObjectView.Name);
                }
            }
            using (LetteringPreferences prefs = dim.GetLetteringPreferences())
                Check(Math.Abs(prefs.GetDimensionText().Size - 3.5) < .001, "Wrong dimension text height.");
            string[] mainText, dualText;
            dim.GetDimensionText(out mainText, out dualText);
            log.WriteLine("REOPEN dim=" + dim.Name + " value=" + Vec(dim.ComputedSize) +
                " associations=" + count + " text=" + String.Join("|", mainText));
        }
    }

    static void ReadSection(SectionView view, string parentName)
    {
        Tag line, parent;
        Tag[] linked, segments;
        int linkedCount, segmentCount;
        UFDraw.SxlineStatus status;
        double[] direction = new double[3], arrows = new double[3];
        uf.Draw.AskSxlineOfSxview(view.Tag, out line);
        uf.Draw.AskSimpleSxline(line, direction, arrows, out parent,
            out linkedCount, out linked, out segmentCount, out segments, out status);
        Check(((DraftingView)NXObjectManager.Get(parent)).Name == parentName, "Wrong section parent: " + view.Name);
        bool hasCutAnchor = false;
        foreach (Tag segment in segments)
        {
            UFDraw.SxsegInfo info;
            Tag objectTag;
            UFDrf.Object[] assoc;
            uf.Draw.AskSxlineSxseg(segment, out info, out objectTag, out assoc);
            hasCutAnchor |= assoc != null && assoc.Any(a => a.object_tag != Tag.Null);
        }
        Check(hasCutAnchor, "Missing associative cut in " + view.Name);
        int hatchCount = view.AskVisibleObjects().OfType<Hatch>().Count();
        Check(hatchCount > 0, "Missing native section hatch.");
        log.WriteLine("REOPEN section=" + view.Name + " parent=" + parentName + " cut_association=True hatch_count=" + hatchCount);
    }

    static DrawingSheet ReadBack(Part part)
    {
        DrawingSheet sheet = part.DrawingSheets.FindObject("KP08-02");
        sheet.Open();
        uf.Draw.SetDisplayState(2);
        DrawingSheetBuilder b = part.DrawingSheets.DrawingSheetBuilder(sheet);
        try
        {
            log.WriteLine("REOPEN sheet=" + sheet.Name + " size=" + b.Length + "x" + b.Height + " projection=" + b.ProjectionAngle);
            Check(b.Length == 420 && b.Height == 297 && b.ProjectionAngle == DrawingSheetBuilder.SheetProjectionAngle.First,
                "Wrong sheet geometry or projection.");
        }
        finally { b.Destroy(); }
        DraftingView[] views = sheet.GetDraftingViews();
        Check(views.Length == 5, "Wrong view count.");
        foreach (DraftingView view in views)
        {
            double[] xy = new double[4];
            uf.Draw.AskViewBorders(view.Tag, xy);
            Matrix3x3 m = view.Matrix;
            Tag scaleExpression;
            double scale;
            uf.Draw.AskViewScale(view.Tag, out scaleExpression, out scale);
            double expected = view is BaseView ? 2 : view.Name == "SECTION_BB" ? 3 : 5;
            Check(Math.Abs(scale - expected) < .001 && !view.IsOutOfDate, "Wrong scale or stale view: " + view.Name);
            log.WriteLine("REOPEN view=" + view.Name + " type=" + view.GetType().Name +
                " paper_scale=" + scale + " stale=" + view.IsOutOfDate + " bounds=" + Vec(xy) +
                " matrix=" + Vec(m.Xx, m.Xy, m.Xz, m.Yx, m.Yy, m.Yz, m.Zx, m.Zy, m.Zz));
        }
        ReadSection(views.OfType<SectionView>().Single(v => v.Name == "SECTION_BB"), "KP08_BOTTOM");
        ReadSection(views.OfType<SectionView>().Single(v => v.Name == "SECTION_DD_SLOT"), "KP08_SIDE_SLOTS");
        DetailViewBuilder detail = part.DraftingViews.CreateDetailViewBuilder(views.OfType<DetailView>().Single());
        try
        {
            Check(detail.Parent.View.Value.Name == "KP08_BOTTOM" && detail.Associative, "Wrong detail link.");
            log.WriteLine("REOPEN detail parent=KP08_BOTTOM associative=True");
        }
        finally { detail.Destroy(); }
        ReadDimensions(part);
        return sheet;
    }

    static void Export(Part part, DrawingSheet sheet)
    {
        PrintPDFBuilder b = part.PlotManager.CreatePrintPdfbuilder();
        try
        {
            b.Filename = Path.GetFullPath("KP08-02.pdf");
            b.SourceBuilder.SetSheets(new NXObject[] { sheet });
            b.Units = PrintPDFBuilder.UnitsOption.Metric;
            b.Size = PrintPDFBuilder.SizeOption.FullScale;
            b.Colors = PrintPDFBuilder.Color.BlackOnWhite;
            b.OutputText = PrintPDFBuilder.OutputTextOption.Text;
            b.Widths = PrintPDFBuilder.Width.CustomThreeWidths;
            WidthDefinition widths = b.CreateWidthDefinition();
            widths.Units = 0;
            widths.Use = 1;
            CustomWidth[] custom = widths.GetCustomWidths();
            custom[0].Width = .25;
            custom[1].Width = .50;
            custom[2].Width = .25;
            b.Commit();
        }
        finally { b.Destroy(); }
        Check(File.Exists("KP08-02.pdf"), "NX PDF export did not produce a file.");
    }
}
