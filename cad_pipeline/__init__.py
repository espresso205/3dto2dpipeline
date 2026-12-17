"""Incremental STEP acquisition and orthographic drawing production."""

import os

# Recipe selection is process-wide so CLI, scheduler, catalogue and child jobs agree.
INTERX_RECIPE = "interx-step-915595c"
NX_R2 = "nx75-gb-20261214-r2"
NX_R3 = "nx75-gb-20261214-r3"
NX_R4 = "nx75-gb-20261214-r4"
NX_R5 = "nx75-gb-20261214-r5"
NX_R6 = "nx75-gb-20261217-r6"
NX_R7 = "nx75-gb-20261217-r7"
NX_R8 = "nx75-gb-20261217-r8"
NX_R9 = "nx75-gb-20261218-r9"
NX_RECIPE = "nx75-gb-20261218-r10"
NX_RECIPES = (NX_R2, NX_R3, NX_R4, NX_R5, NX_R6, NX_R7, NX_R8, NX_R9, NX_RECIPE)
ENGINES = {"interx": INTERX_RECIPE, "nx75": NX_RECIPE}
ENGINE = os.environ.get("CAD_DRAWING_ENGINE", "nx75")
if ENGINE not in ENGINES:
    raise ValueError(f"Unknown CAD_DRAWING_ENGINE {ENGINE!r}")
RECIPE = ENGINES[ENGINE]
UPSTREAM_PREFIXES = ("interx-step-", "nx75-gb-")
PROJECT_URL = "https://github.com/espresso205/3dto2dpipeline"
