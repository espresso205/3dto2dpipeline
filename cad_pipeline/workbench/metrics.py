"""Compute weekly event totals from the persisted production and review records."""

from datetime import date, datetime, timedelta, timezone
from statistics import median

from .library import read
from .releases import status


def weekly(lib, runs, start=None):
    start = start or (datetime.now(timezone.utc).date() - timedelta(days=6))
    end = start + timedelta(days=7)

    def period(value):
        return start <= date.fromisoformat(value[:10]) < end

    inventory = lib.inventory()
    sources = inventory["sources"]
    durations = [
        row["seconds"]
        for path in (lib.work / "runs").glob("*.json")
        for job in [read(path)]
        if period(job["finished"])
        for row in job["convert"]
        if row["status"] == "converted" and "seconds" in row
    ]
    revisions = lib.revisions()
    latest = {}
    for rev in revisions.values():
        if rev.sha not in latest or int(rev.version) > int(latest[rev.sha].version):
            latest[rev.sha] = rev
    released = {}
    for release in sorted(lib.records("release")+lib.records("pack"), key=lambda s: s["created"]):
        for m in release["members"]:
            released.setdefault(m["revision"], release["created"])
    withdrawn = {
        key: next((d["created"] for d in lib.decisions(key) if d["action"] == "withdrawn"), None)
        for key in released
        if status(lib, revisions[key]) == "withdrawn"
    }
    actual = [r for r in runs if period(r["created"])]
    exports = sum(
        "reopened_step_exported" in r.get("receipt", {}).get("stages", [])
        and bool(r["receipt"].get("exported_step_sha256"))
        for r in actual
    )
    newer = [s for r in actual for s in r.get("result", {}).get("scores", [])]
    with_score = sum(r.get("score") is not None and not r.get("plugin_job_id") for r in actual) + sum(
        s.get("final_score") is not None for s in newer
    )
    return dict(
        start=start.isoformat(),
        end_exclusive=end.isoformat(),
        new_sources=sum(period(s["updated"]) and s["status"] in ("fetched", "reused") for s in sources),
        backlog=sum(status(lib, r) in ("pending", "returned") for r in latest.values()),
        released=sum(period(t) for t in released.values()),
        withdrawn=sum(period(t) for t in withdrawn.values() if t),
        median_conversion_seconds=median(durations) if durations else None,
        timed_conversions=len(durations),
        exports=exports
        + sum(bool(c.get("trusted_step_sha256")) for r in actual for c in r.get("case_evidence", [])),
        scored=with_score,
        full_measurement=sum(r.get("coverage") == 1 for r in actual if not r.get("plugin_job_id"))
        + sum(s.get("measurement_weight_coverage") == 1 for s in newer),
    )
