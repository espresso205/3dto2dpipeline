"""Remove one workbench entity, its private files and unshared cache entries."""

import json
import re
import sqlite3
from contextlib import contextmanager, nullcontext
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from ..storage import atomic_json, catalog, digest, model_path, writer
from . import archive, fusion
from .library import fingerprint, read
from .releases import Conflict
from .trash import ACTIVE


def component(key):
    if (
        not isinstance(key, str)
        or not key
        or key.endswith((".", " "))
        or PureWindowsPath(key).name != key
        or PureWindowsPath(key).is_reserved()
        or any(c in key for c in '/\\:*?"<>|\0')
    ):
        raise Conflict("记录路径无效，未删除文件")
    return key


def check_path(root, path):
    if path == root or not path.is_relative_to(root) or path.resolve() != path:
        raise Conflict("文件超出当前库存或包含链接，未删除")


@contextmanager
def staged(lib):
    """Move owned bytes aside on the same volume and undo moves if SQL fails."""
    moved = []
    with TemporaryDirectory(dir=lib.work, prefix=".deleting-") as folder:

        def remove(path):
            check_path(lib.work, path)
            if path.exists():
                backup = Path(folder) / str(len(moved))
                path.rename(backup)
                moved.append((path, backup))

        try:
            with lib.db() as db:
                db.execute("BEGIN IMMEDIATE")
                yield db, remove
        except BaseException:
            for path, backup in reversed(moved):
                backup.replace(path)
            raise


def forget(db, kind, key):
    db.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, key))


def omit_default(db, section, key):
    # Shared repository examples are installed at startup. Only the workspace
    # copy is removable. Retain just its key to prevent automatic reinstallation.
    db.execute(
        "INSERT OR IGNORE INTO records VALUES (?,?,?)",
        ("omitted-" + section, key, json.dumps({"id": key})),
    )


def idle(row):
    if row.get("state") in ACTIVE:
        raise Conflict("任务仍在进行，请等待结束或先取消任务")


def job(lib, db, remove, key):
    rows = lib.records("job")
    row = next((r for r in rows if r["id"] == key), None)
    reports = {
        Path(r["result"]["report"]).stem
        for r in rows
        if r["id"] != key and r.get("result", {}).get("report")
    }
    if row:
        idle(row)
        report = row.get("result", {}).get("report")
        run = Path(report).stem if report else None
        remove(lib.home / "jobs" / (key + ".log"))
        if row.get("source") == "upload" and row["request"].get("upload_id") == key:
            remove(lib.work / "uploads" / key)
        forget(db, "job", key)
    else:
        run = key
        if run in reports or not (lib.work / "runs" / (run + ".json")).is_file():
            raise KeyError(key)
    if run and run not in reports:
        remove(lib.work / "runs" / (component(run) + ".json"))


def evaluation(lib, db, remove, key):
    for kind, directory in (
        ("evaluation", "evaluations"),
        ("connection-probe", "connection-probes"),
    ):
        try:
            row = lib.record(kind, key)
        except KeyError:
            continue
        idle(row)
        if kind == "evaluation":
            if plugin := row.get("plugin_job_id"):
                if any(
                    r["id"] != key and r.get("plugin_job_id") == plugin
                    for r in lib.records(kind)
                ):
                    raise Conflict("其他评测仍在使用这项任务")
                for base in ("fusion-runs", "fusion-private"):
                    remove(lib.home / base / component(plugin))
            collect_objects(lib, db, remove, row.get("artifacts", {}), kind, key)
        remove(lib.home / directory / key)
        forget(db, kind, key)
        return
    if key not in lib.omitted("evaluations") and any(
        r["id"] == key for r in fusion.historical()
    ):
        omit_default(db, "evaluations", key)
        return
    raise KeyError(key)


def collect_objects(lib, db, remove, objects, kind, key):
    # An evaluation and a station export may hold the same content hash.
    used = set()
    for row in db.execute(
        "SELECT * FROM records WHERE kind IN ('evaluation','nx') AND NOT (kind=? AND id=?)",
        (kind, key),
    ):
        field = "artifacts" if row["kind"] == "evaluation" else "files"
        used.update(json.loads(row["body"]).get(field, {}).values())
    for sha in set(objects.values()) - used:
        if not re.fullmatch("[0-9a-f]{64}", sha):
            raise Conflict("归档文件摘要无效")
        remove(lib.home / "objects" / sha[:2] / sha)


def release(lib, db, remove, key):
    if any(r.get("release") == key for r in lib.records("evaluation")):
        raise Conflict("请先彻底删除使用此题包的评测记录，包括回收站中的记录")
    for kind, directory in (("pack", "packs"), ("release", "releases")):
        try:
            snap = lib.record(kind, key)
        except KeyError:
            continue
        remove(lib.home / directory / key)
        forget(db, kind, key)
        if kind == "release":
            for m in snap["members"]:
                db.execute(
                    """DELETE FROM splits WHERE dataset=? AND grp=? AND NOT EXISTS (
                    SELECT 1 FROM records r, json_each(r.body,'$.members') m
                    WHERE r.kind='release' AND json_extract(r.body,'$.name')=splits.dataset
                    AND json_extract(m.value,'$.group')=splits.grp)""",
                    (snap["name"], m["group"]),
                )
        if key in archive.sample_keys():
            omit_default(db, "releases", key)
        return
    raise KeyError(key)


