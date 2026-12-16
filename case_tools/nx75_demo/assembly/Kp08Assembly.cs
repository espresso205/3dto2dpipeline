using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using NXOpen;
using NXOpen.Annotations;
using NXOpen.Assemblies;
using NXOpen.Drawings;
using NXOpen.UF;

internal static partial class Kp08Assembly
{
    const string SheetName = "KP08-01";
    static readonly UFSession Uf = UFSession.GetUFSession();
    static Part part;
    static DrawingSheet sheet;
    static readonly List<Body> bodies = new List<Body>();
    static readonly List<object> occurrences = new List<object>();
    static readonly List<Component> components = new List<Component>();
    static int chineseFont;

    static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        System.Threading.Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
        try
        {
            if (args.Length != 2 || (args[0] != "draw" && args[0] != "verify"))
                throw new ArgumentException("Expected draw or verify and a private bundle path.");
            string bundle = Path.GetFullPath(args[1]);
            Session session = Session.GetSession();
            session.Parts.LoadOptions.ComponentLoadMethod = LoadOptions.LoadMethod.SearchDirectories;
            session.Parts.LoadOptions.SetSearchDirectories(new[] {bundle}, new[] {false});
            session.Parts.LoadOptions.UsePartialLoading = false;
            session.Parts.LoadOptions.UseLightweightRepresentations = false;
            session.Parts.LoadOptions.ComponentsToLoad = LoadOptions.LoadComponents.All;
            PartLoadStatus loaded;
            part = (Part)session.Parts.OpenBaseDisplay(Path.Combine(bundle, "KP08.prt"), out loaded);
            using (loaded)
            {
                for (int i = 0; i < loaded.NumberUnloadedParts; ++i)
                    Console.WriteLine("{0} {1}", loaded.GetPartName(i), loaded.GetStatusDescription(i));
                Require(loaded.NumberUnloadedParts == 0, "All assembly components must load.");
            }
            Require(part.PartUnits == BasePart.Units.Millimeters, "Expected a millimetre assembly.");
            Component root = part.ComponentAssembly.RootComponent;
            Require(root != null, "The assembly root is missing.");
            var modelGroups = new List<Component>();
            var draftingComponents = new List<string>();
            foreach (Component child in root.GetChildren())
            {
                bool draftingComponent;
                Uf.Draw.IsDraftingComponent(child.Tag, out draftingComponent);
                Console.WriteLine("Root child {0} drafting={1}", child.DisplayName, draftingComponent);
                if (draftingComponent)
                {
                    var prototype = child.Prototype as Part;
                    Require(prototype != null && String.Equals(Path.GetDirectoryName(prototype.FullPath), bundle,
                        StringComparison.OrdinalIgnoreCase), "View source resolved outside the private bundle.");
                    draftingComponents.Add(Path.GetFileName(prototype.FullPath));
                }
                else
                    modelGroups.Add(child);
            }
            Require(modelGroups.Count == 7, "Expected seven assembly groups, found " + modelGroups.Count);
            foreach (Component child in modelGroups)
                Collect(child, bundle, "");
            Require(bodies.Count == 35 && occurrences.Count == 29, "Expected 35 solids in 29 occurrences.");
            Console.WriteLine("Loaded 29 local dependency occurrences and 35 solid bodies.");
            if (args[0] == "draw")
            {
                HideImportDatums();
                CreateDrawing();
                part.Save(BasePart.SaveComponents.True, BasePart.CloseAfterSave.False).Dispose();
            }
            else
            {
                sheet = part.DrawingSheets.FindObject(SheetName);
                sheet.Open();
                Uf.Draw.SetDisplayState(2);
                WriteReadback(bundle, draftingComponents);
                var pdf = Path.Combine(bundle, SheetName + ".pdf");
                if (!File.Exists(pdf))
                    Export(bundle);
            }
            part.Close(BasePart.CloseWholeTree.True, BasePart.CloseModified.CloseModified, null);
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }

