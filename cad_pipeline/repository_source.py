"""Resolve repository web pages to verified blobs at a specific Git revision."""

import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

from .sources import SUFFIXES, TREE_LIMIT, Candidate, GitHub, read_limited


class WebSourceError(ValueError):
    def __init__(self, state, message):
        super().__init__(message)
        self.state = state


def github_location(url):
    parsed = urlsplit(url)
    parts = unquote(parsed.path).strip("/").split("/")
    if parsed.hostname not in {"github.com", "www.github.com"} or len(parts) < 2:
        return None
    repo = "/".join(parts[:2]).removesuffix(".git")
    if len(parts) == 2:
        return repo, "HEAD", ""
    if len(parts) >= 4 and parts[2] in {"blob", "tree", "raw"}:
        return repo, parts[3], "/".join(parts[4:])
    return None


def github_models(url, cache, limit, summary, consumed):
    repo, ref, prefix = github_location(url)
    client = GitHub(repo)
    commit = client.revision(ref)
    files = list(client.files(commit, prefix, cache / "github"))
    summary.update(repository=client.origin, commit=commit, step_files=len(files))
    for item in files:
        page = f"{client.origin}/blob/{commit}/{quote(item.path)}"
        if commit + ":" + page in consumed:
            continue
        if item.size <= limit:
            data, download_url = client.download_with_url(item, limit)
        else:
            data, download_url = b"", ""
        yield (
            replace(
                item,
                path=page,
                filename=item.path.rsplit("/", 1)[-1],
                source_page=page,
                download_url=download_url,
            ),
            data,
        )


def gitlab_location(url):
    parsed = urlsplit(url)
    project, _, spec = unquote(parsed.path.strip("/")).partition("/-/")
    project = project.removesuffix(".git")
    segments = project.split("/")
    if len(segments) < 2 or any(
        not re.fullmatch(r"[\w.-]+", p) or p in {".", ".."} for p in segments
    ):
        raise WebSourceError(
            "source_unavailable", "请输入 GitLab 项目、目录或文件页面地址"
        )
    fields = spec.split("/")
    if spec and (fields[0] not in {"blob", "tree", "raw"} or len(fields) < 2):
        raise WebSourceError(
            "source_unavailable", "此 GitLab 地址不是项目、目录或模型文件页面"
        )
    return (
        parsed._replace(path="/" + quote(project), query="", fragment="").geturl(),
        (fields[1] if spec else "HEAD"),
        "/".join(fields[2:]),
    )


def gitlab_models(url, cache, limit, summary, consumed):
    origin, ref, prefix = gitlab_location(url)
    if ref.startswith("-") or not re.fullmatch(r"[\w./-]+", ref):
        raise WebSourceError("source_unavailable", "无效的 Git 引用")
    remote = origin + ".git"
    environment = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")

    def git(*args):
        proc = subprocess.run(
            [
                "git",
                "-c",
                "credential.interactive=never",
                "-c",
                "protocol.file.allow=never",
                "-c",
                "protocol.ext.allow=never",
                *args,
            ],
            capture_output=True,
            env=environment,
            timeout=120,
            check=False,
        )
        if proc.returncode:
            message = proc.stderr.decode("utf-8", errors="replace").lower()
            denied = any(
                word in message
                for word in (
                    "authenticat",
                    "username",
                    "403",
                    "401",
                    "access denied",
                    "not found",
                    "terminal prompts disabled",
                )
            )
            if denied:
                raise WebSourceError(
                    "access_denied",
                    "GitLab 项目不可读取，请核对项目地址和本机 Git 账号权限",
                )
            raise WebSourceError(
                "source_unavailable", "获取 GitLab 项目失败，请检查网络、仓库地址和分支"
            )
        return proc.stdout

    cache.mkdir(parents=True, exist_ok=True)
    mirror = cache / (hashlib.sha256(remote.encode()).hexdigest() + ".git")
    if not mirror.exists():
        with TemporaryDirectory(dir=cache) as tmp:
            stage = Path(tmp) / "repository.git"
            git("init", "--bare", str(stage))
            git("-C", str(stage), "remote", "add", "origin", remote)
            git(
                "-C",
                str(stage),
                "fetch",
                "--depth=1",
                "--filter=blob:none",
                "--no-tags",
                "origin",
                ref,
            )
            stage.rename(mirror)
    else:
        remotes = git("-C", str(mirror), "remote").splitlines()
        if b"origin" not in remotes:
            git("-C", str(mirror), "remote", "add", "origin", remote)
        git(
            "-C",
            str(mirror),
            "fetch",
            "--depth=1",
            "--filter=blob:none",
            "--no-tags",
            "origin",
            ref,
        )
    commit = git("-C", str(mirror), "rev-parse", "FETCH_HEAD^{commit}").decode().strip()
    # --literal-pathspecs prevents URL path text from becoming a Git pathspec expression.
    tree = git(
        "--literal-pathspecs",
        "-C",
        str(mirror),
        "ls-tree",
        "-rz",
        commit,
        "--",
        *([prefix] if prefix else []),
    )
    entries = []
    formats = Counter()
    files = 0
    for line in tree.split(b"\x00"):
        if not line:
            continue
        meta, raw_path = line.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            continue
        path = raw_path.decode("utf-8", errors="replace")
        suffix = Path(path).suffix.lower()
        files += 1
        if suffix in SUFFIXES:
            entries.append((path, oid))
        if suffix in SUFFIXES | {
            ".prt",
            ".x_t",
            ".sldprt",
            ".sldasm",
            ".fcstd",
            ".iges",
            ".igs",
            ".stl",
        }:
            formats[suffix] += 1
    summary.update(
        repository=origin,
        commit=commit,
        files_examined=files,
        step_files=len(entries),
        formats=dict(formats),
    )
    if not entries:
        details = (
            "，包含 " + "、".join(f"{n} 个 {ext}" for ext, n in sorted(formats.items()))
            if formats
            else ""
        )
        summary.update(
            state="no_step",
            detail=f"已检查 GitLab 提交 {commit[:12]} 的 {files} 个文件{details}，未发现 STEP/STP",
        )
    for path, oid in entries:
        suffix = f"{commit}/{quote(path)}"
        page = f"{origin}/-/blob/{suffix}"
        if commit + ":" + page in consumed:
            continue
        size = int(git("-C", str(mirror), "cat-file", "-s", oid))
        data = git("-C", str(mirror), "cat-file", "blob", oid) if size <= limit else b""
        yield (
            Candidate(
                origin,
                commit,
                page,
                size,
                oid,
                source_page=page,
                filename=path.rsplit("/", 1)[-1],
                download_url=f"{origin}/-/raw/{suffix}",
            ),
            data,
        )


