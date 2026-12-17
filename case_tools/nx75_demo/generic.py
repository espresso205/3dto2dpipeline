"""Import a single STEP solid and publish its audited NX 7.5 drawing."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
if __package__:
    from .compact import compact_plan
    from .prepare import REPO, nx_environment, sha
    from .seams import INCIDENCE, planning_brep
else:
    from compact import compact_plan
    from prepare import REPO, nx_environment, sha
    from seams import INCIDENCE, planning_brep


class Rejected(ValueError):
    """NX evidence or the GB drawing checks disqualify this input."""


class WrappedSolid(Rejected):
    """A valid solid is inside an assembly, outside the part planner's scope."""


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def import_step(source, scratch, env, digest, title="part"):
    folder = scratch / "in"
    folder.mkdir()
    label = re.sub("[^a-zA-Z0-9_-]+", "_", title).strip("_-")[:20] or "part"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", label, re.IGNORECASE):
        label = "part_" + label
    step = folder / (label + ".stp")
    prt = folder / (label + ".prt")
    shutil.copyfile(source, step)
    if sha(step) != digest:
        raise RuntimeError("STEP changed while it was being copied")
    translator = Path(env["STEP214UG_DIR"])
    receipt = folder / "step214.log"
    with (folder / "import.log").open("wb") as log:
        result = subprocess.run(
            [
                translator / "step214ug.exe",
                f"D={translator / 'step214ug.def'}",
                f"O={prt}",
                f"L={receipt}",
                step,
            ],
            cwd=folder,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=150,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    if result.returncode or not prt.is_file() or not receipt.is_file():
        raise Rejected(f"STEP214UG could not import a native PRT. See {receipt}")
    return prt, receipt


def check_step_import(receipt, count=1):
    text = receipt.read_text(encoding="ascii", errors="replace")
    outcomes = {
        "Total number of solids input for this translation": count,
        "Number of solids created without body validation faults": count,
        "Number of solids created with body validation fault(s)": 0,
        "Number of solids ending up as sheet bodies": 0,
    }
    for label, expected in outcomes.items():
        actual = re.findall(re.escape(label) + r"[ \t]*:[ \t]*(\d+)", text)
        if actual != [str(expected)]:
            raise Rejected(
                f"STEP214UG could not confirm import of {count} solids ({label}: {actual}). See {receipt}"
            )


def stage_kit(kit, copy):
    # The upstream CLI confines --out to its own root. Only patch this job's copy.
    for name in ("scripts", "split-skill", "drawing-skill", "runtime", "references"):
        shutil.copytree(
            kit / name,
            copy / name,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
        )
    # NX 7.5's front-facing section puts the high rim above the view centre.
    # The kit mirrors that Y coordinate, placing short outside labels on
    # the upper extension line. Correct the candidate points before layout
    # solving and certification, keeping the original model anchors intact.
    plan = copy / "scripts/r02_plan.py"
    content = plan.read_bytes()
    old = b"sy+(h/2-z)/den"
    if content.count(old) != 1:
        raise ValueError("Unrecognised blind-hole section placement rule")
    plan.write_text(
        compact_plan(content.decode("utf-8").replace(old.decode(), "sy+(z-h/2)/den")),
        encoding="utf-8",
        newline="",
    )
    engineering = copy / "runtime/native/Engineering.cs"
    marker = b'if(label==Tag.Null)throw new InvalidOperationException("Missing native section label");'
    data = engineering.read_bytes()
    if data.count(marker) != 1:
        raise ValueError("Unrecognised NX section line style")
    engineering.write_bytes(
        data.replace(
            marker,
            marker
            + b"""
                if (Text(spec,"parent","")=="FRONT" && !spec.ContainsKey("section_matrix")) {
                    Tag sx; draw.AskSxlineOfSxview(tag,out sx);
                    SectionLine lineObject=(SectionLine)NXOpen.Utilities.NXObjectManager.Get(sx);
                    SectionLineStyleBuilder editor=p.Drafting.SectionLines.CreateSectionLineStyleBuilder(lineObject);
                    try {editor.BorderToArrowDistance=32;editor.Commit();}
                    finally {editor.Destroy();}
                }""",
        )
    )
    # Calibrate after NX has computed the actual view border. Dimensions,
    # section lines and all view-dependent geometry are created afterwards.
    native = copy / "runtime/native/Native.cs"
    native.write_bytes(calibrate_views(native.read_bytes()))


def calibrate_views(content):
    # The imported model origin can otherwise plot as an isolated cross
    # outside the part. Hide only standalone points at the global origin.
    marker = b"foreach(CartesianCoordinateSystem csys in part.CoordinateSystems)csys.Blank();"
    if content.count(marker) != 1:
        raise ValueError("Unrecognised NX construction geometry rule")
    content = content.replace(
        marker,
        marker
        + b"""
                    foreach (NXOpen.Point pt in part.Points) {
                        Point3d pos = pt.Coordinates;
                        if (pos.X == 0 && pos.Y == 0 && pos.Z == 0) pt.Blank();
                    }""",
    )
    old = b'view.SetName("IX75_"+Text(spec,"id","VIEW"));view.Update();'
    if content.count(old) != 1:
        raise ValueError("Unrecognised NX base view placement rule")
    return content.replace(
        old,
        old
        + b"""
            if (r02 && spec.ContainsKey("calibration_model_mm")) {
                double[] center = Paper(view, spec["calibration_model_mm"]);
                double x = Number(spec,"x_mm",80), y = Number(spec,"y_mm",80);
                if (Math.Abs(x-center[0]) > 0.001 || Math.Abs(y-center[1]) > 0.001) {
                    Point3d origin = view.GetDrawingReferencePoint();
                    view.MoveView(new Point3d(origin.X+x-center[0], origin.Y+y-center[1], 0));
                    view.Update();
                }
            }
            """,
    )


def gb_command(kit, job, prt, env, command, label, *extra):
    scratch = kit.parent
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            kit / "scripts/part_drawings.py",
            command,
            "--source",
            prt,
            "--out",
            job,
            *extra,
        ],
        cwd=kit,
        env=env,
        capture_output=True,
        timeout=240,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    (scratch / f"{label}.stdout.json").write_bytes(result.stdout)
    (scratch / f"{label}.stderr.log").write_bytes(result.stderr)
    try:
        response = json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError(
            f"GB {command} did not return JSON. See {scratch / (label + '.stderr.log')}"
        ) from error
    return result.returncode, response


