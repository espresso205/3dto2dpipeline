using System;
using System.Collections.Generic;
using NXOpen;
using NXOpen.Annotations;
using NXOpen.UF;

internal static partial class Kp08Assembly
{
    const string BomName = "KP08_ASSEMBLY_BOM";
    static readonly string[,] BomContents = {
        {"件号", "名称", "数量", "备注"},
        {"1", "轴承座", "1", ""},
        {"2", "套圈组", "1", "内、外圈各 1"},
        {"3", "滚珠", "7", ""},
        {"4", "保持架半片", "2", ""},
        {"5", "铆钉", "7", ""},
        {"6", "密封件", "2", ""},
        {"7", "紧定螺钉", "2", ""},
    };

    static void SheetLine(string name, double x1, double y1, double x2, double y2, bool heavy)
    {
        Line line = part.Curves.CreateLine(At(x1, y1), At(x2, y2));
        line.SetName(name);
        line.Color = 1;
        line.LineWidth = heavy ? DisplayableObject.ObjectWidth.Thick : DisplayableObject.ObjectWidth.Thin;
        int dependent;
        string view;
        Uf.View.AskViewDependentStatus(line.Tag, out dependent, out view);
        if (dependent == 0)
            Uf.View.ConvertToView(sheet.View.Tag, line.Tag);
    }

    static void Label(string id, string text, double x, double y, double height)
    {
        DraftingNoteBuilder note = part.Annotations.CreateDraftingNoteBuilder(null);
        try
        {
            note.Text.TextBlock.SetText(new[] {text});
            note.Style.LetteringStyle.GeneralTextSize = height;
            note.Style.LetteringStyle.GeneralTextFont = chineseFont;
            note.Style.LetteringStyle.GeneralTextColor = part.Colors.Find(1);
            note.Style.LetteringStyle.GeneralTextAspectRatio = 1;
            note.Origin.Anchor = OriginBuilder.AlignmentPosition.TopLeft;
            note.Origin.Origin.SetValue(null, null, At(x, y));
            note.Commit().SetName(id);
        }
        finally { note.Destroy(); }
    }

    static void Decorate()
    {
        SheetLine("FRAME_BOTTOM", 25, 5, 415, 5, true);
        SheetLine("FRAME_RIGHT", 415, 5, 415, 292, true);
        SheetLine("FRAME_TOP", 415, 292, 25, 292, true);
        SheetLine("FRAME_LEFT", 25, 292, 25, 5, true);
        DrawTitleBlock();
        Label("PROJECTION", "第一角法", 347, 279.5, 3.5);
        Label("REVISION", "版次  B", 384, 279.5, 3.5);
        Label("SECTION_LABEL", "A-A", 256, 140, 3.5);
        Label("ISO_LABEL", "轴测图", 340, 179, 3.5);
        Label("INTERNAL_LABEL", "铆钉布置  3:1", 41, 221, 3.5);
        Label("BOM_TITLE", "装配明细", 282, 151.5, 3.5);
        Label("ASSEMBLY_NOTE", "座脚下部凹腔及安装接口见 KP08-02。", 32, 28, 3.5);
        Label("REVIEW_NOTE", "审阅用。紧定螺钉与内圈配合待确认。", 32, 39, 3.5);
        CreateBom();
    }

    static void DrawTitleBlock()
    {
        const double dx = -1.5, dy = 1.5;
        SheetLine("TITLE_BOTTOM", 275+dx, 10+dy, 410+dx, 10+dy, true);
        SheetLine("TITLE_RIGHT", 410+dx, 10+dy, 410+dx, 54+dy, true);
        SheetLine("TITLE_TOP", 275+dx, 54+dy, 410+dx, 54+dy, true);
        SheetLine("TITLE_LEFT", 275+dx, 10+dy, 275+dx, 54+dy, true);
        SheetLine("TITLE_MIDDLE", 275+dx, 35+dy, 410+dx, 35+dy, false);
        SheetLine("TITLE_LOW", 275+dx, 22+dy, 410+dx, 22+dy, false);
        SheetLine("TITLE_UPPER_ID", 364+dx, 35+dy, 364+dx, 54+dy, false);
        foreach (double x in new[] {307d, 340d, 374d})
            SheetLine("TITLE_GRID", x+dx, 10+dy, x+dx, 35+dy, false);
        Label("TITLE_KIND", "总装图", 280+dx, 51.5+dy, 3.5);
        Label("TITLE_PRODUCT", "KP08 带座轴承", 280+dx, 44.5+dy, 5);
        Label("TITLE_DRAWING_ID", "KP08-01", 370+dx, 47+dy, 4.5);
        Label("TITLE_SCALE", "比例  2:1", 280+dx, 31+dy, 3.5);
        Label("TITLE_FORMAT", "幅面  A3", 311+dx, 31+dy, 3.5);
        Label("TITLE_UNIT", "单位  mm", 344+dx, 31+dy, 3.5);
        Label("TITLE_PAGE", "页次 1/2", 378+dx, 31+dy, 3.5);
        Label("TITLE_DESIGNED", "设计", 280+dx, 18.5+dy, 3.5);
        Label("TITLE_REVIEW", "校核", 311+dx, 18.5+dy, 3.5);
        Label("TITLE_APPROVAL", "批准", 344+dx, 18.5+dy, 3.5);
        Label("TITLE_DATE", "日期留签", 378+dx, 18.5+dy, 3.5);
    }

