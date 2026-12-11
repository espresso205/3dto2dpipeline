"""Audit modelspace DXF annotations against a private, STEP-bound measurement catalog.

Catalog example (JSON): {"model_sha256":"...", "dimensions":[
  {"id":"mount_pitch_x","feature":"Motor hole pattern","view":"front",
   "expected_mm":31,"tolerance_mm":0.02,"display_template":"{value}"}]}
Tag exactly one DIMENSION, TEXT or MTEXT per id with a group-1000 string in
R02_DIM XDATA. Only that first string identifies the annotation. The optional
template is literal except for one {value}; e.g. "4X Ø{value} THRU". Linear
and radial DIMENSIONs in scaled views may specify model_mm_per_dxf_unit.

Run --help for CLI options. Exit 0 = all catalog dimensions verified,
1 = DXF discrepancies, 2 = invalid inputs / unavailable engine.
"""
import argparse
from collections import defaultdict
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

import ezdxf


REVISION = "ecefef624e5a334ba2a4296f49c05bb906a7c4d4"
ENGINE = "skills/nx-enterprise-drafting/scripts/drafting_review.py"
ENGINE_SHA256 = "de4da03e0141d1462d0a2d2f07d9429d476a902396689d76563fc5f23cc636f2"
APPID = "R02_DIM"


@lru_cache(maxsize=4)
def _coverage_engine(repository):
    # Read only the committed object. A dirty, bare or no-checkout repo works.
    cmd = ["git", "--no-replace-objects", "--no-optional-locks", "-C", str(repository)]
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")

    def git(*args):
        result = subprocess.run(cmd + list(args), capture_output=True, env=env)
        if result.returncode:
            raise ValueError("Cannot read pinned upstream: " + result.stderr.decode(errors="replace").strip())
        return result.stdout

    if git("rev-parse", "--verify", REVISION + "^{commit}").decode().strip() != REVISION:
        raise ValueError("Upstream commit mismatch")
    source = git("cat-file", "blob", REVISION + ":" + ENGINE)
    if hashlib.sha256(source).hexdigest() != ENGINE_SHA256:
        raise ValueError("Upstream engine digest mismatch")
    with tempfile.TemporaryDirectory() as folder:
        module = Path(folder) / "drafting_review.py"
        module.write_bytes(source)
        return runpy.run_path(str(module))["audit_coverage"]


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _normalized(text):
    return " ".join(re.sub(r"%%c", "Ø", text, flags=re.I).replace("⌀", "Ø").split())


