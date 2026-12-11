"""Reproject visible STEP edges and identify missing or displaced drawing contours."""

from collections import Counter

import ezdxf
import numpy as np
from ezdxf.path import make_path

from .library import NEMA, read
from .revisions import source_projection


def paths(doc):
    shapes = []
    for e in doc.modelspace().query('*[layer=="01_THICK_SOLID"]'):
        if (
            e.dxf.get("invisible", 0)
            or doc.layers.get(e.dxf.layer).is_off()
            or doc.layers.get(e.dxf.layer).is_frozen()
        ):
            continue
        curve = make_path(e)
        p = np.array([(v.x, v.y) for v in curve.flattening(0.015)])
        if len(p) > 1:
            shapes.append((p, e.dxf.handle))
    return shapes


def signature(p):
    coords = tuple(map(tuple, p.round(5)))
    return min(coords, tuple(reversed(coords)))


def deviation(source, target):
    if not source or not target:
        return dict(p95_mm=None, max_mm=None, worst_handle=None)
    starts = np.concatenate([p[:-1] for p, _ in target])
    ends = np.concatenate([p[1:] for p, _ in target])
    delta = ends - starts
    lengths = np.maximum(np.sum(delta * delta, axis=1), 1e-20)
    distances = []
    worst = (-1, None)
    for poly, handle in source:
        for a, b in zip(poly[:-1], poly[1:]):
            for point in (a, (a + b) / 2, b):
                proj = np.clip(np.sum((point - starts) * delta, axis=1) / lengths, 0, 1)
                distance = float(np.sqrt(np.min(np.sum((starts + proj[:, None] * delta - point) ** 2, axis=1))))
                distances.append(distance)
                if distance > worst[0]:
                    worst = (distance, handle)
    return dict(p95_mm=float(np.percentile(distances, 95)), max_mm=worst[0], worst_handle=worst[1])


def compare(rev):
    facts = read(rev.facts)
    if facts.get("drawing_format"):
        return benchmark_contours(rev.step, rev.dxf.parent, facts)
    reference, _, _ = source_projection(rev)
    expected = paths(reference)
    actual = paths(ezdxf.readfile(rev.dxf))
    scale = 1.0
    if rev.sha != NEMA:
        num, den = map(float, read(rev.facts)["paper_scale"].split(":"))
        scale = num / den
    return compare_paths(expected, actual, scale)


def benchmark_contours(source, folder, facts):
    from case_tools.compare_step import read_step
    from ..components import components
    from .reference import page_projection

    shape = read_step(source)
    parts = {}
    issues, reports = [], []
    if assembly := facts.get("assembly"):
        definitions, instances, solids = components(source, facts)
        if instances != assembly["instances"]:
            issues.append("装配实例或相对位姿与原始 STEP 不符")
        parts = {d["number"]: solid for d, solid in zip(definitions, solids, strict=True)}
        if set(parts) != {d["number"] for d in facts["documents"][1:]}:
            issues.append("缺少原始 STEP 引用的装配详图")
    for doc in facts["documents"]:
        part = parts.get(doc["number"], shape)
        body = next((d["facts"] for d in facts.get("assembly", {}).get("definitions", [])
                     if d["number"] == doc["number"]), facts)
        actual = paths(ezdxf.readfile(folder / doc["dxf"]))
        clamp_data = None
        if doc.get("clamp_sections"):
            from .. import clamp
            clamp_data = clamp.profile(part)
        for i in range(len(doc["pages"])):
            reference = (clamp.reproject(clamp_data, doc, i) if clamp_data is not None
                         else page_projection(part, body, doc, i))
            expected = paths(reference)
            offset = 310 * i
            page = [(p - [offset, 0], h) for p, h in actual if int(p[:, 0].mean() // 310) == i]
            report = compare_paths(expected, page)
            reports.append(dict(report, document=doc["number"], page=i + 1))
            if not report["passed"]:
                issues.append(f"{doc['number']} 第 {i+1} 页轮廓与原始 STEP 不符")
    return dict(passed=not issues, pages=reports, issues=issues)


def compare_paths(expected, actual, scale=1):
    a, b = Counter(signature(p) for p, _ in expected), Counter(signature(p) for p, _ in actual)
    if not a:
        raise ValueError("参考投影缺少可核对轮廓")
    if a == b:
        return dict(passed=True, curves=len(actual), p95_mm=0, max_mm=0, method="reprojected-polylines")

    # Unmatched short edges must also pass the worst-local-deviation check.
    def unmatched(rows, counts):
        counts = counts.copy()
        missing = []
        for p, handle in rows:
            k = signature(p)
            if counts[k]:
                counts[k] -= 1
            else:
                missing.append((p, handle))
        return missing

    forward = deviation(unmatched(expected, b), actual)
    reverse = deviation(unmatched(actual, a), expected)
    values = [v for v in (forward, reverse) if v["max_mm"] is not None]
    max_mm = max((v["max_mm"] for v in values), default=0) * scale
    p95 = max((v["p95_mm"] for v in values), default=0) * scale
    return dict(
        passed=bool(actual) and p95 <= 0.10 and max_mm <= 0.15 and len(actual) == len(expected),
        expected_curves=len(expected),
        curves=len(actual),
        p95_mm=p95,
        max_mm=max_mm,
        actual_worst_handle=reverse["worst_handle"],
        method="bidirectional-paper-mm",
    )