    static void CreateBom()
    {
        UFTabnot tab = Uf.Tabnot;
        UFTabnot.SectionPrefs prefs;
        tab.AskDefaultSectionPrefs(out prefs);
        prefs.attach_point = (UFTabnot.AttachPoint)1;
        Tag table;
        tab.Create(ref prefs, new[] {282d, 142d, 0d}, out table);
        Uf.Obj.SetName(table, BomName);
        int nrows, ncols;
        tab.AskNmRows(table, out nrows);
        tab.AskNmColumns(table, out ncols);
        double[] widths = {16, 43, 16, 45};
        const double height = 7.6;
        while (nrows < BomContents.GetLength(0))
        {
            Tag row;
            tab.CreateRow(height, out row);
            tab.AddRow(table, row, -1);
            ++nrows;
        }
        while (ncols < widths.Length)
        {
            Tag column;
            tab.CreateColumn(widths[ncols], out column);
            tab.AddColumn(table, column, -1);
            ++ncols;
        }
        while (ncols > widths.Length)
        {
            Tag column;
            tab.AskNthColumn(table, --ncols, out column);
            tab.RemoveColumn(column);
            Uf.Obj.DeleteObject(column);
        }
        Require(nrows == BomContents.GetLength(0) && ncols == widths.Length, "Unexpected NX tabular note layout.");
        for (int r = 0; r < nrows; ++r)
        {
            Tag row;
            tab.AskNthRow(table, r, out row);
            tab.SetRowHeight(row, height);
            for (int c = 0; c < ncols; ++c)
            {
                Tag column, cell;
                tab.AskNthColumn(table, c, out column);
                if (r == 0)
                    tab.SetColumnWidth(column, widths[c]);
                tab.AskCellAtRowCol(row, column, out cell);
                UFTabnot.CellPrefs style;
                tab.AskCellPrefs(cell, out style);
                style.text_font = chineseFont;
                style.text_height = 3.5;
                style.text_aspect_ratio = 1;
                style.horiz_just = (UFTabnot.Just)1;
                style.vert_just = (UFTabnot.Just)1;
                style.text_color = 1;
                style.text_density = 1;
                style.is_a_formula = false;
                tab.SetCellPrefs(cell, ref style);
                tab.SetCellText(cell, BomContents[r, c]);
            }
        }
        tab.Update(table);
    }

    static List<string[]> ReadBom()
    {
        Tag table = Tag.Null;
        Uf.Obj.CycleByName(BomName, ref table);
        Require(table != Tag.Null, "Native BOM was not found after reopening.");
        int rows, columns;
        Uf.Tabnot.AskNmRows(table, out rows);
        Uf.Tabnot.AskNmColumns(table, out columns);
        Require(rows == BomContents.GetLength(0) && columns == BomContents.GetLength(1), "Native BOM size changed.");
        var contents = new List<string[]>();
        for (int r = 0; r < rows; ++r)
        {
            Tag row;
            Uf.Tabnot.AskNthRow(table, r, out row);
            var texts = new string[columns];
            for (int c = 0; c < columns; ++c)
            {
                Tag col, cell;
                Uf.Tabnot.AskNthColumn(table, c, out col);
                Uf.Tabnot.AskCellAtRowCol(row, col, out cell);
                Uf.Tabnot.AskCellText(cell, out texts[c]);
                Require((texts[c] ?? "") == BomContents[r, c], "Native BOM text changed after reopening.");
            }
            contents.Add(texts);
        }
        return contents;
    }
}
