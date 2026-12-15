"""Incremental STEP acquisition and orthographic drawing production."""

import os

# Recipe selection is process-wide so CLI, scheduler, catalogue and child jobs agree.
INTERX_RECIPE = "interx-step-915595c"
NX_RECIPE = "nx75-gb-20261214-r2"
ENGINES = {"interx": INTERX_RECIPE, "nx75": NX_RECIPE}
ENGINE = os.environ.get("CAD_DRAWING_ENGINE", "interx")
if ENGINE not in ENGINES:
    raise ValueError(f"Unknown CAD_DRAWING_ENGINE {ENGINE!r}")
RECIPE = ENGINES[ENGINE]
UPSTREAM_PREFIXES = ("interx-step-", "nx75-gb-")
PROJECT_URL = "https://github.com/espresso205/3dto2dpipeline"
