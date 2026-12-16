"""Prepare a private copy of the 2026-12-14 NX 7.5 kit and import KP08."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RELEASE = "nx75_generic_gb_release_20261214"
ARCHIVE_SHA = "98d8a2d613dad5f419645b904ba5ace515616873597263e056e5a0d8f57bb46b"
SOURCE = REPO / "cases/kp08-interx-demo/KP08.step"
KP08_SHA = "36db30999125844222fce7c15c9e49a91fec92cd5776f96207fa4c2c48527e26"
COMPILERS = (
    "scripts/native.py",
    "split-skill/scripts/split.py",
    "split-skill/scripts/match_parts.py",
    "runtime/agent/runtime.py",
    "runtime/agent/standalone.py",
)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, record):
    path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def architecture(binary):
    # Managed DLLs can report I386 for AnyCPU. Test the native executable.
    with binary.open("rb") as f:
        f.seek(0x3C)
        f.seek(struct.unpack("<I", f.read(4))[0])
        if f.read(4) != b"PE\0\0":
            raise ValueError(f"Invalid PE header in {binary}")
        return {0x14C: "x86", 0x8664: "x64"}[struct.unpack("<H", f.read(2))[0]]


def nx_environment():
    import winreg

    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    key = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as machine:
        for name in ("UGII_BASE_DIR", "UGS_LICENSE_SERVER", "UGII_LANG"):
            if not env.get(name):
                try:
                    env[name] = winreg.QueryValueEx(machine, name)[0]
                except FileNotFoundError:
                    pass
    base = Path(env.get("UG75_BASE_DIR") or env["UGII_BASE_DIR"]).resolve(strict=True)
    ug = base / "UGII"
    for rel in (
        "UGII/ugraf.exe",
        "UGII/managed/NXOpen.dll",
        "UGII/ugfonts/chinesef.fnx",
        "UGII/SignLibrary.exe",
        "UGOPEN/NXSigningResource.res",
        "STEP214UG/step214ug.exe",
    ):
        if not (base / rel).is_file():
            raise FileNotFoundError(base / rel)
    env.update(
        UG75_BASE_DIR=str(base),
        UGII_BASE_DIR=str(base),
        UGII_ROOT_DIR=str(ug) + os.sep,
        STEP214UG_DIR=str(base / "STEP214UG") + os.sep,
        PATH=os.pathsep.join(
            map(
                str,
                (ug, ug / "managed", base / "STEP214UG", base / "DXFDWG", env["PATH"]),
            )
        ),
    )
    return env


def signing_host(kit):
    """Run Siemens' managed SignLibrary entry point in an x86 process on x64 Windows."""
    folder = kit / "runtime/agent"
    host = folder / "SignX86.exe"
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    subprocess.run(
        [
            csc,
            "/nologo",
            "/platform:x86",
            f"/out:{host}",
            Path(__file__).with_name("mount") / "SignX86.cs",
        ],
        check=True,
    )
    changes = {
        "standalone.py": [
            ("[signer,str(exe)]", "[host,signer,str(exe)]"),
            ('[signer,"-verify",str(exe)]', '[host,signer,"-verify",str(exe)]'),
        ],
        "runtime.py": [("[str(signer), *switches", "[host, str(signer), *switches")],
    }
    for name, replacements in changes.items():
        path = folder / name
        text = path.read_text(encoding="utf-8")
        for old, new in replacements:
            if text.count(old) != 1:
                raise ValueError(f"Unexpected SignLibrary call in {name}")
            text = text.replace(old, new)
        path.write_text(
            text + '\nhost = str(Path(__file__).with_name("SignX86.exe"))\n',
            encoding="utf-8",
            newline="\n",
        )


def install_kit(archive, work, arch):
    if sha(archive) != ARCHIVE_SHA:
        raise ValueError(
            "Unrecognized archive. This adapter targets the supplied RAR only."
        )
    subprocess.run(["tar.exe", "-xf", archive, "-C", work], check=True)
    release = work / RELEASE
    for line in (release / "SHA256SUMS.txt").read_text().splitlines():
        digest, name = line.split("  ", 1)
        # This RAR contains the expanded folder, not the ZIP named in the list.
        if name.endswith(".md") and sha(release / name) != digest:
            raise ValueError(f"Wrong release file hash: {name}")
    kit = work / "gb"
    shutil.copytree(release / "nx75-generic-gb", kit)
    if arch == "x86":
        for rel in COMPILERS:
            path = kit / rel
            b = path.read_bytes()
            if (
                b.count(b"/platform:x64") != 1
                or b.count(b"Microsoft.NET/Framework64/") != 1
            ):
                raise ValueError(f"Unexpected compiler flags in {rel}")
            path.write_bytes(
                b.replace(b"/platform:x64", b"/platform:x86").replace(
                    b"Microsoft.NET/Framework64/", b"Microsoft.NET/Framework/"
                )
            )
        signing_host(kit)
    return kit


