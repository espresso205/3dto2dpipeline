"""Package the pinned STEP bridge's inspection, drawing and review."""
import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from . import INTERX_RECIPE as RECIPE, PROJECT_URL
from .storage import atomic_json, digest

UPSTREAM = Path(__file__).resolve().parents[1] / "cad-drafting-3d-2-2d"
RULEPACK = UPSTREAM / "plugin/autocad_step/knowledge/rules.json"
sys.path.insert(0, str(UPSTREAM))

from cad_drafting.drawing_review import review_job
from plugin.autocad_step.plan import NeedsInput


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL,
                                   text=True, timeout=5).strip()


def code_commit():
    root = UPSTREAM.parent
    try:
        if not git(root, "status", "--porcelain", "--", "cad_pipeline", "case_tools", "pipeline.py"):
            return git(root, "rev-parse", "--verify", "HEAD")
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def bridge(command, output, *options):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "plugin.autocad_step.bridge", command,
         *map(str, options), "--output", str(output)],
        cwd=UPSTREAM, capture_output=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        receipt_path = output / "receipt.json"
        receipt = json.loads(receipt_path.read_bytes()) if receipt_path.is_file() else {}
        detail = f"{output}: {receipt.get('error') or result.stderr.strip() or result.stdout.strip()}"
        if receipt.get("state") in {"needs_input", "needs_layout"}:
            raise NeedsInput(detail)
        raise RuntimeError(detail)


def alias(source, destination):
    """Share immutable artifacts where the filesystem supports hard links."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


def main():
    if sys.argv[1:] == ["--check"]:
        from plugin.autocad_step import drawing, geometry
        from plugin.autocad_step.knowledge import load_rulepack
        load_rulepack(RULEPACK)
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("repair", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("part_name", nargs="?")
    parser.add_argument("revision", nargs="?")
    parser.add_argument("parent", nargs="?")
    parser.add_argument("--upstream-job", type=Path, help="Permanent directory for the two bridge jobs")
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    sha = source.stem
    if digest(source) != sha:
        raise ValueError("Cached STEP differs from its recorded SHA-256")
    part_name = args.part_name or sha[:12]
    commit = git(UPSTREAM, "rev-parse", "--verify", "HEAD")
    if not commit.startswith(RECIPE.removeprefix("interx-step-")):
        raise ValueError(f"{RECIPE} requires the pinned submodule at {UPSTREAM} (found {commit})")
    repository = git(UPSTREAM.parent, "config", "--file", ".gitmodules", "--get", f"submodule.{UPSTREAM.name}.url")
    job = (args.upstream_job or output).resolve()
    inspect, raw = job / "inspect", job / "draw"
    try:
        bridge("inspect", inspect, "--source", source, "--rulepack", RULEPACK)
        bridge("draw", raw, "--plan", inspect / "proposed_plan.json")
    except NeedsInput as exc:
        print(str(exc), file=sys.stderr)
        return 3

    review = review_job(raw, source_path=source, expected_source_sha256=sha)
    if job != output:
        for folder in (inspect, raw):
            shutil.copytree(folder, output / folder.name, copy_function=alias)
    atomic_json(output / "upstream-review.json", review)
    receipt = json.loads((raw / "receipt.json").read_bytes())
    alias(raw / "drawing_set.pdf", output / "drawing.pdf")
    alias(receipt["sheets"][0]["dxf"], output / "drawing.dxf")
    documents = []
    for i, sheet in enumerate(receipt["sheets"], 1):
        page = f"sheet-{i}.png"
        alias(sheet["preview"], output / page)
        document = {key: Path(sheet[key]).relative_to(job).as_posix() for key in ("dxf", "pdf", "preview")}
        documents.append(dict(document, number=Path(sheet["dxf"]).stem, part_name=part_name, pages=[page]))
    atomic_json(output / "model.json", dict(source_sha256=sha, part_name=part_name,
                bounds_mm=receipt["model"]["bbox_mm"], solids=receipt["model"]["solid_count"],
                documents=documents))
    files = {p.relative_to(output).as_posix(): {"sha256": digest(p), "bytes": p.stat().st_size}
             for p in sorted(output.rglob("*")) if p.is_file()}
    atomic_json(output / "manifest.json", dict(schema="step-drawing/1", recipe=RECIPE,
                source_sha256=sha, template="interx-step", review=review["status"],
                upstream=dict(path=UPSTREAM.name, repository=repository, commit=commit), upstream_job=str(job),
                files=files, **({"version": args.revision, "parent": args.parent} if args.parent is not None else {}),
                repository=PROJECT_URL, code_commit=code_commit(),
                tools={name: version(name) for name in ("cadquery-ocp", "ezdxf", "pymupdf")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
