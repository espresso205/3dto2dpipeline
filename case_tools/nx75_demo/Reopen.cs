// Read-only check of a relocated drawing and its local references, in a fresh process.
using System;
using System.IO;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using NXOpen;
using NXOpen.Assemblies;
using NXOpen.Annotations;
using NXOpen.Drawings;
using NXOpen.UF;

static class Reopen
{
    static List<object> members = new List<object>();
    static List<string> drawingReferences = new List<string>();
    static string folder;

    static void Inspect(Part part, Component instance, string address)
    {
        if (part == null || !part.IsFullyLoaded || part.PartUnits != BasePart.Units.Millimeters)
            throw new InvalidDataException("Missing or non-metric part " + address);
        string path = Path.GetFullPath(part.FullPath);
        if (!String.Equals(Path.GetDirectoryName(path), folder, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("External dependency " + path);
        int solids = 0;
        foreach (Body b in part.Bodies)
            if (b.IsSolidBody) solids++;
        members.Add(new { address, file = Path.GetFileName(path), solids });
        if (instance == null) return;
        int n = 0;
        foreach (Component c in instance.GetChildren()) {
            bool drafting;
            UFSession.GetUFSession().Draw.IsDraftingComponent(c.Tag, out drafting);
            if (drafting) {
                // NX adds a drawing-only instance when a view shows a subassembly.
                // Require a local part and record it independently of the product BOM.
                string reference = Path.GetFullPath(((Part)c.Prototype).FullPath);
                if (!String.Equals(Path.GetDirectoryName(reference), folder, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("External drafting reference " + reference);
                drawingReferences.Add(Path.GetFileName(reference));
                continue;
            }
            Inspect(c.Prototype as Part, c, address + "/" + (++n));
        }
    }

    static object ReadSheet(DrawingSheet sheet)
    {
        sheet.Open();
        List<object> views = new List<object>();
        UFDraw draw = UFSession.GetUFSession().Draw;
        foreach (DraftingView view in sheet.GetDraftingViews())
        {
            bool section;
            double[] box = new double[4];
            double scale;
            Tag source;
            draw.AskViewScale(view.Tag, out source, out scale);
            draw.AskViewBorders(view.Tag, box);
            draw.IsSxview(view.Tag, out section);
            int cuts = 0, hatches = 0;
            if (section)
            {
                Tag[] bodies;
                draw.AskSxsolidsOfSxview(view.Tag, UFDraw.SxlineLeg.SxlineLeg1, out cuts, out bodies);
                foreach (Tag b in bodies) {
                    Tag hatch;
                    draw.AskXhatchOfSxsolid(b, out hatch);
                    if (hatch != Tag.Null) hatches++;
                }
            }
            views.Add(new { name = view.Name, type = view.GetType().Name, scale,
                            bounds_mm = box, stale = view.IsOutOfDate, section, cuts, hatches });
        }
        return new { name = sheet.Name, size = new[] {sheet.Length, sheet.Height},
                     projection = sheet.ProjectionAngle.ToString(), views };
    }

    static object ReadDimension(Dimension d)
    {
        List<object> links = new List<object>();
        for (int i = 1; i <= d.NumberOfAssociativities; i++)
        {
            using (Associativity link = d.GetAssociativity(i))
                if (link.FirstObject != null)
                    links.Add(new { type = link.FirstObject.GetType().Name,
                                    id = link.FirstObject.JournalIdentifier,
                                    view = link.ObjectView == null ? null : link.ObjectView.Name });
        }
        string[] main, dual;
        d.GetDimensionText(out main, out dual);
        return new { name = d.Name, kind = d.GetType().Name, retained = d.IsRetained,
                     measured = d.ComputedSize, text = main, links };
    }

    public static int Main(string[] args)
    {
        Part part = null;
        try
        {
            folder = Path.GetDirectoryName(Path.GetFullPath(args[0]));
            Session session = Session.GetSession();
            LoadOptions options = session.Parts.LoadOptions;
            options.ComponentLoadMethod = LoadOptions.LoadMethod.FromDirectory;
            options.ComponentsToLoad = LoadOptions.LoadComponents.All;
            options.UsePartialLoading = false;
            options.UseLightweightRepresentations = false;
            options.AllowSubstitution = false;
            PartLoadStatus status;
            part = (Part)session.Parts.OpenBaseDisplay(args[0], out status);
            using (status)
                if (status.NumberUnloadedParts != 0)
                    throw new InvalidDataException(status.GetPartName(0) + ": " + status.GetStatusDescription(0));
            Inspect(part, part.ComponentAssembly.RootComponent, "/root");
            List<object> sheets = new List<object>(), dimensions = new List<object>();
            foreach (DrawingSheet sheet in part.DrawingSheets) sheets.Add(ReadSheet(sheet));
            foreach (Dimension d in part.Dimensions) dimensions.Add(ReadDimension(d));
            File.WriteAllText(args[1], new JavaScriptSerializer().Serialize(
                new { members, drawingReferences, sheets, dimensions }));
            return 0;
        }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
        finally
        {
            if (part != null)
                part.Close(BasePart.CloseWholeTree.True, BasePart.CloseModified.CloseModified, null);
        }
    }
}
