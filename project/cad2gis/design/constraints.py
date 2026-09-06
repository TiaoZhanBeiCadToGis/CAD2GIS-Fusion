"""Mechanical, evidence-safe constraints for assisted-design scenarios.

These checks use only stable model fields and explicitly supplied object IDs.
They do not infer capacity, carrier semantics, FDT ports, CRS, or construction
parameters from candidate geometry.
"""

from __future__ import annotations

from collections.abc import Collection

from .models import (
    CandidateObject,
    ConstraintResult,
    ConstraintStatus,
    Scenario,
    SpatialStatus,
)


LINEAR_BUSINESS_TYPES = frozenset({"CABLE", "INFRASTRUCTURE"})


def _version_constraint(scenario: Scenario, candidate) -> ConstraintResult:
    input_matches = candidate.input_version == scenario.input_version
    rule_matches = candidate.rule_version == scenario.rule_version
    matches = input_matches and rule_matches
    details = {
        "expected_input_version": scenario.input_version,
        "actual_input_version": candidate.input_version,
        "expected_rule_version": scenario.rule_version,
        "actual_rule_version": candidate.rule_version,
    }
    return ConstraintResult(
        rule_id="SCENARIO_VERSION_MATCH",
        status=ConstraintStatus.PASS if matches else ConstraintStatus.FAIL,
        hard_constraint=True,
        message=(
            "Candidate versions match the scenario."
            if matches
            else "Candidate input or rule version is stale."
        ),
        candidate_ids=[candidate.candidate_id],
        details=details,
    )


def _self_loop_constraint(relation) -> ConstraintResult:
    is_self_loop = relation.source_object_id == relation.target_object_id
    return ConstraintResult(
        rule_id="NO_RELATION_SELF_LOOP",
        status=ConstraintStatus.FAIL if is_self_loop else ConstraintStatus.PASS,
        hard_constraint=True,
        message=(
            "Relation source and target are identical."
            if is_self_loop
            else "Relation source and target are distinct."
        ),
        candidate_ids=[relation.candidate_id],
        details={
            "source_object_id": relation.source_object_id,
            "target_object_id": relation.target_object_id,
        },
    )


def _reference_constraint(
    relation,
    known_object_ids: frozenset[str] | None,
) -> ConstraintResult:
    if known_object_ids is None:
        return ConstraintResult(
            rule_id="RELATION_REFERENCES_EXIST",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="Known fact and candidate object IDs were not supplied.",
            candidate_ids=[relation.candidate_id],
            details={"missing_input": "known_object_ids"},
        )
    referenced = [relation.source_object_id, relation.target_object_id]
    missing = sorted({item for item in referenced if item not in known_object_ids})
    return ConstraintResult(
        rule_id="RELATION_REFERENCES_EXIST",
        status=ConstraintStatus.FAIL if missing else ConstraintStatus.PASS,
        hard_constraint=True,
        message=(
            "Relation references unknown objects."
            if missing
            else "Relation references are present in the supplied object identity set."
        ),
        candidate_ids=[relation.candidate_id],
        details={"missing_object_ids": missing} if missing else {},
    )


def _linear_geometry_constraint(candidate: CandidateObject) -> ConstraintResult:
    if candidate.feature_type.upper() not in LINEAR_BUSINESS_TYPES:
        return ConstraintResult(
            rule_id="NO_ZERO_LENGTH_LINEAR_GEOMETRY",
            status=ConstraintStatus.NOT_APPLICABLE,
            hard_constraint=True,
            message="Candidate is not a CABLE or INFRASTRUCTURE object.",
            candidate_ids=[candidate.candidate_id],
        )
    if candidate.proposed_geometry is None:
        return ConstraintResult(
            rule_id="NO_ZERO_LENGTH_LINEAR_GEOMETRY",
            status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=True,
            message="Linear candidate has no proposed geometry.",
            candidate_ids=[candidate.candidate_id],
            details={"missing_input": "proposed_geometry"},
        )
    length = float(candidate.proposed_geometry.length)
    return ConstraintResult(
        rule_id="NO_ZERO_LENGTH_LINEAR_GEOMETRY",
        status=ConstraintStatus.FAIL if length <= 0.0 else ConstraintStatus.PASS,
        hard_constraint=True,
        message=(
            "Linear candidate has zero length."
            if length <= 0.0
            else "Linear candidate has positive length."
        ),
        candidate_ids=[candidate.candidate_id],
        details={"native_coordinate_length": length},
    )


def _metric_output_constraint(
    scenario: Scenario,
    metric_outputs_requested: bool,
) -> ConstraintResult:
    if not metric_outputs_requested:
        status = ConstraintStatus.NOT_APPLICABLE
        message = "No real engineering quantity was requested."
    elif scenario.spatial_status is SpatialStatus.GEOREFERENCED:
        status = ConstraintStatus.PASS
        message = "Scenario is georeferenced for metric engineering output."
    else:
        status = ConstraintStatus.FAIL
        message = "Unverified spatial state cannot produce real engineering quantities."
    return ConstraintResult(
        rule_id="METRIC_ENGINEERING_OUTPUT_ALLOWED",
        status=status,
        hard_constraint=True,
        message=message,
        details={"spatial_status": scenario.spatial_status.value},
    )


def evaluate_structural_constraints(
    scenario: Scenario,
    *,
    known_object_ids: Collection[str] | None = None,
    metric_outputs_requested: bool = False,
) -> list[ConstraintResult]:
    """Evaluate only constraints supported by explicit structural evidence."""

    if not isinstance(scenario, Scenario):
        raise TypeError("scenario must be a Scenario")
    if not isinstance(metric_outputs_requested, bool):
        raise TypeError("metric_outputs_requested must be a boolean")
    normalized_ids: frozenset[str] | None
    if known_object_ids is None:
        normalized_ids = None
    else:
        if isinstance(known_object_ids, (str, bytes)) or not all(
            isinstance(item, str) and item.strip() for item in known_object_ids
        ):
            raise TypeError("known_object_ids must contain non-empty strings")
        normalized_ids = frozenset(known_object_ids)

    results: list[ConstraintResult] = []
    all_candidates = [*scenario.candidate_objects, *scenario.candidate_relations]
    results.extend(_version_constraint(scenario, item) for item in all_candidates)
    for relation in scenario.candidate_relations:
        results.append(_self_loop_constraint(relation))
        results.append(_reference_constraint(relation, normalized_ids))
    results.extend(
        _linear_geometry_constraint(candidate)
        for candidate in scenario.candidate_objects
    )
    results.append(_metric_output_constraint(scenario, metric_outputs_requested))
    return results


__all__ = ["LINEAR_BUSINESS_TYPES", "evaluate_structural_constraints"]