def native_inventory(job, prt, scan):
    path = job / "drawing-types/single/representative-inventory.json"
    if not path.is_file():
        raise RuntimeError(scan.get("reason") or "NX native inventory was not produced")
    inventory = read(path)
    if inventory["backend"] != "NX 7.5 NXOpen" or inventory["inputs"].get(
        str(prt)
    ) != sha(prt):
        raise RuntimeError("NX inventory does not match the imported PRT")
    solids, occurrences = len(inventory["instances"]), len(inventory["occurrences"])
    if solids == 1 and occurrences > 1 and not inventory["issues"]:
        raise WrappedSolid("One NX solid in a multi-level assembly")
    if solids != 1 or occurrences != 1 or inventory["issues"]:
        raise Rejected(
            f"Expected one fully loaded NX solid in one part. Native inventory found "
            f"{solids} solids, {occurrences} occurrences, issues={inventory['issues']}"
        )
    return inventory


def certified_case(job, prt, code, scan):
    native_inventory(job, prt, scan)
    if code or scan["status"] != "preflight_ready":
        raise Rejected(
            f"GB could not certify the solid: {scan.get('blocked') or scan.get('reason') or scan}"
        )
    preflight = read(job / "preflight.json")
    (drawing,) = preflight["drawing_types"]
    if (
        not preflight["complete"]
        or not drawing.get("certificate")
        or not drawing.get("plan")
        or drawing.get("blocked")
    ):
        raise Rejected(
            f"GB certification incomplete: {drawing.get('blocked') or drawing.get('reason')}"
        )
    return drawing


