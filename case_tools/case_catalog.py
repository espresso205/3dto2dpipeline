"""Refresh the four private NEMA-17 review artifacts using freshly measured STEP geometry."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import ezdxf

from .model import measure
from .upstream_review import APPID, review


ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "docs/sample/nema17.step"
LEGACY = ROOT / "docs/sample/nema17-review.dxf"
OUTLINE = "01_THICK_SOLID"


def build_catalog(source, revision="02"):
    _, f = measure(source)
    bolts, bore, slots = f["bolt_centers"], f["bore"], f["slot_centers"]
    (by, bz), (by1, bz1) = bolts[0], bolts[-1]
    (sx, sy), (sx1, sy1) = slots[0], slots[-1]
    (wx, wz), (wx1, wz1) = f["web_centers"]
    sr, br = f["slot_r"], f["bolt_d"] / 2
    faces = f["feature_faces"]
    corner = [f["corner_leg"] + f["corner_r"] * (math.sqrt(2)-1), f["width"] - f["corner_r"]]

    def landmark(kind, radius, center):
        return {"type": kind, "layer": OUTLINE, "radius": radius, "local_center": center}

    views = {"motor": landmark("CIRCLE", br, bolts[0]), "base": landmark("ARC", sr, slots[0]),
             "side": landmark("ARC", f["outer_r"], f["outer_center"]),
             "section": landmark("ARC", f["inner_r"], f["inner_center"])}
    rows = []

    def linear(id_, group, view, axis, lo, hi):
        rows.append(dict(id=id_, feature=group, view=view, dimtype=0, axis=axis,
                         range_mm=[lo, hi], expected_mm=hi-lo, tolerance_mm=.01))

    def target(kind, center, radius, **extra):
        return dict(type=kind, layer=OUTLINE, center=center, radius=radius, **extra)

    def radial(id_, group, view, center, radius, template, targets=None, *, diameter=False):
        rows.append(dict(id=id_, feature=group, view=view, dimtype=3 if diameter else 4,
                         center_mm=center, expected_mm=radius*(2 if diameter else 1), tolerance_mm=.01,
                         display_template=template, outline_targets=targets or [target("ARC", center, radius)]))

    linear("width", "envelope", "motor", 0, 0, f["width"])
    linear("height", "envelope", "motor", 1, 0, f["height"])
    linear("depth", "envelope", "base", 0, 0, f["depth"])
    linear("bolt_y0", "mount_holes", "motor", 0, 0, by)
    linear("bolt_z0", "mount_holes", "motor", 1, 0, bz)
    linear("bolt_pitch_y", "mount_holes", "motor", 0, by, by1)
    linear("bolt_pitch_z", "mount_holes", "motor", 1, bz, bz1)
    radial("bolt_d", "mount_holes", "motor", bolts[-1], br, f"{len(bolts)}x Ø{{value}} THRU",
           [target("CIRCLE", p, br) for p in bolts], diameter=True)
    linear("bore_y", "main_bore", "motor", 0, 0, bore[0])
    linear("bore_z", "main_bore", "motor", 1, 0, bore[1])
    radial("bore_d", "main_bore", "motor", bore, f["bore_d"]/2, "Ø{value} THRU",
           [target("CIRCLE", bore, f["bore_d"]/2)], diameter=True)
    linear("slot_x0", "slots", "base", 0, 0, sx)
    linear("slot_y0", "slots", "base", 1, 0, sy)
    linear("slot_pitch_x", "slots", "base", 0, sx, sx1)
    linear("slot_pitch_y", "slots", "base", 1, sy, sy1)
    linear("slot_width", "slots", "base", 1, sy1-sr, sy1+sr)
    rows[-1]["required_note"] = "Two equal through-slots"
    rows[-1]["outline_layer"] = OUTLINE
    rows[-1]["slot_flanks"] = [[[sx,y+dy],[sx1,y+dy]] for y in (sy,sy1) for dy in (-sr,sr)]
    radial("slot_end_r", "slots", "base", [sx,sy1], sr, f"{len(slots)}x R{{value}}",
           [target("ARC", p, sr, angles=[90,270] if p[0] == sx else [270,90]) for p in slots])
    linear("web_lower_x", "webs", "side", 0, 0, wx)
    linear("web_lower_z", "webs", "side", 1, 0, wz)
    linear("web_upper_x_delta", "webs", "side", 0, wx, wx1)
    linear("web_upper_z", "webs", "side", 1, 0, wz1)
    radial("web_blend_r", "webs", "side", [wx1,wz1], f["web_r"], "4x R{value}")
    linear("web_t", "webs", "base", 1, 0, f["web_t"])
    linear("base_t", "root", "section", 1, 0, f["base_t"])
    linear("upright_t", "root", "section", 0, f["depth"]-f["plate_t"], f["depth"])
    for key in ("inner", "outer"):
        radial(key+"_r", "root", "section", f[key+"_center"], f[key+"_r"], "R{value}")
    linear("chamfer_leg", "chamfers", "base", 0, 0, f["corner_leg"])
    radial("corner_r", "corner_blends", "base", corner, f["corner_r"],
           f"{len(faces['corner_blends'])}x R{{value}}")
    anchors = {"bolt_pitch_y": [[by,bz],[by1,bz]], "bolt_pitch_z": [[by,bz],[by,bz1]],
               "bolt_y0": [bolts[0]], "bolt_z0": [bolts[0]], "bore_y": [bore], "bore_z": [bore],
               "slot_pitch_x": [[sx,sy],[sx1,sy]], "slot_pitch_y": [[sx,sy],[sx,sy1]],
               "slot_x0": [slots[0]], "slot_y0": [slots[0]], "slot_width": [[sx1,sy1-sr],[sx1,sy1+sr]]}
    for row in rows:
        if row["id"] in anchors:
            row["anchor_points_mm"] = anchors[row["id"]]
    # Original X-Z profile above X-Y base. Bind anonymous dimensions only in
    # these exact bytes, then recheck both definition points, geometry and text.
    legacy = {
        "204": dict(id="depth", view="X-Z side", angle=0, endpoints=[[158,189.5,0],[208,189.5,0]]),
        "20E": dict(id="height", view="X-Z side", angle=90, endpoints=[[158,189.5,0],[158,239.5,0]]),
        "218": dict(id="width", view="X-Y base", angle=90, endpoints=[[158,115.5,0],[158,165.5,0]]),
    }
    if revision == "03":
        templates = {"bolt_d": "4×Ø{value} 通孔", "bore_d": "Ø{value} 通孔",
                     "slot_end_r": "4×R{value}", "web_blend_r": "4×R{value}", "corner_r": "8×R{value}"}
        for row in rows:
            if row["id"] in templates:
                row["display_template"] = templates[row["id"]]
            if row["id"] == "slot_width":
                row["required_note"] = "底板设两处等宽贯通长圆槽，槽端以圆心定位"
    return {"model_sha256": f["source_sha256"], "source": "case_tools.model.measure(source)",
            "units": "mm", "all_dimension_entities_required": True,
            "feature_faces": faces, "views": views, "dimensions": rows,
            "legacy_drawings": {"a631b02892427f36567f75c09ef5f8093d6036d86835f62e907cbe253a2e43ff": legacy}}


def negative_checks(drawing, catalog, upstream, model):
    cases = [
        ("delete_dimension", "slot_pitch_x", "missing_id"),
        ("wrong_count", "bolt_d", "display_template_mismatch"),
        ("wrong_visible_value", "bore_d", "display_value_mismatch"),
        ("wrong_measured_span", "width", "dimension_geometry_mismatch"),
        ("translated_datum", "bolt_pitch_y", "dimension_range_mismatch"),
        ("wrong_slot_outline", "slot_end_r", "projected_arc_missing"),
        ("remove_through", "slot_width", "required_note_missing"),
    ]
    checks = []
    with tempfile.TemporaryDirectory() as folder:
        for change, identifier, reason in cases:
            doc = ezdxf.readfile(drawing)
            entities = doc.modelspace()
            dim = next(e for e in entities.query("DIMENSION") if e.get_xdata(APPID)[0].value == identifier)
            if change == "delete_dimension":
                entities.delete_entity(dim)
            elif change in ("wrong_count", "wrong_visible_value"):
                picture = dim.get_geometry_block().query("TEXT MTEXT").first
                if change == "wrong_count":
                    picture.dxf.text = picture.dxf.text.replace("4", "2", 1)
                else:
                    picture.dxf.text = picture.dxf.text.replace("22.5", "25", 1)
            elif change == "wrong_measured_span":
                dim.dxf.defpoint3 += (1,0,0)
            elif change == "translated_datum":
                dim.dxf.defpoint2 += (1,0,0)
                dim.dxf.defpoint3 += (1,0,0)
            elif change == "wrong_slot_outline":
                arc = next(e for e in entities.query("ARC") if abs(e.dxf.radius - catalog["views"]["base"]["radius"]) < 1e-6)
                arc.dxf.end_angle -= 10
            else:
                title_notes = [ref.get_attrib("DESC_2") for ref in entities.query('INSERT[name=="A4_TITLE_GRID"]')]
                if title_notes:
                    note = next(e for e in title_notes if "贯通长圆槽" in e.dxf.text)
                    note.dxf.text = note.dxf.text.replace("贯通", "")
                else:
                    note = next(e for e in entities.query("TEXT") if "two equal through-slots" in e.plain_text().lower())
                    note.dxf.text = "Two equal slots."
            path = Path(folder) / (change + ".dxf")
            doc.saveas(path)
            report = review(dxf=path, model=model, upstream=upstream, catalog=catalog)
            item = next(i for i in report["items"] if i["id"] == identifier)
            checks.append({"mutation": change, "id": identifier, "expected_issue": reason, "issues": item["issues"],
                           "dxf_sha256": report["dxf_sha256"], "covered": report["coverage"]["covered_information_items"],
                           "detected": not report["dimensions_verified"] and reason in item["issues"]})
    return checks


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--upstream", type=Path, default=os.environ.get("CAD_DRAFTING_UPSTREAM"))
    p.add_argument("--source", type=Path, default=MODEL)
    p.add_argument("--revision", choices=("02", "03"), default="03")
    p.add_argument("--drawing", type=Path)
    p.add_argument("--output-dir", type=Path)
    args = p.parse_args()
    if args.upstream is None:
        p.error("Set --upstream or CAD_DRAFTING_UPSTREAM")
    folder = ROOT / "cases" / ("nema17-r" + args.revision)
    args.drawing = args.drawing or folder / "public/Q01/drawing.dxf"
    args.output_dir = args.output_dir or folder / "evidence"
    catalog = build_catalog(args.source, args.revision)
    kwargs = dict(model=args.source, upstream=args.upstream, catalog=catalog)
    with tempfile.TemporaryDirectory() as folder:
        frozen = Path(folder) / args.drawing.name
        frozen.write_bytes(args.drawing.read_bytes())
        current = review(dxf=frozen, **kwargs)
        checks = negative_checks(frozen, catalog, args.upstream, args.source) if current["dimensions_verified"] else []
    old = review(dxf=LEGACY, **kwargs)
    before = {i["id"] for i in old["items"] if not i["issues"]}
    after = {i["id"] for i in current["items"] if not i["issues"]}
    current["comparison_to_legacy"] = {"legacy_dxf_sha256": old["dxf_sha256"],
                                        "preexisting": sorted(before & after), "newly_verified": sorted(after-before)}
    passed = bool(checks) and all(c["detected"] for c in checks)
    negative = {"source_dxf_sha256": current["dxf_sha256"], "model_sha256": catalog["model_sha256"],
                "canonical_catalog_sha256": current["canonical_catalog_sha256"],
                "upstream_commit": current["upstream_commit"], "all_detected": passed, "checks": checks}
    if not checks:
        negative["reason"] = "Corrected baseline must pass before injecting isolated defects"
    results = {"catalog": catalog, "drawing-review": current, "legacy-review": old, "negative-checks": negative}
    if hashlib.sha256(args.drawing.read_bytes()).hexdigest() != current["dxf_sha256"]:
        raise ValueError("Delivered drawing changed during review; rerun the refresh")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, result in results.items():
        (args.output_dir / (name+".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2,
                                                                  allow_nan=False)+"\n", encoding="utf-8")
    print(f"Corrected {current['coverage']['covered_information_items']}/{len(catalog['dimensions'])}, "
          f"legacy {old['coverage']['covered_information_items']}, mutations {sum(c['detected'] for c in checks)}/{len(checks)}")
    return 0 if current["dimensions_verified"] and before == {"width","depth","height"} and passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
