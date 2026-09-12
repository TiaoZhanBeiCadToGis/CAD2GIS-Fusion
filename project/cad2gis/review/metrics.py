"""Metrics that describe rule execution and review progress without claiming accuracy."""

from __future__ import annotations

from collections import Counter
from typing import Mapping, Sequence

from .decisions import ReviewDecision
from .models import ReviewRun, ReviewStatus


def calculate_review_metrics(
    run: ReviewRun,
    decisions: Sequence[ReviewDecision] = (),
    ground_truth: Mapping[str, object] | None = None,
) -> dict[str, object]:
    statuses = Counter(item.status.value for item in run.evaluations)
    executed = sum(item.status is not ReviewStatus.ERROR for item in run.evaluations)
    locatable = sum(bool(item.feature_refs) for item in run.findings)
    latest: dict[str, ReviewDecision] = {}
    for decision in decisions:
        latest[decision.finding_id] = decision
    total_rules = len(run.evaluations)
    total_findings = len(run.findings)
    result = {
        "schema_version": "1.0",
        "review_run_id": run.review_run_id,
        "status_counts": {
            status.value: statuses.get(status.value, 0) for status in ReviewStatus
        },
        "rule_count": total_rules,
        "finding_count": total_findings,
        "execution_coverage": executed / total_rules if total_rules else 0.0,
        "locatable_rate": locatable / total_findings if total_findings else 1.0,
        "human_decision_progress": (
            len(set(latest) & {item.finding_id for item in run.findings}) / total_findings
            if total_findings else 1.0
        ),
        "accuracy": None,
    }
    if ground_truth is not None:
        result.update(dict(ground_truth))
    return result
