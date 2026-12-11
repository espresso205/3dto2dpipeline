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
REVIEW_DPI = 160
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


def codex_json(prompt, schema, images=(), timeout=150, work=None, *, workspace=None, step=None):
    config=agent_settings.credential(work)
    if config:
        if step is not None:
            prompt += "\n原始 STEP 交换文件全文\n" + step.read_bytes().decode("latin-1")
        return agent_settings.completion(config,prompt,schema,images,timeout)
    command = os.environ.get("CAD_CODEX_BIN") or shutil.which("codex.exe") or shutil.which("codex")
    if not command:
        raise ValueError("未找到 Codex CLI")
    model = os.environ.get("CAD_CODEX_REVIEW_MODEL", "gpt-6.2-astra").strip()
    if not model:
        raise ValueError("未配置本机 Codex 审图模型")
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
            "-m",
            model,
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
        try:
            result = subprocess.run(
                [*args, "-"],
                input=prompt,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                cwd=workspace or work,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"本机 Codex 调用超时，{timeout} 秒内未收到结果") from error
        if result.returncode or not output.is_file():
            message = result.stderr.strip().splitlines()
            detail = message[-1][:300] if message else str(result.returncode)
            if "quota exceeded" in detail.lower():
                raise ValueError("本机 Codex 当前用量不足，未返回审图结果")
            raise ValueError(
                "本机 Codex 未返回审图结果 · " + detail
            )
        return json.loads(output.read_bytes())


def render_pages(folder, documents, dpi=REVIEW_DPI):
    count = 0
    for drawing in documents:
        drawing["pages"] = []
        with pymupdf.open(folder / drawing["pdf"]) as pdf:
            for page in pdf:
                count += 1
                path = folder / f"sheet-{count}.png"
                page.get_pixmap(dpi=dpi, alpha=False).save(path)
                drawing["pages"].append(path.name)


