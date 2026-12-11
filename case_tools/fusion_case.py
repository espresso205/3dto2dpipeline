"""Coordinator-only Q01 preparation. Use the registered v4 bundled Python with -B.

check-gt validates the annotation design in memory. check also verifies public
assets. freeze publishes a new self-contained snapshot under evidence/fusion-case
after drawing review. None of these commands contacts Fusion or a model.
"""
import argparse
import hashlib
import json
import math
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from fusion_pipeline.input_assets import iter_assets, load_manifest, read_asset, verify_manifest
from src import dimension_probes
from src.io_utils import sha, strict_json
from src.robust_metrics import build_section_plan


ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "cases/nema17-r03"
GT = ROOT / "docs/sample/nema17.step"
GT_HASH = "ee28ab7d424d166a28d2e92eabe38c1a5dab59d0ca169cd2e3516e0e8015af41"
CONFIG = Path.home() / ".codex/local/fusion-benchmark/pipeline-v4-rollback-20261125.json"
ASSETS = (
    ("task", "task", "TASK.md", "text/markdown"),
    ("drawing", "drawing", "drawing.dxf", "application/dxf"),
    ("sheet-1", "view", "sheet-1.png", "image/png"),
    ("sheet-2", "view", "sheet-2.png", "image/png"),
)


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def public_manifest(folder):
    if (folder / "inputs.json").exists():
        reviewed = load_manifest(folder / "inputs.json", "Q01")
        if [(a["path"], a["role"]) for a in iter_assets(reviewed)] != [
                (name, role) for _, role, name, _ in ASSETS]:
            raise ValueError("Reviewed manifest differs from the Q01 attachment contract")
        return reviewed
    descriptors = []
    for identifier, role, name, mime in ASSETS:
        path = folder / name
        if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
            raise ValueError(f"Linked public asset path: {name}")
        info = path.stat()
        limit = {"task": 1, "drawing": 16, "view": 8}[role] * 1024**2
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            raise ValueError(f"Invalid public file or size: {name}")
        descriptors.append(dict(id=identifier, role=role, path=name, mime=mime,
                                display_name=name, bytes=info.st_size, sha256=sha(path)))
    manifest = dict(schema="fusion-public-inputs/1", case_id="Q01",
                    task=descriptors[0], attachments=descriptors[1:])
    verify_manifest(manifest, folder)
    return manifest


def annotations(facts, gt, tolerance):
    if facts["source_sha256"] != GT_HASH or sha(gt) != GT_HASH:
        raise ValueError("Model measurements or STEP belong to another revision")
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Evaluation tolerance must be finite and positive in mm")
    # The installed worker takes an absolute linear tolerance for these probes.
    items = [dict(id=field, type="plane_pair", axis=axis, nominal=facts[field], tol=tolerance)
             for field, axis in (("depth", "x"), ("width", "y"), ("height", "z"),
                                 ("plate_t", "x"), ("web_t", "y"), ("base_t", "z"))]
    if not math.isclose(facts["bolt_d"], 2 * facts["slot_r"], abs_tol=1e-8):
        raise ValueError("Expected equal bolt and slot-end diameters on the bound revision")
    features = facts["feature_faces"]
    # The checker groups *all* cylindrical faces by diameter, across every axis.
    groups = [
        ("bore", facts["bore_d"], len(features["main_bore"])),
        ("bolt_and_slot_ends", facts["bolt_d"], len(features["mount_holes"]) + len(features["slots"])),
        ("inner_root", 2 * facts["inner_r"], 1),
        ("outer_root", 2 * facts["outer_r"], 1),
        ("web_and_corner_blends", 2 * facts["web_r"], 4 + len(features["corner_blends"])),
    ]
    for name, diameter, count in groups:
        items.append(dict(id=name, type="cylinder", nominal=diameter, count=count, tol=tolerance))

    # Sections use world-coordinate offsets. Cut the upright through its thickness,
    # the foot through its thickness, and the upright through a mounting-hole row.
    sections = [
        dict(id="upright", axis="x", offset=facts["x0"] + facts["depth"] - facts["plate_t"] / 2),
        dict(id="base", axis="z", offset=facts["z0"] + facts["base_t"] / 2),
        dict(id="bolt_row", axis="y", offset=facts["y0"] + min(p[0] for p in facts["bolt_centers"])),
    ]
    ann = dict(gt_sha256=GT_HASH, items=items, sections=sections)
    faces = dimension_probes.load_faces(gt)
    checks = [dimension_probes.CHECKS[item["type"]](item, faces) for item in items]
    failed = [row["id"] for row in checks if not row["pass"]]
    if failed:
        raise ValueError(f"GT dimension self-check failed for {failed}")
    return ann, dict(gt_checks=checks, section_plan=build_section_plan(gt, ann))


