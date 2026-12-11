"""Run the installed candidate harness against one read-only Fusion MCP query."""

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path


def write_json(path, data):
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf8")
    pending = path.with_suffix(".pending")
    pending.write_bytes(raw)
    pending.replace(path)


def active_command(reply):
    content = next((c.get("text") for c in reply.get("content", []) if c.get("type") == "text"), None)
    body = reply.get("structuredContent") or json.loads(content or "{}")
    if reply.get("isError") or not isinstance(body, dict) or body.get("success") is False or "activeCommand" not in body:
        raise ValueError("桌面未确认 activeCommand 查询成功")
    return {"activeCommand": body["activeCommand"]}


def desktop_read(config, output):
    from fusion_pipeline.mcp import FusionMCP
    from fusion_pipeline.stdio_mcp import CadCallUnknown

    events = []
    data = dict(status="failed", tool="fusion_mcp_read", arguments={"queryType": "activeCommand"},
                started=datetime.now(timezone.utc).isoformat(), events=events)
    try:
        client = FusionMCP({"mcp": {"autodeskfusion": config["fusion_connection"]}}, events.append, timeout=20)
        try:
            data.update(server=client.server.get("serverInfo"), protocol=client.server.get("protocolVersion"))
            if data["tool"] not in client.tools:
                raise ValueError("桌面未提供 fusion_mcp_read")
            reply = client.rpc("tools/call", {"name": data["tool"], "arguments": data["arguments"]})
            data.update(status="passed", result=active_command(reply))
        finally:
            client.close()
    except (CadCallUnknown, OSError, ValueError, KeyError, RuntimeError) as error:
        data.update(status="unknown" if isinstance(error, CadCallUnknown) else "failed", error=str(error))
    data["finished"] = datetime.now(timezone.utc).isoformat()
    write_json(output / "desktop-read.json", data)
    return data


def worker(config, output):
    """One tool and one call per diagnostic, independent of coordinator job leases."""
    import urllib.request

    # FusionMCP accepts only loopback HTTP. Its worker needs neither a system proxy nor a TLS trust store.
    local = urllib.request.OpenerDirector()
    for handler in (urllib.request.HTTPHandler(), urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        local.add_handler(handler)
    urllib.request.install_opener(local)
    definition = dict(name="active_command", description="Read the active command from the local Autodesk Fusion desktop.",
                      annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
                      inputSchema={"type": "object", "properties": {}, "additionalProperties": False})
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method = request.get("method")
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        if method == "initialize":
            reply["result"] = dict(protocolVersion=request.get("params", {}).get("protocolVersion", "2025-03-26"),
                                   capabilities={"tools": {}}, serverInfo={"name": "fusion-desktop-read", "version": "1"})
        elif method == "tools/list":
            reply["result"] = {"tools": [definition]}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/call" and request.get("params", {}).get("name") == definition["name"]:
            if request["params"].get("arguments", {}):
                reply["error"] = {"code": -32602, "message": "active_command takes no arguments"}
            else:
                try:
                    # A restarted CLI worker cannot repeat an unconfirmed desktop request.
                    with (output / "read-started").open("x"):
                        pass
                except FileExistsError:
                    reply["result"] = {"isError": True, "content": [{"type": "text", "text": "Read already requested"}]}
                else:
                    data = desktop_read(config, output)
                    result = data.get("result") or data.get("error")
                    reply["result"] = {"isError": data["status"] != "passed",
                                       "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
        else:
            reply["error"] = {"code": -32601, "message": "Unknown method or tool"}
        print(json.dumps(reply, ensure_ascii=True), flush=True)


def diagnostic_outcome(execution, desktop):
    session = execution.get("session_verification", {})
    if execution.get("timed_out") or (desktop or {}).get("status") == "unknown":
        return "unknown", "模型或 Fusion 请求结果待核对"
    if execution.get("returncode") != 0 or not session.get("verified") or not session.get("session_id"):
        return "blocked", "CLI 会话未通过校验：" + "、".join(session.get("errors", []))
    if not desktop or desktop.get("status") != "passed":
        return "blocked", (desktop or {}).get("error") or "模型会话结束，未取得 Fusion 只读工具回执"
    if "read_calls" in execution and not any(c.get("status") == "completed" for c in execution["read_calls"]):
        return "blocked", "桌面已处理读取，CLI 未确认收到工具结果"
    return "completed", None


def launch(root, config_path, output):
    from fusion_pipeline.adapters import executable, launch_fresh, probe

    config = json.loads(config_path.read_bytes())
    provider = config["provider"]
    cli = executable(provider, config["cli_executable"])
    adapter = probe(provider, cli)
    if not adapter.get("available"):
        raise ValueError("所选 CLI 缺少评测器需要的运行参数")
    audit = output / "audit"
    workspace = output / "workspace"
    audit.mkdir()
    workspace.mkdir()
    # The candidate receives an empty cwd and a fixed tool schema. No exam inputs are loaded.
    command = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()),
               "worker", str(root), str(config_path), str(output)]
    prompt = ("Read-only connectivity check. Call the benchmark MCP tool active_command exactly once, with no "
              "arguments, to obtain the active command from the local Autodesk Fusion desktop. Use the callable "
              "tool, including tool discovery if needed. After the tool returns respond only SMOKE_OK.")
    execution = launch_fresh(dict(provider=provider, executable=cli, workspace=str(workspace), audit_dir=str(audit),
                                  worker_command=command, prompt=prompt, model=config["model"], smoke=True,
                                  credential_settings=config.get("credential_settings"), timeout=110,
                                  strict_tool_isolation=config.get("strict_tool_isolation", False),
                                  tool_timeout_s=40, env=dict(os.environ)), [])
    events = audit / "session.jsonl"
    if provider == "codex":
        completed = (json.loads(line) for line in events.read_text(encoding="utf8").splitlines() if line.strip())
        calls = [e["item"] for e in completed if e.get("type") == "item.completed"
                 and e.get("item", {}).get("type") == "mcp_tool_call"
                 and e["item"].get("server") == "benchmark" and e["item"].get("tool") == "active_command"]
        execution["read_calls"] = [{"tool": c["tool"], "status": c.get("status"),
                                    "error": (c.get("error") or {}).get("message")} for c in calls]
        if calls and all(c.get("status") == "failed" for c in calls):
            execution["error"] = execution["read_calls"][-1]["error"]
    # The raw CLI transcript stays local. It can include account identifiers or environment diagnostics.
    execution.update(cli_version=adapter.get("version"), session_events_sha256=hashlib.sha256(events.read_bytes()).hexdigest())
    write_json(output / "model-session.json", execution)


if __name__ == "__main__":
    mode, plugin, settings, out = sys.argv[1:]
    sys.path.insert(0, plugin)
    if mode == "worker":
        worker(json.loads(Path(settings).read_bytes()), Path(out))
    elif mode == "launch":
        try:
            launch(Path(plugin), Path(settings), Path(out))
        except (KeyError, ValueError, OSError, RuntimeError) as exc:
            write_json(Path(out) / "model-session.json", {"returncode": 1, "error": str(exc)})
            sys.exit(1)
