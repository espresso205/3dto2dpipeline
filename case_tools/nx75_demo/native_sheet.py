"""Run a source-bound NXOpen sheet plan using the installed GB standalone executor."""

import shutil
import subprocess
import sys
import tempfile
from math import dist, isclose
from pathlib import Path
from zipfile import ZipFile

from . import generic, reflow
from .prepare import nx_environment, sha


def instrument(source):
    """Ask NX for the actual text boxes on the job copy, including after reopen."""
    source = generic.calibrate_views(source.encode("utf8")).decode("utf8")
    marker = 'row["x_mm"]=d.AnnotationOrigin.X;row["y_mm"]=d.AnnotationOrigin.Y;'
    if source.count(marker) != 1:
        raise ValueError("Unexpected NXOpen dimension receipt format")
    return source.replace(
        marker,
        marker
        + """
            double[] corner=new double[3]; double width,height;
            UFSession.GetUFSession().Drf.AskAnnotationTextBox(d.Tag,corner,out width,out height);
            row["text_box_mm"]=new double[]{corner[0],corner[1],width,height};
            row["dimension_type"]=d.GetType().Name;
    """,
    )


def invoke(folder, prt, kit, env, sheet=None):
    sys.path.insert(0, str(kit / "runtime"))
    try:
        from agent import runtime, standalone
    finally:
        sys.path.pop(0)
    folder.mkdir()
    base = Path(env["UGII_BASE_DIR"])
    src = folder / "Sheet.cs"
    src.write_text(
        instrument(runtime.journal_source()) if sheet else runtime.journal_source(),
        encoding="utf-8-sig",
    )
    request = {
        "request_id": "DrawingModel",
        "action": "draw" if sheet else "scan",
        "native_directory": str(folder),
        "native_source": str(prt),
        "source_sha256": sha(prt),
        "ug_base_dir": str(base),
        "execution_mode": "standalone",
        "exchange_formats": [],
        "plan": {"sheets": [sheet]} if sheet else {},
    }
    generic.save(folder / "request.json", request)
    with (folder / "execution.log").open("wb") as log:
        command = standalone.command(base, folder, src, env, log)
        subprocess.run(
            command,
            env=env,
            cwd=folder,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=300,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    result = generic.read(folder / "receipt.json")
    if (
        not result["ok"]
        or not result.get("copy_closed")
        or result["source_sha256"] != sha(prt)
        or result["native_prt_sha256"] != sha(folder / result["native_prt"])
        or not result["host_version"].startswith("7.5.")
    ):
        raise RuntimeError(f"NX failed to reopen {folder}: {result.get('error')}")
    return result


def convert(work, source, out, step, planner, kind):
    """Publish only after native close/reopen, vector audit and model checks."""
    kit = work / "gb"
    env = nx_environment()
    folder = Path(tempfile.mkdtemp(prefix="sheet-", dir=work))
    print(f"NX work directory: {folder}", file=sys.stderr, flush=True)
    env.update(TEMP=str(folder), TMP=str(folder), UGII_TMP_DIR=str(folder))
    prt, log = generic.import_step(source, folder, env, step["source_sha256"])
    generic.check_step_import(log, step["solids"])
    scan = invoke(folder / "scan", prt, kit, env)
    bodies = scan["geometry_reopen"]
    if len(bodies) != step["solids"]:
        raise generic.Rejected("NX solid count differs from STEP")
    sheet = planner(bodies)

    def render(candidate, iteration):
        job = folder / ("draw" if not iteration else f"reflow-{iteration}")
        return job, invoke(job, prt, kit, env, candidate)

    job, receipt, sheet, placement = reflow.fit(sheet, render)
    for rows in (receipt["geometry_before"], receipt["geometry_reopen"]):
        if len(rows) != len(bodies) or any(
            a["faces"] != b["faces"]
            or not isclose(a["volume_mm3"], b["volume_mm3"], rel_tol=1e-6)
            or dist(a["exact_bbox_mm"], b["exact_bbox_mm"]) > 0.001
            for a, b in zip(rows, bodies, strict=True)
        ):
            raise ValueError("NX drawing changed model geometry")
    (reopened,) = receipt["sheets_reopen"]
    if {v["id"] for v in reopened["views"]} != {
        "IX75_" + v["id"] for v in sheet["views"]
    } or any(v["out_of_date"] for v in reopened["views"]):
        raise ValueError("Native projection coverage differs")
    notes = {
        r["id"]: r for r in receipt["drafting_reopen"] if r["native_type"] == "Note"
    }
    for note in sheet["notes"]:
        n = notes[note["id"]]
        if (
            n["text"] != note["text"]
            or dist(n["position_mm"], [note["x_mm"], note["y_mm"]]) > 0.02
        ):
            raise ValueError("Native note changed: " + note["id"])
    dims = receipt["dimensions_reopen"]
    expected = {d["id"]: d for d in sheet["dimensions"]}
    if len(expected) != len(dims) or expected.keys() != {d["id"] for d in dims}:
        raise ValueError("Missing native dimension associations")
    for d in dims:
        goal = expected[d["id"]]
        if (
            len(d["associations"])
            < (1 if goal["kind"] in ("radius", "diameter") else 2)
            or d["decimal_places"] != goal["decimal_places"]
            or abs(d["actual_mm"] - goal["expected_mm"]) > 0.001
            or d["before_text"]
            != ([goal["before_text"]] if "before_text" in goal else [])
            or {a.get("view") for a in d["association_witnesses"]}
            != {"IX75_" + goal["view_id"]}
        ):
            raise ValueError(
                "Incorrect dimension, group or view after reopen: " + d["id"]
            )
    for v in receipt["r02_reopen"][0]["calibration"]:
        planned = next(p for p in sheet["views"] if p["id"] == v["id"])
        if dist(v["center_mm"], [planned["x_mm"], planned["y_mm"]]) > 0.2:
            raise ValueError("View not centered " + v["id"])
    sys.path.insert(0, str(kit / "scripts"))
    try:
        import paper_gate

        paper = paper_gate.check(
            job / "DRAWING.pdf",
            {"sheets": [sheet]},
            generic.read(kit / "references/gb-policy.json"),
        )
    finally:
        sys.path.pop(0)
    if paper["issues"]:
        raise ValueError(f"NX paper check failed {paper['issues']}")
    out.mkdir()
    files = {
        "drawing.pdf": receipt["exports"][0]["sha256"],
        "drawing.prt": receipt["native_prt_sha256"],
    }
    for name, path in (
        ("drawing.pdf", "DRAWING.pdf"),
        ("drawing.prt", receipt["native_prt"]),
    ):
        shutil.copyfile(job / path, out / name)
        if sha(out / name) != files[name]:
            raise ValueError("Native file hash mismatch")
    if len(receipt["dependencies"]) > 1:
        package = out / "drawing-prt.zip"
        with ZipFile(package, "x", compression=8) as archive:
            for item in receipt["dependencies"]:
                child = Path(item["copy"]).resolve(strict=True)
                if (
                    child.suffix.lower() != ".prt"
                    or not child.is_relative_to(job)
                    or sha(child) != item["copy_sha256"]
                ):
                    raise ValueError("Unverified assembly component")
                archive.write(child, child.relative_to(job))
        files["drawing-prt.zip"] = sha(package)
        files.pop("drawing.prt")
    evidence = {
        "status": "passed",
        "issues": [],
        "host_version": receipt["host_version"],
        "source_sha256": step["source_sha256"],
        "certificate_kind": kind,
        "sheets": [reopened],
        "views": [dict(v, sheet=sheet["name"]) for v in reopened["views"]],
        "dimensions": dims,
        "placement": placement,
        "notes": sheet["notes"],
        "artifacts": files,
        "paper_gate": paper,
        "manufacturing_release": False,
        "native_receipt_sha256": sha(job / "receipt.json"),
        "native_volume_mm3": sum(b["volume_mm3"] for b in bodies),
    }
    generic.save(out / "nx-check.json", evidence)
    return evidence
