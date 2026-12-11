"""Workspace-specific agent configuration stored under the current Windows user."""

import base64
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

DEFAULT_MODEL = "gpt-4.1"


def target(work):
    scope = os.path.normcase(str(Path(work).resolve()))
    return "3dto2dpipeline/agent/" + hashlib.sha256(scope.encode()).hexdigest()


def credential(work):
    if work is None or os.name != "nt":
        return None
    import win32cred, pywintypes

    try:
        blob = win32cred.CredRead(target(work), win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
    except pywintypes.error as exc:
        if exc.winerror == 1168:
            return None
        raise ValueError("无法读取当前 Windows 用户的凭据") from None
    return json.loads(blob)


def public(work):
    row = credential(work)
    model = row["model"] if row else os.environ.get("CAD_CODEX_REVIEW_MODEL", "gpt-6.2-astra")
    return dict(mode="custom" if row else "local", model=model, configured=bool(row))


def configure(work, mode, model, key):
    if os.name != "nt":
        if mode == "local":
            return public(work)
        raise ValueError("自定义密钥需要 Windows 凭据管理器")
    import win32cred

    previous = credential(work)
    if mode == "local":
        if previous:
            win32cred.CredDelete(target(work), win32cred.CRED_TYPE_GENERIC)
    else:
        key = key.strip() or (previous or {}).get("key")
        if not key or len(key) > 1000 or not key.isascii() or any(c.isspace() for c in key):
            raise ValueError("请输入有效的 API 密钥")
        blob = json.dumps(dict(model=model or DEFAULT_MODEL, key=key))
        win32cred.CredWrite(
            dict(
                Type=win32cred.CRED_TYPE_GENERIC,
                TargetName=target(work),
                CredentialBlob=blob,
                Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE,
                UserName="OpenAI",
            )
        )
    return public(work)


class FixedEndpoint(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def completion(config, prompt, schema, images, timeout):
    content = [dict(type="text", text=prompt)]
    for path in images:
        url = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
        content.append(dict(type="image_url", image_url=dict(url=url)))
    body = dict(
        model=config["model"],
        messages=[dict(role="user", content=content)],
        response_format=dict(
            type="json_schema", json_schema=dict(name="cad_result", strict=True, schema=schema)
        ),
    )
    request = Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + config["key"]},
    )
    try:
        with build_opener(FixedEndpoint()).open(request, timeout=timeout) as response:
            return json.loads(json.load(response)["choices"][0]["message"]["content"])
    except HTTPError as exc:
        raise ValueError(f"OpenAI 请求失败 HTTP {exc.code}") from None
    except (URLError, TimeoutError, KeyError, IndexError, TypeError, ValueError):
        raise ValueError("OpenAI 未返回可用的结构化结果") from None
