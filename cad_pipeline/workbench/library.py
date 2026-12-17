"""Resolve immutable drawing revisions from the example collection and live inventory."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .. import NX_RECIPES, UPSTREAM_PREFIXES
from ..storage import catalog, connect, digest

ROOT = Path(__file__).resolve().parents[2]
NEMA = "ee28ab7d424d166a28d2e92eabe38c1a5dab59d0ca169cd2e3516e0e8015af41"


def read(path):
    return json.loads(path.read_bytes())


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass
class Revision:
    id: str
    sha: str
    name: str
    version: str
    step: Path
    dxf: Path
    pages: list
    pdf: Path | None
    facts: Path
    manifest: Path | None
    evidence: Path | None
    origin: str
    source_path: str
    family: str
    credit: dict | None
    upstream: str = ""
    parent: str = ""
    calibrated: bool = False
    updated: str = ""
    benchmark: bool = False
    upstream_manifest: dict | None = None
    note: str = ""

    def upstream_asset(self, name):
        """Resolve only bytes bound to this published upstream revision."""
        folder = self.dxf.parent
        path = (folder / name).resolve()
        entry = self.upstream_manifest["files"].get(name)
        if not entry or not path.is_relative_to(folder) or not path.is_file():
            raise ValueError("上游清单缺少图版文件 " + name)
        if digest(path) != entry["sha256"]:
            raise ValueError("上游图版文件摘要不符 " + name)
        return path

    def model_facts(self):
        return read(self.upstream_asset("model.json") if self.upstream_manifest else self.facts)

    def upstream_report(self):
        report = read(self.upstream_asset("upstream-review.json"))
        if report["source_sha256"] != self.sha:
            raise ValueError("上游审图回执引用了其他 STEP")
        return report

    def assets(self):
        files = {"drawing.dxf": self.dxf}
        files.update({f"sheet-{i}.png": p for i, p in enumerate(self.pages, 1)})
        if self.pdf:
            files["drawing.pdf"] = self.pdf
        if self.benchmark or self.upstream_manifest:
            for doc in self.model_facts()["documents"]:
                for name in (doc["dxf"],doc["pdf"]):
                    files[name] = self.dxf.parent/name
        if self.benchmark:
            files["model-preview.png"] = self.dxf.parent/"model-preview.png"
        if self.upstream_manifest:
            files["upstream-review.json"] = self.dxf.parent / "upstream-review.json"
            if self.upstream_manifest["recipe"] in NX_RECIPES:
                for name in self.upstream_manifest["files"]:
                    if Path(name).name == name and (
                        name.endswith((".svg", ".prt", ".zip", ".json"))
                        or name in ("profile.dxf", "rebuilt.step", "with-profile.pdf")
                    ):
                        files[name] = self.dxf.parent / name
        return files

    def expected(self):
        if self.manifest is None:
            return {"drawing.dxf": read(self.evidence / "legacy-review.json")["dxf_sha256"]}
        m = read(self.manifest)
        if "files" in m:
            return {k: v["sha256"] for k, v in m["files"].items()}
        return {r["path"]: r["sha256"] for r in [m["task"], *m["attachments"]]}


def family(path):
    name = path.lower()
    from ..discovery import FAMILIES,matches
    for label in FAMILIES:
        if matches(label,name):
            return label
    if "plate" in name:
        return "板件"
    if any(v in name for v in ("shaft", "cylinder", "bearing", "pulley", "sprocket")):
        return "回转件"
    if "bracket" in name:
        return "支架"
    return "机械零件"


class Library:
    def __init__(self, work):
        self.work = Path(work).resolve()
        self._resolved = {}
        self.home = self.work / "workbench"
        self.home.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reviews (
                    seq INTEGER PRIMARY KEY, rev TEXT, binding TEXT, action TEXT, page INTEGER,
                    feature TEXT, note TEXT, author TEXT, created TEXT);
                CREATE TABLE IF NOT EXISTS records (
                    kind TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(kind,id));
                CREATE TABLE IF NOT EXISTS splits (
                    dataset TEXT, grp TEXT, split TEXT, PRIMARY KEY(dataset,grp));
            """)
            bundle = ROOT/"data/benchmark-v1"
            if (bundle/"collection.json").is_file():
                omitted = {r[0] for r in db.execute("SELECT id FROM records WHERE kind='omitted-parts'")}
                for entry in read(bundle/"collection.json")["members"]:
                    if entry["sha"] in omitted:
                        continue
                    receipt = bundle/entry["folder"]/"review.json"
                    if db.execute("SELECT 1 FROM records WHERE kind='ai-review' AND id=?", (entry["revision"],)).fetchone():
                        continue
                    if digest(receipt)!=entry["review_sha256"]:
                        raise ValueError("样例 AI 审查回执摘要冲突")
                    db.execute("INSERT OR IGNORE INTO records VALUES ('ai-review',?,?)",
                               (entry["revision"],receipt.read_text(encoding="utf-8")))

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.home / "platform.sqlite", timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                yield db

    def record(self, kind, key):
        with self.db() as db:
            row = db.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, key)).fetchone()
        if row is None:
            raise KeyError(key)
        return json.loads(row[0])

    def records(self, kind):
        with self.db() as db:
            return [
                json.loads(r[0])
                for r in db.execute("SELECT body FROM records WHERE kind=? ORDER BY rowid DESC", (kind,))
            ]

    def save(self, kind, key, value, *, replace=False):
        with self.db() as db:
            sql = "INSERT OR REPLACE" if replace else "INSERT"
            db.execute(f"{sql} INTO records VALUES (?,?,?)", (kind, key, json.dumps(value, ensure_ascii=False)))

    def omitted(self, section):
        return {r["id"] for r in self.records("omitted-" + section)}

    def decisions(self, rev):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM reviews WHERE rev=? ORDER BY seq DESC", (rev,))]

    def inventory(self):
        if not (self.work / "catalog.sqlite").is_file():
            return {"models": [], "sources": []}
        with closing(connect(self.work, read_only=True)) as db:
            return catalog(db)

    def revisions(self):
        credits = read(ROOT / "data/attribution.json")
        for row in self.records("credit"):
            credits[row["sha"]] = row["credit"]
        sample = ROOT / "data/examples-v1"
        members = read(sample / "dataset.json")["members"]
        nema_src = next(m["sources"][0] for m in members if m["sha256"] == NEMA)
        output = {}
        omitted = self.omitted("parts")
        for number in (() if NEMA in omitted else ("03", "02", "01")):
            case = ROOT / "cases" / ("nema17-r" + ("03" if number == "01" else number))
            evi, public = case / "evidence", case / "public/Q01"
            if number == "01":
                dxf = ROOT / "docs/sample/nema17-review.dxf"
                pages, pdf, manifest = [dxf.with_suffix(".png")], None, None
            else:
                dxf = public / "drawing.dxf"
                pages, pdf, manifest = (
                    sorted(public.glob("sheet-*.png")),
                    evi / "drawing.pdf",
                    public / "inputs.json",
                )
            rev = Revision(
                "Q01-r" + number,
                NEMA,
                "NEMA-17 电机安装支架",
                number,
                ROOT / "docs/sample/nema17.step",
                dxf,
                pages,
                pdf,
                evi / "model.json",
                manifest,
                evi,
                nema_src["origin"],
                nema_src["path"],
                "支架",
                credits.get(NEMA),
                nema_src["revision"],
                {"03": "Q01-r02", "02": "Q01-r01"}.get(number, ""),
            )
            rev.updated = nema_src["updated"]
            output[rev.id] = rev

        def append(sha, folder, step, src, manifest_hash=None):
            manifest = folder / "manifest.json"
            if not manifest.is_file():
                return
            data = read(manifest)
            if manifest_hash and digest(manifest) != manifest_hash:
                raise ValueError(f"{sha[:12]} 图纸清单摘要冲突")
            path = src["path"]
            token = data["files"]["drawing.dxf"]["sha256"]
            key = f"P-{sha[:12]}-{token[:12]}"
            benchmark = data.get("template")=="benchmark-a4"
            upstream = data.get("recipe", "").startswith(UPSTREAM_PREFIXES)
            if benchmark or upstream:
                from ..auto_review import revision_id
                key = revision_id(folder)
            if upstream and data["source_sha256"] != sha:
                raise ValueError(f"{sha[:12]} 上游图版引用了其他 STEP")
            if sha == NEMA and data.get("template") == "nema17-r03":
                return
            name = Path(path).stem.replace("_", " ")
            if path.endswith("5_holes-Plate.step"):
                name = ("L" if Path(path).name.startswith("L_") else "T") + " 形五孔连接板"
            pages = [folder / p for p in data["files"] if p.startswith("sheet-") and p.endswith(".png")]
            pages.sort(key=lambda p: int(p.stem.split("-")[1]))
            if key in output:
                return
            prior = [r for r in output.values() if r.sha == sha]
            number = max((int(r.version) for r in prior), default=0) + 1
            output[key] = Revision(
                key,
                sha,
                name,
                data.get("version", f"{number:02d}"),
                step,
                folder / "drawing.dxf",
                pages,
                folder / "drawing.pdf",
                folder / "model.json",
                manifest,
                None,
                src["origin"],
                path,
                family(path),
                credits.get(sha),
                src["revision"],
                data.get("parent", max(prior,key=lambda r:int(r.version)).id if prior else ""),
                upstream_manifest=data if upstream else None,
                note=data.get("note", ""),
            )
            output[key].updated = src["updated"]
            if benchmark or upstream:
                entry = output[key]
                entry.benchmark = benchmark
                entry.updated = src.get("drawn") or entry.updated
                if prior:
                    entry.name, entry.family = prior[0].name, prior[0].family
                drawing_facts = entry.model_facts()
                if drawing_facts.get("part_name"):
                    entry.name = drawing_facts["part_name"]
                if drawing_facts.get("assembly") or drawing_facts.get("solids", drawing_facts.get("solid_count", 0)) > 1:
                    entry.family = "装配体"

        for m in members:
            if m["sha256"] in omitted:
                continue
            append(
                m["sha256"],
                (sample / m["drawing"]).parent,
                sample / m["step"],
                m["sources"][0],
                m["drawing_manifest_sha256"],
            )
        calibration = ROOT / "data/calibration-v1"
        if (calibration / "dataset.json").exists():
            for m in read(calibration / "dataset.json")["members"]:
                sha = m["sha256"]
                if sha in omitted:
                    continue
                credits.setdefault(sha, m["attribution"])
                folder = (calibration / m["drawing"]).parent
                append(sha, folder, calibration / m["step"], m["sources"][0], m["drawing_manifest_sha256"])
                token = read(folder / "manifest.json")["files"]["drawing.dxf"]["sha256"]
                rev = output[f"P-{sha[:12]}-{token[:12]}"]
                rev.name, rev.family = m["name"], m["family"]
                rev.calibrated = m["checks"]["passed"]
        bundle=ROOT/"data/benchmark-v1"
        collection=read(bundle/"collection.json")["members"] if (bundle/"collection.json").is_file() else []
        collection = [entry for entry in collection if entry["sha"] not in omitted]
        folders={}
        for entry in collection:
            sha=entry["sha"]
            credits.setdefault(sha,entry["credit"])
            folders.setdefault(sha,[]).append((entry.get("recipe_dir","reconstruction-v3"),0,
                bundle/entry["folder"]/"drawing",ROOT/entry["step"],entry["source"],entry["manifest_sha256"]))
        stock = self.inventory()
        sources = {s["sha"]: s for s in stock["sources"] if s["sha"]}
        for m in stock["models"]:
            for folder in (self.work/"drawings").glob("*/"+m["sha"]):
                folders.setdefault(m["sha"],[]).append((folder.parent.name,1,folder,self.work/m["step"],sources[m["sha"]],None))
        upstream_folders = []
        for sha, choices in folders.items():
            for recipe,_,folder,step,src,manifest_hash in sorted(choices,key=lambda row:row[:2]):
                if recipe.startswith(UPSTREAM_PREFIXES):
                    upstream_folders.append((sha, folder, step, src, manifest_hash))
                else:
                    append(sha,folder,step,src,manifest_hash)
        # Every recipe and its future repairs share the catalogue identity of the same STEP.
        # Imported aliases and bundled filenames such as "source.step" are provenance only.
        known = {entry["sha"]: (entry["name"], output[entry["revision"]].source_path, entry["family"])
                 for entry in collection}
        for rev in output.values():
            if rev.benchmark and rev.sha in known:
                name, source_path, group = known[rev.sha]
                rev.name = name
                rev.family = family(source_path) if group == "回转件" else group
        # A repaired drawing can be a child of an inventory entry. Load
        # versioned entries before resolving their saved children.
        deferred = []
        for args in upstream_folders:
            if (args[1] / "manifest.json").is_file() and read(args[1] / "manifest.json").get("version"):
                append(*args)
            else:
                deferred.append(args)
        for row in reversed(self.records("revision")):
            parent = output[row["parent"]]
            folder = self.home / row["folder"] if "folder" in row else self.home / "revisions" / row["id"]
            if digest(folder / "manifest.json") != row["manifest_sha256"]:
                raise ValueError("派生图版清单摘要冲突 " + row["id"])
            if "folder" in row:
                append(parent.sha, folder, parent.step,
                       dict(origin=parent.origin, path=parent.source_path, revision=parent.upstream,
                            updated=row["created"]), row["manifest_sha256"])
                output[row["id"]].note = row["note"]
                continue
            rev = Revision(
                **(
                    vars(parent)
                    | dict(
                        id=row["id"],
                        version=row["version"],
                        parent=parent.id,
                        benchmark=row.get("benchmark", parent.benchmark),
                        dxf=folder / "drawing.dxf",
                        pdf=folder / "drawing.pdf",
                        pages=[folder / p for p in row["pages"]],
                        facts=folder / "model.json",
                        manifest=folder / "manifest.json",
                        evidence=folder,
                        note=row.get("note", ""),
                        calibrated=False,
                        updated=row["created"],
                    )
                )
            )
            output[rev.id] = rev
        # Assign any implicit version after the already-published historical revisions.
        for args in deferred:
            append(*args)
        self._resolved = output
        return output

    def resolve(self, key):
        return self._resolved.get(key) or self.revisions()[key]
