"""Index invariant mass/area signatures, then confirm candidate duplicates by solid overlap."""

from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
import sys

from case_tools.compare_step import UncertainVolume, read_step, describe
from .step_score import score
from .storage import atomic_json, digest, model_path

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def bundled():
    paths = {}
    for folder in ("examples-v1", "calibration-v1", "benchmark-v1"):
        directory = ROOT / "data" / folder
        index = directory / ("collection.json" if folder == "benchmark-v1" else "dataset.json")
        if index.exists():
            for row in json.loads(index.read_bytes())["members"]:
                sha = row.get("sha") or row["sha256"]
                paths[sha] = (ROOT if folder == "benchmark-v1" else directory) / row["step"]
    return paths


def signature(path):
    metrics = describe(read_step(path), "STEP")
    return metrics["solids"], metrics["volume_mm3"], metrics["area_mm2"]


def identify(root, path, sha):
    try:
        sig = signature(path)
    except UncertainVolume:
        # Keep validated spline parts and assemblies under their byte hash only. Never use an
        # uncertain mass as a geometry signature or as evidence of equivalence.
        return {}
    existing = dict(bundled())
    with closing(sqlite3.connect(root / "catalog.sqlite")) as stock:
        for row in stock.execute("SELECT sha FROM models"):
            existing[row[0]] = root / model_path(row[0])
    with closing(sqlite3.connect(root / "geometry-index.sqlite", timeout=30)) as cache:
        cache.execute(
            "CREATE TABLE IF NOT EXISTS signatures(sha TEXT PRIMARY KEY, solids INTEGER, volume REAL, area REAL)"
        )
        known = {r[0] for r in cache.execute("SELECT sha FROM signatures")}
        for key in existing.keys() - known:
            try:
                other = signature(existing[key])
            except (OSError, ValueError, RuntimeError):
                other = (0, 0, 0)
            cache.execute("INSERT OR REPLACE INTO signatures VALUES (?,?,?,?)", (key, *other))
        cache.execute("INSERT OR REPLACE INTO signatures VALUES (?,?,?,?)", (sha, *sig))
        cache.commit()
        n, vol, area = sig
        for (key,) in cache.execute(
            "SELECT sha FROM signatures WHERE solids=? AND ABS(volume-?)<=? AND ABS(area-?)<=? ORDER BY sha",
            (n, vol, max(1e-7, vol * 1e-7), area, max(1e-7, area * 1e-7)),
        ):
            if key == sha or key not in existing:
                continue
            verdict = score(existing[key], path)
            if min(verdict["geometry_iou"], verdict["placement_iou"]) >= 0.9999999:
                return dict(
                    canonical=key,
                    source_sha256=sha,
                    geometry_iou=verdict["geometry_iou"],
                    placement_iou=verdict["placement_iou"],
                )
    return {}


if __name__ == "__main__":
    root, path, out = map(Path, sys.argv[1:])
    try:
        result = identify(root, path, digest(path))
    except (ValueError, RuntimeError) as exc:
        result = {"error": str(exc)}
    atomic_json(out, result)