def is_dataset(url):
    parsed = urlsplit(url)
    return parsed.hostname in {
        "huggingface.co",
        "hf-mirror.com",
    } and parsed.path.startswith("/datasets/")


def dataset_models(url, cache, limit, summary, consumed):
    parsed = urlsplit(url)
    parts = parsed.path.strip("/").split("/")
    if len(parts) < 3 or parts[0] != "datasets":
        raise WebSourceError("source_unavailable", "请输入数据集的项目、目录或文件地址")
    base = f"{parsed.scheme}://{parsed.netloc}"
    repo = "/".join(parts[1:3])
    project = base + "/datasets/" + repo
    api = base + "/api/datasets/" + repo
    mode = parts[3] if len(parts) > 3 else ""
    if mode and (mode not in {"tree", "blob", "resolve"} or len(parts) < 5):
        raise WebSourceError("source_unavailable", "此数据集网址未指向文件或目录")
    ref = parts[4] if mode else "main"
    path = "/".join(parts[5:])
    folder = path if mode == "tree" else path.rpartition("/")[0]

    def get(target):
        try:
            return urlopen(
                Request(target, headers={"User-Agent": "step-drawing-pipeline/2"}),
                timeout=20,
            )
        except HTTPError as exc:
            state = "access_denied" if exc.code in {401, 403} else "source_unavailable"
            raise WebSourceError(
                state, f"数据集服务返回 HTTP {exc.code} · {target}"
            ) from exc

    commit = ref
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        metadata_url = api if ref == "main" else api + "/revision/" + ref
        with get(metadata_url) as res:
            metadata = json.loads(read_limited(res, TREE_LIMIT))
        commit = metadata["sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise WebSourceError("source_unavailable", "数据集缺少有效的提交摘要")
        summary["declared_license"] = (metadata.get("cardData") or {}).get("license")
    tree = (
        f"{api}/tree/{commit}"
        + ("/" + folder if folder else "")
        + "?recursive=true&limit=1000"
    )
    files = []
    seen = set()
    while tree and tree not in seen:
        seen.add(tree)
        with get(tree) as res:
            for entry in json.loads(read_limited(res, TREE_LIMIT)):
                if (
                    entry["type"] == "file"
                    and Path(entry["path"]).suffix.lower() in SUFFIXES
                    and (
                        mode not in {"blob", "resolve"}
                        or entry["path"] == unquote(path)
                    )
                ):
                    files.append(entry)
            following = re.search(
                r'<([^>]+)>;\s*rel="next"', res.headers.get("Link", "")
            )
            tree = urljoin(tree, following[1]) if following else ""
    summary.update(repository=project, commit=commit, step_files=len(files))
    for entry in files:
        member = quote(entry["path"])
        page = f"{project}/blob/{commit}/{member}"
        if commit + ":" + page in consumed:
            continue
        download = f"{project}/resolve/{commit}/{member}"
        size = int(entry["size"])
        lfs = entry.get("lfs", {})
        raw = b""
        if size <= limit:
            with get(download) as res:
                raw = read_limited(res, limit)
            if lfs and hashlib.sha256(raw).hexdigest() != lfs["oid"]:
                raise WebSourceError(
                    "source_unavailable", "下载的 STEP 与数据集清单的 SHA-256 不符"
                )
        yield (
            Candidate(
                project,
                commit,
                page,
                size,
                "" if lfs else entry["oid"],
                source_page=page,
                filename=entry["path"].rsplit("/", 1)[-1],
                download_url=download,
            ),
            raw,
        )
