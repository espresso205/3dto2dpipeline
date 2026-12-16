"""Single-piece adapter regressions, with opt-in tests against NX 7.5."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import generic
import pytest

WORK = Path(__file__).resolve().parents[2] / ".pipeline/nx75"
NATIVE = pytest.mark.skipif(
    os.environ.get("NX75_TEST_GENERIC_PART") != "1", reason="Requires local NX 7.5"
)


def test_uncertified_single_body_is_rejected(tmp_path):
    prt = tmp_path / "part.prt"
    prt.write_bytes(b"fixture")
    path = tmp_path / "j/drawing-types/single/representative-inventory.json"
    path.parent.mkdir(parents=True)
    generic.save(
        path,
        {
            "backend": "NX 7.5 NXOpen",
            "inputs": {str(prt): generic.sha(prt)},
            "instances": [{}],
            "occurrences": [{}],
            "issues": [],
        },
    )
    with pytest.raises(generic.Rejected, match="unsupported geometry"):
        generic.certified_case(
            tmp_path / "j",
            prt,
            1,
            {"status": "needs_input", "blocked": {"sample": "unsupported geometry"}},
        )


def test_publication_rolls_back_on_missing_file(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "drawing.pdf").write_bytes(b"fixture")
    out = tmp_path / "delivery"
    with pytest.raises(FileNotFoundError):
        generic.publish(staging, out)
    assert not out.exists()


def cli(source, out):
    return subprocess.run(
        [
            sys.executable,
            "-B",
            Path(generic.__file__),
            "--work",
            WORK,
            "--source",
            source,
            "--out",
            out,
        ],
        capture_output=True,
        encoding="utf-8",
        timeout=240,
        check=False,
        env=dict(os.environ, PYTHONUTF8="1"),
    )


@NATIVE
def test_native_periodic_plate_delivery(tmp_path):
    source = WORK.parents[1] / "cases/nx75-occt-plate/plate-occt.step"
    out = tmp_path / "delivery"
    result = cli(source, out)
    assert result.returncode == 0, result.stderr
    check = generic.read(out / "nx-check.json")
    assert len(check["seam_proof"]["matches"]) == 2
    assert len(check["dimensions"]) == 10
    assert len(check["sheets"]) == 1
    assert {v["id"] for v in check["views"]} == {
        "IX75_FRONT",
        "IX75_TOP",
        "IX75_SEC_H02",
    }
    assert all(d["associations"] for d in check["dimensions"])
    assert not check["manufacturing_release"]


@NATIVE
def test_native_bracket_delivery(tmp_path):
    import pymupdf

    (source,) = (WORK / "nt/nx75-preflight0/split").glob("*/P00001_bracket_B001.step")
    out = tmp_path / "delivery"
    result = cli(source, out)
    assert result.returncode == 0, result.stderr
    assert {path.name for path in out.iterdir()} == {
        "drawing.pdf",
        "drawing.prt",
        "nx-check.json",
    }
    check = generic.read(out / "nx-check.json")
    receipt = generic.read(Path(check["native_receipt"]))
    assert check["source_sha256"] == generic.sha(source)
    assert check["dimensions"] == receipt["dimensions_reopen"]
    assert {row["id"]: row["actual_mm"] for row in check["dimensions"]}[
        "H01_D"
    ] == pytest.approx(4)
    assert len(check["dimensions"]) == 10
    assert len(check["views"]) == 3
    assert not check["issues"] and not check["paper_gate"]["issues"]
    for filename, digest in check["artifacts"].items():
        assert generic.sha(out / filename) == digest
    with pymupdf.open(out / "drawing.pdf") as pdf:
        assert len(pdf) == len(check["paper_gate"]["pages"]) == 1

    existing = cli(source, out)
    assert existing.returncode == 1
    assert generic.read(out / "nx-check.json") == check


@NATIVE
def test_native_multibody_step_is_rejected(tmp_path):
    env = generic.nx_environment()
    env.update(TEMP=str(tmp_path), TMP=str(tmp_path), UGII_TMP_DIR=str(tmp_path))
    prt = tmp_path / "multi.prt"
    step = tmp_path / "multi.step"
    shutil.copyfile(WORK / "nt/nx75-models0/multibody.prt", prt)
    translator = Path(env["STEP214UG_DIR"])
    export = subprocess.run(
        [
            translator / "step214ug.exe",
            f"D={translator / 'ugstep214.def'}",
            f"O={step}",
            f"L={tmp_path / 'export.log'}",
            prt,
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert export.returncode == 0 and step.is_file(), export.stdout
    out = tmp_path / "delivery"
    result = cli(step, out)
    assert result.returncode == 3, result.stderr
    assert "2 solids" in result.stderr
    assert not out.exists()
