"""User-facing part features and an explainable estimate of reconstruction difficulty."""

from ..difficulty import grade
from .library import NEMA


def classify(lib, rev, facts):
    if rev.upstream_manifest:
        count = facts.get("solids", facts.get("solid_count"))
        kind = "unknown" if count is None else "assembly" if count > 1 else "part"
        return dict(kind=kind, features=[], difficulty=None, assessment=None, difficulty_reasons=[])
    features = set()
    components = facts.get("assembly", {}).get("definitions", [])
    entries = [p["facts"] for p in components] or [facts]
    for f in entries:
        if f.get("tooth_count"):
            features.add("周期齿形")
        if f.get("unbound_surfaces"):
            features.add("曲面")
        for w in f.get("bore_walls", []):
            i = "XYZ".index(w["axis"])
            extent = f["bounds_mm"][i + 3] - f["bounds_mm"][i]
            a, b = w["axial_interval_mm"]
            features.add(
                "通孔" if abs(a) < 0.001 and abs(b - extent) < 0.001 else "有深度孔"
            )
        for row in f.get("feature_schedule", []):
            features.add(
                {"plane": "台阶", "slot": "长圆槽", "outer cylinder": "轴段"}[
                    row["kind"]
                ]
            )
    if rev.sha == NEMA:
        features.update(("通孔", "长圆槽", "加强筋", "圆角"))
    is_assembly = bool(components) or facts.get("solids", 0) > 1
    if facts.get("clamp_drawing"):
        features.update(("管座", "成形曲面", "圆角"))
    if facts.get("swept_clamp"):
        features.update(("管座", "成形曲面"))
    if is_assembly:
        features.add("装配体")
    if not features:
        features.add("轮廓")
    assessment = grade(lib, rev)
    metrics = assessment["most_demanding"]
    reasons = [
        f"主实体 {metrics['faces']} 个面、{metrics['inner_wires']} 个内环、{metrics['radii']} 种曲率半径"
    ]
    if components:
        reasons.append(
            f"{len(components)} 种零件、{len(facts['assembly']['instances'])} 个实体实例"
        )
    elif is_assembly:
        reasons.append(
            f"{assessment['distinct_signatures']} 种实体、{assessment['solid_count']} 个实体实例"
        )
    return dict(
        difficulty=assessment["score"],
        assessment=assessment,
        difficulty_reasons=reasons,
        features=sorted(features),
        kind="assembly" if is_assembly else "part",
    )


def documents(rev):
    facts = rev.model_facts()
    return facts.get("documents") or (
        [
            dict(
                number="Q01" if rev.sha == NEMA else "P001",
                pdf="drawing.pdf",
                dxf="drawing.dxf",
                pages=[f"sheet-{i}.png" for i in range(1, len(rev.pages) + 1)],
            )
        ]
        if rev.pdf
        else []
    )
