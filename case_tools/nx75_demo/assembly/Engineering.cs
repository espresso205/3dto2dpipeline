using System;
using System.Collections.Generic;
using NXOpen;
using NXOpen.Annotations;
using NXOpen.Drawings;
using NXOpen.UF;
using NXOpen.Utilities;

internal static partial class Kp08Assembly
{
    const double ModelTolerance = 0.005;
    static readonly Dictionary<string, double> RequiredDimensions = new Dictionary<string, double> {
        {"SHAFT_BORE", 8}, {"SHAFT_CENTER_HEIGHT", 15}, {"FOOT_DIAMETER", 5},
        {"FOOT_PITCH", 42.4}, {"TOTAL_LENGTH", 55}, {"TOTAL_WIDTH", 15}, {"TOTAL_HEIGHT", 28.5},
        {"INNER_RING_WIDTH", 12}, {"OUTER_RING_WIDTH", 7}, {"COLLAR_DIA", 12}
    };

    static Point3d P(double x, double y, double z)
    {
        return new Point3d(x, y, z);
    }

    static double[] ArrayOf(Point3d point)
    {
        return new[] {point.X, point.Y, point.Z};
    }

    static double Distance(Point3d a, Point3d b)
    {
        return Math.Sqrt(Math.Pow(a.X-b.X, 2) + Math.Pow(a.Y-b.Y, 2) + Math.Pow(a.Z-b.Z, 2));
    }

    static Edge Circle(double radius, Point3d center, int axis)
    {
        foreach (Body body in bodies)
        foreach (Edge edge in body.GetEdges())
        {
            if (edge.SolidEdgeType != Edge.EdgeType.Circular)
                continue;
            IntPtr evaluator;
            Uf.Eval.Initialize(edge.Tag, out evaluator);
            try
            {
                UFEval.Arc arc;
                Uf.Eval.AskArc(evaluator, out arc);
                if (Math.Abs(arc.radius-radius) > ModelTolerance ||
                    Distance(P(arc.center[0], arc.center[1], arc.center[2]), center) > ModelTolerance ||
                    Math.Abs(arc.x_axis[axis]) > ModelTolerance ||
                    Math.Abs(arc.y_axis[axis]) > ModelTolerance ||
                    Math.Abs(arc.limits[1]-arc.limits[0]) < 6.27)
                    continue;
                return edge;
            }
            finally { Uf.Eval.Free(evaluator); }
        }
        throw new InvalidOperationException("No full circular rim at " + String.Join(",", ArrayOf(center)));
    }

    static UFDrf.Object Witness(NXObject geometry, DraftingView view, UFDrf.AssocType mode, int index)
    {
        return new UFDrf.Object {
            object_tag = geometry.Tag, object_view_tag = view.Tag, object_assoc_type = mode,
            object_assoc_modifier = index, assoc_dwg_pos = new double[2]
        };
    }

    static UFDrf.Object Center(Edge edge, DraftingView view)
    {
        return Witness(edge, view, UFDrf.AssocType.ArcCenter, 0);
    }

    static UFDrf.Object Endpoint(DraftingView view, Point3d target, int axis)
    {
        Edge selected = null;
        int endpoint = 0;
        double score = double.MaxValue;
        foreach (Body body in bodies)
        foreach (Edge edge in body.GetEdges())
        {
            if (edge.SolidEdgeType != Edge.EdgeType.Linear)
                continue;
            Point3d a, b;
            edge.GetVertices(out a, out b);
            if (Distance(a, b) < 0.2)
                continue;
            Point3d[] points = {a, b};
            for (int i = 0; i < points.Length; ++i)
            {
                Point3d candidate = points[i];
                double distance = Distance(candidate, target);
                if (Math.Abs(ArrayOf(candidate)[axis]-ArrayOf(target)[axis]) > ModelTolerance || distance >= score)
                    continue;
                selected = edge;
                endpoint = i + 1;
                score = distance;
            }
        }
        Require(selected != null && score < 5, "No suitable model endpoint at " + String.Join(",", ArrayOf(target)));
        return Witness(selected, view, UFDrf.AssocType.EndPoint, endpoint);
    }

