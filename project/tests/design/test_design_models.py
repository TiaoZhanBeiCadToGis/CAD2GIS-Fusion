"""Contract tests for the isolated assisted-design domain models."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from cad2gis.design import (
    MODEL_SCHEMA_VERSION,
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
    ConversionFeedback,
    DesignMode,
    DesignStatus,
    PublicationRecord,
    ReviewDecision,
    Scenario,
    ScoreBreakdown,
    SpatialStatus,
)
from shapely.geometry import LineString, Point, Polygon


def _constraint() -> ConstraintResult:
    return ConstraintResult(
        rule_id="NO_ZERO_LENGTH",
        status=ConstraintStatus.PASS,
        hard_constraint=True,
        message="Geometry has positive length.",
        candidate_ids=["candidate-1"],
        details={"length": 12.5},
    )


def _candidate(
    *,
    status: DesignStatus = DesignStatus.CANDIDATE,
    geometry=None,
    candidate_id: str = "candidate-1",
) -> CandidateObject:
    return CandidateObject(
        scenario_id="scenario-1",
        candidate_id=candidate_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type="CABLE",
        source_objects=["source-cable-1"],
        generation_rule="AGA_COMPLETION_V1",
        design_reason="Connect an evidenced service gap.",
        input_version="provisional-input-v1",
        rule_version="design-rules-v1",
        confidence=0.75,
        review_required=True,
        constraint_results=[_constraint()],
        design_status=status,
        original_geometry=None,
        proposed_geometry=geometry or LineString([(0.0, 0.0), (1.25, 2.5)]),
        code=None,
        attributes={"CAPACITE": None},
        extensions={"evidence_refs": ["report.json"]},
    )


def _relation() -> CandidateRelation:
    return CandidateRelation(
        scenario_id="scenario-1",
        candidate_id="relation-1",
        candidate_kind=CandidateKind.DERIVED_CANDIDATE,
        relation_type="LOGICAL_UPSTREAM",
        source_object_id="source-cable-1",
        target_object_id="source-boite-1",
        source_objects=["source-cable-1", "source-boite-1"],
        generation_rule="UNIQUE_TOPOLOGY_RELATION_V1",
        design_reason="A unique relation is supported by source topology.",
        input_version="provisional-input-v1",
        rule_version="design-rules-v1",
        confidence=0.9,
        review_required=True,
        constraint_results=[_constraint()],
        design_status=DesignStatus.CANDIDATE,
        attributes={"network_direction": "UPSTREAM"},
    )


def test_enum_values_are_stable_strings():
    assert DesignMode.COMPLETION.value == "COMPLETION"
    assert SpatialStatus.RELATIVE_SPACE.value == "RELATIVE_SPACE"
    assert CandidateKind.CORRECTION_CANDIDATE.value == "CORRECTION_CANDIDATE"
    assert DesignStatus.NEEDS_INFORMATION.value == "NEEDS_INFORMATION"
    assert ConstraintStatus.UNVERIFIABLE.value == "UNVERIFIABLE"
    assert MODEL_SCHEMA_VERSION == "1.0"


@pytest.mark.parametrize("candidate_id", ["", "   "])
def test_candidate_id_is_required(candidate_id):
    with pytest.raises(ValueError, match="candidate_id"):
        _candidate(candidate_id=candidate_id)


def test_candidate_requires_source_objects():
    candidate = _candidate()
    candidate.source_objects = []
    with pytest.raises(ValueError, match="source_objects"):
        candidate.__post_init__()


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_confidence_must_be_between_zero_and_one(confidence):
    candidate = _candidate()
    candidate.confidence = confidence
    with pytest.raises(ValueError, match="confidence"):
        candidate.__post_init__()


def test_official_code_may_remain_unknown():
    candidate = _candidate()
    assert candidate.code is None
    assert CandidateObject.from_record(candidate.to_record()).code is None


def test_candidate_can_follow_publication_path():
    candidate = _candidate()
    candidate.transition_to(DesignStatus.REVIEWED)
    candidate.transition_to(DesignStatus.APPROVED)
    candidate.transition_to(DesignStatus.PUBLISHED)
    assert candidate.design_status is DesignStatus.PUBLISHED


def test_needs_information_can_return_to_review():
    candidate = _candidate()
    candidate.transition_to(DesignStatus.REVIEWED)
    candidate.transition_to(DesignStatus.NEEDS_INFORMATION)
    candidate.transition_to(DesignStatus.REVIEWED)
    candidate.transition_to(DesignStatus.APPROVED)
    assert candidate.design_status is DesignStatus.APPROVED


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (DesignStatus.CANDIDATE, DesignStatus.PUBLISHED),
        (DesignStatus.REJECTED, DesignStatus.PUBLISHED),
        (DesignStatus.PUBLISHED, DesignStatus.REVIEWED),
        (DesignStatus.REVIEWED, DesignStatus.REVIEWED),
    ],
)
def test_illegal_status_transitions_are_rejected(start, target):
    candidate = _candidate(status=start)
    expected = "只有 APPROVED 才能 PUBLISHED" if target is DesignStatus.PUBLISHED else "Illegal"
    with pytest.raises(ValueError, match=expected):
        candidate.transition_to(target)


def test_relation_uses_stable_ids_and_same_state_machine():
    relation = _relation()
    relation.transition_to(DesignStatus.REVIEWED)
    relation.transition_to(DesignStatus.REJECTED)
    assert relation.source_object_id == "source-cable-1"
    assert relation.target_object_id == "source-boite-1"
    assert relation.design_status is DesignStatus.REJECTED
    with pytest.raises(ValueError, match="只有 APPROVED 才能 PUBLISHED"):
        relation.transition_to(DesignStatus.PUBLISHED)


@pytest.mark.parametrize(
    "geometry",
    [
        Point(1.123456789, 2.987654321),
        LineString([(0.0, 0.0), (1.123456789, 2.987654321)]),
        Polygon([(0.0, 0.0), (2.0, 0.0), (2.0, 1.0), (0.0, 0.0)]),
    ],
)
def test_candidate_geometry_round_trip_is_exact(geometry):
    candidate = _candidate(geometry=geometry)
    record = candidate.to_record()
    json.dumps(record)
    restored = CandidateObject.from_record(record)
    assert restored.proposed_geometry.equals_exact(geometry, tolerance=0.0)


def test_scenario_nested_json_round_trip_preserves_contract():
    scenario = Scenario(
        scenario_id="scenario-1",
        mode=DesignMode.COMPLETION,
        spatial_status=SpatialStatus.GEOREFERENCE_CANDIDATE,
        input_version="provisional-input-v1",
        rule_version="design-rules-v1",
        input_manifest_ref="design_inputs/aga/design_input_manifest.json",
        profile="morocco_aga",
        candidate_objects=[_candidate()],
        candidate_relations=[_relation()],
        metadata={"freeze_status": "PROVISIONAL"},
    )
    record = scenario.to_record()
    encoded = json.dumps(record)
    restored = Scenario.from_record(json.loads(encoded))

    assert restored == scenario
    assert restored.schema_version == MODEL_SCHEMA_VERSION
    assert restored.candidate_objects[0].proposed_geometry.equals_exact(
        scenario.candidate_objects[0].proposed_geometry,
        tolerance=0.0,
    )


def test_supporting_models_are_json_serializable_and_round_trip():
    decided_at = datetime(2026, 8, 28, 9, 30, tzinfo=timezone.utc)
    models = [
        _constraint(),
        ScoreBreakdown(
            components={"coverage": 0.8, "risk": None},
            eligible=False,
            total_score=None,
            ineligible_reasons=["CAPACITY_UNVERIFIABLE"],
        ),
        ReviewDecision(
            decision_id="decision-1",
            scenario_id="scenario-1",
            candidate_id="candidate-1",
            from_status=DesignStatus.REVIEWED,
            to_status=DesignStatus.APPROVED,
            actor="gis-01",
            reason="Evidence confirmed.",
            decided_at=decided_at,
            before={"code": None},
            after={"code": "SOURCE-CONFIRMED-CODE"},
            affected_object_ids=["source-cable-1"],
        ),
        PublicationRecord(
            publication_id="publication-1",
            scenario_id="scenario-1",
            candidate_id="candidate-1",
            input_version="provisional-input-v1",
            actor="publisher-01",
            published_at=decided_at,
            published_code=None,
            rollback_ref="snapshots/publication-1.json",
            extensions={"transaction_id": "tx-1"},
        ),
        ConversionFeedback(
            feedback_id="feedback-1",
            scenario_id="scenario-1",
            source_objects=["source-cable-1"],
            original_result={"feature_type": "INFRASTRUCTURE"},
            proposed_correction={"feature_type": "CABLE"},
            evidence=[{"kind": "source_text", "value": "FO 24"}],
            applicability_scope="AGA_AL_BARAKA_TR2_ONLY",
            human_decision=None,
            extensions={"status": "OPEN"},
        ),
    ]

    for model in models:
        record = model.to_record()
        json.dumps(record)
        assert type(model).from_record(record) == model


def test_naive_review_and_publication_times_are_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        ReviewDecision(
            decision_id="decision-1",
            scenario_id="scenario-1",
            candidate_id="candidate-1",
            from_status=DesignStatus.REVIEWED,
            to_status=DesignStatus.APPROVED,
            actor="gis-01",
            reason="Evidence confirmed.",
            decided_at=datetime(2026, 8, 28, 9, 30),  # noqa: DTZ001 - invalid by design
        )

    with pytest.raises(ValueError, match="timezone-aware"):
        PublicationRecord(
            publication_id="publication-1",
            scenario_id="scenario-1",
            candidate_id="candidate-1",
            input_version="provisional-input-v1",
            actor="publisher-01",
            published_at=datetime(2026, 8, 28, 9, 30),  # noqa: DTZ001 - invalid by design
        )
