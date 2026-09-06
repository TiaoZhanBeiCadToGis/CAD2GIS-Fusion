from __future__ import annotations

from importlib import import_module

import pytest
from cad2gis.design import (
    CandidateKind,
    CandidateObject,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    DesignStatus,
    Scenario,
    ScoreBreakdown,
    SpatialStatus,
)
from shapely import wkb
from shapely.geometry import Point


def _qgis_api():
    try:
        module = import_module("cad2gis.design.qgis_adapter")
    except ModuleNotFoundError:
        pytest.fail("cad2gis.design.qgis_adapter is not implemented")
    return (
        module.DesignQgisAdapter,
        module.QgisReviewAction,
        module.QgisReviewRequest,
    )


def _candidate(
    candidate_id: str,
    *,
    status: DesignStatus = DesignStatus.REVIEWED,
    original: Point | None = None,
    proposed: Point | None = None,
) -> CandidateObject:
    return CandidateObject(
        scenario_id="scenario-1",
        candidate_id=candidate_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type="BOITE",
        source_objects=[f"source-{candidate_id}"],
        generation_rule="AGA_COMPLETION_V1",
        design_reason="Resolve an evidenced service gap.",
        input_version="aga-v31-provisional",
        rule_version="design-rules-v1",
        confidence=0.75,
        review_required=True,
        constraint_results=[
            ConstraintResult(
                rule_id="SOURCE_EVIDENCE_REQUIRED",
                status=ConstraintStatus.PASS,
                hard_constraint=True,
                message="Source evidence is attached.",
                candidate_ids=[candidate_id],
                details={"evidence_count": 1},
            )
        ],
        design_status=status,
        original_geometry=original or Point(1.0, 2.0),
        proposed_geometry=proposed or Point(4.0, 6.0),
        attributes={"CAPACITE": None},
        extensions={"evidence_refs": ["reports/evidence.json"]},
    )


def _scenario() -> Scenario:
    return Scenario(
        scenario_id="scenario-1",
        mode=DesignMode.COMPLETION,
        spatial_status=SpatialStatus.RELATIVE_SPACE,
        input_version="aga-v31-provisional",
        rule_version="design-rules-v1",
        input_manifest_ref="design_inputs/aga-v31/design_input_manifest.json",
        profile="morocco_aga",
        candidate_objects=[
            _candidate("candidate-1"),
            _candidate(
                "candidate-2",
                original=Point(10.0, 10.0),
                proposed=Point(11.0, 12.0),
            ),
        ],
        metadata={"freeze_status": "PROVISIONAL"},
    )


def _adapter():
    DesignQgisAdapter, _, _ = _qgis_api()
    return DesignQgisAdapter(
        [_scenario()],
        evidence={
            "scenario-1": {
                "candidate-1": [
                    {
                        "kind": "source_text",
                        "reference": "reports/evidence.json",
                        "value": "PBO 01",
                    }
                ]
            }
        },
        scores={
            "scenario-1": ScoreBreakdown(
                components={"coverage": 0.8, "risk": None},
                eligible=True,
                total_score=0.8,
            )
        },
        alternatives={
            "scenario-1": {"candidate-1": ["candidate-2"]}
        },
    )


