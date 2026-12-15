"""Build an independent flat-bottom two-hole plate in NX 7.5 and export AP214."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
from prepare import nx_environment

MODEL = r"""
using System;
using NXOpen;
using NXOpen.UF;

internal static class PlateFixture
{
    static Tag Cut(UFModl model, Tag body, double[] origin, string diameter)
    {
        Tag feature, tool;
        model.CreateCyl1(FeatureSigns.Nullsign, origin, "12", diameter,
                         new[] {0.0, 0.0, 1.0}, out feature);
        model.AskFeatBody(feature, out tool);
        int count;
        Tag[] result;
        model.SubtractBodies(body, tool, out count, out result);
        if (count != 1) throw new InvalidOperationException("Cut did not yield one solid.");
        return result[0];
    }

    static void Main(string[] args)
    {
        Session session = Session.GetSession();
        Part part = session.Parts.NewDisplay(args[0], Part.Units.Millimeters);
        try
        {
            UFModl model = UFSession.GetUFSession().Modl;
            Tag block, body;
            model.CreateBlock1(FeatureSigns.Nullsign, new double[3], new[] {"44", "26", "8"}, out block);
            model.AskFeatBody(block, out body);
            body = Cut(model, body, new[] {10.0, 8.0, -1.0}, "5");
            Cut(model, body, new[] {32.0, 18.0, 3.0}, "4");
            part.Save(BasePart.SaveComponents.False, BasePart.CloseAfterSave.False).Dispose();
        }
        finally { part.Close(BasePart.CloseWholeTree.True, BasePart.CloseModified.CloseModified, null); }
    }
}
"""


def generate(work, out):
    work = work.resolve(strict=True)
    out = out.resolve()
    if out.suffix.lower() not in (".step", ".stp"):
        raise ValueError("Expected a STEP output path")
    if out.exists():
        raise FileExistsError(out)

    scratch = Path(tempfile.mkdtemp(prefix="gentest-plate-", dir=work))
    print(f"NX fixture run: {scratch}", flush=True)
    env = nx_environment()
    env.update(TEMP=str(scratch), TMP=str(scratch), UGII_TMP_DIR=str(scratch))
    base = Path(env["UGII_BASE_DIR"])
    ug = base / "UGII"
    translator = Path(env["STEP214UG_DIR"])
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    worker = scratch / "PlateFixture.exe"
    signer_host = work / "gb/runtime/agent/SignX86.exe"
    signer = ug / "SignLibrary.exe"
    prt = scratch / "plate_nx.prt"
    step = scratch / "plate_nx.step"
    source = scratch / "PlateFixture.cs"
    source.write_text(MODEL, encoding="ascii")
    refs = []
    for name in ("NXOpen.dll", "NXOpen.UF.dll", "NXOpen.Utilities.dll"):
        library = scratch / name
        shutil.copyfile(ug / "managed" / name, library)
        refs.append(f"/r:{library}")

    log_path = scratch / "console.log"
    with log_path.open("wb") as log:

        def run(*command):
            return subprocess.run(
                command,
                cwd=scratch,
                env=env,
                check=True,
                timeout=90,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

        resource = base / "UGOPEN/NXSigningResource.res"
        run(
            compiler,
            "/nologo",
            "/platform:x86",
            f"/out:{worker}",
            f"/resource:{resource},NXSigningResource.res",
            *refs,
            source,
        )
        run(signer_host, signer, worker)
        run(signer_host, signer, "-verify", worker)
        if b"is correctly signed" not in log_path.read_bytes().lower():
            raise RuntimeError(f"NX signature verification failed. See {log_path}")
        run(worker, prt)
        run(
            translator / "step214ug.exe",
            f"D={translator / 'ugstep214.def'}",
            f"O={step}",
            f"L={scratch / 'export.log'}",
            prt,
        )

    contents = step.read_bytes()
    if not contents.rstrip().endswith(b"END-ISO-10303-21;"):
        raise RuntimeError(f"NX produced an incomplete STEP export. See {log_path}")
    with out.open("xb") as target:
        target.write(contents)
    print(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    generate(args.work, args.out)