    static Line MakeCrownWitness()
    {
        var target = P(4.75, 0, 13.5);
        foreach (Body body in bodies)
        foreach (Edge edge in body.GetEdges())
        {
            if (edge.SolidEdgeType != Edge.EdgeType.Circular)
                continue;
            IntPtr evaluator;
            Uf.Eval.Initialize(edge.Tag, out evaluator);
            try
            {
                double t;
                double[] limits = new double[2], actual = new double[3];
                Uf.Eval.AskLimits(evaluator, limits);
                Uf.Eval.EvaluateClosestPoint(evaluator, ArrayOf(target), out t, actual);
                if (Distance(target, P(actual[0], actual[1], actual[2])) > ModelTolerance)
                    continue;
                double fraction = (t-limits[0])/(limits[1]-limits[0]);
                Scalar parameter = part.Scalars.CreateScalar(fraction, Scalar.DimensionalityType.None, SmartObject.UpdateOption.WithinModeling);
                Point extremum = part.Points.CreatePoint(edge, parameter, SmartObject.UpdateOption.WithinModeling);
                Require(Distance(extremum.Coordinates, target) < ModelTolerance, "Incorrect housing crown extremum.");
                Scalar start = part.Scalars.CreateScalar(0, Scalar.DimensionalityType.None, SmartObject.UpdateOption.WithinModeling);
                Point end = part.Points.CreatePoint(edge, start, SmartObject.UpdateOption.WithinModeling);
                Line witness = part.Curves.CreateLine(extremum, end);
                witness.SetName("HOUSING_CROWN_WITNESS");
                witness.SetVisibility(SmartObject.VisibilityOption.Visible);
                witness.Blank();
                extremum.Blank();
                end.Blank();
                return witness;
            }
            finally { Uf.Eval.Free(evaluator); }
        }
        throw new InvalidOperationException("No exact housing crown witness.");
    }

    static void AddEngineering(DraftingView front, DraftingView top, DraftingView right, Line crownWitness)
    {
        Edge bore = Circle(4, P(8.5, 0, 0), 0);
        Edge leftHole = Circle(2.5, P(0, -21.2, -10), 2);
        Edge rightHole = Circle(2.5, P(0, 21.2, -10), 2);
        Diameter("SHAFT_BORE", front, bore, P(8.5, -2.828427, 2.828427), 114, 224, "");
        Diameter("FOOT_DIAMETER", top, rightHole, P(1.767767, 22.967767, -10), 222, 109, "2X");
        Linear("SHAFT_CENTER_HEIGHT", true, Center(bore, front), Endpoint(front, P(6.5, 27.5, -15), 2), 216, 164);
        Linear("FOOT_PITCH", false, Center(leftHole, top), Center(rightHole, top), 151, 70);
        Linear("TOTAL_LENGTH", false, Endpoint(front, P(6.5, -27.5, -15), 1),
               Endpoint(front, P(6.5, 27.5, -15), 1), 151, 132);
        Linear("TOTAL_WIDTH", false, Center(bore, right), Endpoint(right, P(-6.5, 25.5, -15), 0), 53, 139);
        Linear("TOTAL_HEIGHT", true, Witness(crownWitness, front, UFDrf.AssocType.EndPoint, 1),
               Endpoint(front, P(6.5, 27.5, -15), 2), 232, 185);
        CenterMark("SHAFT_CENTER", front, bore, P(8.5, 0, 0));
        CenterMark("LEFT_HOLE_CENTER", top, leftHole, P(0, -21.2, -10));
        CenterMark("RIGHT_HOLE_CENTER", top, rightHole, P(0, 21.2, -10));
    }

    static void CenterMark(string name, DraftingView view, Edge rim, Point3d center)
    {
        var mark = part.Annotations.Centerlines.CreateCenterMarkBuilder(null);
        try
        {
            mark.Settings.Size = 5;
            mark.Settings.Width = CenterlineSettingsBuilder.CenterlineThickness.Thin;
            mark.Locations.Add(rim, view, center);
            mark.Commit().SetName(name);
        }
        finally { mark.Destroy(); }
    }

