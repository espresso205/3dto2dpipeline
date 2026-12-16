using System;
using System.Collections.Generic;
using NXOpen;
using NXOpen.Annotations;
using NXOpen.Assemblies;
using NXOpen.Drawings;
using NXOpen.UF;
using NXOpen.Utilities;

internal static partial class Kp08Assembly
{
    sealed class SectionCurve
    {
        public Body Body;
        public Curve Curve;
    }

    static List<SectionCurve> SectionCurves(DraftingView view)
    {
        var result = new List<SectionCurve>();
        var visible = new HashSet<Tag>();
        foreach (DisplayableObject obj in view.AskVisibleObjects())
            visible.Add(obj.Tag);
        int count;
        Tag[] solids;
        Uf.Draw.AskSxsolidsOfSxview(view.Tag, UFDraw.SxlineLeg.SxlineLeg1, out count, out solids);
        foreach (Tag solid in solids)
        {
            Tag source;
            Uf.Draw.AskSolidOfSection(solid, out source);
            var body = (Body)NXObjectManager.Get(source);
            Tag[] cuts;
            Uf.Draw.AskSxedgesOfSxsolid(solid, out count, out cuts);
            foreach (Tag cut in cuts)
            {
                Tag tag;
                Uf.Draw.AskCurveOfSxedge(cut, out tag);
                if (tag == Tag.Null || !visible.Contains(tag))
                    continue;
                var curve = NXObjectManager.Get(tag) as Curve;
                if (curve != null)
                    result.Add(new SectionCurve {Body = body, Curve = curve});
            }
        }
        return result;
    }

    static SectionCurve FindCut(List<SectionCurve> cuts, string occurrence, Point3d first, Point3d last)
    {
        foreach (SectionCurve cut in cuts)
        {
            if (cut.Body.OwningComponent.DisplayName != occurrence || !(cut.Curve is Line))
                continue;
            Point3d a = Evaluate(cut.Curve, 0), b = Evaluate(cut.Curve, 1);
            if ((Distance(a, first) < ModelTolerance && Distance(b, last) < ModelTolerance) ||
                (Distance(b, first) < ModelTolerance && Distance(a, last) < ModelTolerance))
                return cut;
        }
        throw new InvalidOperationException("Missing visible section edge of " + occurrence + " at " + String.Join(",", ArrayOf(first)));
    }

    static UFDrf.Object CutEnd(SectionCurve cut, DraftingView view, Point3d point)
    {
        int index = Distance(Evaluate(cut.Curve, 0), point) < ModelTolerance ? 1 : 2;
        Require(Distance(Evaluate(cut.Curve, index - 1), point) < ModelTolerance, "Cut endpoint mismatch");
        return Witness(cut.Curve, view, UFDrf.AssocType.EndPoint, index);
    }

    static void AddRingDimensions(DraftingView section, DraftingView front, List<SectionCurve> cuts)
    {
        Point3d innerLeft = P(-3.5, 0, 5.7), innerRight = P(8.5, 0, 6);
        Point3d outerLeft = P(-3.5, 0, 10.7), outerRight = P(3.5, 0, 10.7);
        Linear("INNER_RING_WIDTH", false,
            CutEnd(FindCut(cuts, "Inner Ring001", P(-3.5, 0, 4), innerLeft), section, innerLeft),
            CutEnd(FindCut(cuts, "Inner Ring001", P(8.5, 0, 4), innerRight), section, innerRight),
            266, 245);
        Linear("OUTER_RING_WIDTH", false,
            CutEnd(FindCut(cuts, "Outer Ring001", P(-3.5, 0, 9.2), outerLeft), section, outerLeft),
            CutEnd(FindCut(cuts, "Outer Ring001", P(3.5, 0, 9.2), outerRight), section, outerRight),
            261, 228);
        Edge rim = Circle(6, P(8.5, 0, 0), 0);
        Require(rim.OwningComponent.DisplayName == "Inner Ring001", "The front collar rim belongs to the wrong occurrence");
        Diameter("COLLAR_DIA", front, rim, P(8.5, 4.242640687, 4.242640687), 186, 201, "");
    }

    static string GroupPath(Body body)
    {
        Component occurrence = body.OwningComponent;
        return "/" + occurrence.Parent.DisplayName + "/" + occurrence.DisplayName;
    }

    static readonly Dictionary<int, string> CalloutGroup = new Dictionary<int, string> {
        {1, "Case"}, {2, "Rings"}, {3, "Balls"}, {4, "Cages"}, {5, "Rivets"},
        {6, "Seals"}, {7, "Set screws"}
    };

    static void Balloon(int number, DraftingView view, SectionCurve target, double fraction, double x, double y)
    {
        string path = GroupPath(target.Body);
        Require(path.StartsWith("/" + CalloutGroup[number] + "/", StringComparison.Ordinal), "Incorrect balloon group " + number);
        var builder = part.Annotations.IdSymbols.CreateIdSymbolBuilder(null);
        try
        {
            builder.Type = IdSymbolBuilder.SymbolTypes.Circle;
            builder.Size = 7.0;
            builder.UpperText = number.ToString();
            builder.Style.LetteringStyle.GeneralTextFont = chineseFont;
            builder.Style.LetteringStyle.GeneralTextSize = 3.5;
            builder.Style.LetteringStyle.GeneralTextColor = part.Colors.Find(1);
            var leader = part.Annotations.CreateLeaderData();
            leader.Arrowhead = LeaderData.ArrowheadType.FilledArrow;
            leader.StubSize = 0;
            Point3d pick = Evaluate(target.Curve, fraction);
            leader.Leader.SetValue(target.Curve, view, pick);
            builder.Leader.Leaders.Append(leader);
            builder.Origin.Origin.SetValue(null, null, At(x, y));
            var symbol = (IdSymbol)builder.Commit();
            symbol.SetName("BOM_ITEM_" + number);
        }
        finally { builder.Destroy(); }
    }

