from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from numbers import Real

import pandas as pd
from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    FactStatus,
    FieldAction,
    ProjectedSurveyScenario,
    ScenarioError,
    SurveyScenarioPolicy,
    SurveySynthesisPolicy,
)


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    layer: str | None
    object_code: str | None
    context: Mapping[str, object]


@dataclass(frozen=True)
class ScenarioValidationReport:
    ok: bool
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]
    public_counts: dict[str, int]
    demand_totals: dict[str, int]
    masked_fields: list[str]
    semantic_digest: str


def _issue(
    code: str,
    message: str,
    *,
    layer: str | None = None,
    object_code: str | None = None,
    **context: object,
) -> ValidationIssue:
    return ValidationIssue(code, message, layer, object_code, dict(context))


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError):
        pass
    return True


def _object_code(row: pd.Series, index: object) -> str:
    code = row.get("CODE")
    return str(code).strip() if _present(code) and str(code).strip() else f"ROW:{index}"


def _integral_nonnegative(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    numeric = float(value)
    return math.isfinite(numeric) and numeric >= 0 and numeric.is_integer()


def _crs_name(frame) -> str:
    return "UNKNOWN" if frame.crs is None else frame.crs.to_string().upper()


def validate_projected_scenario(
    scenario: ProjectedSurveyScenario, policy: SurveyScenarioPolicy
) -> ScenarioValidationReport:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []
    actual_layers = set(scenario.public_layers)
    expected_layers = set(BUSINESS_LAYERS)
    if actual_layers != expected_layers:
        errors.append(
            _issue(
                "PUBLIC_LAYER_SET_INVALID",
                "public package must contain the exact eight business layers",
                missing=sorted(expected_layers - actual_layers),
                extra=sorted(actual_layers - expected_layers),
            )
        )

    public_counts = {
        layer: len(scenario.public_layers[layer]) if layer in scenario.public_layers else 0
        for layer in BUSINESS_LAYERS
    }
    for layer in BUSINESS_LAYERS:
        if layer in scenario.public_layers and public_counts[layer] != policy.expected_survey_counts[layer]:
            errors.append(
                _issue(
                    "PUBLIC_COUNT_MISMATCH",
                    "public row count does not match policy",
                    layer=layer,
                    expected=policy.expected_survey_counts[layer],
                    actual=public_counts[layer],
                )
            )

    for layer in BUSINESS_LAYERS:
        if layer not in scenario.public_layers:
            continue
        frame = scenario.public_layers[layer]
        if "CODE" in frame.columns:
            codes = [str(value).strip() for value in frame["CODE"] if _present(value) and str(value).strip()]
            duplicates = sorted(code for code, count in Counter(codes).items() if count > 1)
            for code in duplicates:
                errors.append(
                    _issue(
                        "PUBLIC_CODE_DUPLICATE",
                        "public layer contains a duplicate non-empty CODE",
                        layer=layer,
                        object_code=code,
                    )
                )

        if layer in scenario.hidden_layers:
            public_crs = _crs_name(frame)
            hidden_crs = _crs_name(scenario.hidden_layers[layer])
            if public_crs != hidden_crs:
                errors.append(
                    _issue(
                        "PUBLIC_CRS_CHANGED",
                        "public layer CRS differs from source truth",
                        layer=layer,
                        public_crs=public_crs,
                        source_crs=hidden_crs,
                    )
                )

    demand_totals = {"residential": 0, "business": 0, "total": 0}
    if "IMB" in scenario.public_layers:
        frame = scenario.public_layers["IMB"]
        demand = policy.demand_rule
        required = (demand.residential_field, demand.business_field, demand.total_field)
        missing_fields = [field for field in required if field not in frame.columns]
        if missing_fields:
            errors.append(
                _issue(
                    "DEMAND_FIELD_MISSING",
                    "IMB demand fields are missing",
                    layer="IMB",
                    fields=missing_fields,
                )
            )
        else:
            for index, row in frame.iterrows():
                code = _object_code(row, index)
                raw_values = [row[field] for field in required]
                invalid = [field for field, value in zip(required, raw_values) if not _integral_nonnegative(value)]
                if invalid:
                    errors.append(
                        _issue(
                            "DEMAND_VALUE_INVALID",
                            "demand must be a non-negative integer",
                            layer="IMB",
                            object_code=code,
                            fields=invalid,
                        )
                    )
                    continue
                residential, business, total = (int(value) for value in raw_values)
                demand_totals["residential"] += residential
                demand_totals["business"] += business
                demand_totals["total"] += total
                if residential + business != total:
                    errors.append(
                        _issue(
                            "DEMAND_BALANCE_FAILED",
                            "NB_LOC_TOT must equal residential plus business demand",
                            layer="IMB",
                            object_code=code,
                            residential=residential,
                            business=business,
                            total=total,
                        )
                    )
            expected_totals = {
                "residential": demand.expected_residential,
                "business": demand.expected_business,
                "total": demand.expected_total,
            }
            if demand_totals != expected_totals:
                errors.append(
                    _issue(
                        "DEMAND_TOTAL_MISMATCH",
                        "aggregate demand does not match policy",
                        layer="IMB",
                        expected=expected_totals,
                        actual=demand_totals.copy(),
                    )
                )

    expected_masked = sorted(
        field_ref for field_ref, rule in policy.field_rules.items() if rule.action is FieldAction.MASK_NULL
    )
    if sorted(scenario.masked_fields) != expected_masked:
        errors.append(
            _issue(
                "MASK_DECLARATION_MISMATCH",
                "scenario masked-field declaration differs from policy",
                expected=expected_masked,
                actual=sorted(scenario.masked_fields),
            )
        )
    for field_ref in expected_masked:
        layer, field = field_ref.split(".", 1)
        if layer not in scenario.public_layers or field not in scenario.public_layers[layer].columns:
            continue
        frame = scenario.public_layers[layer]
        for index, row in frame.iterrows():
            if _present(row[field]):
                errors.append(
                    _issue(
                        "DESIGN_LEAKAGE_DETECTED",
                        "a masked design-result field contains a public value",
                        layer=layer,
                        object_code=_object_code(row, index),
                        field=field,
                    )
                )

    evidence_keys = {
        (item.layer, item.object_code, item.field)
        for item in scenario.evidence
        if item.visibility == "PUBLIC"
    }
    for layer in BUSINESS_LAYERS:
        if layer not in scenario.public_layers:
            continue
        frame = scenario.public_layers[layer]
        for index, row in frame.iterrows():
            code = _object_code(row, index)
            for field, value in row.items():
                if _present(value) and (layer, code, str(field)) not in evidence_keys:
                    errors.append(
                        _issue(
                            "PUBLIC_EVIDENCE_MISSING",
                            "public fact has no source evidence record",
                            layer=layer,
                            object_code=code,
                            field=str(field),
                        )
                    )

    return ScenarioValidationReport(
        ok=not errors,
        errors=errors,
        warnings=warnings,
        public_counts=public_counts,
        demand_totals=demand_totals,
        masked_fields=list(scenario.masked_fields),
        semantic_digest=scenario.semantic_digest,
    )


def require_valid_scenario(
    scenario: ProjectedSurveyScenario, policy: SurveyScenarioPolicy
) -> ScenarioValidationReport:
    report = validate_projected_scenario(scenario, policy)
    if not report.ok:
        issues = [
            {
                **asdict(issue),
                "context": dict(issue.context),
            }
            for issue in report.errors
        ]
        raise ScenarioError(
            "SCENARIO_VALIDATION_FAILED",
            "projected survey scenario failed validation",
            context={"issues": issues},
        )
    return report


def validate_synthesized_scenario(
    scenario: ProjectedSurveyScenario,
    policy: SurveySynthesisPolicy,
) -> ScenarioValidationReport:
    errors: list[ValidationIssue] = []
    warnings: list[ValidationIssue] = []
    expected_layers = set(BUSINESS_LAYERS)
    actual_layers = set(scenario.public_layers)
    if actual_layers != expected_layers:
        errors.append(
            _issue(
                "PUBLIC_LAYER_SET_INVALID",
                "public package must contain the exact eight business layers",
                missing=sorted(expected_layers - actual_layers),
                extra=sorted(actual_layers - expected_layers),
            )
        )
    public_counts = {
        layer: len(scenario.public_layers[layer]) if layer in scenario.public_layers else 0
        for layer in BUSINESS_LAYERS
    }
    for layer in BUSINESS_LAYERS:
        if layer not in scenario.public_layers:
            continue
        frame = scenario.public_layers[layer]
        if "CODE" in frame.columns:
            codes = [str(value).strip() for value in frame["CODE"] if _present(value) and str(value).strip()]
            duplicates = sorted(code for code, count in Counter(codes).items() if count > 1)
            for code in duplicates:
                issue = _issue(
                    "PUBLIC_CODE_DUPLICATE_ALLOWED"
                    if layer in policy.allowed_duplicate_code_layers
                    else "PUBLIC_CODE_DUPLICATE",
                    "source duplicate CODE is retained for review"
                    if layer in policy.allowed_duplicate_code_layers
                    else "public CODE must be unique",
                    layer=layer,
                    object_code=code,
                )
                if layer in policy.allowed_duplicate_code_layers:
                    warnings.append(issue)
                else:
                    errors.append(issue)
        if layer in scenario.hidden_layers and _crs_name(frame) != _crs_name(scenario.hidden_layers[layer]):
            errors.append(_issue("PUBLIC_CRS_CHANGED", "public CRS differs from hidden truth", layer=layer))

    demand_totals = {"residential": 0, "business": 0, "total": 0}
    if "IMB" in scenario.public_layers:
        frame = scenario.public_layers["IMB"]
        fields = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
        missing = [field for field in fields if field not in frame.columns]
        if missing:
            errors.append(_issue("DEMAND_FIELD_MISSING", "IMB demand fields are missing", layer="IMB", fields=missing))
        else:
            for index, row in frame.iterrows():
                code = _object_code(row, index)
                values = [row[field] for field in fields]
                if not all(_integral_nonnegative(value) for value in values):
                    errors.append(_issue("DEMAND_VALUE_INVALID", "demand must be non-negative integers", layer="IMB", object_code=code))
                    continue
                residential, business, total = (int(value) for value in values)
                demand_totals["residential"] += residential
                demand_totals["business"] += business
                demand_totals["total"] += total
                if residential + business != total:
                    errors.append(_issue("DEMAND_BALANCE_FAILED", "demand identity failed", layer="IMB", object_code=code))

    for field_ref in policy.masked_fields:
        layer, separator, field = field_ref.partition(".")
        if separator and layer in scenario.public_layers and field in scenario.public_layers[layer].columns:
            for index, row in scenario.public_layers[layer].iterrows():
                if _present(row[field]):
                    errors.append(
                        _issue("DESIGN_LEAKAGE_DETECTED", "masked design field is public", layer=layer, object_code=_object_code(row, index), field=field)
                    )

    public_evidence = {
        (item.layer, item.object_code, item.field): item
        for item in scenario.evidence
        if item.visibility == "PUBLIC"
    }
    for layer in BUSINESS_LAYERS:
        if layer not in scenario.public_layers:
            continue
        for index, row in scenario.public_layers[layer].iterrows():
            code = _object_code(row, index)
            for field, value in row.items():
                if _present(value) and (layer, code, str(field)) not in public_evidence:
                    errors.append(_issue("PUBLIC_EVIDENCE_MISSING", "public fact lacks evidence", layer=layer, object_code=code, field=str(field)))

    shift_limit = policy.degradation.max_shift_m if policy.degradation is not None else 0.0
    for record in scenario.transformations:
        if record.operation != "SHIFT_GEOMETRY":
            continue
        parameters = dict(record.parameters)
        distance = float(parameters.get("distance_m", float("inf")))
        if not math.isfinite(distance) or distance < 0 or distance > shift_limit:
            errors.append(
                _issue(
                    "DEGRADATION_SHIFT_EXCEEDED",
                    "recorded position shift exceeds policy",
                    layer=record.layer,
                    object_code=record.object_code,
                    distance_m=distance,
                    limit_m=shift_limit,
                )
            )
        evidence = public_evidence.get((record.layer, record.object_code, "geometry"))
        if evidence is None or evidence.status is not FactStatus.SYNTHETIC:
            errors.append(
                _issue(
                    "SYNTHETIC_EVIDENCE_MISSING",
                    "synthetic geometry shift lacks synthetic evidence",
                    layer=record.layer,
                    object_code=record.object_code,
                )
            )

    return ScenarioValidationReport(
        ok=not errors,
        errors=errors,
        warnings=warnings,
        public_counts=public_counts,
        demand_totals=demand_totals,
        masked_fields=list(scenario.masked_fields),
        semantic_digest=scenario.semantic_digest,
    )


def require_valid_synthesized_scenario(
    scenario: ProjectedSurveyScenario,
    policy: SurveySynthesisPolicy,
) -> ScenarioValidationReport:
    report = validate_synthesized_scenario(scenario, policy)
    if not report.ok:
        raise ScenarioError(
            "SCENARIO_VALIDATION_FAILED",
            "synthesized survey scenario failed validation",
            context={"issues": [{**asdict(issue), "context": dict(issue.context)} for issue in report.errors]},
        )
    return report


__all__ = [
    "ScenarioValidationReport",
    "ValidationIssue",
    "require_valid_scenario",
    "require_valid_synthesized_scenario",
    "validate_projected_scenario",
    "validate_synthesized_scenario",
]
