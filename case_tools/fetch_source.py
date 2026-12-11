"""Fetch this audited STEP revision and check its content before writing a receipt."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from model import SOURCE_SHA256

REPOSITORY = "FreeCAD/FreeCAD-library"
COMMIT = "abe9eaf5243196137c68b25dda740b30dae6a423"
MODEL_PATH = "Electrical Parts/Motors/Stepper/NEMA/Nema-17_Mount_Bracket/Nema-17_MountBracket.step"
BLOB = "0664e1b2b9f2ee6fc363135279639f86ab01b044"
RAW = f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/{quote(MODEL_PATH)}"
BLOB_URL = f"https://api.github.com/repos/{REPOSITORY}/git/blobs/{BLOB}"


def read(url):
    with urlopen(Request(url, headers={"User-Agent": "cad-drawing-case-replay"}), timeout=18) as response:
        return response.read(500_000)


def publish(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise FileExistsError(f"Contents differ: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        name = Path(stream.name)
        stream.write(data)
    try:
        name.rename(path)
    finally:
        name.unlink(missing_ok=True)


def fetch(output, receipt):
    try:
        raw = read(RAW)
        transport = RAW
    except (OSError, URLError):
        entry = json.loads(read(BLOB_URL))
        if entry.get("sha") != BLOB or entry.get("encoding") != "base64":
            raise ValueError("Unexpected GitHub blob response")
        raw = base64.b64decode(entry["content"])
        transport = BLOB_URL
    sha = hashlib.sha256(raw).hexdigest()
    if sha != SOURCE_SHA256 or len(raw) != 164716:
        raise ValueError("Remote source identity differs from reviewed model")
    publish(output, raw)
    manifest = dict(source=RAW, transport=transport, commit=COMMIT, git_blob=BLOB,
                    bytes=len(raw),sha256=sha, retrieved_utc=datetime.now(timezone.utc).isoformat(),
                    model_author="Juan Jose Luna Espinosa", part_license="CC BY-SA 4.0",
                    license_evidence="CreatedBy, License and LicenseURL in the companion FCStd properties")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(f"{len(raw)} bytes, SHA-256 {sha}")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--receipt", type=Path, required=True)
    parsed = args.parse_args()
    fetch(parsed.out, parsed.receipt)

