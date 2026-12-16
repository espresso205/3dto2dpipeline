"""Verify release relationships and take a portable, digest-checked coordinator backup."""

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import NX_RECIPES, batch
from ..storage import atomic_json, connect, digest, writer
from .library import Library, fingerprint, read


def verify(lib):
    issues = []
    releases = lib.records("release")
    for r in releases:
        root = lib.home / "releases" / r["id"]
        try:
            if read(root / "snapshot.json") != r:
                raise ValueError("快照与数据库记录不符")
            private = {row["case"]: row for row in read(root / "private/cases.json")["cases"]}
            if read(root / "attribution.json") != {m["case"]: m["credit"] for m in r["members"]}:
                raise ValueError("署名表摘要冲突")
            for m in r["members"]:
                case = m["case"]
                p = root / "public" / case
                if digest(p / "inputs.json") != m["inputs_sha256"]:
                    raise ValueError(case + " 公开清单冲突")
                for a in [m["inputs"]["task"], *m["inputs"]["attachments"]]:
                    if digest(p / a["path"]) != a["sha256"]:
                        raise ValueError(case + " " + a["path"] + " 摘要冲突")
                files = root / "private" / case
                for k, name, expected in (
                    ("gt", "gt.step", m["sha"]),
                    ("annotations", "annotations.json", m["annotations_sha256"]),
                ):
                    if (
                        private[case][k] != case + "/" + name
                        or private[case]["expected_hashes"][k] != expected
                        or digest(files / name) != expected
                    ):
                        raise ValueError(case + " " + name + " 私有输入冲突")
                if (
                    fingerprint(read(files / "dimension-review.json")) != m["dimension_digest"]
                    or fingerprint(read(files / "format-review.json")) != m["format_digest"]
                ):
                    raise ValueError(case + " 审图报告摘要冲突")
        except (ValueError, OSError, KeyError) as error:
            issues.append(r["id"] + " " + str(error))
    from .packs import checked_files
    for snap in lib.records("pack"):
        try:
            list(checked_files(lib,snap,True))
        except (OSError,ValueError,KeyError) as error:
            issues.append(snap["id"]+" "+str(error))
    return dict(releases_checked=len(releases)+len(lib.records("pack")), issues=issues)


def _backup_ignore(directory, names):
    ignored = shutil.ignore_patterns(
        "*.sqlite", "*.sqlite-wal", "*.sqlite-shm", ".job-*", "*.zip", "__pycache__"
    )(directory, names)
    # These ZIPs are manifest-bound NX deliverables, including in derived drawings.
    if "manifest.json" in names and ignored.intersection({"drawing-prt.zip", "drawing-dxf.zip"}):
        manifest = read(Path(directory) / "manifest.json")
        if manifest.get("recipe") in NX_RECIPES:
            ignored.difference_update({"drawing-prt.zip", "drawing-dxf.zip"} & manifest["files"].keys())
    return ignored


def checkpoint(source, destination, restore=False):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError("请选择库存目录之外尚不存在的目标目录")
    if not (source / "workbench/platform.sqlite").is_file():
        raise ValueError("未找到工作台数据库")
    destination.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "checkpoint"
        stage.mkdir()
        if restore:
            for relative, expected in read(source / "backup.json")["files"].items():
                p = stage / relative
                if not p.resolve().is_relative_to(stage):
                    raise ValueError("备份路径无效")
                if digest(source / relative) != expected:
                    raise ValueError(relative + " 备份摘要冲突")
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / relative, p)
        else:
            lib = Library(source)
            with writer(source), lib.db() as guard:
                guard.execute("BEGIN IMMEDIATE")
                if any(r["state"] in ("running", "queued") for r in lib.records("job")):
                    raise ValueError("请在当前批次完成后建立备份")
                for relative in ("models", "drawings", "trees", "browser-cursors","runs", "workbench"):
                    directory = source / relative
                    if not directory.exists():
                        continue
                    shutil.copytree(
                        directory,
                        stage / relative,
                        ignore=_backup_ignore,
                    )
                for relative in ("catalog.sqlite", "workbench/platform.sqlite"):
                    if (source / relative).exists():
                        with (
                            closing(sqlite3.connect(source / relative)) as db,
                            closing(sqlite3.connect(stage / relative)) as target,
                        ):
                            db.backup(target)
        checked = verify(Library(stage))
        if (stage / "catalog.sqlite").exists():
            with closing(connect(stage, read_only=True)) as db:
                checked["issues"].extend(batch.verify(db, stage)["issues"])
        if checked["issues"]:
            raise ValueError(str(checked["issues"]))
        if not restore:
            atomic_json(
                stage / "backup.json",
                dict(
                    files={p.relative_to(stage).as_posix(): digest(p) for p in stage.rglob("*") if p.is_file()}
                ),
            )
        stage.rename(destination)
        return dict(path=str(destination), **checked)