def remove_sample_sheets(lib, db, ids):
    for sample in lib.records("sample"):
        deleted = {s["sheet"] for s in sample["sheets"] if s["revision"] in ids}
        if not deleted:
            continue
        # Keep the original sheet numbers for review forms already in circulation.
        sample["sheets"] = [s for s in sample["sheets"] if s["sheet"] not in deleted]
        if sample["sheets"]:
            db.execute(
                "UPDATE records SET body=? WHERE kind='sample' AND id=?",
                (json.dumps(sample), sample["id"]),
            )
        else:
            forget(db, "sample", sample["id"])
        for report in lib.records("observations"):
            if report["pack"] != sample["id"]:
                continue
            kept = [o for o in report["observations"] if o["sheet"] not in deleted]
            if kept == report["observations"]:
                continue
            forget(db, "observations", report.pop("id"))
            if kept:
                report["observations"] = kept
                report["id"] = fingerprint(
                    {k: v for k, v in report.items() if k != "created"}
                )
                db.execute(
                    "INSERT OR IGNORE INTO records VALUES ('observations',?,?)",
                    (report["id"], json.dumps(report)),
                )


def part(lib, db, remove, sha):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise KeyError(sha)
    revisions = [r for r in lib.revisions().values() if r.sha == sha]
    ids = {r.id for r in revisions}
    if not ids and not any(m["sha"] == sha for m in lib.inventory()["models"]):
        raise KeyError(sha)
    for snap in lib.records("pack") + lib.records("release"):
        if any(m.get("sha") == sha or m["revision"] in ids for m in snap["members"]):
            raise Conflict(
                f"请先彻底删除引用该零件的题包「{snap['id']}」，包括回收站中的题包"
            )
    omitted = lib.omitted("evaluations")
    for row in lib.records("evaluation") + fusion.historical():
        if row["id"] not in omitted and (
            row.get("revision") in ids
            or ids.intersection(row.get("revisions", ()))
            or row.get("gt_sha256") == sha
        ):
            raise Conflict("请先彻底删除关联评测记录，包括回收站中的记录")
    for kind in ("repair", "ai-review-job", "nx"):
        for row in lib.records(kind):
            if (
                row.get("parent_revision")
                or row.get("revision")
                or row.get("plan", {}).get("revision")
            ) not in ids:
                continue
            idle(row)
            key = component(row["id"])
            if kind == "repair":
                remove(lib.home / "repair-attempts" / key)
            if kind == "nx":
                collect_objects(lib, db, remove, row.get("files", {}), kind, key)
            forget(db, kind, row["revision"] if kind == "ai-review-job" else key)
    for kind in ("selection", "plan"):
        for plan in lib.records(kind):
            if ids.intersection(plan["settings"].get("revisions", ())) or any(
                m["revision"] in ids for m in plan["members"]
            ):
                forget(db, kind, plan["plan_id"])
    remove_sample_sheets(lib, db, ids)
    for rev in revisions:
        key = component(rev.id)
        db.execute("DELETE FROM reviews WHERE rev=?", (key,))
        for kind in ("revision", "ai-review", "drawing-design"):
            forget(db, kind, key)
        for base in ("projections", "revisions"):
            remove(lib.home / base / key)
        remove(lib.home / "meshes" / (key + "-assembly-faces.json"))
        if not rev.dxf.is_relative_to(lib.work):
            omit_default(db, "parts", sha)
    forget(db, "credit", sha)
    remove(lib.work / model_path(sha))
    for folder in (lib.work / "drawings").glob("*/" + sha):
        remove(folder)
    for base in (lib.home, lib.work):
        for folder in (base / "upstream-jobs").glob("*"):
            if not folder.is_dir():
                continue
            check_path(lib.work, folder)
            marker = (
                folder / "manifest.json" if base == lib.home else folder / "step.json"
            )
            if (
                marker.is_file()
                and read(marker).get("source_sha256") == sha
                or not marker.exists()
                and (folder / "model.step").is_file()
                and digest(folder / "model.step") == sha
            ):
                remove(folder)
    remove(lib.home / "meshes" / (sha + ".json"))
    remove(lib.home / "thumbnails" / (sha + ".png"))
    for path in (lib.home / "difficulty").glob("*/" + sha + ".json"):
        remove(path)
    for name, alias in (("geometry-index", "geometry"), ("catalog", "stock")):
        path = lib.work / (name + ".sqlite")
        if not path.exists():
            continue
        check_path(lib.work, path)
        db.execute(f"ATTACH DATABASE ? AS {alias}", (str(path),))
        if alias == "geometry":
            db.execute("DELETE FROM geometry.signatures WHERE sha=?", (sha,))
        else:
            for table in ("sources", "drawings", "models"):
                db.execute(f"DELETE FROM stock.{table} WHERE sha=?", (sha,))
            remove(lib.work / "catalog.json")
            atomic_json(lib.work / "catalog.json", catalog(db))
    return sorted(ids)


def permanent(lib, section, key):
    action = {
        "jobs": job,
        "evaluations": evaluation,
        "releases": release,
        "parts": part,
    }[section]
    exclusive = writer(lib.work) if section in ("parts", "jobs") else nullcontext()
    try:
        with exclusive, staged(lib) as (db, remove):
            revisions = action(lib, db, remove, component(key))
            forget(db, "trash-" + section, key)
    except (OSError, sqlite3.Error) as exc:
        raise Conflict("清理失败，请关闭正在使用的文件后重试") from exc
    if section == "parts":
        lib._resolved.clear()
    return {"id": key, "revisions": revisions or []}
