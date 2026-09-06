"""Recomputable paired observations, not estimates of human-verified accuracy.

Invalid rows/duplicate identities raise ValueError for the whole dataset. Missing
measurements and incomplete/non-comparable pairs remain explicit exclusions.
Only valid pairs contribute to each metric's numerator AND denominator.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
import math


SAMPLE_KINDS = ("REAL_CASE", "SYNTHETIC_TEST", "RULE_DEMO")
IDENTITY_FIELDS = (
    "comparison_id", "record_id", "workflow", "sample_kind", "actor",
    "input_version", "input_hash", "scope", "scenario", "rule_version",
    "evidence_ref",
)
REQUIRED_FIELDS = (*IDENTITY_FIELDS, "seconds", "steps")
NUMERIC_FIELDS = (
    "seconds", "steps", "valid_demand", "covered_demand", "processed_candidates",
    "accepted_candidates", "modified_accepted_candidates", "revisions",
)
COMPARABILITY_FIELDS = (
    "actor", "input_version", "input_hash", "scope", "scenario", "rule_version",
    "sample_kind",
)
# Numerator fields, denominator fields, and whether to subtract numerator
# observations from the denominator (paired efficiency metrics only).
METRIC_DEFINITIONS = {
    "time_improvement": (("ASSISTED.seconds",), ("MANUAL.seconds",), True),
    "step_reduction": (("ASSISTED.steps",), ("MANUAL.steps",), True),
    "coverage_rate": (("ASSISTED.covered_demand",), ("ASSISTED.valid_demand",), False),
    "acceptance_rate": (
        ("ASSISTED.accepted_candidates", "ASSISTED.modified_accepted_candidates"),
        ("ASSISTED.processed_candidates",), False,
    ),
    "average_revisions": (
        ("ASSISTED.revisions",),
        ("ASSISTED.accepted_candidates", "ASSISTED.modified_accepted_candidates"), False,
    ),
}


def _finite(value: int | float, context: str) -> int | float:
    try:
        if math.isfinite(value):
            return value
    except OverflowError:
        pass
    raise ValueError(f"{context}: nonfinite value or numeric overflow")


def _number(value: object, field: str, record_id: str) -> int | float | None:
    context = f"record {record_id!r} field {field}"
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value or value.upper() == "NULL":
            return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{context}: expected a nonnegative number, not a boolean/object")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{context}: invalid number") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"{context}: expected a finite nonnegative number")
    as_float = _finite(float(number), context)
    if number != 0 and as_float == 0:
        raise ValueError(f"{context}: numeric underflow")
    if field != "seconds":
        if number != number.to_integral_value():
            raise ValueError(f"{context}: counts must be integral")
        return int(number)
    return as_float


def _normalize(records: list[dict]) -> list[dict]:
    if not isinstance(records, list):
        raise ValueError("records must be a list of dictionaries")
    normalized = []
    seen = set()
    for index, source in enumerate(records, start=1):
        if not isinstance(source, dict):
            raise ValueError(f"row {index}: expected a dictionary")
        for field in REQUIRED_FIELDS:
            if field not in source:
                raise ValueError(f"row {index}: missing required field {field}")
        row = {}
        for field in IDENTITY_FIELDS:
            value = source[field]
            if (not isinstance(value, str) or not value.strip()
                    or value.strip().upper() in {"NULL", "待补"}):
                raise ValueError(f"row {index}: {field} must be a known nonempty string")
            row[field] = value
        if row["workflow"] not in {"MANUAL", "ASSISTED"}:
            raise ValueError(f"row {index}: unknown workflow")
        if row["sample_kind"] not in SAMPLE_KINDS:
            raise ValueError(f"row {index}: unknown sample_kind")
        record_id = row["record_id"]
        if record_id in seen:
            raise ValueError(f"duplicate record_id: {record_id!r}")
        seen.add(record_id)
        for field in NUMERIC_FIELDS:
            row[field] = _number(source.get(field), field, record_id)
        valid, covered = row["valid_demand"], row["covered_demand"]
        if valid is not None and covered is not None and covered > valid:
            raise ValueError(f"record {record_id!r}: covered_demand exceeds valid_demand")
        processed = row["processed_candidates"]
        known_accepted = sum(
            row[field] for field in ("accepted_candidates", "modified_accepted_candidates")
            if row[field] is not None
        )
        if processed is not None and known_accepted > processed:
            raise ValueError(f"record {record_id!r}: accepted candidates exceed processed_candidates")
        normalized.append(row)
    return normalized


def _sum(values: list[int | float], context: str) -> int | float:
    return _finite(sum(values), context)


def _metric(numerator, denominator, *, count=0, exclusions=None, null_reason=None):
    value = None
    if null_reason is None:
        value = _finite(numerator / denominator, "metric ratio")
    return {
        "value": value,
        "numerator": numerator,
        "denominator": denominator,
        "valid_pair_count": count,
        "exclusions": exclusions if exclusions is not None else [],
        "null_reason": null_reason,
    }


def _pair_metrics(comparison_id: str, rows: list[dict], by_workflow: dict, reasons: list[str]) -> dict:
    def exclusion(causes):
        return [{
            "comparison_id": comparison_id,
            "record_ids": [row["record_id"] for row in rows],
            "reasons": list(causes),
        }]

    def component(fields):
        values, missing = [], []
        for reference in fields:
            workflow, field = reference.split(".")
            value = by_workflow[workflow][field]
            if value is None:
                missing.append(f"missing:{reference}")
            else:
                values.append(value)
        return (None if missing else _sum(values, "+".join(fields))), missing

    metrics = {}
    for name, (num_fields, den_fields, subtract) in METRIC_DEFINITIONS.items():
        if reasons:
            metrics[name] = _metric(None, None, exclusions=exclusion(reasons), null_reason="incomparable")
            continue
        numerator, missing_num = component(num_fields)
        denominator, missing_den = component(den_fields)
        if subtract:
            numerator = (None if numerator is None or denominator is None
                         else _finite(denominator - numerator, name))
        causes = list(dict.fromkeys(missing_den + missing_num))
        null_reason = None
        if denominator is None:
            null_reason = "missing_denominator"
        elif denominator == 0:
            null_reason = "zero_denominator"
            causes.append(f"zero_denominator:{'+'.join(den_fields)}")
        elif numerator is None:
            null_reason = "missing_numerator"
        metrics[name] = _metric(
            numerator, denominator, count=0 if null_reason else 1,
            exclusions=exclusion(causes) if null_reason else [], null_reason=null_reason,
        )
    return metrics


def _aggregate(comparisons: list[dict], name: str) -> dict:
    items = [comparison["metrics"][name] for comparison in comparisons]
    valid = [item for item in items if item["valid_pair_count"] == 1]
    exclusions = [entry for item in items for entry in item["exclusions"]]
    if not valid:
        return _metric(None, None, exclusions=exclusions, null_reason="no_valid_pairs")
    return _metric(
        _sum([item["numerator"] for item in valid], f"{name} numerator"),
        _sum([item["denominator"] for item in valid], f"{name} denominator"),
        count=len(valid), exclusions=exclusions,
    )


def summarize_design_metrics(records: list[dict]) -> dict:
    """Return JSON-safe provenance, pair details and separate sample-kind totals.

    Required keys include seconds/steps; their *values* may be None, blank or
    NULL. Optional counts may be omitted. Accepted categories are disjoint;
    revisions can exceed confirmed candidates because one can be revised often.
    Coverage/acceptance/revisions use ASSISTED measurements of comparable pairs.
    Neither evidence authenticity nor human accuracy is certified here.
    """
    normalized = _normalize(records)
    paired = defaultdict(list)
    for row in normalized:
        paired[row["comparison_id"]].append(row)
    comparisons = []
    for comparison_id, rows in paired.items():
        by_workflow = {}
        for row in rows:
            workflow = row["workflow"]
            if workflow in by_workflow:
                raise ValueError(f"comparison {comparison_id!r}: duplicate workflow {workflow}")
            by_workflow[workflow] = row
        reasons = [f"missing_workflow:{workflow}" for workflow in ("MANUAL", "ASSISTED")
                   if workflow not in by_workflow]
        if not reasons:
            reasons = [f"mismatch:{field}" for field in COMPARABILITY_FIELDS
                       if by_workflow["MANUAL"][field] != by_workflow["ASSISTED"][field]]
        comparisons.append({
            "comparison_id": comparison_id,
            "record_ids": [row["record_id"] for row in rows],
            "sample_kinds": sorted({row["sample_kind"] for row in rows}),
            "comparable": not reasons,
            "incomparability_reasons": reasons,
            "metrics": _pair_metrics(comparison_id, rows, by_workflow, reasons),
        })
    groups = {}
    for kind in SAMPLE_KINDS:
        selected = [item for item in comparisons if kind in item["sample_kinds"]]
        groups[kind] = {
            "record_count": sum(row["sample_kind"] == kind for row in normalized),
            "comparison_count": len(selected),
            "metrics": {name: _aggregate(selected, name) for name in METRIC_DEFINITIONS},
        }
    return {
        "schema_version": "1.0",
        "record_count": len(normalized),
        "records": normalized,
        "comparisons": comparisons,
        "groups": groups,
    }