    static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }

    static void Collect(Component item, string bundle, string parent)
    {
        Part prototype = item.Prototype as Part;
        Require(prototype != null && !item.IsSuppressed, "Unresolved or suppressed occurrence " + item.DisplayName);
        string resolved = Path.GetFullPath(prototype.FullPath);
        Require(String.Equals(Path.GetDirectoryName(resolved), bundle, StringComparison.OrdinalIgnoreCase),
                "Dependency resolved outside the private bundle: " + resolved);
        string address = parent + "/" + item.DisplayName;
        components.Add(item);
        int solids = 0;
        foreach (Body original in prototype.Bodies)
        {
            if (!original.IsSolidBody)
                continue;
            Body occurrence = item.FindOccurrence(original) as Body;
            Require(occurrence != null, "Missing body occurrence " + address);
            bodies.Add(occurrence);
            ++solids;
        }
        occurrences.Add(new { path = address, file = Path.GetFileName(resolved), solid_count = solids });
        foreach (Component child in item.GetChildren())
            Collect(child, bundle, address);
    }

    static Point3d At(double x, double y)
    {
        return new Point3d(x, y, 0);
    }

    static void CreateDrawing()
    {
        Require(part.DrawingSheets.ToArray().Length == 0, "Source must be the original assembly with no drawing sheets.");
        Uf.Draw.SetDisplayState(1);
        Component rivets = Array.Find(part.ComponentAssembly.RootComponent.GetChildren(), c => c.DisplayName == "Rivets");
        Require(rivets != null, "Rivet subassembly is missing.");
        Part rivetPart = (Part)rivets.Prototype;
        Line crownWitness = MakeCrownWitness();
        DrawingSheetBuilder builder = part.DrawingSheets.DrawingSheetBuilder(null);
        try
        {
            builder.Option = DrawingSheetBuilder.SheetOption.CustomSize;
            builder.Units = DrawingSheetBuilder.SheetUnits.Metric;
            builder.Length = 420;
            builder.Height = 297;
            builder.Name = SheetName;
            builder.ProjectionAngle = DrawingSheetBuilder.SheetProjectionAngle.First;
            builder.ScaleNumerator = 2;
            builder.ScaleDenominator = 1;
            builder.AutoStartViewCreation = false;
            sheet = (DrawingSheet)builder.Commit();
        }
        finally { builder.Destroy(); }
        sheet.Open();
        Uf.Draw.SetDisplayState(2);

        // Looking from +X, screen-right +Y, up +Z.
        BaseView front = Base("FRONT", 151, 183, new Vector3d(1, 0, 0), new Vector3d(0, 1, 0), 2);
        DraftingView top = Projection("TOP", front, 151, 97);
        DraftingView right = Projection("RIGHT", front, 53, 183);
        BaseView iso = Base("ISO", 339, 224, new Vector3d(1, -1, 1), new Vector3d(1, 1, 0), 2);
        DraftingView section = Section(front, Circle(4, P(8.5, 0, 0), 0));
        DraftingView internals = Base("RIVETS", 66, 249, new Vector3d(1, 0, 0), new Vector3d(0, 1, 0), 3,
                                     rivetPart);
        foreach (Component child in part.ComponentAssembly.RootComponent.GetChildren())
        {
            bool draftingComponent;
            Uf.Draw.IsDraftingComponent(child.Tag, out draftingComponent);
            if (draftingComponent && child.Prototype == rivetPart)
                part.ComponentAssembly.ReplaceReferenceSetInOwners("KP08_DRAW_GEOMETRY", new[] {child});
        }
        internals.Update();
        PlaceIsometric(iso, section);
        foreach (DraftingView view in new DraftingView[] {front, top, right, iso, section, internals})
            LogView(view);

        chineseFont = part.Fonts.AddFont("chinesef", FontCollection.Type.Nx);
        Decorate();
        AddEngineering(front, top, right, crownWitness);
        List<SectionCurve> cuts = SectionCurves(section);
        AddRingDimensions(section, front, cuts);
        AddCallouts(section, cuts);
        AddRivetCallout(internals);
        part.DraftingViews.UpdateViews(DraftingViewCollection.ViewUpdateOption.All, sheet);
    }

    static void PlaceIsometric(BaseView iso, DraftingView section)
    {
        // Protect the A-A callout lane, projection note, caption and frame.
        double[] box = new double[4], cut = new double[4];
        Uf.Draw.AskViewBorders(iso.Tag, box);
        Uf.Draw.AskViewBorders(section.Tag, cut);
        Point3d origin = iso.GetDrawingReferencePoint();
        double[] safe = {cut[2]+14, 181, 408, 274};
        double dx = Math.Max(safe[0]-box[0], Math.Min(0, safe[2]-box[2]));
        double dy = Math.Max(safe[1]-box[1], Math.Min(0, safe[3]-box[3]));
        if (dx!=0 || dy!=0)
            iso.MoveView(At(origin.X+dx, origin.Y+dy));
        double[] moved = new double[4];
        Uf.Draw.AskViewBorders(iso.Tag, moved);
        Require(moved[0]>=safe[0]-.001 && moved[1]>=safe[1]-.001 &&
                moved[2]<=safe[2]+.001 && moved[3]<=safe[3]+.001, "No space for the isometric view.");
        Console.WriteLine("Isometric view translation (mm): {0}, {1}", dx, dy);
    }

    static BaseView Base(string name, double x, double y, Vector3d normal, Vector3d right, double scale,
                         Part modelPart = null)
    {
        BaseViewBuilder builder = part.DraftingViews.CreateBaseViewBuilder(null);
        try
        {
            ModelingView seed = null;
            foreach (ModelingView model in (modelPart ?? part).ModelingViews)
                if (model.Name.Equals("Top", StringComparison.OrdinalIgnoreCase))
                    seed = model;
            Require(seed != null, "NX modeling view TOP was not found.");
            if (modelPart != null)
            {
                builder.Style.ViewStyleBase.Part = modelPart;
                builder.Style.ViewStyleBase.PartName = modelPart.FullPath;
            }
            builder.SelectModelView.SelectedView = seed;
            OvtBuilder orientation = builder.Style.ViewStyleOrientation.Ovt;
            orientation.AssociativeOrientation = true;
            orientation.NormalDirection = part.Directions.CreateDirection(At(0, 0), normal, SmartObject.UpdateOption.WithinModeling);
            orientation.XDirection = part.Directions.CreateDirection(At(0, 0), right, SmartObject.UpdateOption.WithinModeling);
            builder.Scale.Numerator = scale;
            builder.Scale.Denominator = 1;
            ViewStyle(builder.Style);
            builder.Placement.Placement.SetValue(null, null, At(x, y));
            BaseView view = (BaseView)builder.Commit();
            view.SetName("KP08_" + name);
            view.Update();
            return view;
        }
        finally { builder.Destroy(); }
    }

    static DraftingView Projection(string name, DraftingView parent, double x, double y)
    {
        ProjectedViewBuilder builder = part.DraftingViews.CreateProjectedViewBuilder(null);
        try
        {
            builder.Parent.View.Value = parent;
            ViewStyle(builder.Style);
            builder.Placement.Placement.SetValue(null, null, At(x, y));
            DraftingView view = (DraftingView)builder.Commit();
            view.SetName("KP08_" + name);
            view.Update();
            return view;
        }
        finally { builder.Destroy(); }
    }

    static void ViewStyle(ViewStyleBuilder style)
    {
        style.ViewStyleGeneral.AutomaticUpdate = true;
        style.ViewStyleGeneral.Reference = false;
        style.ViewStyleGeneral.ExtractedEdges = NXOpen.Preferences.GeneralExtractedEdgesOption.Associative;
        style.ViewStyleGeneral.Centerlines = false;
        style.ViewStyleVisibleLines.VisibleWidth = NXOpen.Preferences.Width.Thick;
        style.ViewStyleVisibleLines.VisibleFont = NXOpen.Preferences.Font.Solid;
    }

    static void BlankModelDatums(Part model)
    {
        model.WCS.Visibility = false;
        foreach (CartesianCoordinateSystem csys in model.CoordinateSystems)
            csys.Blank();
        foreach (NXObject item in model.Datums)
        {
            DisplayableObject datum = item as DisplayableObject;
            if (datum != null)
                datum.Blank();
        }
        foreach (Point point in model.Points)
            point.Blank();
    }

    static void HideImportDatums()
    {
        const string name = "KP08_DRAW_GEOMETRY";
        BlankModelDatums(part);
        var prepared = new HashSet<Part>();
        for (int i = components.Count - 1; i >= 0; --i)
        {
            Component component = components[i];
            Part model = (Part)component.Prototype;
            if (prepared.Add(model))
            {
                var members = new List<NXObject>();
                foreach (Body body in model.Bodies)
                    if (body.IsSolidBody)
                        members.Add(body);
                if (model.ComponentAssembly.RootComponent != null)
                    members.AddRange(model.ComponentAssembly.RootComponent.GetChildren());
                ReferenceSet geometry = model.CreateReferenceSet();
                geometry.SetName(name);
                geometry.AddObjectsToReferenceSet(members.ToArray());
            }
            part.ComponentAssembly.ReplaceReferenceSetInOwners(name, new[] {component});
        }
    }

    static object LogView(DraftingView view)
    {
        double[] border = new double[4];
        Uf.Draw.AskViewBorders(view.Tag, border);
        Matrix3x3 m = view.Matrix;
        double scale;
        Tag scaleSource;
        Uf.Draw.AskViewScale(view.Tag, out scaleSource, out scale);
        var matrix = new[] {m.Xx, m.Xy, m.Xz, m.Yx, m.Yy, m.Yz, m.Zx, m.Zy, m.Zz};
        Console.WriteLine("{0} {1} {2} bounds {3} matrix {4}", view.Name, view.GetType().Name, scale,
                          String.Join(",", border), String.Join(",", matrix));
        return new { id = view.Name, nx_type = view.GetType().Name, scale,
                     bounds_mm = border, axes = matrix, out_of_date = view.IsOutOfDate,
                     journal_id = view.JournalIdentifier };
    }

    static void WriteReadback(string bundle, List<string> draftingComponents)
    {
        var views = new List<object>();
        foreach (DraftingView view in sheet.GetDraftingViews())
        {
            Require(!view.IsOutOfDate, "Stale drawing view after reopening: " + view.Name);
            views.Add(LogView(view));
        }
        var dimensions = ReadDimensions();
        var table = ReadBom();
        Require(views.Count == 6 && sheet.ProjectionAngle == DrawingSheet.ProjectionAngleType.FirstAngle,
                "Expected six first-angle drawing views.");
        foreach (string name in new[] {"KP08_TOP", "KP08_RIGHT"})
        {
            var projected = part.DraftingViews.FindObject(name) as ProjectedView;
            Require(projected != null, "Missing projected view " + name);
            var builder = part.DraftingViews.CreateProjectedViewBuilder(projected);
            try { Require(builder.Parent.View.Value.Name == "KP08_FRONT", "Invalid projection parent " + name); }
            finally { builder.Destroy(); }
        }
        var section = (DraftingView)part.DraftingViews.FindObject("KP08_SECTION_AA");
        var cut = ReadSection(section);
        DraftingView rivets = (DraftingView)part.DraftingViews.FindObject("KP08_RIVETS");
        Require(draftingComponents.Count == 1 && draftingComponents[0] == "Rivets.prt",
            "Unexpected source part for the rivet layout view.");
        var balloons = ReadCallouts(section, rivets);
        var report = new {
            root = part.FullPath, sheet = sheet.Name, projection = sheet.ProjectionAngle.ToString(),
            views, dimensions, table, cut, balloons, solid_count = bodies.Count, occurrences, draftingComponents
        };
        File.WriteAllText(Path.Combine(bundle, "nx-readback.json"),
                          new JavaScriptSerializer().Serialize(report), new UTF8Encoding(false));
    }

    static void Export(string bundle)
    {
        var pdf = part.PlotManager.CreatePrintPdfbuilder();
        try
        {
            pdf.Filename = Path.Combine(bundle, "KP08-01.pdf");
            pdf.SourceBuilder.SetSheets(new NXObject[] {sheet});
            pdf.Units = PrintPDFBuilder.UnitsOption.Metric;
            pdf.Size = PrintPDFBuilder.SizeOption.FullScale;
            pdf.Colors = PrintPDFBuilder.Color.BlackOnWhite;
            pdf.OutputText = PrintPDFBuilder.OutputTextOption.Text;
            pdf.Widths = PrintPDFBuilder.Width.CustomThreeWidths;
            WidthDefinition widths = pdf.CreateWidthDefinition();
            widths.Units = 0;
            widths.Use = 1;
            CustomWidth[] group = widths.GetCustomWidths();
            group[0].Width = 0.25;
            group[1].Width = 0.50;
            group[2].Width = 0.25;
            pdf.Commit();
        }
        finally { pdf.Destroy(); }
    }
}
