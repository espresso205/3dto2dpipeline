"""Fusion-hosted exchange check on a frozen drawing-only candidate."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import traceback

import adsk.core
import adsk.fusion


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def description(doc):
    design = adsk.fusion.Design.cast(doc.products.itemByProductType("DesignProductType"))
    if not design:
        raise RuntimeError("Imported document has no Design product")
    bodies = [body for comp in design.allComponents for body in comp.bRepBodies]
    if len(bodies) != 1 or not bodies[0].isSolid:
        raise ValueError("Expected exactly one solid body")
    return design, dict(solids=1, faces=bodies[0].faces.count, volume_mm3=bodies[0].volume*1000)


def run(context):
    app = adsk.core.Application.get()
    script = Path(__file__).resolve()
    job = script.with_name("case-folder.txt")
    case = Path(job.read_text(encoding="utf-8-sig").strip()) if job.exists() else script.parents[2]/"cases/nema17-r02"
    evidence = case/"evidence"
    final = evidence/"fusion-roundtrip"
    # Every created doc is a private temporary import owned by this script.
    active_at_start = app.activeDocument
    opened = []
    status = {"operation":"local_candidate_archive_roundtrip", "fusion_version":app.version,
              "candidate_source":"independent_drawing_only_step", "stages":[]}
    try:
        if final.exists():
            raise FileExistsError("A native receipt already exists; select a new case directory")
        candidate = case/"reconstruction/candidate.step"
        expected = json.loads((evidence/"offline-cases.json").read_text(encoding="utf-8"))["cases"][0]
        status["submitted_sha256"] = sha(candidate)
        if status["submitted_sha256"] != expected["expected_hashes"]["candidate"]:
            raise ValueError("Candidate identity changed")
        with TemporaryDirectory(prefix="fusion-roundtrip-",dir=evidence) as tmp:
            stage=Path(tmp)/"out"
            stage.mkdir()
            archive=stage/"candidate.f3d"
            step=stage/"reopened.step"
            imports=app.importManager
            imported=imports.importToNewDocument(imports.createSTEPImportOptions(str(candidate)))
            if not imported: raise RuntimeError("Candidate import failed")
            opened.append(imported)
            design,status["imported"]=description(imported)
            status["stages"].append("candidate_step_imported")
            export=design.exportManager
            if not export.execute(export.createFusionArchiveExportOptions(str(archive))):
                raise RuntimeError("F3D export failed")
            status["f3d_sha256"]=sha(archive)
            status["stages"].append("local_f3d_written")
            imported.close(False)
            opened.pop()
            reopened=imports.importToNewDocument(imports.createFusionArchiveImportOptions(str(archive)))
            if not reopened: raise RuntimeError("Archive reopen failed")
            opened.append(reopened)
            design,status["reopened"]=description(reopened)
            status["stages"].append("local_f3d_reopened")
            export=design.exportManager
            if not export.execute(export.createSTEPExportOptions(str(step))):
                raise RuntimeError("STEP export from reopened F3D failed")
            status["exported_step_sha256"]=sha(step)
            status["stages"].append("reopened_step_exported")
            status["status"]="completed"
            (stage/"receipt.json").write_text(json.dumps(status,indent=2),encoding="utf-8")
            stage.rename(final)
    except Exception:
        status["status"]="failed"
        status["error"]=traceback.format_exc()
        (evidence/"fusion-roundtrip-error.json").write_text(json.dumps(status,indent=2),encoding="utf-8")
    finally:
        for doc in reversed(opened):
            if doc and doc.isValid:
                doc.close(False)
        if active_at_start and active_at_start.isValid:
            active_at_start.activate()