def review(folder, documents, inventory, numeric_issues, work=None, repair_context=None, *,
           review_all_pages=False, progress=None):
    settings = agent_settings.public(work)
    record = dict(
        engine="openai-api" if settings["configured"] else "codex-cli",
        requested_model=settings["model"],
        review_protocol="pdf-visual/2",
        started=now(),
        pages=[],
        documents=[],
        issues=list(numeric_issues),
    )
    if numeric_issues and not review_all_pages:
        return dict(
            record, state="returned", reason="几何、尺寸或图页核验未通过", repair="missing_geometry"
        )
    try:
        page_index = []
        for drawing in documents:
            path = folder / drawing["pdf"]
            receipt = dict(number=drawing["number"], pdf_sha256=digest(path), pages=[])
            record["documents"].append(receipt)
            with pymupdf.open(path) as pdf:
                if not pdf.page_count or pdf.page_count != len(drawing["pages"]):
                    raise ValueError("PDF 与逐页附件数不同")
                for page, image in zip(pdf, drawing["pages"], strict=True):
                    raw = page.get_pixmap(dpi=REVIEW_DPI, alpha=False).tobytes("png")
                    if hashlib.sha256(raw).hexdigest() != digest(folder / image):
                        raise ValueError("送审图像与最终 PDF 光栅化结果不符 · " + image)
                    page_index.append((receipt, page.number + 1, folder / image))
        if not page_index:
            raise ValueError("图版没有可送审的图页")
        document_pages = {d["number"]: len(d["pages"]) for d in documents}
        for first in range(0, len(page_index), 8):
            batch = page_index[first:first + 8]
            expected = list(range(first + 1, first + len(batch) + 1))
            labels = [f"{i} = {doc['number']} 第 {page} 页" for i, (doc, page, _) in zip(expected, batch)]
            features = {}
            for index, (doc, page, _) in zip(expected, batch, strict=True):
                entry = inventory.get(doc["number"], {})
                features[index] = entry.get("by_page", {}).get(page, entry.get("features", []))
            prompt = (
                "Review these final engineering drawings for a 2D-to-STEP reconstruction benchmark. "
                f"Delivered document numbers and page counts: {json.dumps(document_pages)}. "
                f"Attached images in order: {', '.join(labels)}. Use the attachment index as the response page number. "
                "Inspect each image. Check outlines, projection directions, dimensions, hole sizes and locations, "
                "section depths, material side, and angled or curved profiles. Check assembly quantities, "
                "frames, positions and references against the supplied component drawings. Dimensions may be on "
                "another sheet. Use the delivery manifest to resolve references. Other batches review their own "
                "pages. Evaluate the images attached here, including any reference contradicted by the manifest. "
                "Accept ordinate callouts tied to features. Flag missing reconstruction data or colliding lettering. "
                "Supply a specific visible observation per image. No tools. Answer findings in Chinese. "
                f"Dimensional readback by attachment index: {json.dumps(features, ensure_ascii=False, separators=(',', ':'))}"
            )
            if repair_context:
                prompt += ("\n这是修订图。对照原退回项，检查当前图页中对应的几何、标注和打印可读性。"
                           "修订方案是供核对的建议。如果图面以其他规范表达解决了同一问题，请认可该项。"
                           "把需要修复的具体缺陷及所在页列入 issues，改进建议可写进 observed。\n"
                           + json.dumps(repair_context, ensure_ascii=False))
            if progress:
                progress("visual", f"AI 正在审阅第 {expected[0]} 至 {expected[-1]} 页", first, len(page_index))
            result = codex_json(prompt, RESULT, [image for _, _, image in batch], work=work)
            rows = result["pages"]
            if [r["page"] for r in rows] != expected or not all(r["observed"].strip() for r in rows):
                raise ValueError("AI 漏审图页或缺少观察记录")
            for row, (doc, page, image) in zip(rows, batch, strict=True):
                item = dict(row, number=doc["number"], page=page, image=image.name, image_sha256=digest(image))
                doc["pages"].append(item)
                record["pages"].append(item)
            if progress:
                progress("visual", "已收到逐页视觉意见", first + len(batch), len(page_index))
            if result["decision"] != "approved" or any(r["issues"] for r in rows):
                record["issues"].append(result["reason"] or "AI 要求复核")
                record["repair"] = result.get("repair", "none")
        record["state"] = "returned" if record["issues"] else "approved"
        if numeric_issues:
            record.update(reason="几何、尺寸或图页核验未通过", repair="missing_geometry")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        record.update(state="pending", reason=str(error)[:500])
    record["finished"] = now()
    return record


def receipt_issues(review, folder, key, sha, documents):
    """Verify every reviewed page against the frozen candidate, including legacy review receipts."""
    if review.get("state") != "approved":
        issues = [review.get("reason"), *review.get("issues", [])]
        for page in review.get("pages", []):
            issues.extend(f"{page['number']} 第 {page['page']} 页　{i}" for i in page.get("issues", []))
        return list(dict.fromkeys(i for i in issues if i)) or ["逐页视觉复核未通过"]
    docs = review.get("documents", [])
    if (review.get("revision") != key or review.get("sha") != sha or review.get("issues")
            or review.get("manifest_sha256") != digest(folder / "manifest.json")
            or review.get("numeric_sha256") != digest(folder / "numeric-review.json")
            or [d.get("number") for d in docs] != [d["number"] for d in documents]):
        return ["视觉回执与图版产物或图号不符"]
    for drawing, receipt in zip(documents, docs):
        pages = receipt.get("pages", [])
        if (receipt.get("pdf_sha256") != digest(folder / drawing["pdf"])
                or len(pages) != len(drawing["pages"]) or not pages):
            return ["视觉回执未覆盖最终 PDF 的全部图页"]
        for i, (name, page) in enumerate(zip(drawing["pages"], pages), 1):
            if (page.get("page") != i or not page.get("observed", "").strip() or page.get("issues") != []
                    or page.get("image_sha256") != digest(folder / name)):
                return [f"{drawing['number']} 第 {i} 页缺少与最终 PNG 相符的通过回执"]
    return []
