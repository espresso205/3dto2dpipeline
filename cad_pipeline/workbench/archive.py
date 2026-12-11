"""Install the published example snapshot from its immutable repository bytes."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from ..storage import atomic_json, digest
from .library import ROOT, fingerprint, read


def install(lib):
    archive = ROOT / "data/acceptance-2026-12-11"
    snap = read(archive / "mechanical-v1.json")
    key = snap["id"]
    if any(s["id"] == key for s in lib.records("release")):
        return
    zipfile = archive / "mechanical-v1-public.zip"
    summary = read(archive / "summary.json")
    evidence = archive / "coordinator-evidence.zip"
    if (
        digest(zipfile) != summary["public_zip_sha256"]
        or digest(evidence) != summary["coordinator_evidence_sha256"]
    ):
        raise ValueError("仓库样例快照的公开压缩包摘要不符")
    base = lib.home / "releases" / key
    base.parent.mkdir(parents=True, exist_ok=True)
    revisions = lib.revisions()
    with TemporaryDirectory(dir=base.parent) as tmp:
        stage = Path(tmp) / "snapshot"
        private = stage / "private"
        private.mkdir(parents=True)
        cases = []
        with ZipFile(zipfile) as z, ZipFile(evidence) as coordinator:
            for member in snap["members"]:
                rev = revisions[member["revision"]]
                case = member["case"]
                public = stage / "public" / case
                public.mkdir(parents=True)
                manifest = member["inputs"]
                for a in [
                    manifest["task"],
                    *manifest["attachments"],
                    dict(path="inputs.json", sha256=member["inputs_sha256"]),
                ]:
                    p = public / a["path"]
                    p.write_bytes(z.read(case + "/" + p.name))
                    if digest(p) != a["sha256"]:
                        raise ValueError(case + " 样例快照公开附件不符")
                files = private / case
                files.mkdir()
                shutil.copyfile(rev.step, files / "gt.step")
                for name in (
                    "annotations.json",
                    "gt-checks.json",
                    "dimension-review.json",
                    "format-review.json",
                ):
                    (files / name).write_bytes(coordinator.read(case + "/" + name))
                if (
                    digest(files / "gt.step") != member["sha"]
                    or digest(files / "annotations.json") != member["annotations_sha256"]
                ):
                    raise ValueError(case + " 样例快照私有输入不符")
                for name, expected in (
                    ("dimension", member["dimension_digest"]),
                    ("format", member["format_digest"]),
                ):
                    if fingerprint(read(files / (name + "-review.json"))) != expected:
                        raise ValueError(case + " 样例快照审图证据变更")
                cases.append(
                    dict(
                        case=case,
                        gt=case + "/gt.step",
                        annotations=case + "/annotations.json",
                        expected_hashes=dict(gt=member["sha"], annotations=member["annotations_sha256"]),
                    )
                )
            (stage / "attribution.json").write_bytes(z.read("attribution.json"))
        atomic_json(private / "cases.json", dict(cases=cases))
        atomic_json(stage / "snapshot.json", snap)
        if base.exists():
            if read(base / "snapshot.json") != snap:
                raise ValueError("样例快照目录已被占用")
        else:
            stage.rename(base)
        with lib.db() as db:
            for m in snap["members"]:
                db.execute(
                    "INSERT OR IGNORE INTO splits VALUES (?,?,?)", (snap["name"], m["group"], m["split"])
                )
            db.execute(
                "INSERT OR IGNORE INTO records VALUES ('release',?,?)",
                (key, json.dumps(snap, ensure_ascii=False)),
            )
