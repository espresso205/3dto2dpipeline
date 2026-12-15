"""Build, sign and run the KP08 drawing worker in a fresh private directory."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prepare import nx_environment

REPO = Path(__file__).resolve().parents[3]
WORK = REPO / ".pipeline/n75/asm"
MANAGED = ("NXOpen.dll", "NXOpen.UF.dll", "NXOpen.Utilities.dll")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_command(args, scratch, env, log_path):
    result = subprocess.run(
        [str(arg) for arg in args],
        cwd=scratch,
        env=env,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=110,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    with log_path.open("ab") as log:
        log.write(result.stdout)
        log.write(result.stderr)
    if result.returncode:
        message = (result.stdout + result.stderr).decode("utf-8", "replace")
        raise RuntimeError(
            f"{Path(args[0]).name} exited {result.returncode}. {log_path}\n{message}"
        )
    return result.stdout


def audit_pdf(path, kit):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(kit / "scripts"))
    from paper_gate import inspect_page

    with fitz.open(path) as pdf:
        if len(pdf) != 1:
            raise ValueError("Expected one KP08-01 page")
        page = pdf[0]
        drawings = page.get_drawings()
        vectors = sum(len(path["items"]) for path in drawings)
        paper = inspect_page(
            page,
            {
                "width_mm": 420,
                "height_mm": 297,
                "line_group_mm": [0.50, 0.25],
                "frame_clearance_mm": 5.1,
                "frame": {
                    "style": "enterprise",
                    "margins_mm": {"left": 25, "top": 5, "right": 5, "bottom": 5},
                },
            },
        )
        searched = page.get_text()
        if (
            paper["issues"]
            or vectors < 100
            or paper["images"]
            or any(text not in searched for text in ("KP08-01", "42.4", "28.5", "A-A"))
        ):
            raise ValueError(
                f"NX vector drawing or searchable text failed validation: {paper}"
            )
        page.get_pixmap(matrix=fitz.Matrix(1.42, 1.42), alpha=False).save(
            path.with_suffix(".png")
        )
        return {
            **paper,
            "page_count": len(pdf),
            "vector_primitives": vectors,
            "extracted_text": searched,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input", type=Path, help="KP08.prt, with its 29 dependencies alongside it"
    )
    parser.add_argument("run_name", help="New directory name under .pipeline/n75/asm")
    args = parser.parse_args()
    source = args.input.resolve(strict=True)
    if source.name.lower() != "kp08.prt":
        parser.error("Expected root KP08.prt")
    if Path(args.run_name).name != args.run_name or args.run_name in (".", ".."):
        parser.error("Supply a fresh directory name under .pipeline/n75/asm")
    job = WORK / args.run_name
    job.mkdir(parents=True)
    bundle = job / "deliver"
    bundle.mkdir()
    scratch = job / "work"
    scratch.mkdir()

    parts = sorted(source.parent.glob("*.prt"))
    if len(parts) != 30:
        raise ValueError(f"Expected the full 30-file KP08 input, found {len(parts)}")
    input_hashes = {part.name: digest(part) for part in parts}
    for part in parts:
        copy = bundle / part.name
        shutil.copyfile(part, copy)
        if digest(copy) != input_hashes[part.name]:
            raise RuntimeError(f"Snapshot mismatch: {copy.name}")

    env = nx_environment()
    env.update(UGII_TMP_DIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
    base = Path(env["UGII_BASE_DIR"])
    ugii = base / "UGII"
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    signer = ugii / "SignLibrary.exe"
    sign_host = scratch / "SignX86.exe"
    resource = base / "UGOPEN/NXSigningResource.res"
    worker = scratch / "Kp08Assembly.exe"
    refs = []
    for name in MANAGED:
        shutil.copyfile(ugii / "managed" / name, scratch / name)
        refs.append("/reference:" + str(scratch / name))
    log = scratch / "nx.log"
    run_command(
        [
            csc,
            "/nologo",
            "/platform:x86",
            "/target:exe",
            "/codepage:65001",
            "/utf8output",
            "/out:" + str(worker),
            "/resource:" + str(resource) + ",NXSigningResource.res",
            "/r:System.Web.Extensions.dll",
            *refs,
            *sorted(Path(__file__).resolve().parent.glob("*.cs")),
        ],
        scratch,
        env,
        log,
    )
    sign_source = Path(__file__).resolve().parent.parent / "mount/SignX86.cs"
    run_command(
        [csc, "/nologo", "/platform:x86", "/out:" + str(sign_host), sign_source],
        scratch,
        env,
        log,
    )
    run_command([sign_host, signer, worker], scratch, env, log)
    verified = run_command([sign_host, signer, "-verify", worker], scratch, env, log)
    if b"is correctly signed" not in verified.lower():
        raise RuntimeError(f"NX managed signature could not be verified. {log}")
    run_command([worker, "draw", bundle], scratch, env, log)
    run_command([worker, "verify", bundle], scratch, env, log)
    pdf_info = audit_pdf(bundle / "KP08-01.pdf", source.parents[1] / "gb")
    if {part.name: digest(part) for part in parts} != input_hashes:
        raise RuntimeError("Input changed during snapshot or drawing")
    (bundle / "audit.json").write_text(
        json.dumps(
            {
                "source": str(source),
                "input_sha256": input_hashes,
                "bundle_sha256": {
                    part.name: digest(bundle / part.name) for part in parts
                },
                "drawing_sha256": digest(bundle / source.name),
                "pdf_sha256": digest(bundle / "KP08-01.pdf"),
                "pdf": pdf_info,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(bundle)


if __name__ == "__main__":
    main()