def _validate_rows(catalog):
    rows = catalog.get("dimensions")
    if not isinstance(rows, list) or not rows:
        raise ValueError("dimensions must be a nonempty list")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Each dimension must be an object")
        for key in ("id", "feature"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError("Expected nonempty dimension " + key)
        if row["id"] in seen:
            raise ValueError("Duplicate dimension id: " + row["id"])
        seen.add(row["id"])
        for key, default in [("expected_mm", None), ("tolerance_mm", .02), ("model_mm_per_dxf_unit", 1)]:
            value = row.get(key, default)
            if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
                raise ValueError("Expected nonnegative finite " + key)
        if row.get("model_mm_per_dxf_unit", 1) == 0:
            raise ValueError("View scale must be positive")
        template = row.get("display_template", "{value}")
        if not isinstance(template, str) or template.count("{value}") != 1:
            raise ValueError("display_template requires one {value} placeholder")
    return rows


def _visible(entity):
    layer = entity.doc.layers.get(entity.dxf.layer)
    return not (entity.dxf.get("invisible", 0) or layer.is_off() or layer.is_frozen())


def _landmarks(doc, views):
    """Register each 1:1 orthographic view using visible projected outlines."""
    curves = [e for e in doc.modelspace().query("CIRCLE ARC") if _visible(e)]
    origins = {}
    for name, spec in views.items():
        candidates = [e for e in curves if e.dxftype() == spec["type"]
                      and e.dxf.layer == spec["layer"] and abs(e.dxf.radius - spec["radius"]) < 1e-5]
        if candidates:
            # Cluster equal X (STEP projection may differ in the last decimal).
            first = min(candidates, key=lambda e: (round(e.dxf.center.x, 5), round(e.dxf.center.y, 5)))
            origins[name] = [first.dxf.center[i] - spec["local_center"][i] for i in range(2)]
    return origins, curves


def _check_projection(row, entity, item, origins, curves):
    issues = item["issues"]
    origin = origins.get(row["view"])
    if origin is None:
        issues.append("view_landmark_missing")
        return
    if entity.dxftype() != "DIMENSION" or entity.dimtype != row["dimtype"]:
        issues.append("wrong_dimension_type")
        return
    tol = row["tolerance_mm"]
    if "range_mm" in row:
        axis = row["axis"]
        angle = math.radians(entity.dxf.get("angle", 0) - axis * 90)
        if abs(math.sin(angle)) > 1e-6:
            issues.append("wrong_dimension_axis")
        points = [entity.dxf.defpoint2, entity.dxf.defpoint3]
        actual = sorted(p[axis] - origin[axis] for p in points)
        item["range_mm"] = actual
        if any(abs(a-b) > tol for a,b in zip(actual, row["range_mm"])):
            issues.append("dimension_range_mismatch")
        anchors = [[p.x-origin[0], p.y-origin[1]] for p in points]
        if any(not any(math.dist(p, wanted) < tol for p in anchors)
               for wanted in row.get("anchor_points_mm", [])):
            issues.append("extension_anchor_mismatch")
    else:
        center = entity.dxf.defpoint
        if entity.dimtype == 3:
            center = center.lerp(entity.dxf.defpoint4)
        item["center_local_mm"] = [center[i] - origin[i] for i in range(2)]
        if math.dist(item["center_local_mm"], row["center_mm"]) > tol:
            issues.append("radial_anchor_mismatch")
    # Resolve the entire bore/slot group against projected outlines. The
    # definition points of a DIMENSION alone do not prove its target exists.
    matches = []
    for target in row.get("outline_targets", []):
        ex, ey = [origin[i] + target["center"][i] for i in range(2)]
        found = [e for e in curves if e.dxftype() == target["type"] and e.dxf.layer == target["layer"]
                 and math.hypot(e.dxf.center.x-ex, e.dxf.center.y-ey) < tol
                 and abs(e.dxf.radius - target["radius"]) < tol]
        if "angles" in target:
            found = [e for e in found if all(abs((a-b+180) % 360-180) < .01 for a,b in
                     zip((e.dxf.start_angle,e.dxf.end_angle), target["angles"]))]
        if len(found) != 1:
            issues.append("projected_" + target["type"].lower() + "_missing")
        else:
            matches.append(found[0].dxf.handle)
            if (entity.dimtype == 4 and math.dist(row["center_mm"], target["center"]) < tol):
                arc = found[0]
                angle = (entity.dxf.defpoint4 - entity.dxf.defpoint).angle_deg
                sweep = (arc.dxf.end_angle - arc.dxf.start_angle) % 360
                offset = (angle - arc.dxf.start_angle) % 360
                if sweep + .01 < offset < 359.99:
                    issues.append("radius_arrow_outside_arc")
    if row.get("outline_targets"):
        item["outline_handles"] = matches
    if "slot_flanks" in row:
        lines = [e for e in entity.doc.modelspace().query("LINE")
                 if e.dxf.layer == row["outline_layer"] and _visible(e)]
        flanks = []
        for a, b in row["slot_flanks"]:
            start, end = ([origin[i] + p[i] for i in range(2)] for p in (a,b))
            found = []
            for line in lines:
                p, q = line.dxf.start.vec2, line.dxf.end.vec2
                if any(math.dist(u,start) < tol and math.dist(v,end) < tol for u,v in [(p,q),(q,p)]):
                    found.append(line.dxf.handle)
            if len(found) != 1:
                issues.append("slot_flank_missing")
            flanks.extend(found)
        item["slot_flank_handles"] = flanks


def _inspect(row, matches):
    expected = row["expected_mm"]
    tolerance = row.get("tolerance_mm", .02)
    issues = []
    item = {"id": row["id"], "feature": row["feature"], "expected_mm": expected,
            "tolerance_mm": tolerance, "handles": [e.dxf.handle for e in matches], "issues": issues}
    if len(matches) != 1:
        issues.append("duplicate_id" if matches else "missing_id")
        return item
    entity = matches[0]
    kind = entity.dxftype()
    item["entity_type"] = kind
    if not _visible(entity):
        issues.append("annotation_hidden")
    if kind == "DIMENSION":
        if entity.dimtype not in (0, 1, 3, 4):
            issues.append("unsupported_dimension_type")
            return item
        measured = entity.get_measurement() * row.get("model_mm_per_dxf_unit", 1)
        if not math.isfinite(measured):
            issues.append("nonfinite_dimension_geometry")
            return item
        item["geometry_mm"] = measured
        if abs(measured - expected) > tolerance:
            issues.append("dimension_geometry_mismatch")
        block = entity.get_geometry_block()
        texts = [e.plain_text() for e in block.query("TEXT MTEXT") if _visible(e)] if block else []
        if len(texts) != 1:
            issues.append("missing_or_ambiguous_dimension_picture_text")
            return item
        display = texts[0]
        override = entity.dxf.get("text", "")
        if override not in ("", "<>"):
            pattern = re.escape(_normalized(override)).replace("<>", r"(?:Ø|R)?[0-9]+(?:\.[0-9]+)?")
            if re.fullmatch(pattern, _normalized(display)) is None:
                issues.append("dimension_override_differs_from_picture")
    elif kind in ("TEXT", "MTEXT"):
        display = entity.plain_text()
    else:
        issues.append("unsupported_annotation_entity")
        return item
    item["display_text"] = display
    prefix, suffix = _normalized(row.get("display_template", "{value}")).split("{value}")
    pattern = re.escape(prefix) + r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+))" + re.escape(suffix)
    match = re.fullmatch(pattern, _normalized(display))
    if match is None:
        issues.append("display_template_mismatch")
    else:
        value = float(match[1])
        if not math.isfinite(value) or abs(value - expected) > tolerance:
            issues.append("display_value_mismatch")
        if math.isfinite(value):
            item["displayed_mm"] = value
    return item


