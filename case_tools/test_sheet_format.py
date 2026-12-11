import tempfile
import unittest
from pathlib import Path

import ezdxf

from case_tools.sheet_format import check_print_layout


DRAWING = Path(__file__).resolve().parents[1] / "cases/nema17-r03/public/Q01/drawing.dxf"


class PrintedDrawing(unittest.TestCase):
    def test_title_fields_on_both_print_layouts(self):
        report = check_print_layout(DRAWING)
        self.assertEqual([page["layout"] for page in report["pages"]], ["Q01-01", "Q01-02"])
        self.assertIn("贯通长圆槽", report["pages"][0]["fields"]["DESC_2"])
        self.assertIn("45°", report["pages"][1]["fields"]["DESC_2"])

    def test_correct_dimensions_with_loose_or_overflowing_description(self):
        with tempfile.TemporaryDirectory() as folder:
            for change in ("loose", "overflow"):
                with self.subTest(change=change):
                    doc = ezdxf.readfile(DRAWING)
                    m = doc.modelspace()
                    field = m.query('INSERT[name=="A4_TITLE_GRID"]').first.get_attrib("DESC_1")
                    if change == "loose":
                        m.add_text(field.dxf.text, dxfattribs={"insert": (20, 6), "height": 2.5})
                    else:
                        field.dxf.text = field.dxf.text * 5
                    path = Path(folder) / f"{change}.dxf"
                    doc.saveas(path)
                    with self.assertRaisesRegex(ValueError, "Loose text|outside its ruled cell"):
                        check_print_layout(path)