def test_issue_payload_contains_map_evidence_constraints_scores_and_actions():
    adapter = _adapter()

    payload = adapter.issue_payload("scenario-1", "candidate-1")

    assert payload["scenario"] == {
        "scenario_id": "scenario-1",
        "mode": "COMPLETION",
        "spatial_status": "RELATIVE_SPACE",
        "input_version": "aga-v31-provisional",
        "rule_version": "design-rules-v1",
        "profile": "morocco_aga",
    }
    assert payload["extent"] == [1.0, 2.0, 4.0, 6.0]
    assert wkb.loads(payload["current_geometry"], hex=True).equals(Point(1.0, 2.0))
    assert wkb.loads(payload["proposed_geometry"], hex=True).equals(Point(4.0, 6.0))
    assert payload["evidence"] == [
        {
            "kind": "source_text",
            "reference": "reports/evidence.json",
            "value": "PBO 01",
        }
    ]
    assert payload["constraints"][0]["rule_id"] == "SOURCE_EVIDENCE_REQUIRED"
    assert payload["score"] == {
        "components": {"coverage": 0.8, "risk": None},
        "eligible": True,
        "total_score": 0.8,
        "ineligible_reasons": [],
    }
    assert [item["candidate_id"] for item in payload["alternatives"]] == [
        "candidate-2"
    ]
    assert payload["actions"] == [
        "ACCEPT",
        "SELECT_ALTERNATIVE",
        "MANUAL_SELECT",
        "MODIFY",
        "PREVIEW_MODIFICATION",
        "REJECT",
        "NEEDS_INFORMATION",
        "UNDO",
        "PREVIOUS",
        "NEXT",
    ]


def test_adapter_rejects_evidence_for_unknown_candidate():
    DesignQgisAdapter, _, _ = _qgis_api()

    with pytest.raises(ValueError, match="unknown evidence candidate_id"):
        DesignQgisAdapter(
            [_scenario()],
            evidence={
                "scenario-1": {
                    "missing-candidate": [
                        {"kind": "source_text", "value": "unbound evidence"}
                    ]
                }
            },
        )


def test_payload_and_review_request_do_not_mutate_source_candidate():
    adapter = _adapter()
    scenario = adapter.scenario("scenario-1")
    candidate = scenario.candidate_objects[0]
    original_record = candidate.to_record()

    payload = adapter.issue_payload("scenario-1", "candidate-1")
    request = adapter.build_review_request(
        "scenario-1",
        "candidate-1",
        action="ACCEPT",
        actor="gis-reviewer-01",
        reason="Source evidence confirmed.",
    )
    payload["candidate"]["attributes"]["CAPACITE"] = 999

    assert candidate.to_record() == original_record
    assert request.to_record() == {
        "scenario_id": "scenario-1",
        "candidate_id": "candidate-1",
        "action": "ACCEPT",
        "actor": "gis-reviewer-01",
        "reason": "Source evidence confirmed.",
        "expected_input_version": "aga-v31-provisional",
        "expected_rule_version": "design-rules-v1",
        "proposed_changes": {},
        "missing_information": [],
        "responsible_role": None,
        "decision_id": None,
    }
    assert candidate.design_status is DesignStatus.REVIEWED


def test_navigation_is_deterministic_and_does_not_wrap():
    adapter = _adapter()

    assert adapter.next_issue("scenario-1")["candidate_id"] == "candidate-1"
    assert (
        adapter.next_issue("scenario-1", "candidate-1")["candidate_id"]
        == "candidate-2"
    )
    assert adapter.next_issue("scenario-1", "candidate-2") is None
    assert adapter.previous_issue("scenario-1", "candidate-1") is None
    assert (
        adapter.previous_issue("scenario-1", "candidate-2")["candidate_id"]
        == "candidate-1"
    )


@pytest.mark.parametrize(
    ("action", "kwargs", "message"),
    [
        ("MODIFY", {}, "proposed_changes"),
        (
            "NEEDS_INFORMATION",
            {"missing_information": ["confirmed capacity"]},
            "responsible_role",
        ),
        ("UNDO", {}, "decision_id"),
    ],
)
def test_review_requests_require_action_specific_evidence(action, kwargs, message):
    adapter = _adapter()

    with pytest.raises(ValueError, match=message):
        adapter.build_review_request(
            "scenario-1",
            "candidate-1",
            action=action,
            actor="gis-reviewer-01",
            reason="Review action requested.",
            **kwargs,
        )


def test_qgis_adapter_contract_is_exported_from_public_design_api():
    _, QgisReviewAction, QgisReviewRequest = _qgis_api()
    design = import_module("cad2gis.design")

    assert design.DesignQgisAdapter is not None
    assert design.QgisReviewAction is QgisReviewAction
    assert design.QgisReviewRequest is QgisReviewRequest
