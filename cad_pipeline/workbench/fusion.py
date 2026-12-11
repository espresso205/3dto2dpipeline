"""Coordinator adapter for the installed portable benchmark and archived run receipts."""

import json
import os
import subprocess
import sys
from pathlib import Path

from ..storage import atomic_bytes, atomic_json, digest, now
from .library import ROOT, read
from .releases import Conflict


def installation():
    base = os.environ.get("FUSION_BENCHMARK_HOME")
    config = os.environ.get("FUSION_BENCHMARK_CONFIG")
    if not base or not config:
        home = Path.home() / ".codex/plugins/cache/espresso205-local/fusion-benchmark"
        found = sorted(home.glob("*/mcp.json"))
        if found:
            service = read(found[-1])["mcpServers"]["fusion_benchmark"]
            arguments = service["args"]
            base = base or next((str(Path(p).parent) for p in arguments if p.endswith("bootstrap.py")), None)
            config = config or arguments[arguments.index("--config") + 1]
    if not base or not config or not Path(config).is_file():
        raise Conflict("请配置 Fusion 评测器目录和本机协调器配置")
    folder = Path(base)
    python = folder / "runtime/python/python.exe"
    return folder, python if python.is_file() else Path(sys.executable), Path(config)


def make_annotations(rev, dest):
    from .probes import native_annotations

    ann = native_annotations(rev, read(rev.facts))
    atomic_json(dest / "annotations.json", ann)
    try:
        root, python, _ = installation()
    except Conflict:
        return ann
    public = dest.parent.parent / "public" / dest.name
    args = [
        str(python),
        "-X",
        "utf8",
        "-B",
        str(Path(__file__).with_name("probes.py")),
        str(root),
        str(dest),
        str(public),
    ]
    result = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=90)
    if result.returncode:
        raise Conflict("标准件探针自检失败 " + result.stderr.decode("utf8", "replace")[-400:])
    return ann


def tool(config, name, args):
    root, python, _ = installation()
    messages = [
        dict(
            jsonrpc="2.0",
            id=1,
            method="initialize",
            params=dict(
                protocolVersion="2025-03-26",
                capabilities={},
                clientInfo=dict(name="step-workbench", version="1"),
            ),
        ),
        dict(jsonrpc="2.0", method="notifications/initialized"),
        dict(jsonrpc="2.0", id=2, method="tools/call", params=dict(name=name, arguments=args)),
    ]
    result = subprocess.run(
        [
            str(python),
            "-X",
            "utf8",
            "-B",
            str(root / "fusion-benchmark-bootstrap.py"),
            "serve",
            "--config",
            str(config),
        ],
        input="\n".join(json.dumps(r) for r in messages) + "\n",
        cwd=root,
        capture_output=True,
        timeout=60,
        encoding="utf-8",
        errors="replace",
    )
    replies = [json.loads(s) for s in result.stdout.splitlines() if s.startswith("{")]
    answer = next((r.get("result") for r in replies if r.get("id") == 2), None)
    if not answer or answer.get("isError"):
        raise Conflict(f"Fusion 管理接口 {name} 未返回成功回执")
    return answer["structuredContent"]


def historical():
    base = ROOT / "cases/nema17-r02/evidence"
    rows = []
    for key, title, path in (
        ("r02-reopened", "Fusion 重开导出", base / "fusion-roundtrip/evaluation"),
        ("r02-candidate", "候选 STEP 离线评分", base / "offline-v4"),
    ):
        score = read(path / "summary.json")
        row = score["cases"][0]
        receipt = read(base / "fusion-roundtrip/receipt.json")
        rows.append(
            dict(
                id=key,
                revision="Q01-r02",
                title=title,
                state="completed",
                created=score["ended_at"],
                score=round(row["final_score"] * 100, 3),
                protocol=score["protocol_id"],
                mode=score["coordinate_mode"],
                coverage=row.get("measurement_weight_coverage"),
                metrics=score["scored_metrics"],
                actual_inputs=read(base / "drawing-only-run.json")["received"],
                receipt=receipt if key == "r02-reopened" else {"submitted_sha256": receipt["submitted_sha256"]},
                files=(
                    ["candidate.f3d", "reopened.step", "report.md"] if key == "r02-reopened" else ["report.md"]
                ),
            )
        )
    probe = read(base / "fusion-connect/probe.json")
    rows.append(
        dict(
            id="r02-probe",
            title="Fusion 连接预检",
            revision="Q01-r02",
            state="unknown",
            created=probe["ended_at_utc"],
            score=None,
            detail=probe["error"],
            model_called=False,
        )
    )
    path = ROOT / "cases/nema17-r03/evidence/fusion-connect/probe.json"
    probe = read(path)
    rows.insert(
        0,
        dict(
            id="r03-probe",
            title="图版 03 · Fusion 连接预检",
            revision="Q01-r03",
            state="unknown",
            created=probe["ended_at_utc"],
            score=None,
            detail=probe["error_type"] + " · " + probe["error"],
            model_called=probe["model_called"],
            receipt=probe,
            files=["probe.json"],
        ),
    )
    return rows