    static void AddCallouts(DraftingView section, List<SectionCurve> cuts)
    {
        Balloon(1, section, FindCut(cuts, "Metal case", P(-6.5, 0, -13.5), P(-1.25, 0, -13.5)),
            .52, 237, 125);
        Balloon(2, section, FindCut(cuts, "Outer Ring001", P(3.5, 0, 9.2), P(3.5, 0, 10.7)),
            .70, 289, 215);
        SectionCurve ball = cuts.Find(c => c.Body.OwningComponent.DisplayName == "Ball 006" && c.Curve is Arc);
        Require(ball != null, "Missing visible Ball 006 section rim");
        Balloon(3, section, ball, .75, 289, 200);
        Balloon(4, section, FindCut(cuts, "Cage 001", P(0, 0, -8.5), P(.1, 0, -8.5)),
            .5, 305, 159);
        Balloon(6, section, FindCut(cuts, "Seal 001", P(3.5, 0, -6.2), P(3.5, 0, -8.8)),
            .55, 300, 173);
        Balloon(7, section, FindCut(cuts, "Body", P(7.5, 0, 4), P(7.5, 0, 7)),
            .72, 293, 186);
    }

    static SectionCurve RivetTarget(DraftingView view)
    {
        const double radius = .460977222864;
        Point3d center = P(-.25, 6.75726649304234, 3.25412807707492);
        Body source = bodies.Find(b => GroupPath(b) == "/Rivets/Rivet 001");
        Require(source != null, "Missing Rivet 001 occurrence.");
        bool sourceHasRim = false;
        foreach (Edge edge in source.GetEdges())
        {
            if (edge.SolidEdgeType != Edge.EdgeType.Circular)
                continue;
            IntPtr evaluator;
            Uf.Eval.Initialize(edge.Tag, out evaluator);
            try
            {
                UFEval.Arc rim;
                Uf.Eval.AskArc(evaluator, out rim);
                if (Distance(P(rim.center[0], rim.center[1], rim.center[2]), center) < ModelTolerance &&
                    Math.Abs(rim.radius - radius) < ModelTolerance)
                    sourceHasRim = true;
            }
            finally { Uf.Eval.Free(evaluator); }
        }
        Require(sourceHasRim, "Missing the model edge of the Rivet 001 head.");
        foreach (DisplayableObject obj in view.AskVisibleObjects())
        {
            var arc = obj as Arc;
            if (arc != null && Distance(arc.CenterPoint, center) < ModelTolerance &&
                Math.Abs(arc.Radius - radius) < ModelTolerance)
                return new SectionCurve {Body = source, Curve = arc};
        }
        throw new InvalidOperationException("No visible Rivet 001 head in the rivet view.");
    }

    static void AddRivetCallout(DraftingView view)
    {
        Balloon(5, view, RivetTarget(view), .38, 96, 269);
    }

    static List<object> ReadCallouts(DraftingView section, DraftingView rivets)
    {
        var report = new List<object>();
        var cuts = SectionCurves(section);
        SectionCurve rivet = RivetTarget(rivets);
        var seen = new HashSet<int>();
        foreach (IdSymbol symbol in part.Annotations.IdSymbols)
        {
            if (!symbol.Name.StartsWith("BOM_ITEM_", StringComparison.Ordinal))
                continue;
            var builder = part.Annotations.IdSymbols.CreateIdSymbolBuilder(symbol);
            try
            {
                int number = Int32.Parse(builder.UpperText);
                Require(symbol.Name == "BOM_ITEM_" + number && seen.Add(number), "Inconsistent balloon number");
                LeaderData[] leaders = builder.Leader.Leaders.GetContents();
                Require(leaders.Length == 1, "Expected one attached leader in " + symbol.Name);
                DisplayableObject attachment;
                View view;
                Point3d pick;
                leaders[0].Leader.GetValue(out attachment, out view, out pick);
                DraftingView expectedView = number == 5 ? rivets : section;
                Require(attachment != null && view != null && view.Tag == expectedView.Tag, "Unresolved leader in " + symbol.Name);
                SectionCurve cut = number == 5 && rivet.Curve.Tag == attachment.Tag ? rivet :
                    cuts.Find(c => c.Curve.Tag == attachment.Tag);
                Require(cut != null, "Balloon does not point at a visible section edge: " + symbol.Name);
                string path = GroupPath(cut.Body);
                Require(path.StartsWith("/" + CalloutGroup[number] + "/", StringComparison.Ordinal), "Unexpected leader component " + path);
                report.Add(new {id = symbol.Name, item = number, occurrence = path,
                    view = view.Name, attachment = attachment.JournalIdentifier, pick_mm = ArrayOf(pick)});
            }
            finally { builder.Destroy(); }
        }
        Require(seen.SetEquals(CalloutGroup.Keys), "Expected all seven BOM balloons.");
        return report;
    }

    static Point3d Evaluate(DisplayableObject curve, double fraction)
    {
        IntPtr eval;
        Uf.Eval.Initialize(curve.Tag, out eval);
        try
        {
            double[] limits = new double[2], xyz = new double[3];
            Uf.Eval.AskLimits(eval, limits);
            Uf.Eval.Evaluate(eval, 0, limits[0] + fraction * (limits[1] - limits[0]), xyz, new double[0]);
            return P(xyz[0], xyz[1], xyz[2]);
        }
        finally { Uf.Eval.Free(eval); }
    }

}
