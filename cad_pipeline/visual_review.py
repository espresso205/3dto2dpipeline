"""Local Codex visual review of images rasterized from the actual public PDFs."""

import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pymupdf

from .storage import digest, now


def schema_object(fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


TEXT = {"type": "string"}
RESULT = schema_object(
    {
        "pages": {
            "type": "array",
            "items": schema_object(
                {
                    "page": {"type": "integer"},
                    "observed": TEXT,
                    "issues": {"type": "array", "items": TEXT},
                }
            ),
        },
        "decision": {"type": "string", "enum": ["approved", "returned"]},
        "reason": TEXT,
        "repair": {"type": "string", "enum": ["none", "enlarge", "spread", "missing_geometry"]},
    }
)


from . import agent_settings


def codex_json(prompt, schema, images=(), timeout=150, work=None):
    config=agent_settings.credential(work)
    if config:
        return agent_settings.completion(config,prompt,schema,images,timeout)
    command = os.environ.get("CAD_CODEX_BIN") or shutil.which("codex.exe") or shutil.which("codex")
    if not command:
        raise ValueError("未找到 Codex CLI")
    with tempfile.TemporaryDirectory(prefix="cad-review-") as tmp:
        work = Path(tmp)
        contract = work / "schema.json"
        contract.write_text(json.dumps(schema), encoding="utf-8")
        output = work / "result.json"
        args = [
            command,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "-c",
            'approval_policy="never"',
            "-c",
            'model_reasoning_effort="low"',
            "--output-schema",
            str(contract),
            "-o",
            str(output),
        ]
        for img in images:
            args += ["-i", str(img.resolve())]
        result = subprocess.run(
            [*args, "-"],
            input=prompt,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            cwd=work,
            timeout=timeout,
        )
        if result.returncode or not output.is_file():
            message = result.stderr.strip().splitlines()
            raise ValueError(
                "Codex CLI 未返回审查结果 · " + (message[-1][:300] if message else str(result.returncode))
            )
        return json.loads(output.read_bytes())


def render_pages(folder, documents, dpi=160):
    count = 0
    for drawing in documents:
        drawing["pages"] = []
        with pymupdf.open(folder / drawing["pdf"]) as pdf:
            for page in pdf:
                count += 1
                path = folder / f"sheet-{count}.png"
                page.get_pixmap(dpi=dpi, alpha=False).save(path)
                drawing["pages"].append(path.name)


def review(folder, documents, inventory, numeric_issues, work=None):
    record = dict(
        engine="openai-api" if agent_settings.public(work)["configured"] else "codex-cli",
        review_protocol="pdf-visual/2",
        started=now(),
        pages=[],
        documents=[],
        issues=list(numeric_issues),
    )
    if numeric_issues:
        return dict(
            record, state="returned", reason="几何、尺寸或图页核验未通过", repair="missing_geometry"
        )
    try:
        for drawing in documents:
            path = folder / drawing["pdf"]
            receipt = dict(number=drawing["number"], pdf_sha256=digest(path), pages=[])
            record["documents"].append(receipt)
            with pymupdf.open(path) as pdf:
                if pdf.page_count != len(drawing["pages"]):
                    raise ValueError("PDF 与逐页附件数不同")
                for page, image in zip(pdf, drawing["pages"], strict=True):
                    raw = page.get_pixmap(dpi=160, alpha=False).tobytes("png")
                    if hashlib.sha256(raw).hexdigest() != digest(folder / image):
                        raise ValueError("送审图像与最终 PDF 光栅化结果不符 · " + image)
            pages = drawing["pages"]
            for first in range(0, len(pages), 8):
                images = [folder / name for name in pages[first : first + 8]]
                expected = list(range(first + 1, first + 1 + len(images)))
                prompt = (
                    "Review the attached final engineering drawing page images for a 2D-to-STEP reconstruction benchmark. "
                    f"Drawing {drawing['number']}, attached pages in order {expected}, total {len(pages)}. "
                    "Inspect each actual image. Check readable outlines, projection directions, dimension attachment, "
                    "hole size, centre and termination, section depths, material side, angled/curved profiles, "
                    "and for assemblies BOM, quantities, frames, positions and component drawing references. "
                    "Nominal reconstruction only. Accept ordinate callouts tied to features. Spread findings across pages "
                    "only where evidence supports them. For a partial batch assess the attached pages locally. "
                    "The coordinator verifies the complete PDF page inventory and reviews other batches independently. "
                    "Request correction for missing reconstruction data or ambiguous/colliding lettering. "
                    "Supply one page number and a specific visible observation per image. "
                    "No tools. Answer findings in Chinese. Adjacent pages may carry other feature dimensions. "
                    f"STEP-derived document inventory: {json.dumps(inventory.get(drawing['number'], {}), ensure_ascii=False)[:9000]}"
                )
                result = codex_json(prompt, RESULT, images,work=work)
                rows = result["pages"]
                if [r["page"] for r in rows] != expected or not all(r["observed"].strip() for r in rows):
                    raise ValueError("AI 漏审图页或缺少观察记录")
                for row, img in zip(rows, images):
                    item = dict(**row, number=drawing["number"], image=img.name, image_sha256=digest(img))
                    receipt["pages"].append(item)
                    record["pages"].append(item)
                if result["decision"] != "approved" or any(r["issues"] for r in rows):
                    record["issues"].append(result["reason"] or "AI 要求复核")
                    record["repair"] = result.get("repair", "none")
        record["state"] = "returned" if record["issues"] else "approved"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        record.update(state="pending", reason=str(error)[:500])
    record["finished"] = now()
    return record