def import_kp08(folder, env):
    if sha(SOURCE) != KP08_SHA:
        raise ValueError(
            "The drawing profile is only verified for the original KP08 STEP"
        )
    folder.mkdir()
    source = folder / "KP08.stp"
    shutil.copyfile(SOURCE, source)
    translator = Path(env["STEP214UG_DIR"])
    with (folder / "console.txt").open("wb") as log:
        subprocess.run(
            [
                translator / "step214ug.exe",
                f"D={translator / 'step214ug.def'}",
                f"O={folder / 'KP08.prt'}",
                f"L={folder / 'KP08.log'}",
                source,
            ],
            env=dict(env, UGII_TMP_DIR=str(folder)),
            cwd=folder,
            check=True,
            timeout=180,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    root = folder / "KP08.prt"
    if (
        not root.is_file()
        or len(list(folder.glob("*.prt"))) != 30
        or sha(source) != KP08_SHA
        or sha(SOURCE) != KP08_SHA
    ):
        raise RuntimeError(f"KP08 import incomplete. See {folder / 'KP08.log'}")
    return root


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, required=True, help="New short ASCII directory")
    p.add_argument(
        "--archive", type=Path, default=Path.home() / "Downloads" / (RELEASE + ".rar")
    )
    p.add_argument(
        "--split", action="store_true", help="Also run the original full part preflight"
    )
    p.add_argument(
        "--tools-only",
        action="store_true",
        help="Install the feature tools in an existing workspace",
    )
    args = p.parse_args()
    work = args.work.resolve()
    if args.tools_only:
        if not (work / "setup.json").is_file():
            p.error("Run the initial setup first")
        install_tools(work)
        return
    env = nx_environment()
    nx = Path(env["UGII_BASE_DIR"])
    arch = architecture(nx / "UGII/ugraf.exe")
    work.mkdir(parents=True)
    kit = install_kit(args.archive.resolve(), work, arch)
    install_tools(work)
    python = work / "active/Scripts/python.exe"
    subprocess.run(["uv", "venv", "--python", "3.12", python.parents[1]], check=True)
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            python,
            "-r",
            kit / "requirements.txt",
            "pymupdf==1.26.7",
            "pillow",
        ],
        check=True,
    )
    version = subprocess.check_output(
        [
            python,
            "-c",
            "from agent.runtime import installation;print(installation()[1])",
        ],
        cwd=kit / "runtime",
        env=env,
        text=True,
    ).strip()
    root = import_kp08(work / "in01", env)
    record = {
        "nx_version": version,
        "architecture": arch,
        "archive_sha256": ARCHIVE_SHA,
        "source_sha256": KP08_SHA,
        "compiler_adaptations": list(COMPILERS) if arch == "x86" else [],
        "root": str(root),
        "python": str(python),
    }
    save(work / "setup.json", record)
    if args.split:
        job = kit / "jobs/kp1"
        with (work / "preflight.log").open("wb") as log:
            result = subprocess.run(
                [
                    python,
                    "scripts/part_drawings.py",
                    "preflight",
                    "--source",
                    root,
                    "--out",
                    job,
                ],
                cwd=kit,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=1800,
            )
        if not (job / "preflight.json").is_file():
            raise RuntimeError(f"NX preflight failed. See {work / 'preflight.log'}")
        report = json.loads((job / "preflight.json").read_bytes())
        if (
            not report["complete"]
            or len(report["instances"]) != 35
            or report["issues"]
            or len(report["inputs"]) != 30
        ):
            raise RuntimeError("Incomplete KP08 assembly inventory")
        # Preserve the original part planner's refusal separately from assembly drawing.
        record.update(
            preflight_returncode=result.returncode,
            part_plans=sum("plan" in row for row in report["drawing_types"]),
        )
        save(work / "setup.json", record)
        if result.returncode and not (
            result.returncode == 1
            and report["drawing_types"]
            and all(row.get("blocked") for row in report["drawing_types"])
        ):
            result.check_returncode()
    print(json.dumps(record, indent=2))


def install_tools(work):
    python = work / "tools/Scripts/python.exe"
    if not python.exists():
        subprocess.run(
            ["uv", "venv", "--python", "3.12", python.parents[1]], check=True
        )
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            python,
            "quiddity==0.3.12",
            "draftwright==0.6.0a2",
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
