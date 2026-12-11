# Drawing Workbench Handoff Implementation Plan

> **For agentic workers:** Execute inline in this task, one independently verifiable task at a time. Keep each test cycle focused.

**Goal:** Complete the drawing-generation and workbench gaps listed in `docs/handoff-drawing-workbench.md`, preserving the approved Q01-r03 master and immutable existing packs.

**Architecture:** Extend the existing STEP-to-drawing path in `benchmark_drawing.py`, `engineering.py`, `sheets.py`, and `drawing_checks.py`. Keep export, revision repair, Fusion diagnostics, and page behavior behind the existing workbench API and static pages, binding new evidence to existing revision and pack records.

**Tech Stack:** Python 3.12, FastAPI, ezdxf, PyMuPDF, SimpleCADAPI/OCCT, vanilla JavaScript and CSS, unittest, Playwright/browser acceptance.

[Handoff](../../handoff-drawing-workbench.md)　[Verified outcomes and delivery artifacts](../../drawing-workbench-delivery.md)

## Global Constraints

- Use the approved NEMA-17 Q01 drawing revision 03 as the visual template.
- Preserve old frozen packs and their attachment digests.
- Produce printable PDF and one PNG per page for each new or revised drawing.
- Bind dimensions to original STEP features and reread saved DXF definitions and displayed values.
- Keep drawing verification separate from reconstruction scoring.
- Public archives contain selected drawing media and public materials only; paired archives include matching GT STEP files.
- Label current Fusion configuration, requested model and actual invocation evidence separately.

---

### Task 1: Chinese drawing sheets and STEP-bound dimensions

**Files:** `cad_pipeline/engineering.py`, `cad_pipeline/sheets.py`, `cad_pipeline/drawing_checks.py`, `cad_pipeline/benchmark_drawing.py`, `case_tools/test_drawing.py`, `case_tools/test_workbench.py`.

- [x] Cover Chinese title fields, parameterized drawing identity/date/sheet count, and structured readback that does not depend on English annotation tokens.
- [x] Add a through-hole-plate fixture that fits on one page and assert PDF, PNG, and DXF page counts agree.
- [x] Add regression assertions for the five-page sprocket feature inventory and for relocated-hole, missing-depth, and omitted-instance cases.
- [x] Implement the minimum template and feature-readback changes to pass those tests, retaining the NEMA-r03 master files unchanged.
- [x] Reopen the generated DXF and render each PDF page and PNG, then inspect the through-hole plate and sprocket A4 outputs on screen.

### Task 2: PDF and PNG exports

**Files:** `cad_pipeline/workbench/packs.py`, `cad_pipeline/workbench/api.py`, `pipeline.py`, `cad_pipeline/workbench/static/catalogue.js`, `case_tools/test_workbench.py`.

- [x] Verify that CLI export accepts PDF or PNG, web selections preserve the chosen format, and frozen manifests enumerate ordered pages with accurate digests.
- [x] Keep PDF as the CLI default and export the exact PNG images reviewed for each PDF page.
- [x] Verify public ZIPs contain only the selected media and matching public documents, while paired ZIPs contain the same files and the corresponding GT STEP.
- [x] Run the targeted pack tests and `verify-workbench` against the local inventory.

### Task 3: Drawing verification and first-review repair

**Files:** `cad_pipeline/drawing_checks.py`, `cad_pipeline/auto_review.py`, `cad_pipeline/workbench/edited.py`, `cad_pipeline/workbench/api.py`, `cad_pipeline/workbench/library.py`, `cad_pipeline/workbench/static/app.js`, `cad_pipeline/workbench/static/review-actions.js`, `case_tools/test_workbench.py`.

- [x] Cover a repair task bound to parent revision, STEP digest, review issues, and task ID, including idempotent repeated requests.
- [x] Verify that a geometry failure remains returned even when reconstruction scoring is high and a complete drawing can still be sampled when reconstruction scoring is low.
- [x] Implement task lifecycle persistence and child-revision generation through the shared drawing worker and revision inventory. Retain parent drawings and attempts on failure.
- [x] Render both deliverables and rerun structured geometric readback before a repaired child can become pack-eligible.
- [x] Run regression checks for 29 NEMA dimensions, seven negative drawing fixtures, group-shifted holes, missing assembly instances, and missing depth.

### Task 4: Fusion connection and run evidence

**Files:** `cad_pipeline/workbench/fusion.py`, `cad_pipeline/workbench/api.py`, `cad_pipeline/workbench/static/pages.js`, `case_tools/test_workbench.py`.

- [x] Cover a read-only connection-probe endpoint and for run-detail fields separating configuration source, requested model, actual invocation evidence, planned attachments, and received attachments.
- [x] Run the probe independently from formal evaluation dispatch and record its timestamp and last completed stage.
- [x] Add explicit current-support and actionable failure states for empty selection, preflight failure, and waiting for CAD.
- [x] Preserve historical probes, formal runs, same-account trials, and candidate STEP scoring as distinct record types.
- [x] Verify no test or UI path treats a configuration model string as proof of an actual model call.

### Task 5: Three workbench paths and browser acceptance

**Files:** `cad_pipeline/workbench/static/app.js`, `cad_pipeline/workbench/static/catalogue.js`, `cad_pipeline/workbench/static/pages.js`, `cad_pipeline/workbench/static/style.css`, `docs/evidence/drawing-workbench/` acceptance evidence, `case_tools/test_workbench.py`.

- [x] Add browser assertions for import-to-review, return-to-repair, selection-to-public-and-paired-download, candidate-to-score, and Fusion connection-result flows.
- [x] Make collection, pack, and run pages expose their primary actions and next steps in clear Chinese labels.
- [x] Remove decorative dot separators, use a 16 px base size and 14 px helper text on the primary pages, and preserve necessary technical tokens.
- [x] Check status text contrast and the desktop and 390 px layouts. Capture screenshots and archive pack contents and run IDs.
- [x] Run the complete unit suite and `pipeline.py verify-workbench --work-dir .pipeline/platform-demo`. Record any live Fusion handshake blocker as an observed result.
