"""Reversible removal of displayed records without breaking frozen evidence links."""

from .releases import Conflict
from ..storage import now

ACTIVE = {"running", "queued", "starting", "preflight", "dispatching", "preparing", "modeling",
          "scoring", "repairing", "verifying", "claimed", "cancel_requested", "cancelling"}


def visible(lib, section, rows):
    deleted = {r["id"] for r in lib.records("trash-" + section)} | lib.omitted(section)
    return [row for row in rows if row["id"] not in deleted]


def require_visible(lib, section, key):
    if key in lib.omitted(section):
        raise KeyError(key)
    try:
        lib.record("trash-" + section, key)
    except KeyError:
        return
    raise KeyError(key)


def remove(lib, section, row):
    if row.get("state") in ACTIVE:
        raise Conflict("请等任务结束或先取消任务，再移入回收站")
    name = row.get("name") or row.get("case_name") or row.get("title") or row.get("request", {}).get("filename")
    section_name = {"evaluations": "评测记录", "jobs": "采集批次", "releases": "题包"}[section]
    record = dict(id=row["id"], name=name or section_name, version=row.get("version"),
                  created=row.get("created"), deleted=now())
    lib.save("trash-" + section, row["id"], record, replace=True)
    return record


def restore(lib, section, key):
    with lib.db() as db:
        if not db.execute("DELETE FROM records WHERE kind=? AND id=?", ("trash-" + section, key)).rowcount:
            raise KeyError(key)
    return {"id": key}
