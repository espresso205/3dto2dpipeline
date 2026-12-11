"""Coordinator adapter for the installed portable benchmark and archived run receipts."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from uuid import uuid4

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


def configuration(path, source):
    config = read(path)
    provider = config.get("provider", "opencode")
    return dict(config_source=source + " / " + path.name, provider=provider,
                requested_model=config.get("models", {}).get(provider, config.get("model")),
                execution_backend=config.get("execution_backend"))


def config_origin():
    return "FUSION_BENCHMARK_CONFIG" if os.environ.get("FUSION_BENCHMARK_CONFIG") else "已注册插件 mcp.json"


HARNESSES = {"codex": "Codex", "claude": "Claude Code", "opencode": "OpenCode"}


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def harness_executable(config, provider):
    configured = config.get(provider)
    if provider == config.get("provider", "opencode"):
        configured = config.get("cli_executable") or configured
    path = str(configured) if configured else shutil.which(provider)
    return path if path and Path(path).is_file() else None


def harnesses(config):
    rows = []
    for provider, label in HARNESSES.items():
        default = (config.get("models") or {}).get(provider)
        if not default and provider == config.get("provider", "opencode"):
            default = config.get("model")
        models = [default] if default else []
        if provider == "codex":
            try:
                catalog = read(codex_home() / "models_cache.json")
                models.extend(m["slug"] for m in catalog["models"]
                              if m.get("visibility") == "list" and m.get("slug", "").startswith("gpt-"))
            except (OSError, ValueError, KeyError, TypeError):
                pass
        default = "gpt-6.1-sol" if "gpt-6.1-sol" in models else default
        rows.append(dict(id=provider, name=label, available=bool(harness_executable(config, provider)),
                         models=list(dict.fromkeys(models)), default_model=default,
                         reconstruction_model="gpt-6.2-astra" if provider == "codex" and "gpt-6.2-astra" in models else default))
    return rows


def codex_credentials(source, directory):
    """Map a local environment-lookup helper to the portable adapter's env_key format."""
    if not source.is_file():
        return None
    settings = tomllib.loads(source.read_text(encoding="utf-8-sig"))
    selected = settings.get("model_provider")
    connection = settings.get("model_providers", {}).get(selected, {})
    if "auth" not in connection:
        return str(source)
    auth = connection["auth"]
    args = auth.get("args") if isinstance(auth, dict) else None
    helper = Path(auth.get("command", "")).name.lower() if isinstance(auth, dict) else ""
    match = None
    if helper in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"} and isinstance(args, list) and len(args) >= 2:
        switches = [str(value).lower() for value in args[:-1]]
        if switches[-1] == "-command" and all(s in {"-nologo", "-noprofile", "-noninteractive"} for s in switches[:-1]):
            match = re.fullmatch(
                r"""\s*\[Console\]::Out\.Write\(\[Environment\]::GetEnvironmentVariable\(['"]([A-Z_][A-Z0-9_]*)['"]\s*,\s*['"](?:User|Machine)['"]\)\)\s*""",
                str(args[-1]), re.IGNORECASE)
    if not match:
        raise Conflict("协调器的 Codex 适配器需要 env_key 认证。请为该适配器指定兼容的本机凭据配置")
    allowed = {"name", "base_url", "wire_api", "requires_openai_auth", "request_max_retries",
               "stream_max_retries", "stream_idle_timeout_ms"}
    if set(connection) - allowed - {"auth"} or not re.fullmatch(r"[A-Za-z0-9_-]+", selected or ""):
        raise Conflict("当前 Codex 提供方含适配器不支持的配置项")
    from urllib.parse import urlsplit
    url = urlsplit(connection.get("base_url", ""))
    if url.username or url.password or url.query or url.fragment:
        raise Conflict("请为 Codex 提供方使用不含凭据的端点地址")
    fields = {k: v for k, v in connection.items() if k in allowed}
    fields["env_key"] = match.group(1)
    lines = ["model_provider = " + json.dumps(selected), "[model_providers." + selected + "]"]
    lines.extend(k + " = " + json.dumps(v, ensure_ascii=False) for k, v in fields.items())
    adapted = directory / "codex-provider.toml"
    atomic_bytes(adapted, ("\n".join(lines) + "\n").encode("utf8"))
    return str(adapted)