    static DraftingView Section(DraftingView parent, Edge bore)
    {
        UFDrf.Object attachment = Center(bore, parent);
        Tag section;
        Uf.Draw.CreateSimpleSxview(sheet.Tag, 2, new double[] {0, 1, 0}, new double[] {1, 0, 0},
            parent.Tag, ref attachment, new[] {263d, 183d}, out section);
        var view = (DraftingView)NXObjectManager.Get(section);
        view.SetName("KP08_SECTION_AA");
        Tag line;
        Uf.Draw.AskSxlineOfSxview(section, out line);
        var style = part.Drafting.SectionLines.CreateSectionLineStyleBuilder((SectionLine)NXObjectManager.Get(line));
        try
        {
            style.Standard = SectionLineStyleBuilder.StandardStyle.GbStandard;
            style.Letter = "A";
            style.DisplayLabel = true;
            style.ArrowLength = 9;
            style.BorderToArrowDistance = 6;
            style.ArrowheadLength = 2.8;
            style.Commit();
        }
        finally { style.Destroy(); }

        Tag label;
        Uf.Draw.AskViewLabel(section, out label);
        var format = new UFDraw.ViewLabelParms {view_label_parm_type = UFDraw.ViewLabelParmType.ViewLabelSectionView};
        if (label != Tag.Null)
        {
            Uf.Draw.AskViewLabelParms(label, ref format);
            format.view_label = false;
            Uf.Draw.SetViewLabelParms(label, ref format);
        }
        view.Style.VisibleLines.VisibleWidth = NXOpen.Preferences.Width.Thick;
        view.Update();
        return view;
    }

    static object ReadSection(DraftingView view)
    {
        bool isSection;
        Uf.Draw.IsSxview(view.Tag, out isSection);
        Require(isSection, "Missing native section view.");
        int count;
        Tag[] solids;
        Uf.Draw.AskSxsolidsOfSxview(view.Tag, UFDraw.SxlineLeg.SxlineLeg1, out count, out solids);
        int hatchCount = 0;
        var sources = new List<string>();
        foreach (Tag solid in solids)
        {
            Tag source, hatch;
            Uf.Draw.AskSolidOfSection(solid, out source);
            Uf.Draw.AskXhatchOfSxsolid(solid, out hatch);
            if (hatch != Tag.Null)
                ++hatchCount;
            var body = (Body)NXObjectManager.Get(source);
            sources.Add(body.OwningComponent.DisplayName);
        }
        Tag line;
        Uf.Draw.AskSxlineOfSxview(view.Tag, out line);
        var style = part.Drafting.SectionLines.CreateSectionLineStyleBuilder((SectionLine)NXObjectManager.Get(line));
        string letter;
        try { letter = style.Letter; }
        finally { style.Destroy(); }
        Require(letter == "A" && hatchCount > 0 && sources.Contains("Inner Ring001") &&
                sources.Contains("Outer Ring001") && sources.Contains("Metal case"),
                "Incomplete native cut through the shaft axis.");
        return new { letter, solid_sections = count, hatched_sections = hatchCount, cut_components = sources };
    }

    static void Linear(string id, bool vertical, UFDrf.Object first, UFDrf.Object second, double x, double y)
    {
        UFDrf.Text text = new UFDrf.Text {user_dim_text = "", appended_text = ""};
        Tag result;
        if (vertical)
            Uf.Drf.CreateVerticalDim(ref first, ref second, ref text, new[] {x, y, 0}, out result);
        else
            Uf.Drf.CreateHorizontalDim(ref first, ref second, ref text, new[] {x, y, 0}, out result);
        ConfigureDimension((Dimension)NXObjectManager.Get(result), id, "");
    }

    static void Diameter(string id, DraftingView view, Edge edge, Point3d pick, double x, double y, string prefix)
    {
        using (DimensionData data = part.Annotations.NewDimensionData())
        using (Associativity association = part.Annotations.NewAssociativity())
        {
            association.FirstObject = edge;
            association.ObjectView = view;
            association.PointOption = AssociativityPointOption.OnCurve;
            association.PickPoint = pick;
            data.MeasurementDirectionView = view;
            data.SetAssociativity(1, new[] {association});
            Dimension dimension = part.Dimensions.CreateHoleDimension(data, At(x, y));
            ConfigureDimension(dimension, id, prefix);
        }
    }

