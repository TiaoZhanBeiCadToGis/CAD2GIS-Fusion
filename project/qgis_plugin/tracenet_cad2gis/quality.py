"""Evidence-gated quality values for the QGIS presentation layer.

Structural health and automatic mapping coverage are operational indicators.
They are deliberately kept separate from human-verified accuracy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QualitySnapshot:
    structural_health: str
    automatic_mapping: str
    verified_accuracy: str
    accuracy_note: str


def _percent(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "--"
    if 0.0 <= number <= 1.0:
        number *= 100.0
    return f"{number:.1f}%"


def build_quality_snapshot(payload: dict | None) -> QualitySnapshot:
    payload = payload or {}
    health = payload.get("health") if isinstance(payload.get("health"), dict) else {}
    stats = payload.get("stats") if isinstance(payload.get("stats"), dict) else {}
    structural = _percent(health.get("score"))
    mapping = _percent(
        (stats.get("automatic_acceptance_breakdown") or {}).get("rule_direct_share",
            stats.get("effective_auto_rate", stats.get("auto_conversion_rate")))
    )

    evaluation = (
        payload.get("quality_evaluation")
        if isinstance(payload.get("quality_evaluation"), dict) else {}
    )
    verified = str(evaluation.get("status") or "").lower() == "verified"
    has_evidence = all(
        evaluation.get(key) not in (None, "")
        for key in ("accuracy", "sample_size", "ground_truth_version")
    )
    if verified and has_evidence:
        accuracy = _percent(evaluation.get("accuracy"))
        note = (
            f"人工 GT {evaluation['ground_truth_version']} · "
            f"n={evaluation['sample_size']}"
        )
    else:
        accuracy = "待评测"
        note = "需冻结人工标注 GT；不会用健康分或映射率代替准确率"
        if stats.get("drawing_profile") == "generic":
            note += " · 通用规则试跑，跨项目语义尚未人工验证"
        quarantined = (stats.get("semantic_evidence_gate") or {}).get("geometry_only_quarantined", 0)
        if quarantined:
            note += f" · {quarantined} 个仅几何候选已隔离到复核层"

    return QualitySnapshot(structural, mapping, accuracy, note)
