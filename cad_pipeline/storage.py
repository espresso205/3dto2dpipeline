"""One local writer, a SQLite catalog, and immutable content-addressed files."""
import errno
import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile

from . import INTERX_RECIPE, NX_RECIPES, RECIPE


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def model_path(sha):
    return Path("models", sha[:2], sha + ".step")


def drawing_path(sha):
    return Path("drawings", RECIPE, sha)


@contextmanager
def writer(root, *, wait_seconds=0):
    root.mkdir(parents=True, exist_ok=True)
    # OS releases this lock on process exit, including an unclean exit.
    with (root / "writer.lock").open("a+b") as lock:
        deadline = time.monotonic() + wait_seconds
        while True:
            lock.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError(f"Another pipeline is writing to {root}") from error
                time.sleep(min(0.25, remaining))
        yield


def connect(root, *, read_only=False):
    database = root / "catalog.sqlite"
    if read_only:
        db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        return db
    db = sqlite3.connect(database)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS models (
            sha TEXT PRIMARY KEY, size INTEGER NOT NULL, acquired TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sources (
            origin TEXT, revision TEXT, path TEXT, size INTEGER NOT NULL, blob TEXT,
            sha TEXT REFERENCES models, status TEXT NOT NULL, detail TEXT, updated TEXT NOT NULL,
            PRIMARY KEY(origin, revision, path)
        );
        CREATE INDEX IF NOT EXISTS sources_blob ON sources(blob) WHERE blob != '';
        CREATE TABLE IF NOT EXISTS drawings (
            sha TEXT REFERENCES models, recipe TEXT, status TEXT NOT NULL, detail TEXT, updated TEXT NOT NULL,
            PRIMARY KEY(sha, recipe)
        );
    """)
    return db


def pending(db, limit, retry):
    return [r[0] for r in db.execute("""
        SELECT m.sha FROM models m LEFT JOIN drawings d ON d.sha=m.sha AND d.recipe=?
        WHERE d.status IS NULL OR (? AND d.status IN ('failed','rejected'))
        ORDER BY d.status IS NOT NULL, m.rowid LIMIT ?
    """, (RECIPE, retry, limit))]


def catalog(db):
    sources = [dict(row) for row in db.execute("SELECT * FROM sources ORDER BY origin,revision,path")]
    models = []
    for row in db.execute("""
        SELECT m.sha, m.size, COALESCE(d.status,'pending') AS status, d.detail
        FROM models m LEFT JOIN drawings d ON d.sha=m.sha AND d.recipe=? ORDER BY m.rowid
    """, (RECIPE,)):
        model = dict(row)
        model["step"] = model_path(row["sha"]).as_posix()
        if row["status"] == "converted":
            model["drawing_manifest"] = (drawing_path(row["sha"]) / "manifest.json").as_posix()
        models.append(model)
    return {"schema": "step-drawing-catalog/1", "recipe": RECIPE, "models": models, "sources": sources}


def check_drawing(directory, sha, recipe=RECIPE):
    """Verify the binding to the source as well as all recorded output bytes."""
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if manifest["schema"] != "step-drawing/1" or manifest["source_sha256"] != sha or manifest["recipe"] != recipe:
        raise ValueError(f"Incorrect drawing identity at {directory}")
    files = manifest["files"]
    required = {"drawing.dxf", "drawing.pdf", "sheet-1.png", "model.json"}
    if recipe in {"orthographic-v2", "reconstruction-v3", "reconstruction-v4"}:
        required.add("normalized.step")
        facts=json.loads((directory/"model.json").read_bytes())
        if facts.get("normalized",{}).get("sha256")!=files.get("normalized.step",{}).get("sha256"):
            raise ValueError(f"Incorrect normalized STEP binding at {directory}")
    if recipe in {"reconstruction-v3", "reconstruction-v4"}:
        required.update(("model-preview.png","numeric-review.json"))
        for drawing in facts["documents"]:
            required.update([drawing["pdf"],drawing["dxf"],*drawing["pages"]])
    if recipe in NX_RECIPES:
        from .nx_audit import validate_package
        required.update(validate_package(directory, manifest, sha))
    if recipe == INTERX_RECIPE:
        required.update(("inspect/receipt.json", "inspect/plan.json", "inspect/proposed_plan.json",
                         "draw/receipt.json", "draw/plan.json", "draw/drawing_set.pdf", "upstream-review.json"))
        for stage in ("inspect", "draw"):
            required.update(f"{stage}/{name}" for name in
                            ("release_gate.json", "manufacturing_interaction.json", "design_intent_interaction.json"))
        review = json.loads((directory / "upstream-review.json").read_bytes())
        if (review["source_sha256"] != sha or review["expected_source_sha256"] != sha
                or review["status"] != manifest["review"]):
            raise ValueError(f"Incorrect upstream review binding at {directory}")
        facts = json.loads((directory / "model.json").read_bytes())
        for doc in facts["documents"]:
            required.update((doc["pdf"], doc["dxf"], doc["preview"], *doc["pages"]))
    if manifest["template"] == "nema17-r03":
        required.update(("sheet-2.png", "format-review.json", "dimension-map.json"))
    if not required.issubset(files):
        raise ValueError(f"Incomplete drawing manifest at {directory}")
    root = directory.resolve()
    for name, metadata in files.items():
        relative = PureWindowsPath(name)
        if (relative.anchor or not relative.parts or ".." in relative.parts or relative.as_posix() != name
                or (recipe not in (INTERX_RECIPE, *NX_RECIPES) and relative.name != name)):
            raise ValueError(f"Invalid artifact name {name!r}")
        path = directory / name
        if not path.resolve().is_relative_to(root):
            raise ValueError(f"Artifact escapes drawing directory: {name!r}")
        if path.stat().st_size != metadata["bytes"] or digest(path) != metadata["sha256"]:
            raise ValueError(f"Artifact digest mismatch at {path}")
    return manifest