    static void ConfigureDimension(Dimension dim, string id, string prefix)
    {
        dim.SetName(id);
        double actual = dim.ComputedSize;
        Console.WriteLine("Dimension {0} = {1}", id, actual);
        Require(Math.Abs(actual-RequiredDimensions[id]) < ModelTolerance, "NX calculated unexpected dimension " + id + " = " + actual);
        dim.ToleranceType = ToleranceType.None;
        dim.NominalDecimalPlaces = RequiredDimensions[id] % 1 == 0 ? 0 : 1;
        using (DimensionPreferences prefs = dim.GetDimensionPreferences())
        {
            using (UnitsFormatPreferences format = prefs.GetUnitsFormatPreferences())
            {
                format.DecimalPointCharacter = DecimalPointCharacter.Period;
                prefs.SetUnitsFormatPreferences(format);
            }
            if (id == "FOOT_DIAMETER")
                prefs.TextOrientation = TextOrientation.Horizontal;
            dim.SetDimensionPreferences(prefs);
        }
        using (LetteringPreferences prefs = dim.GetLetteringPreferences())
        {
            Lettering text = prefs.GetDimensionText();
            text.Size = 3.5;
            text.AspectRatio = 1;
            TextCfw cfw = text.Cfw;
            cfw.Font = chineseFont;
            cfw.Width = LineWidth.Normal;
            text.Cfw = cfw;
            prefs.SetDimensionText(text);
            dim.SetLetteringPreferences(prefs);
        }
        using (LineAndArrowPreferences prefs = dim.GetLineAndArrowPreferences())
        {
            prefs.ArrowheadLength = 2.7;
            var thin = new LineCfw(1, DisplayableObject.ObjectFont.Solid, LineWidth.Thin);
            prefs.SetFirstArrowLineCfw(thin);
            prefs.SetSecondArrowLineCfw(thin);
            prefs.SetFirstExtensionLineCfw(thin);
            prefs.SetSecondExtensionLineCfw(thin);
            dim.SetLineAndArrowPreferences(prefs);
        }
        if (!String.IsNullOrEmpty(prefix))
            using (AppendedText appended = part.Annotations.NewAppendedText())
            {
                appended.SetBeforeText(new[] {prefix});
                dim.SetAppendedText(appended);
            }
    }

    static List<object> ReadDimensions()
    {
        var dimensions = new List<object>();
        var seen = new HashSet<string>();
        foreach (Dimension dim in part.Dimensions)
        {
            Require(RequiredDimensions.ContainsKey(dim.Name) && seen.Add(dim.Name), "Unexpected native dimension " + dim.Name);
            Require(Math.Abs(dim.ComputedSize-RequiredDimensions[dim.Name]) < ModelTolerance, "Dimension size changed after reopen.");
            var links = new List<object>();
            for (int i = 1; i <= dim.NumberOfAssociativities; ++i)
                using (Associativity a = dim.GetAssociativity(i))
                    if (a.FirstObject != null)
                        links.Add(new { object_type = a.FirstObject.GetType().Name,
                                        journal_id = a.FirstObject.JournalIdentifier, view = a.ObjectView == null ? "" : a.ObjectView.Name,
                                        pick_mm = ArrayOf(a.PickPoint) });
            Require(links.Count >= (dim is HoleDimension ? 1 : 2),
                    "Dimension lost attachments: " + dim.Name);
            string[] prefix;
            using (AppendedText appended = dim.GetAppendedText())
                prefix = appended.GetBeforeText();
            dimensions.Add(new { id = dim.Name, value_mm = dim.ComputedSize, links, prefix, journal_id = dim.JournalIdentifier });
        }
        Require(seen.Count == RequiredDimensions.Count, "Some required dimensions were not present after reopen.");
        return dimensions;
    }
}
