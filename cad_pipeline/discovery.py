"""Keyword families and resumable round-robin selection of STEP candidates."""

from collections import deque
import re

FAMILIES = {
    "弹簧": ("spring", "springs", "compression spring", "torsion spring", "ressort", "弹簧"),
    "法兰": ("flange", "flanges", "flanged", "法兰"),
    "齿轮": ("gear", "gears", "pinion", "cogwheel", "齿轮"),
    "链轮": ("sprocket", "sprockets", "链轮"),
    "轴承": ("bearing", "bearings", "轴承"),
}


def terms(value):
    return list(dict.fromkeys(s.strip().casefold() for s in re.split(r"[,，;；\n]+", value) if s.strip()))


def matches(term, path):
    aliases = next((v for v in FAMILIES.values() if term in v), (term,))
    normalized = re.sub(r"[_./-]+", " ", path.casefold())
    return any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", normalized) for w in aliases)


def rotate(groups):
    active = deque((key, iter(items)) for key, items in groups)
    while active:
        key, items = active.popleft()
        try:
            value = next(items)
        except StopIteration:
            continue
        yield key, value
        active.append((key, items))


def by_keyword(rows, query, history):
    buckets = {term: [] for term in query}
    for row in rows:
        for term in query:
            if matches(term, row.path):
                buckets[term].append(row)
                break
    return rotate(sorted(buckets.items(), key=lambda kv: history.get(kv[0], 0)))
