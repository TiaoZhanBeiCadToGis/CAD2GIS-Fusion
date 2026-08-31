"""Explainable scenario scoring with hard-constraint eligibility gates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math

from .models import ConstraintResult, ConstraintStatus, ScoreBreakdown


BLOCKING_HARD_STATUSES = frozenset(
    {
        ConstraintStatus.FAIL,
        ConstraintStatus.UNVERIFIABLE,
        ConstraintStatus.ERROR,
    }
)


def _normalized_weights(
    components: Mapping[str, float | None],
    weights: Mapping[str, float],
) -> dict[str, float]:
    if set(weights) != set(components):
        raise ValueError("weights and components must have the same component names")
    normalized: dict[str, float] = {}
    for name, value in weights.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"weight {name} must be a finite non-negative number")
        normalized[name] = float(value)
    if sum(normalized.values()) <= 0.0:
        raise ValueError("weights must have a positive total")
    return normalized


def score_scenario(
    *,
    constraints: Sequence[ConstraintResult],
    components: Mapping[str, float | None],
    weights: Mapping[str, float] | None,
) -> ScoreBreakdown:
    """Return a score without defaults or hard-constraint compensation."""

    if isinstance(constraints, (str, bytes)) or not all(
        isinstance(item, ConstraintResult) for item in constraints
    ):
        raise TypeError("constraints must contain ConstraintResult values")
    validated_components = ScoreBreakdown(
        components=dict(components),
        eligible=True,
        total_score=None,
    ).components
    blockers = [
        f"{item.rule_id}:{item.status.value}"
        for item in constraints
        if item.hard_constraint and item.status in BLOCKING_HARD_STATUSES
    ]
    if blockers:
        return ScoreBreakdown(
            components=validated_components,
            eligible=False,
            total_score=None,
            ineligible_reasons=blockers,
        )
    if weights is None:
        return ScoreBreakdown(
            components=validated_components,
            eligible=True,
            total_score=None,
        )
    normalized_weights = _normalized_weights(validated_components, weights)
    if any(value is None for value in validated_components.values()):
        return ScoreBreakdown(
            components=validated_components,
            eligible=True,
            total_score=None,
        )
    total_weight = sum(normalized_weights.values())
    total_score = sum(
        float(validated_components[name]) * normalized_weights[name]
        for name in validated_components
    ) / total_weight
    return ScoreBreakdown(
        components=validated_components,
        eligible=True,
        total_score=total_score,
    )


__all__ = ["BLOCKING_HARD_STATUSES", "score_scenario"]