def capture_evidence(lib, run, status):
    """Archive only hash-bound submissions and exports reported by this managed job."""
    run_root = (lib.home / "fusion-runs").resolve()
    if not status.get("run_path"):
        return
    directory = Path(status["run_path"]).resolve()
    if directory.parent != run_root:
        raise Conflict("插件返回了当前运行库之外的目录")
    progress = directory / "pipeline-status.json"
    if not progress.is_file():
        return
    evidence = []
    outputs = dict(run.get("artifacts", {}))
    for row in read(progress).get("cases", []):
        case = row["case_id"]
        if case not in run["cases"]:
            raise Conflict("插件返回了其他任务的题号")
        item = {"case": case, "state": row["state"], "workspace_inputs": row.get("input_manifest")}
        workspace = Path(row["workspace"]) if row.get("workspace") else None
        exported = directory / "trusted_export" / case
        native = row.get("native_document") or {}
        artifacts = [
            (
                "submission.f3d",
                workspace / "submission.f3d" if workspace else None,
                native.get("sha256") or row.get("f3d_sha256"),
            ),
            ("reopened.step", row.get("trusted_step"), row.get("trusted_step_sha256")),
            (
                "reopen-report.json",
                row.get("trusted_report") or exported / "reopen_report.json",
                row.get("trusted_report_sha256"),
            ),
            ("export-receipt.json", exported / "export-receipt.json", row.get("export_receipt_sha256")),
        ]
        for name, source, expected in artifacts:
            if not source or not expected:
                continue
            path = Path(source).resolve()
            if not path.is_relative_to(directory) or not path.is_file() or digest(path) != expected:
                raise Conflict(case + " · " + name + " 与插件回执不符")
            target = lib.home / "objects" / expected[:2] / expected
            if not target.exists():
                raw = path.read_bytes()
                import hashlib

                if hashlib.sha256(raw).hexdigest() != expected:
                    raise Conflict(case + " · 读取时产物发生变化")
                atomic_bytes(target, raw)
            outputs[case + "-" + name] = expected
            if name == "reopened.step":
                item["trusted_step_sha256"] = expected
        evidence.append(item)
    run.update(case_evidence=evidence, artifacts=outputs, files=list(outputs))


def start(lib, release, request, run):
    _, _, original = installation()
    picked = [m for m in release["members"] if request["split"] == "all" or m["split"] == request["split"]]
    if not picked:
        raise Conflict("所选划分中没有题目")
    frozen = lib.home / "releases" / release["id"]
    for m in picked:
        public = frozen / "public" / m["case"]
        manifest = read(public / "inputs.json")
        if (
            digest(public / "inputs.json") != m["inputs_sha256"]
            or manifest != m["inputs"]
            or any(
                digest(public / a["path"]) != a["sha256"] for a in [manifest["task"], *manifest["attachments"]]
            )
        ):
            raise Conflict("冻结附件摘要冲突 " + m["case"])
    config = read(original)
    private = read(frozen / "private/cases.json")
    members = {m["case"]: m for m in release["members"]}
    if {r["case"] for r in private["cases"]} != members.keys() or len(private["cases"]) != len(members):
        raise Conflict("冻结的私有成员清单冲突")
    for row in private["cases"]:
        m = members[row["case"]]
        for key in ("gt", "annotations"):
            expected = m["sha"] if key == "gt" else m["annotations_sha256"]
            filename = "gt.step" if key == "gt" else "annotations.json"
            path = frozen / "private" / m["case"] / filename
            if (
                row[key] != m["case"] + "/" + filename
                or digest(path) != expected
                or expected != row["expected_hashes"][key]
            ):
                raise Conflict("冻结的私有评测输入摘要冲突")
            row[key] = str(path)
    config_file = lib.home / "evaluations" / run["id"] / "config.json"
    runtime_cases = config_file.with_name("cases.json")
    atomic_json(runtime_cases, private)
    config.update(
        questions_root=str(frozen / "public"),
        private_cases=str(runtime_cases),
        case_ids=[m["case"] for m in picked],
        coordinate_mode=request["mode"],
        runs_root=str(lib.home / "fusion-runs"),
        private_runs_root=str(lib.home / "fusion-private"),
    )
    atomic_json(config_file, config)
    run.update(
        capabilities=tool(config_file, "capabilities", {}),
        preflight=tool(config_file, "preflight", {}),
        cases=[m["case"] for m in picked],
        inputs=[dict(case=m["case"], manifest=m["inputs"]) for m in picked],
    )
    if run["preflight"].get("configuration_validation", {}).get("status") != "passed":
        raise Conflict("评测器配置预检未通过")
    # A deployment can point at a separately isolated, verified worker profile.
    # The registered desktop configuration has no OS isolation; record this exactly.
    if request["formal"] and run["preflight"].get("strict_gt_isolation") is not True:
        raise Conflict("正式盲测需要独立运行账户或虚拟机，本机适配器报告 strict_gt_isolation=false")
    run.update(state="dispatching", created=now())
    lib.save("evaluation", run["id"], run, replace=True)
    result = tool(
        config_file,
        "start_run",
        dict(
            case_ids=config["case_ids"],
            coordinate_mode=request["mode"],
            protocol=release["protocol"],
            cad_backend="fusion",
        ),
    )
    run.update(plugin_job_id=result["run_id"], state=result["state"])
