"""Register a completed drawing-only reconstruction and its Fusion round trip in a local workbench."""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path
from uuid import UUID

from cad_pipeline.storage import atomic_bytes, digest, now
from cad_pipeline.workbench.catalogue import documents
from cad_pipeline.workbench.inspection import inspect
from cad_pipeline.workbench.library import Library, fingerprint, read
from cad_pipeline.workbench.releases import Conflict, status


def match(actual, expected, description):
    if actual != expected:
        raise Conflict(description + "不符")


def checked_session(trial, public):
    receipt = read(trial / "session.json")
    events = [json.loads(line) for line in (trial / "events.jsonl").read_bytes().splitlines() if line]
    session = str(UUID(receipt["session"]))
    match([e["thread_id"] for e in events if e["type"] == "thread.started"], [session], "会话编号")
    match((receipt["returncode"], events[-1]["type"]), (0, "turn.completed"), "会话完成状态")
    match(receipt["requested_model"], public["model"], "请求模型")
    reported = next((e["model"] for e in events if isinstance(e.get("model"), str)), None)
    match(receipt.get("actual_model"), reported, "会话回报模型")
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    tools = [i["type"] for i in items if i["type"] not in ("reasoning", "agent_message")]
    match((receipt["tool_events"], tools), ([], []), "独立读图会话工具记录")
    answers = [json.loads(i["text"]) for i in items if i["type"] == "agent_message"]
    answer = read(trial / "answer.json")
    match(answers, [answer], "会话交付内容")
    match((trial / "model.py").read_text(encoding="utf-8"), answer["model_script"], "建模程序")
    return {
        "id": session,
        "provider": public["provider"],
        "requested_model": public["model"],
        "reported_model": reported,
        "tool_event_count": 0,
        "public_inputs_sha256": digest(trial / "public-inputs.json"),
        "session_sha256": digest(trial / "session.json"),
        "events_sha256": digest(trial / "events.jsonl"),
        "answer_sha256": digest(trial / "answer.json"),
        "program_sha256": digest(trial / "model.py"),
    }


def register(lib, trial, native, reopened, comparison_sha256):
    public = read(trial / "public-inputs.json")
    rev = lib.resolve(public["revision"])
    review = lib.record("ai-review", rev.id)
    audit = inspect(rev)
    match(
        (review["revision"], review["sha"], review["state"], status(lib, rev, audit)),
        (rev.id, rev.sha, "approved", "approved"),
        "已审图版",
    )
    match(review.get("binding", audit["binding"]), audit["binding"], "审图绑定")
    match(review["manifest_sha256"], digest(rev.manifest), "图版清单")
    match(review["numeric_sha256"], digest(rev.dxf.parent / "numeric-review.json"), "尺寸核验回执")
    match(digest(rev.step), rev.sha, "源 STEP 摘要")
    docs = documents(rev)
    page_names = [page for doc in docs for page in doc["pages"]]
    names = page_names + list(dict.fromkeys(doc["dxf"] for doc in docs))
    match(public["pdf_pages"], len(page_names), "公开图纸页数")
    assets = rev.assets()
    drawings = {name: digest(assets[name]) for name in names}
    match(public["drawings"], drawings, "公开图纸与图版")
    match({name: digest(trial / "public" / name) for name in names}, drawings, "候选工作区图纸")
    session = checked_session(trial, public)

    fusion_file = native.parent / "receipt.json"
    fusion = read(fusion_file)
    match(fusion["status"], "completed", "Fusion 回执状态")
    match(fusion.get("revision", rev.id), rev.id, "Fusion 图版")
    if "submitted_sha256" in fusion:
        submitted, exported = fusion["submitted_sha256"], fusion["export_sha256"]
        counts = [len(fusion[k]) for k in ("imported_solids", "reopened_solids", "exported_solids")]
        stages = [
            "candidate_step_imported_and_f3d_archived",
            "f3d_reopened_and_step_written",
            "step_reimported",
        ]
    else:
        submitted, exported = fusion["candidate_sha256"], fusion["fusion_step_sha256"]
        counts = [fusion[k]["solid_count"] for k in ("imported", "reopened", "fusion_export")]
        stages = [
            "candidate_step_imported",
            "native_f3d_exported",
            "native_f3d_reopened",
            "fusion_reopened_step_exported_and_reimported",
        ]
    match(fusion["stages"], stages, "Fusion 导入、重开及回读阶段")
    files = {
        "candidate.step": (trial / "public/candidate.step", submitted),
        "candidate.f3d": (native, fusion["f3d_sha256"]),
        "reopened.step": (reopened, exported),
        "strip-comparison.json": (trial / "strip-comparison.json", comparison_sha256),
    }
    for name, (file, expected) in files.items():
        match(digest(file), expected, name + " 摘要")
    comparison = read(files["strip-comparison.json"][0])
    match(
        (comparison["source_sha256"], comparison["candidate_sha256"]), (rev.sha, exported), "抽样测量实物"
    )
    match(counts, [comparison["closed_valid_solids_each"]] * 3, "各阶段有效实体数")
    geometry = {
        k: comparison[k]
        for k in (
            "closed_valid_solids_each",
            "rays",
            "exterior_readings",
            "maximum_exterior_deviation_mm",
            "rms_exterior_deviation_mm",
            "maximum_per_strip_differing_material_mm",
            "relative_volume_delta_percent",
        )
    }
    geometry["unresolved_count"] = len(comparison["unresolved"])
    receipt = {
        "revision": rev.id,
        "binding": audit["binding"],
        "manifest_sha256": review["manifest_sha256"],
        "numeric_sha256": review["numeric_sha256"],
        "source_sha256": rev.sha,
        "drawings": drawings,
        "session": session,
        "fusion_version": fusion["fusion_version"],
        "fusion_receipt_sha256": digest(fusion_file),
        "stages": stages,
        "solids_per_stage": counts,
        "artifacts": {k: v[1] for k, v in files.items()},
    }
    receipt_bytes = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode()
    hashes = {**receipt["artifacts"], "trial-receipt.json": hashlib.sha256(receipt_bytes).hexdigest()}
    for name, sha in hashes.items():
        destination = lib.home / "objects" / sha[:2] / sha
        if destination.exists():
            match(digest(destination), sha, "归档对象 " + name)
        else:
            raw = receipt_bytes if name == "trial-receipt.json" else files[name][0].read_bytes()
            match(hashlib.sha256(raw).hexdigest(), sha, "归档时 " + name + " 摘要")
            atomic_bytes(destination, raw)
    key = "eval-drawing-" + fingerprint([rev.id, session["id"]])[:20]
    row = {
        "id": key,
        "kind": "drawing_trial",
        "state": "completed",
        "title": "图纸复原与 Fusion 重开",
        "created": now(),
        "revision": rev.id,
        "case_name": rev.name,
        "provider": session["provider"],
        "requested_model": session["requested_model"],
        "reported_model": session["reported_model"],
        "session_id": session["id"],
        "pages": len(page_names),
        "drawing_files": len(drawings),
        "score": None,
        "sampled_geometry": geometry,
        "fusion_version": fusion["fusion_version"],
        "artifacts": hashes,
        "files": list(hashes),
    }
    try:
        lib.save("evaluation", key, row)
    except sqlite3.IntegrityError:
        old = lib.record("evaluation", key)
        match(old["artifacts"], hashes, "此会话的既有存档")
        return old
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("work-dir", "trial", "f3d", "reopened"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--comparison-sha256", required=True)
    args = parser.parse_args()
    print(
        register(Library(args.work_dir), args.trial, args.f3d, args.reopened, args.comparison_sha256)["id"]
    )
