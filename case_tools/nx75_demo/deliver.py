"""Rebuild and independently check the KP08 installation and assembly sheets."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from math import isclose
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pymupdf
from prepare import KP08_SHA, REPO, SOURCE, nx_environment, save, sha

HERE = Path(__file__).resolve().parent
PAPER = {
    "width_mm": 420,
    "height_mm": 297,
    "line_group_mm": [0.50, 0.25],
    "frame": {"margins_mm": {"left": 25, "top": 5, "right": 5, "bottom": 5}},
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(path):
    return json.loads(path.read_bytes())


def run(args, folder, env, log):
    with log.open("ab") as stream:
        subprocess.run(
            args,
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=True,
            timeout=240,
        )


def verify_input(work, source=SOURCE):
    from part_drawings import checked_preflight

    job = work / "gb/jobs/kp1"
    report = checked_preflight(work / "in01/KP08.prt", job)
    inventory = read(job / "native-inventory.json")
    require(
        sha(source) == sha(work / "in01/KP08.stp") == KP08_SHA, "Source STEP mismatch"
    )
    require(
        report["complete"]
        and not report["issues"]
        and len(report["instances"]) == 35
        and len(report["inputs"]) == 30,
        "Incomplete native inventory",
    )
    count = sum(
        read(Path(m["path"]))["verified_pair_count"] for m in report["split_manifests"]
    )
    require(count == 35, "Incomplete PRT/AP214 split")
    return {
        "source_sha256": KP08_SHA,
        "parts": len(report["inputs"]),
        "solids": len(report["instances"]),
        "verified_split_pairs": count,
        "volume_sum_mm3": sum(g["volume_mm3"] for g in inventory["geometry"].values()),
        "planner_blocks": Counter(r.get("blocked") for r in report["drawing_types"]),
        "planner_ready": sum("plan" in r for r in report["drawing_types"]),
    }


def reopen(work, scratch, parts, env):
    base = Path(env["UGII_BASE_DIR"])
    signer = [work / "gb/runtime/agent/SignX86.exe", base / "UGII/SignLibrary.exe"]
    reader = scratch / "Reader.exe"
    csc = Path(env["WINDIR"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    refs = []
    for name in ("NXOpen.dll", "NXOpen.UF.dll", "NXOpen.Utilities.dll"):
        shutil.copyfile(base / "UGII/managed" / name, scratch / name)
        refs.append("/r:" + str(scratch / name))
    log = scratch / "verify.log"
    run(
        [
            csc,
            "/nologo",
            "/platform:x86",
            "/r:System.Web.Extensions.dll",
            *refs,
            f"/resource:{base / 'UGOPEN/NXSigningResource.res'},NXSigningResource.res",
            f"/out:{reader}",
            HERE / "Reopen.cs",
        ],
        scratch,
        env,
        log,
    )
    run([*signer, reader], scratch, env, log)
    run([*signer, "-verify", reader], scratch, env, log)
    require(b"is correctly signed" in log.read_bytes().lower(), "NX signature missing")
    results = []
    for name in ("KP08", "KP08-02"):
        target = scratch / (name + ".json")
        run([reader, parts / (name + ".prt"), target], scratch, env, log)
        results.append(read(target))
    return results


def check_reopen(records, step):
    main, detail = records
    require(
        main["drawingReferences"] == ["Rivets.prt"] and not detail["drawingReferences"],
        "Unexpected view-only reference",
    )
    require(
        len(main["members"]) == 30 and sum(m["solids"] for m in main["members"]) == 35,
        "The archived assembly did not load all 35 solids",
    )
    require(
        len(detail["members"]) == 1 and detail["members"][0]["solids"] == 1,
        "The housing sheet must reopen independently",
    )
    values = {}
    for i, result in enumerate(records, 1):
        (sheet,) = result["sheets"]
        require(
            sheet["name"] == f"KP08-0{i}"
            and sheet["size"] == [420, 297]
            and sheet["projection"] == "FirstAngle",
            "Unexpected sheet",
        )
        views = sheet["views"]
        expected = (
            {
                "KP08_FRONT": 2,
                "KP08_TOP": 2,
                "KP08_RIGHT": 2,
                "KP08_ISO": 2,
                "KP08_SECTION_AA": 2,
                "KP08_RIVETS": 3,
            }
            if i == 1
            else {
                "KP08_BOTTOM": 2,
                "SECTION_BB": 3,
                "DETAIL_C": 5,
                "KP08_SIDE_SLOTS": 2,
                "SECTION_DD_SLOT": 5,
            }
        )
        require(
            len(views) == len(expected)
            and {v["name"]: v["scale"] for v in views} == expected,
            f"Unexpected paper views or scales: {views}",
        )
        require(not any(v["stale"] for v in views), "Outdated view")
        sections = [v for v in views if v["section"]]
        require(
            len(sections) == i and all(v["hatches"] > 0 for v in sections),
            "Missing native hatching",
        )
        for d in result["dimensions"]:
            require(not d["retained"] and d["links"], "Detached dimension " + d["name"])
            name, value = d["name"], d["measured"]
            require(
                name not in values
                and isclose(value, step["expected_mm"][name], abs_tol=1e-5),
                f"Dimension differs from STEP: {name} = {value}",
            )
            values[name] = value
    require(values.keys() == step["expected_mm"].keys(), "Missing KP08 dimensions")
    return values


def paper_check(pdfs, dest):
    from merge_pdfs import merge
    from paper_gate import inspect_page

    labels = ("总装图", "安装接口详图")
    result = merge(
        [(p, p.stem + " " + title) for p, title in zip(pdfs, labels)], dest, verify=True
    )
    require(result["page_count"] == 2, "Expected two sheets")
    with pymupdf.open(dest) as doc:
        for i, page in enumerate(doc):
            check = inspect_page(page, PAPER)
            require(not check["issues"] and not check["images"], str(check))
            require(pdfs[i].stem in page.get_text(), "Missing drawing number")
            result["pages"][i].update(check)
            result["pages"][i]["source"] = pdfs[i].name
            page.get_pixmap(dpi=180, alpha=False).save(
                dest.parent / (pdfs[i].stem + ".png")
            )
    result["out"] = dest.name
    return result


def make_zip(dest, files):
    with ZipFile(dest, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            archive.write(path, path.name)


def publish(work, output, source=SOURCE):
    from exchange.plot import export_plot

    sys.path.insert(0, str(work / "gb/scripts"))
    require(
        read(work / "setup.json")["architecture"] == "x86",
        "KP08 workers target x86 NX 7.5",
    )
    inventory = verify_input(work, source)
    output.parent.mkdir(parents=True, exist_ok=True)
    require(not output.exists(), "Use a new directory")
    scratch = Path(tempfile.mkdtemp(prefix="qa-", dir=work))
    stage = scratch / "stage"
    stage.mkdir()
    evidence = stage / "verification"
    evidence.mkdir()
    env = dict(
        nx_environment(), UGII_TMP_DIR=str(scratch), TEMP=str(scratch), TMP=str(scratch)
    )
    python = Path(sys.executable)
    run(
        [
            REPO / ".venv/Scripts/python.exe",
            HERE / "measure.py",
            evidence / "step.json",
            source,
        ],
        scratch,
        env,
        scratch / "measure.log",
    )
    step = read(evidence / "step.json")
    require(
        isclose(inventory["volume_sum_mm3"], step["volume_sum_mm3"], rel_tol=1e-5),
        "Native and STEP solid volume sums differ",
    )
    run(
        [python, HERE / "assembly/run.py", work / "in01/KP08.prt", scratch.name],
        scratch,
        env,
        scratch / "assembly.log",
    )
    assembly = REPO / ".pipeline/n75/asm" / scratch.name / "deliver"
    drawing = read(assembly / "nx-readback.json")
    require(
        sorted(b["item"] for b in drawing["balloons"]) == list(range(1, 8))
        and all(b["attachment"] and b["occurrence"] for b in drawing["balloons"]),
        "Missing BOM leader",
    )
    save(
        evidence / "assembly.json",
        {k: drawing[k] for k in ("table", "cut", "solid_count", "balloons")},
    )
    run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            HERE / "mount/Run.ps1",
            "-SourceFolder",
            work / "in01",
            "-WorkDir",
            scratch / "mount",
        ],
        scratch,
        env,
        scratch / "mount.log",
    )
    mount = scratch / "mount/delivery"
    pdfs = [assembly / "KP08-01.pdf", mount / "KP08-02.pdf"]
    paper = paper_check(pdfs, stage / "KP08-NX75.pdf")
    save(evidence / "pdf.json", paper)
    prts = sorted(assembly.glob("*.prt")) + [mount / "KP08-02.prt"]
    require(
        len(prts) == 31,
        "Expected 30 assembly parts plus the independent installation drawing",
    )
    archive = stage / "KP08-NX75-PRT.zip"
    make_zip(archive, prts)
    unpacked = scratch / "relocated"
    with ZipFile(archive) as z:
        z.extractall(unpacked)
    records = reopen(work, scratch, unpacked, env)
    values = check_reopen(records, step)
    save(evidence / "reopen.json", records)
    plots = export_plot(stage / "KP08-NX75.pdf", scratch)
    make_zip(stage / "KP08-NX75-DXF.zip", [scratch / r["file"] for r in plots])
    save(evidence / "dxf.json", plots)
    require(
        all(sha(unpacked / p.name) == sha(p) for p in prts), "Archive contents changed"
    )
    require(inventory == verify_input(work, source), "Input changed during export")
    summary = {
        "nx": read(work / "setup.json")["nx_version"],
        "input": inventory,
        "drawing": "KP08",
        "status": "awaiting_review",
        "views": sum(len(r["sheets"][0]["views"]) for r in records),
        "checked_dimensions_mm": values,
        "files": {p.name: sha(p) for p in stage.iterdir() if p.is_file()},
    }
    save(evidence / "summary.json", summary)
    shutil.copytree(stage, output)
    print(output, scratch, sep="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    publish(
        args.work.resolve(strict=True),
        args.out.resolve(),
        args.source.resolve(strict=True),
    )