def review(*, dxf, catalog, model, upstream):
    """Return a JSON-ready report. catalog may be a dict or a JSON filename."""
    dxf, model = Path(dxf), Path(model)
    if not isinstance(catalog, dict):
        catalog = json.loads(Path(catalog).read_text(encoding="utf-8-sig"))
    if not isinstance(catalog, dict) or catalog.get("model_sha256") != _sha(model):
        raise ValueError("Catalog model_sha256 differs from source model")
    rows = _validate_rows(catalog)
    audit_coverage = _coverage_engine(Path(upstream).resolve())
    drawing_sha = _sha(dxf)
    doc = ezdxf.readfile(dxf)
    if _sha(dxf) != drawing_sha:
        raise ValueError("Drawing changed while reading")
    if doc.units != 4:
        raise ValueError("DXF requires millimetre units ($INSUNITS=4)")
    by_id = defaultdict(list)
    origins, curves = _landmarks(doc, catalog.get("views", {}))
    notes = [_normalized(e.plain_text()) for e in doc.modelspace().query("TEXT MTEXT") if _visible(e)]
    for ref in doc.modelspace().query('INSERT[name=="A4_TITLE_GRID"]'):
        if _visible(ref):
            notes.extend(_normalized(a.dxf.text) for a in ref.attribs
                         if a.dxf.tag in ("DESC_1", "DESC_2") and _visible(a) and not a.is_invisible)
    legacy_bindings = catalog.get("legacy_drawings", {}).get(drawing_sha, {})
    tagged = 0
    for entity in doc.modelspace():
        if entity.has_xdata(APPID):
            identifier = next((t.value for t in entity.get_xdata(APPID) if t.code == 1000), None)
            if not identifier:
                raise ValueError("Missing R02_DIM id on " + entity.dxf.handle)
            by_id[identifier].append(entity)
            tagged += 1
        elif entity.dxf.handle in legacy_bindings and entity.dxftype() == "DIMENSION":
            binding = legacy_bindings[entity.dxf.handle]
            if (entity.dimtype == 0 and abs(entity.dxf.angle - binding["angle"]) < 1e-5
                    and all(math.dist(p, q) < 1e-5 for p, q in zip(
                        [entity.dxf.defpoint2, entity.dxf.defpoint3], binding["endpoints"]))):
                by_id[binding["id"]].append(entity)
    items = []
    features = {}
    mappings = []
    for row in rows:
        identifier, feature = row["id"], row["feature"]
        item = _inspect(row, by_id.get(identifier, []))
        if len(item["handles"]) == 1 and item["handles"][0] in legacy_bindings:
            item["binding"] = "frozen_legacy_handle_and_endpoints"
            item["legacy_geometry"] = legacy_bindings[item["handles"][0]]
        elif len(item["handles"]) == 1 and "dimtype" in row:
            _check_projection(row, by_id[identifier][0], item, origins, curves)
        if "required_note" in row and not any(row["required_note"].casefold() in
                [s.strip().casefold() for s in re.split(r"[.。]", t)] for t in notes):
            item["issues"].append("required_note_missing")
        items.append(item)
        # Count the requested dimensions per feature/view. This catalog does
        # not establish a complete inventory of all manufacturing requirements.
        view = row.get("view", "unspecified")
        key = (feature, view)
        if key not in features:
            group_id = json.dumps(key, ensure_ascii=False)
            features[key] = {"id": group_id, "geometry_ref": group_id, "view": view,
                             "kind": "catalog_dimension_group", "critical": True, "required": []}
        group = features[key]
        group["required"].append(identifier)
        if not item["issues"]:
            mappings.append({"feature_id": group["id"], "aspect": identifier, "method": "dimension",
                             "state": "verified", "annotation_ids": item["handles"],
                             "evidence": f"DXF {drawing_sha} #{item['handles'][0]}: {item['display_text']}"})
    coverage = audit_coverage({"schema": "nx-drafting.information-coverage/1", "drawing_id": dxf.name,
                               "model_sha256": catalog["model_sha256"], "inventory_review": {"status": "pending"},
                               "features": list(features.values()), "mappings": mappings})
    unknown = sorted(by_id.keys() - {row["id"] for row in rows})
    unbound = [e.dxf.handle for e in doc.modelspace().query("DIMENSION")
               if not e.has_xdata(APPID) and e.dxf.handle not in legacy_bindings]
    verified = (coverage["covered_information_items"] == len(rows) and not unknown
                and not (unbound and catalog.get("all_dimension_entities_required")))
    catalog_bytes = json.dumps(catalog, sort_keys=True, ensure_ascii=False, allow_nan=False,
                               separators=(",", ":")).encode()
    return {"dimensions_verified": verified, "items": items, "unexpected_ids": unknown,
            "canonical_catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
            "coverage": coverage, "tagged_entity_count": tagged, "unbound_dimension_handles": unbound,
            "view_origins_mm": origins,
            "dxf_sha256": drawing_sha, "model_sha256": catalog["model_sha256"],
            "upstream_commit": REVISION, "upstream_function": ENGINE + "::audit_coverage",
            "native_host_status": "unsupported", "manufacturing_release": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for key in ("model", "catalog", "dxf"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--upstream", type=Path, default=os.environ.get("CAD_DRAFTING_UPSTREAM"),
                        help="Local Git repo containing the pin (or set CAD_DRAFTING_UPSTREAM)")
    args = parser.parse_args()
    if args.upstream is None:
        parser.error("Supply --upstream or CAD_DRAFTING_UPSTREAM")
    try:
        result = review(**vars(args))
    except (ValueError, OSError, ezdxf.DXFError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))
    return 0 if result["dimensions_verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
