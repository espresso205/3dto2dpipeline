"""Discover STEP files at an immutable GitHub revision or in a local directory."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .storage import atomic_json


DEFAULT_REPO = "FreeCAD/FreeCAD-library"
DEFAULT_PREFIX = "Mechanical Parts"
SUFFIXES = {".stp", ".step"}
TREE_LIMIT = 32 * 1024 * 1024


@dataclass(frozen=True)
class Candidate:
    origin: str
    revision: str
    path: str
    size: int
    blob: str = ""
    source_page: str = ""
    download_url: str = ""
    filename: str = ""
    archive_member: str = ""

    @property
    def key(self):
        return self.origin, self.revision, self.path


def local_revision(stat):
    return f"{stat.st_mtime_ns}-{stat.st_size}"


def local_files(directory, work_dir):
    directory = directory.resolve(strict=True)
    if not directory.is_dir() or directory == work_dir:
        raise ValueError("Choose a model directory distinct from the working directory")
    for folder, dirs, names in os.walk(directory):
        parent = Path(folder)
        dirs[:] = sorted(d for d in dirs if d not in {".git", ".venv"} and
                         not (parent / d).is_symlink() and (parent / d).resolve() != work_dir)
        for name in sorted(names):
            path = parent / name
            if path.suffix.lower() in SUFFIXES and path.is_file() and not path.is_symlink():
                st = path.stat()
                yield Candidate(directory.as_uri(), local_revision(st), path.relative_to(directory).as_posix(), st.st_size)


def read_limited(stream, limit):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Response exceeds {limit} bytes")
    return data


def local_bytes(directory, item, limit):
    with (directory / item.path).open("rb") as stream:
        data = read_limited(stream, limit)
        if local_revision(os.fstat(stream.fileno())) != item.revision:
            raise ValueError("File changed during acquisition. Rescan the directory.")
    return data


class GitHub:
    def __init__(self, repo, timeout=20, retries=2):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or any(s in {".", ".."} for s in repo.split("/")):
            raise ValueError("Expected --repo OWNER/REPOSITORY")
        self.repo = repo
        self.api = f"https://api.github.com/repos/{repo}"
        self.origin = f"https://github.com/{repo}"
        self.timeout = timeout
        self.retries = retries

    def get(self, url, limit, accept="application/vnd.github+json"):
        headers = {"User-Agent": "step-drawing-pipeline/1", "Accept": accept}
        token = os.environ.get("GITHUB_TOKEN")
        request = Request(url, headers=headers)
        if token and urlsplit(url).hostname == "api.github.com":
            request.add_unredirected_header("Authorization", f"Bearer {token}")
        for attempt in range(self.retries + 1):
            delay = 2 ** min(attempt, 4)
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    return read_limited(response, limit)
            except HTTPError as error:
                limited = error.code == 429 or (error.code == 403 and
                    (error.headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in error.headers))
                if limited:
                    retry = error.headers.get("Retry-After")
                    reset = error.headers.get("X-RateLimit-Reset", "")
                    if retry and retry.isdigit():
                        delay = max(delay, int(retry))
                    elif reset.isdigit():
                        delay = max(delay, int(reset) - int(time.time()) + 1)
                    if delay > 30 or attempt == self.retries:
                        raise RateLimited(f"GitHub rate limit at {url}. Retry after {delay}s or supply GITHUB_TOKEN.") from error
                elif error.code not in {408, 500, 502, 503, 504} or attempt == self.retries:
                    raise
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                if attempt == self.retries:
                    raise
            time.sleep(delay)

    def revision(self, ref):
        if re.fullmatch(r"[0-9a-fA-F]{40}", ref):
            return ref.lower()
        result = json.loads(self.get(f"{self.api}/commits/{quote(ref, safe='')}", 2 * 1024 * 1024))
        sha = result["sha"]
        if not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise ValueError("Invalid commit SHA in GitHub response")
        return sha

    def files(self, ref, prefix, cache):
        sha = self.revision(ref)
        prefix = prefix.strip("/")
        cache_key = hashlib.sha256(json.dumps([self.repo, sha, prefix]).encode()).hexdigest()
        index = cache / f"{cache_key}.json"
        if index.is_file():
            return (Candidate(**row) for row in json.loads(index.read_bytes()))
        rows = []

        def collect(tree, base=""):
            for entry in tree:
                path = base + entry["path"]
                if prefix and path != prefix and not path.startswith(prefix + "/"):
                    continue
                if (entry["type"] == "blob" and entry["mode"] in {"100644", "100755"}
                        and Path(path).suffix.lower() in SUFFIXES):
                    rows.append(Candidate(self.origin, sha, path, int(entry["size"]), entry["sha"]))

        tree_url = f"{self.api}/git/trees"
        cursor=index.with_suffix(".cursor.json")
        tree = ({"truncated": True} if cursor.is_file() else
                json.loads(self.get(f"{tree_url}/{sha}?recursive=1", TREE_LIMIT)))
        if not tree["truncated"]:
            collect(tree["tree"])
        else:
            saved=json.loads(cursor.read_bytes()) if cursor.is_file() else {}
            pending = saved.get("pending",[(sha, "")])
            rows=[Candidate(**item) for item in saved.get("rows",[])]
            while pending:
                tree_sha, base = pending.pop()
                listing = json.loads(self.get(f"{tree_url}/{tree_sha}", TREE_LIMIT))
                if listing["truncated"]:
                    raise ValueError(f"GitHub truncated the single directory {base!r}")
                collect(listing["tree"], base)
                for entry in listing["tree"]:
                    path = base + entry["path"] + "/"
                    if entry["type"] == "tree" and (not prefix or path.startswith(prefix + "/") or
                                                     (prefix + "/").startswith(path)):
                        pending.append((entry["sha"], path))
                atomic_json(cursor,dict(pending=pending,rows=[asdict(item) for item in rows]))
        # Start the default mechanical collection with brackets, plates and rails.
        rows.sort(key=lambda item: (self.repo == DEFAULT_REPO and prefix == DEFAULT_PREFIX and
                                    not item.path.startswith("Mechanical Parts/Mountings/"), item.path))
        atomic_json(index, [asdict(item) for item in rows])
        index.with_suffix(".cursor.json").unlink(missing_ok=True)
        return iter(rows)

    def download(self, item, limit):
        return self.download_with_url(item, limit)[0]

    def download_with_url(self, item, limit):
        blob_url = f"{self.api}/git/blobs/{item.blob}"
        raw = f"https://raw.githubusercontent.com/{self.repo}/{item.revision}/{quote(item.path)}"
        try:
            return self.get(blob_url, limit, "application/vnd.github.raw+json"), blob_url
        except RateLimited:
            raise
        except (OSError, HTTPException):
            return self.get(raw, limit, "application/octet-stream"), raw


class RateLimited(RuntimeError):
    pass