def selected_configuration(config, provider, model, target, *, formal):
    original = config.get("provider", "opencode")
    provider = provider or original
    if provider not in HARNESSES:
        raise Conflict("此协调器不支持所选 CLI")
    model = model or (config.get("models") or {}).get(provider) or (config.get("model") if original == provider else None)
    if not isinstance(model, str) or not model.strip() or len(model.strip()) > 160 or any(ord(c) < 32 for c in model):
        raise Conflict("请输入所选 CLI 支持的模型标识")
    model = model.strip()
    binary = harness_executable(config, provider)
    if not binary:
        raise Conflict(HARNESSES[provider] + " 可执行文件未找到")
    if provider != original:
        config.pop("credential_settings", None)
        config.pop("reasoning", None)
    config.update(provider=provider, model=model, models={**(config.get("models") or {}), provider: model},
                  cli_executable=binary, execution_backend="unified_gateway")
    if provider == "codex":
        source = Path(config.get("credential_settings") or (codex_home() / "config.toml"))
        credentials = codex_credentials(source, target.parent)
        if credentials:
            config["credential_settings"] = credentials
        if not formal:
            config["strict_tool_isolation"] = False
            config["native_tools_authorization"] = {"source": "本机 Codex 同账号运行选择"}
    return config


def current_configuration():
    try:
        _, _, config = installation()
        settings = read(config)
        candidates = harnesses(settings)
        preferred = next((h["id"] for h in candidates if h["id"] == "codex" and h["available"]
                          and h["default_model"] == "gpt-6.1-sol"), None)
        return dict(configured=True, harnesses=candidates,
                    preferred_provider=preferred or settings.get("provider", "opencode"),
                    **configuration(config, config_origin()))
    except (ValueError, KeyError, OSError) as error:
        return dict(configured=False, detail=str(error))


def probe_stages(receipt):
    handshake = receipt.get("mcp_handshake", {})
    connection = receipt.get("cad_connection", {})
    last = "desktop_lease" if receipt.get("lease_owner") else "configuration"
    if handshake.get("status") == "passed":
        last = "mcp_handshake"
    if connection.get("status") == "passed":
        last = "cad_connection"
    if receipt.get("error_type") == "FileExistsError" and not handshake.get("executed"):
        stage = "desktop_lease"
    elif receipt.get("lease_error") or receipt.get("cleanup_error"):
        stage = "cleanup"
    elif connection.get("executed") or last == "cad_connection":
        stage = "cad_connection"
    else:
        stage = "mcp_handshake"
    return dict(last_completed_stage=last, stage=stage, connection_status=connection.get("status"))


def connection_probe(lib):
    key = "probe-" + uuid4().hex[:16]
    output = lib.home / "connection-probes" / key
    run = dict(id=key, kind="connection_probe", title="本机 Fusion 连接检测", created=now(),
               state="blocked", score=None, invocations=[], model_called=False, stage="configuration",
               last_completed_stage=None)
    try:
        root, python, config = installation()
        run.update(configuration(config, config_origin()), last_completed_stage="configuration", stage="probe")
        result = subprocess.run(
            [str(python), "-X", "utf8", "-B", str(root / "fusion-benchmark-bootstrap.py"),
             "cad-probe", "--config", str(config), "--output", str(output), "--stage", "connect"],
            cwd=root, capture_output=True, timeout=420,
        )
        files = [p for p in (output / "probe.json", output / "lease-release-failure.json") if p.is_file()]
        if not files:
            raise Conflict(f"连接探针退出码 {result.returncode}，缺少连接回执")
        # A failed release supersedes the earlier probe receipt.
        receipt = read(files[-1])
        run.update(probe_stages(receipt), files=[p.name for p in files],
                   artifacts={p.name: digest(p) for p in files})
        connected = run["connection_status"] == "passed"
        unknown = receipt.get("reconciliation_required") or receipt.get("error_type") == "CadCallUnknown"
        run.update(state="completed" if connected and receipt["status"] == "passed" else
                   "unknown" if unknown else "blocked",
                   model_called=receipt.get("model_called"),
                   receipt={k: receipt.get(k) for k in ("status", "error_type", "model_called",
                            "reconciliation_required", "mcp_handshake", "cad_connection", "ended_at_utc")},
                   detail=receipt.get("error") or receipt.get("lease_error") or receipt.get("cleanup_error"),
                   receipt_sha256=run["artifacts"][files[-1].name])
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        run.update(detail=str(error), state="unknown" if isinstance(error, subprocess.TimeoutExpired) else "blocked")
    run["finished"] = now()
    lib.save("connection-probe", key, run)
    return run


