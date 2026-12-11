"""Isolated OCCT process for a single drawing."""
from importlib.metadata import version
from pathlib import Path
import subprocess
import sys

from . import PROJECT_URL, RECIPE
from .drafting import generate, RejectedModel
from .storage import atomic_json, digest


def code_commit():
    root = Path(__file__).resolve().parents[1]
    try:
        def git(*args):
            return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL,
                                           text=True, timeout=5).strip()
        if not git("status", "--porcelain", "--", "cad_pipeline", "case_tools", "pipeline.py"):
            return git("rev-parse", "--verify", "HEAD")
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def main():
    if sys.argv[1:] == ["--check"]:
        from importlib import import_module
        import_module("matplotlib.backends.backend_pdf")  # check the renderer before claiming work
        return 0
    source, output = map(Path, sys.argv[1:3])
    repair = int(sys.argv[3]) if len(sys.argv)>3 else 0
    part_name = sys.argv[4] if len(sys.argv)>4 else None
    revision = sys.argv[5] if len(sys.argv) > 5 else None
    sha = source.stem
    if digest(source) != sha:
        raise ValueError("Cached STEP differs from its recorded SHA-256")
    try:
        template, review = generate(source, output, sha, repair, part_name, revision)
    except RejectedModel as exc:
        print(str(exc), file=sys.stderr)
        return 3
    files = {p.name: {"sha256": digest(p), "bytes": p.stat().st_size}
             for p in sorted(output.iterdir()) if p.is_file()}
    atomic_json(output / "manifest.json", dict(schema="step-drawing/1", recipe=RECIPE,
                source_sha256=sha, template=template, review=review, files=files,
                **({"version": revision, "parent": sys.argv[6]} if len(sys.argv) > 6 else {}),
                repository=PROJECT_URL, code_commit=code_commit(),
                tools={name: version(name) for name in ("simplecadapi", "ezdxf", "matplotlib", "pymupdf")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
