"""Quiddity recognition in a separate interpreter from the OCCT measurement pass."""

import glob
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from prepare import save, sha


def recognize(source):
    # No text geometry is built here. Avoid indexing every installed system font
    # in build123d's optional drawing support (including malformed legacy fonts).
    original = glob.glob

    def no_fonts(path, *args, **kwargs):
        if str(path).lower().endswith(("*ttf", "*otf", "*ttc")):
            return []
        return original(path, *args, **kwargs)

    glob.glob = no_fonts
    try:
        from build123d import import_step
    finally:
        glob.glob = original
    import quiddity

    solids = import_step(str(source)).solids()
    results = []
    for i, solid in enumerate(solids):
        facts = {"index": i, "volume_mm3": solid.volume, "errors": []}
        for kind, reader in (
            ("holes", quiddity.recognise_holes),
            ("chamfers", quiddity.recognise_chamfers),
        ):
            try:
                facts[kind] = [asdict(item) for item in reader(solid)]
            except (ValueError, RuntimeError, IndexError, ArithmeticError) as error:
                facts[kind] = []
                facts["errors"].append({"feature": kind, "reason": str(error)})
        results.append(facts)
    return {
        "source_sha256": sha(source),
        "version": version("quiddity"),
        "solids": results,
    }


if __name__ == "__main__":
    save(Path(sys.argv[1]), recognize(Path(sys.argv[2])))
