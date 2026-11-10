"""File-backed scoring policies for engineering workspace comparison."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml

from .candidate_evaluation import (
    CandidateScoringPolicy,
    MetricNormalizationRule,
)
from .stages import StageContractError


_POLICY_KEYS = {
    "schema_version",
    "policy_id",
    "project_id",
    "detail_level",
    "assignment_scope",
    "authority",
    "rule_refs",
    "metrics",
}
_METRIC_KEYS = {
    "code",
    "weight",
    "direction",
    "minimum",
    "maximum",
    "rule_refs",
}


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field} must be a mapping")
    return value


def _exact_keys(value: Mapping[str, object], expected: set[str], field: str) -> None:
    if set(value) != expected:
        raise ValueError(f"{field} keys are invalid")


def load_candidate_scoring_policy(path: Path) -> CandidateScoringPolicy:
    """Load one strict, digest-bound candidate scoring policy from YAML."""

    source = Path(path)
    try:
        record = _mapping(
            yaml.safe_load(source.read_text(encoding="utf-8")), "policy"
        )
        _exact_keys(record, _POLICY_KEYS, "policy")
        if str(record["schema_version"]) != "1.0":
            raise ValueError("unsupported scoring-policy schema")
        metrics = record["metrics"]
        if not isinstance(metrics, list) or not metrics:
            raise TypeError("metrics must be a non-empty list")
        weights: list[tuple[str, float]] = []
        rules: list[MetricNormalizationRule] = []
        for index, raw_metric in enumerate(metrics):
            metric = _mapping(raw_metric, f"metrics[{index}]")
            _exact_keys(metric, _METRIC_KEYS, f"metrics[{index}]")
            code = str(metric["code"]).strip()
            weights.append((code, metric["weight"]))  # type: ignore[arg-type]
            rules.append(
                MetricNormalizationRule.create(
                    code,
                    metric["direction"],
                    metric["minimum"],  # type: ignore[arg-type]
                    metric["maximum"],  # type: ignore[arg-type]
                    tuple(metric["rule_refs"]),  # type: ignore[arg-type]
                )
            )
        return CandidateScoringPolicy.create(
            policy_id=record["policy_id"],
            project_id=record["project_id"],
            detail_level=record["detail_level"],
            assignment_scope=record["assignment_scope"],
            metric_weights=tuple(weights),
            required_metric_codes=tuple(code for code, _ in weights),
            normalization_rules=tuple(rules),
            authority=record["authority"],
            rule_refs=tuple(record["rule_refs"]),  # type: ignore[arg-type]
        )
    except Exception as exc:
        if isinstance(exc, StageContractError) and exc.code == (
            "CANDIDATE_SCORING_POLICY_FILE_INVALID"
        ):
            raise
        raise StageContractError(
            "CANDIDATE_SCORING_POLICY_FILE_INVALID",
            path=str(source),
            reason=getattr(exc, "code", type(exc).__name__),
        ) from exc