def plan_part(kit, prt, env, source, digest, step, receipt):
    job = kit / "j"
    code, scan = gb_command(kit, job, prt, env, "scan-and-plan", "01-scan")
    if not (
        scan.get("status") == "needs_input"
        and not scan.get("issues")
        and list(scan.get("blocked", {}).values()) == [INCIDENCE]
    ):
        drawing = certified_case(job, prt, code, scan)
        check_step_import(receipt)
        return job, drawing, None

    # Preserve the raw scan, PRT and initial refusal. Retry only for proven
    # periodic boundaries, through the same GB certificate and both audits.
    inventory = native_inventory(job, prt, scan)
    check_step_import(receipt)
    if step is None:
        path = kit.parent / "step.json"
        subprocess.run(
            [
                REPO / ".venv/Scripts/python.exe",
                Path(__file__).with_name("measure.py"),
                path,
                source,
            ],
            env=env,
            check=True,
            timeout=150,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        step = read(path)
    if step["source_sha256"] != digest:
        raise Rejected("STEP measurements belong to another source")
    key = inventory["instances"][0]["geometry_key"]
    if set(inventory["geometry"]) != {key}:
        raise Rejected("Expected a single native geometry record")
    raw = inventory["geometry"][key]
    try:
        boundary, matches = planning_brep(raw, step)
    except ValueError as error:
        raise Rejected(f"GB could not certify the solid: {error}") from error
    copy = kit.parent / "planning-inventory.json"
    save(copy, dict(inventory, geometry={key: boundary}))
    job = kit / "periodic"
    drawing = certified_case(
        job,
        prt,
        *gb_command(
            kit, job, prt, env, "scan-and-plan", "01-periodic", "--inventory", copy
        ),
    )
    return job, drawing, {"raw_brep": raw, "matches": matches}


def audit_case(job, drawing, code, response, *, final=False):
    audit_path = job / "audit.json"
    if not audit_path.is_file() or read(audit_path) != response:
        raise RuntimeError(
            f"GB audit report is unavailable or inconsistent: {response}"
        )
    (case,) = response["cases"]
    if case["drawing_type"] != drawing["id"]:
        raise RuntimeError("GB audit case differs from the certified drawing")
    if (
        code
        or response["status"] != "audited"
        or case["status"] != "audited"
        or case["issues"]
    ):
        raise Rejected(
            f"GB {'final' if final else 'plan'} audit: {case['issues'] or case.get('blocked_reason') or response['status']}"
        )
    return case


def verified_delivery(job, prt, drawing, case):
    record = read(job / "progress.json")[drawing["id"]]
    if record.get("delivery_complete") is not True:
        raise Rejected(
            f"Native drawing delivery incomplete: {record.get('review_notes') or record.get('reason') or record['status']}"
        )
    workflow_id, job_id = record["workflow_id"], record["job_id"]
    workflow = read(job / "data/workflows" / f"{workflow_id}.json")
    native_job = job / "data/jobs" / job_id
    status = read(native_job / "status.json")
    receipt_path = native_job / "native/receipt.json"
    receipt = read(receipt_path)
    if (
        status.get("receipt_sha256") != sha(receipt_path)
        or receipt.get("ok") is not True
        or not str(receipt.get("host_version", "")).startswith("7.5.")
        or receipt.get("execution_mode") != "standalone"
        or receipt.get("request_id") != status["request"]["request_id"]
        or receipt.get("source_sha256") != sha(prt)
    ):
        raise Rejected("NX saved/reopened receipt identity or source hash differs")
    checks = workflow["delivery"]["checks"]
    if (
        workflow.get("delivery_complete") is not True
        or workflow.get("job_id") != job_id
        or workflow["deliverables"] != record["deliverables"]
        or checks["native_geometry"]["solid_occurrence_count"] != 1
        or not checks["native_geometry"]["ok"]
        or not checks["native_drawing"]["ok"]
        or receipt.get("copy_closed") is not True
    ):
        raise Rejected("GB workflow lacks completed native geometry and drawing checks")
    dimensions = receipt["dimensions_reopen"]
    sheets = receipt["sheets_reopen"]
    if (
        len(dimensions) != checks["native_drawing"]["dimension_count"]
        or [s["name"] for s in sheets] != receipt["sheet_names"]
    ):
        raise Rejected(
            "Native reopened sheet or dimension coverage differs from the delivery"
        )
    paper = case.get("pdf_gate")
    if not paper or paper["issues"] or len(paper["pages"]) != len(sheets) or not sheets:
        raise Rejected(f"paper_gate did not pass every reopened sheet: {paper}")
    artifacts = {}
    (pdf_export,) = [row for row in receipt["exports"] if row["format"] == "pdf"]
    for suffix, digest in (
        ("prt", receipt["native_prt_sha256"]),
        ("pdf", pdf_export["sha256"]),
    ):
        (artifact,) = [row for row in record["deliverables"] if row["format"] == suffix]
        path = Path(artifact["path"]).resolve(strict=True)
        if (
            not path.is_relative_to(job / "output")
            or sha(path) != digest
            or artifact["sha256"] != digest
        ):
            raise Rejected(
                f"Delivered {suffix.upper()} differs from the native receipt"
            )
        artifacts[suffix] = path
    views = [
        dict(view, sheet=sheet["name"]) for sheet in sheets for view in sheet["views"]
    ]
    if (
        not views
        or any(not sheet["views"] for sheet in sheets)
        or any(view["out_of_date"] for view in views)
    ):
        raise Rejected("Native receipt contains missing or out-of-date drawing views")
    return artifacts, {
        "status": "passed",
        "issues": [],
        "dimensions": dimensions,
        "sheets": sheets,
        "views": views,
        "workflow_review_state": record["status"],
        "paper_gate": paper,
        "certificate_kind": drawing["certificate"]["kind"],
        "native_prt_source_sha256": receipt["source_sha256"],
        "native_receipt": str(receipt_path),
        "native_receipt_sha256": status["receipt_sha256"],
        "host_version": receipt["host_version"],
        "workflow_id": workflow_id,
        "job_id": job_id,
        "manufacturing_release": False,
    }


def publish(staging, out):
    out.mkdir(parents=True, exist_ok=False)
    created = []
    try:
        # Write the verified receipt last as the completed-publication marker.
        for name in ("drawing.pdf", "drawing.prt", "nx-check.json"):
            target = out / name
            with (staging / name).open("rb") as ready, target.open("xb") as output:
                created.append(target)
                shutil.copyfileobj(ready, output)
    except BaseException:
        for path in reversed(created):
            path.unlink()
        out.rmdir()
        raise


def convert(work, source, out, title="part", *, step=None):
    work = work.resolve(strict=True)
    source = source.resolve(strict=True)
    out = out.resolve()
    if not source.is_file() or source.suffix.lower() not in (".step", ".stp"):
        raise ValueError("Expected a STEP (.step or .stp) file")
    if out.exists():
        raise FileExistsError(f"Output directory must be new: {out}")
    kit = work / "gb"
    if not (kit / "scripts/part_drawings.py").is_file():
        raise ValueError(f"Missing original GB CLI under {kit}")
    if out.is_relative_to(kit.resolve()):
        raise ValueError("Choose an output directory outside the original GB package")
    scratch = Path(tempfile.mkdtemp(prefix="gentest-", dir=work))
    print(f"NX work directory: {scratch}", file=sys.stderr, flush=True)
    env = nx_environment()
    env.update(
        UGII_TMP_DIR=str(scratch),
        TEMP=str(scratch),
        TMP=str(scratch),
        XDG_CACHE_HOME=str(scratch),
        PYTHONDONTWRITEBYTECODE="1",
    )
    digest = sha(source)
    prt, import_receipt = import_step(source, scratch, env, digest, title)
    local_kit = scratch / "gb"
    stage_kit(kit, local_kit)
    job, drawing, seam_proof = plan_part(
        local_kit, prt, env, source, digest, step, import_receipt
    )
    audit_case(
        job, drawing, *gb_command(local_kit, job, prt, env, "audit", "02-plan-audit")
    )
    deadline = time.monotonic() + 240
    attempt = 0
    while True:
        attempt += 1
        code, run = gb_command(
            local_kit, job, prt, env, "run", f"03-run-{attempt}", "--mode", "standalone"
        )
        if run["status"] not in {"prepared", "queued", "running"}:
            break
        if code or time.monotonic() >= deadline:
            raise RuntimeError(f"GB standalone drawing did not finish in {job}")
        time.sleep(1)
    code_audit, audit = gb_command(local_kit, job, prt, env, "audit", "04-final-audit")
    if code or run["status"] != "review_required":
        record = run.get("results", {}).get(drawing["id"], {})
        job_id = record.get("job_id")
        status_path = job / "data/jobs" / job_id / "status.json" if job_id else None
        delivery = (
            read(status_path).get("delivery", {})
            if status_path and status_path.is_file()
            else {}
        )
        reason = (
            delivery.get("errors")
            or record.get("reason")
            or run.get("reason")
            or run["status"]
        )
        if run["status"] in {"execution_unknown", "needs_connection", "failed"}:
            raise RuntimeError(f"GB standalone execution failed: {reason}")
        raise Rejected(f"GB standalone drawing failed: {reason}")
    case = audit_case(job, drawing, code_audit, audit, final=True)
    artifacts, evidence = verified_delivery(job, prt, drawing, case)
    if seam_proof:
        evidence["seam_proof"] = seam_proof
    if sha(source) != digest:
        raise RuntimeError("Original STEP changed during conversion")
    evidence.update(
        source=str(source),
        source_sha256=digest,
        audit=str(job / "audit.json"),
        step214_receipt=str(import_receipt),
        artifacts={f"drawing.{kind}": sha(path) for kind, path in artifacts.items()},
    )
    staging = scratch / "publish"
    staging.mkdir()
    for kind, path in artifacts.items():
        target = staging / f"drawing.{kind}"
        shutil.copyfile(path, target)
        if sha(target) != evidence["artifacts"][target.name]:
            raise RuntimeError(f"Delivery file changed while being copied: {path}")
    save(staging / "nx-check.json", evidence)
    publish(staging, out)
    return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("work", "source", "out"):
        parser.add_argument(f"--{option}", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        convert(args.work, args.source, args.out)
    except Rejected as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 3
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        subprocess.SubprocessError,
    ) as error:
        print(f"NX adapter failed: {error}", file=sys.stderr)
        return 1
    print(args.out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