def model_probe(lib, provider, model):
    from .fusion_diagnostic import diagnostic_outcome

    key = "probe-" + uuid4().hex[:16]
    output = lib.home / "connection-probes" / key
    output.mkdir(parents=True)
    run = dict(id=key, kind="model_probe", title="模型与 Fusion 只读诊断", state="blocked",
               provider=provider, requested_model=model, config_source="本次运行选择", stage="configuration",
               last_completed_stage=None, created=now(), score=None, invocations=[], files=[], artifacts={})
    try:
        root, _, source = installation()
        frozen = output / "config.json"
        config = selected_configuration(read(source), provider, model, frozen, formal=False)
        atomic_json(frozen, config)
        run.update(configuration(frozen, "本次诊断的配置副本"), configuration_sha256=digest(frozen),
                   stage="model_smoke", last_completed_stage="configuration")
        subprocess.run([sys.executable, "-X", "utf8", "-B", str(Path(__file__).with_name("fusion_diagnostic.py")),
                        "launch", str(root), str(frozen), str(output)], cwd=root, capture_output=True, timeout=180,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if not (output / "model-session.json").is_file():
            raise Conflict("执行器结束，缺少模型会话回执")
        execution = read(output / "model-session.json")
        desktop = read(output / "desktop-read.json") if (output / "desktop-read.json").is_file() else None
        state, detail = diagnostic_outcome(execution, desktop)
        session = execution.get("session_verification") or {}
        if session.get("session_id"):
            run["invocations"].append(dict(scope="model_smoke", session=session["session_id"],
                model=session.get("actual_model") or session.get("final_model"), verified=session.get("verified"),
                source=session.get("model_identity_source"), receipt="model-session.json",
                receipt_sha256=digest(output / "model-session.json")))
        run.update(state=state, detail=execution.get("error") or detail,
                   cli_version=execution.get("cli_version"), connection_status=(desktop or {}).get("status"),
                   model_called=True if run["invocations"] and session.get("verified") else None,
                   receipt={"desktop_read": desktop, "session": session})
        if desktop:
            run["stage"] = "cad_connection"
            if desktop["status"] == "passed":
                run["last_completed_stage"] = "cad_connection"
            elif desktop.get("server"):
                run["last_completed_stage"] = "mcp_handshake"
        elif session.get("verified"):
            run["last_completed_stage"] = "model_smoke"
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        run.update(detail=str(error), state="unknown" if isinstance(error, subprocess.TimeoutExpired) else "blocked")
    for name in ("model-session.json", "desktop-read.json"):
        if (output / name).is_file():
            run["files"].append(name)
            run["artifacts"][name] = digest(output / name)
    run["finished"] = now()
    lib.save("connection-probe", key, run)
    return run


def attachments(manifest, pages=None):
    """Keep the frozen reading order; count TASK separately from drawing attachments."""
    files = []
    image_page = 0
    task = manifest.get("task")
    for asset in manifest.get("attachments", manifest.get("files", [])):
        name = asset["path"]
        if Path(name).name.lower() == "task.md":
            task = asset
            continue
        image = name.lower().endswith((".png", ".jpg", ".jpeg"))
        image_page += int(image)
        files.append(dict(path=name, sha256=asset["sha256"], page=image_page if image else None))
    ranges = manifest.get("document_pages") or []
    if pages is None:
        pages = max((d["last"] for d in ranges), default=image_page or None)
    return dict(files=files, count=len(files), pages=pages, document_pages=ranges,
                task={"path": task["path"], "sha256": task["sha256"]} if task else None,
                file_count=len(files) + int(bool(task)))


def describe_run(lib, run):
    """Read legacy records against their own frozen package and coordinator copy."""
    if run.get("protocol") == "step-reconstruction/1":
        run["kind"] = "step_submission"
        case = run["case"]
        try:
            snap = lib.record("pack", run["release"])
        except KeyError:
            snap = {}
        member = next((m for m in snap.get("members", []) if m["case"] == case), {})
        run.setdefault("case_name", member.get("name"))
        run.setdefault("gt_sha256", member.get("sha") or run.get("result", {}).get("gt_sha256"))
        run["planned"] = {case: attachments(run.get("inputs") or member.get("inputs", {}), member.get("pages"))}
    elif "formal" in run:
        run.setdefault("kind", "formal" if run["formal"] else "same_account")
        if not run.get("protocol") and run.get("release"):
            try:
                run["protocol"] = lib.record("release", run["release"]).get("protocol")
            except KeyError:
                pass
        config = lib.home / "evaluations" / run["id"] / "config.json"
        if config.is_file() and "requested_model" not in run:
            run.update(configuration(config, "该次协调器配置副本"))
        previous = run.get("planned", {})
        run["planned"] = {
            entry["case"]: attachments(entry["manifest"], previous.get(entry["case"], {}).get("pages"))
            for entry in run.get("inputs", [])
        }
        run.setdefault("invocations", [])
        if not run.get("stage"):
            run["stage"] = run.get("job_status", {}).get("failure_stage") or (
                "preflight" if run.get("preflight") else run["state"])
    return run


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
    drawing_only = read(base / "drawing-only-run.json")
    delivered = dict(attachments(dict(files=drawing_only["received"])), source="archived_input_receipt")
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
                kind="historical_score",
                case="Q01",
                revision="Q01-r02",
                title=title,
                state="completed",
                created=score["ended_at"],
                score=round(row["final_score"] * 100, 3),
                protocol=score["protocol_id"],
                mode=score["coordinate_mode"],
                coverage=row.get("measurement_weight_coverage"),
                metrics=score["scored_metrics"],
                module_scores=row.get("module_scores", {}),
                environment=f"同账号独立会话，{drawing_only['cad']} 生成候选" +
                            ("，Fusion 重开导出" if key == "r02-reopened" else "，本地离线评分"),
                actual_inputs=drawing_only["received"],
                received={"Q01": delivered},
                receipt=receipt if key == "r02-reopened" else {"submitted_sha256": receipt["submitted_sha256"]},
                files=(
                    ["candidate.step", "candidate.f3d", "reopened.step", "report.md"]
                    if key == "r02-reopened" else ["candidate.step", "report.md"]
                ),
            )
        )
    probe = read(base / "fusion-connect/probe.json")
    rows.append(
        dict(
            id="r02-probe",
            kind="historical_probe",
            title="Fusion 连接预检",
            revision="Q01-r02",
            state="unknown",
            created=probe["ended_at_utc"],
            score=None,
            detail=probe["error"],
            model_called=probe["model_called"],
            receipt=probe,
            files=["probe.json"],
            **probe_stages(probe),
        )
    )
    path = ROOT / "cases/nema17-r03/evidence/fusion-connect/probe.json"
    probe = read(path)
    rows.insert(
        0,
        dict(
            id="r03-probe",
            kind="historical_probe",
            title="图版 03 Fusion 连接预检",
            revision="Q01-r03",
            state="unknown",
            created=probe["ended_at_utc"],
            score=None,
            detail=probe["error_type"] + "　" + probe["error"],
            model_called=probe["model_called"],
            receipt=probe,
            files=["probe.json"],
            **probe_stages(probe),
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
    progress_raw = progress.read_bytes()
    progress_data = json.loads(progress_raw)
    progress_digest = hashlib.sha256(progress_raw).hexdigest()
    run.update(stage=progress_data.get("failure_stage") or progress_data.get("stage") or run.get("stage"),
               protocol=progress_data.get("scoring_protocol") or run.get("protocol"),
               detail=progress_data.get("error") or run.get("detail"))
    received, calls = {}, []
    def record_session(execution, source, sha, case=None):
        session = execution.get("session_verification") or {}
        model = session.get("actual_model") or session.get("final_model")
        if model or (session.get("verified") and session.get("session_id")):
            calls.append(dict(case=case, scope="case" if case else "model_smoke",
                              session=session.get("session_id"), verified=session.get("verified"),
                              source=session.get("model_identity_source") or "session_verification",
                              model=model, receipt=source.name, receipt_sha256=sha))

    smoke = directory / "smoke-result.json"
    if smoke.is_file() and smoke.resolve().parent == directory:
        raw = smoke.read_bytes()
        record_session(json.loads(raw), smoke, hashlib.sha256(raw).hexdigest())
    plans = {i["case"]: i["manifest"] for i in run.get("inputs", [])}
    for row in progress_data.get("cases", []):
        case = row["case_id"]
        if case not in run["cases"]:
            raise Conflict("插件返回了其他任务的题号")
        item = {"case": case, "state": row["state"], "workspace_inputs": row.get("input_manifest")}
        for field in ("final_score", "failure_stage", "failure", "measurement_weight_coverage"):
            if row.get(field) is not None:
                item[field] = row[field]
        workspace = Path(row["workspace"]) if row.get("workspace") else None
        manifest = row.get("input_manifest")
        if manifest and workspace and case in plans:
            if not workspace.resolve().is_relative_to(directory) or manifest != plans[case]:
                raise Conflict(case + " 执行端附件与冻结输入不一致")
            packet = attachments(manifest, run.get("planned", {}).get(case, {}).get("pages"))
            for asset in [manifest["task"], *packet["files"]]:
                path = (workspace / asset["path"]).resolve()
                if (not path.is_relative_to(workspace.resolve()) or not path.is_file()
                        or digest(path) != asset["sha256"]):
                    raise Conflict(case + " 执行端文件摘要不符")
            received[case] = dict(packet, source="candidate_workspace")
        record_session(row.get("execution") or {}, progress, progress_digest, case)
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
                if hashlib.sha256(raw).hexdigest() != expected:
                    raise Conflict(case + " · 读取时产物发生变化")
                atomic_bytes(target, raw)
            outputs[case + "-" + name] = expected
            if name == "reopened.step":
                item["trusted_step_sha256"] = expected
        evidence.append(item)
    run.update(case_evidence=evidence, artifacts=outputs, files=list(outputs), received=received, invocations=calls)


def start(lib, release, request, run):
    picked = [m for m in release["members"] if request["split"] == "all" or m["split"] == request["split"]]
    if not picked:
        raise Conflict("所选划分中没有题目")
    run.update(cases=[m["case"] for m in picked],
               inputs=[dict(case=m["case"], manifest=m["inputs"]) for m in picked],
               planned={m["case"]: attachments(m["inputs"], len(lib.resolve(m["revision"]).pages)) for m in picked},
               received={}, invocations=[], stage="configuration")
    _, _, original = installation()
    config_file = lib.home / "evaluations" / run["id"] / "config.json"
    config = read(original)
    selected = request.get("provider") or request.get("model")
    if selected:
        run.update(provider=request.get("provider") or config.get("provider", "opencode"),
                   requested_model=request.get("model"), config_source="本次运行选择")
        config = selected_configuration(config, request.get("provider"), request.get("model"),
                                        config_file, formal=request["formal"])
    else:
        run.update(configuration(original, config_origin()))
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
    run.update(configuration(config_file, "本次冻结的协调器配置"), configuration_sha256=digest(config_file))
    run["stage"] = "preflight"
    run["capabilities"] = tool(config_file, "capabilities", {})
    run["preflight"] = tool(config_file, "preflight", {})
    if run["preflight"].get("configuration_validation", {}).get("status") != "passed":
        raise Conflict("评测器配置预检未通过：" + str(run["preflight"].get("configuration_validation", {}).get("reason", "未返回原因")))
    # A deployment can point at a separately isolated, verified worker profile.
    # The registered desktop configuration has no OS isolation; record this exactly.
    if request["formal"] and run["preflight"].get("strict_gt_isolation") is not True:
        raise Conflict("正式盲测需要独立运行账户或虚拟机，本机适配器报告 strict_gt_isolation=false")
    run.update(state="dispatching", stage="dispatching")
    lib.save("evaluation", run["id"], run, replace=True)
    result = tool(
        config_file,
        "start_run",
        dict(
            case_ids=config["case_ids"],
            coordinate_mode=request["mode"],
            protocol=release["protocol"],
            cad_backend="fusion",
            provider=run["provider"],
            model=run["requested_model"],
        ),
    )
    run.update(plugin_job_id=result["run_id"], state=result["state"])