def private_config(destination):
    config = strict_json(CONFIG)
    if (config["protocol"], config["coordinate_mode"], config["cad_backend"],
            config["execution_backend"], config["strict_tool_isolation"]) != (
            "fusion-step-adapted-v4.0", "geometry", "fusion", "unified_gateway", True):
        raise ValueError("Registered adapter configuration has changed")
    config.update(case_ids=["Q01"], questions_root=str(destination / "public"),
                  private_cases=str(destination / "private/cases.json"))
    return config


def freeze(source, destination, manifest, ann, diagnostics, gt):
    if destination.exists():
        raise FileExistsError(destination)
    config = private_config(destination)
    with TemporaryDirectory(prefix="fusion-stage-", dir=destination.parent) as temp:
        stage = Path(temp) / "package"
        public = stage / "public/Q01"
        private = stage / "private"
        private.mkdir(parents=True)
        public.mkdir(parents=True)
        for asset in iter_assets(manifest):
            _, data = read_asset(manifest, source, asset["id"])
            (public / asset["path"]).write_bytes(data)
        (public / "inputs.json").write_bytes(encoded(manifest))
        load_manifest(public / "inputs.json", "Q01")
        (private / "gt.step").write_bytes(gt.read_bytes())
        if sha(private / "gt.step") != ann["gt_sha256"]:
            raise ValueError("Reference STEP changed during freeze")
        annotation_file = private / "annotations.json"
        annotation_file.write_bytes(encoded(ann))
        final_private = destination / "private"
        row = dict(case="Q01", gt=str(final_private / "gt.step"),
                   annotations=str(final_private / annotation_file.name),
                   expected_hashes=dict(gt=GT_HASH, annotations=sha(annotation_file)))
        (private / "cases.json").write_bytes(encoded(dict(cases=[row])))
        (private / "gt-checks.json").write_bytes(encoded(diagnostics))
        (private / "pipeline.json").write_bytes(encoded(config))
        # Same-volume rename on Windows refuses to replace an existing destination.
        stage.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check-gt", "check", "publish-inputs", "freeze"))
    parser.add_argument("--case-dir", type=Path, default=CASE,
                        help="Directory holding the selected drawing revision and its measurements")
    parser.add_argument("--tol-mm", type=float, default=0.05,
                        help="Absolute evaluation tolerance in mm (default 0.05)")
    parser.add_argument("--reviewed-manifest-sha256", help="Require the manifest digest printed by check")
    args = parser.parse_args()
    case = args.case_dir.resolve()
    ann, diagnostics = annotations(strict_json(case / "evidence/model.json"), GT, args.tol_mm)
    print(f"Q01 GT passed {len(ann['items'])} scalar probes. Planned {len(ann['sections'])} sections.")
    if args.action == "check-gt":
        return
    source = case / "public/Q01"
    manifest = public_manifest(source)
    digest = hashlib.sha256(encoded(manifest)).hexdigest()
    if args.reviewed_manifest_sha256 and digest != args.reviewed_manifest_sha256.lower():
        raise ValueError("Drawing inputs differ from the reviewed manifest")
    print(f"Validated public manifest SHA-256 {digest}")
    if args.action == "publish-inputs":
        path = source / "inputs.json"
        if not path.exists():
            with TemporaryDirectory(dir=source) as folder:
                pending = Path(folder) / "inputs.json"
                pending.write_bytes(encoded(manifest))
                pending.rename(path)
        if sha(path) != digest:
            raise ValueError("Existing manifest differs from the selected inputs")
        load_manifest(path, "Q01")
    if args.action == "freeze":
        destination = case / "evidence/fusion-case"
        freeze(source, destination, manifest, ann, diagnostics, GT)
        print(f"Coordinator pipeline configuration: {destination / 'private/pipeline.json'}")


if __name__ == "__main__":
    main()
