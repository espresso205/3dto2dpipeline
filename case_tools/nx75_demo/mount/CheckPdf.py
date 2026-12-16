"""Check the exported KP08-02 PDF with the supplied UG 7.5 paper gate."""

import argparse
import json
import sys
from pathlib import Path

import pymupdf

sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument(
        "--kit",
        type=Path,
        default=Path(__file__).resolve().parents[3] / ".pipeline/nx75/gb",
    )
    parser.add_argument("--report", type=Path)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.kit / "scripts"))
    from paper_gate import inspect_page

    sheet = {
        "width_mm": 420,
        "height_mm": 297,
        "frame": {"margins_mm": {"left": 25, "top": 5, "right": 5, "bottom": 5}},
        "line_group_mm": [0.50, 0.25],
        "frame_clearance_mm": 5.1,
    }
    with pymupdf.open(args.pdf) as doc:
        if len(doc) != 1:
            raise SystemExit("KP08-02 PDF must contain one landscape A3 page.")
        page = doc[0]
        report = inspect_page(page, sheet)
        if (
            report["text_mode"] != "outlined_with_hidden_search_text"
            or report["images"]
        ):
            raise SystemExit(
                "Expected NX vector outlines with hidden text and zero raster images."
            )
        extracted = [line.strip() for line in page.get_text().splitlines()]
        expected = (
            "KP08-02",
            "42.4",
            "8.3",
            "1.3",
            "2.7",
            "2.3",
            "5:1",
            "13",
            "4X 2",
            "45",
            "22",
            "1.5",
            "10.4",
            "2.4",
            "0.4",
            "D-D",
            "2.9",
        )
        for text in expected:
            if text not in extracted:
                raise SystemExit(f"Missing search text: {text!r}")
        if extracted.count("1.3") < 2:
            raise SystemExit(
                "Expected two 1.3 dimensions for the recess offset and side slot base margin."
            )
        if args.preview:
            page.get_pixmap(dpi=135, alpha=False).save(args.preview)

    payload = json.dumps(report, indent=2)
    if args.report:
        args.report.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
