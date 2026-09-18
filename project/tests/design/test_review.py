"""SYNTHETIC_TEST coverage for the local candidate-review session."""

from copy import deepcopy
from datetime import datetime, timedelta
from importlib import import_module
import json
import sys

import pytest
from shapely.geometry import Point

from cad2gis.design.models import (
    CandidateKind, CandidateObject, CandidateRelation, ConstraintResult,
    ConstraintStatus, DesignMode, DesignStatus, ReviewDecision, Scenario,
    SpatialStatus,
)
from cad2gis.design.qgis_adapter import DesignQgisAdapter, QgisReviewRequest


@pytest.fixture
def api():
    return _review_api


def _review_api():
    try:
        module = import_module("cad2gis.design.review")
    except ModuleNotFoundError as exc:
        if exc.name != "cad2gis.design.review":
            raise
        pytest.fail("ReviewService is not implemented")
    return module.ReviewService, module.ReviewError


def candidate(candidate_id="box", **changes):
    values = dict(
        scenario_id="synthetic", candidate_id=candidate_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE, feature_type="BOITE",
        source_objects=[f"source-{candidate_id}"],
        generation_rule="SYNTHETIC_TEST", design_reason="Synthetic test evidence",
        input_version="synthetic-input-v1", rule_version="synthetic-rule-v1",
        confidence=0.8, original_geometry=Point(1.125, 2.25),
        proposed_geometry=Point(1.125, 2.25),
        attributes={"CAPACITE": None, "nested": {"tags": ["original"]}},
        extensions={"sample_kind": "SYNTHETIC_TEST", "source_ports": ["port-1"]},
        constraint_results=[ConstraintResult(
            "SYNTHETIC_EVIDENCE", ConstraintStatus.PASS, True,
            candidate_ids=[candidate_id], details={"evidence_ref": "synthetic-only"},
        )],
    )
    values.update(changes)
    return CandidateObject(**values)


def relation(candidate_id="link", source="box", target="cable", **changes):
    values = candidate(candidate_id).to_record()
    for key in ("feature_type", "original_geometry_wkb", "proposed_geometry_wkb", "code"):
        values.pop(key)
    values.update(relation_type="SYNTHETIC_LINK", source_object_id=source,
                  target_object_id=target)
    values.update(changes)
    return CandidateRelation.from_record(values)


def scenario(objects=None, relations=None):
    return Scenario(
        scenario_id="synthetic", mode=DesignMode.COMPLETION,
        spatial_status=SpatialStatus.RELATIVE_SPACE,
        input_version="synthetic-input-v1", rule_version="synthetic-rule-v1",
        input_manifest_ref="SYNTHETIC_TEST/manifest.json", profile="SYNTHETIC_TEST",
        candidate_objects=[candidate()] if objects is None else objects,
        candidate_relations=[] if relations is None else relations,
        metadata={"sample_kind": "SYNTHETIC_TEST"},
    )


def request(action="ACCEPT", candidate_id="box", **kwargs):
    values = dict(
        scenario_id="synthetic", candidate_id=candidate_id, action=action,
        actor="synthetic-reviewer", reason="Synthetic review only",
        expected_input_version="synthetic-input-v1",
        expected_rule_version="synthetic-rule-v1",
    )
    values.update(kwargs)
    return QgisReviewRequest(**values)


def records(service):
    return {item["candidate_id"]: item for key in ("candidate_objects", "candidate_relations")
            for item in service.scenario("synthetic").to_record()[key]}


def unchanged(service, before, history, revision):
    assert service.scenario("synthetic").to_record() == before
    assert service.history("synthetic") == history
    assert service.revision("synthetic") == revision


def test_accept_is_detached_json_safe_and_records_each_legal_transition(api):
    ReviewService, _ = api()
    source = scenario()
    before = source.to_record()
    service = ReviewService([source])
    assert service.revision("synthetic") == 0
    intent = DesignQgisAdapter([source]).build_review_request(
        "synthetic", "box", action="ACCEPT", actor="synthetic-reviewer",
        reason="Synthetic review only",
    )
    preview = service.preview(intent)
    unchanged(service, before, [], 0)
    transaction = service.apply(intent, expected_revision=0)
    assert source.to_record() == before
    assert records(service)["box"]["design_status"] == "APPROVED"
    assert [(d["from_status"], d["to_status"]) for d in transaction["decisions"]] == [
        ("CANDIDATE", "REVIEWED"), ("REVIEWED", "APPROVED"),
    ]
    for decision in transaction["decisions"]:
        ReviewDecision.from_record(decision)
    assert transaction["decision_id"] == transaction["decisions"][-1]["decision_id"]
    assert transaction["before"] == before
    assert transaction["after"] == service.scenario("synthetic").to_record()
    assert preview["after"] == transaction["after"]
    assert transaction["actor"] == "synthetic-reviewer"
    assert transaction["reason"] == "Synthetic review only"
    assert transaction["input_version"] == "synthetic-input-v1"
    assert transaction["rule_version"] == "synthetic-rule-v1"
    assert transaction["revision_before"] == 0
    assert transaction["revision_after"] == 1
    assert datetime.fromisoformat(transaction["decided_at"]).utcoffset() == timedelta(0)
    assert json.loads(json.dumps(transaction, allow_nan=False)) == transaction


def test_all_mutable_boundaries_are_detached(api):
    ReviewService, _ = api()
    source = scenario()
    service = ReviewService([source])
    before = source.to_record()
    source.candidate_objects[0].attributes["nested"]["tags"].append("caller")
    source.candidate_objects[0].constraint_results.clear()
    view = service.scenario("synthetic")
    view.candidate_objects[0].attributes["nested"]["tags"].append("view")
    view.candidate_objects[0].transition_to("REVIEWED")
    preview = service.preview(request())
    preview["after"]["candidate_objects"].clear()
    unchanged(service, before, [], 0)
    transaction = service.apply(request(), expected_revision=0)
    expected = deepcopy(transaction)
    transaction["after"]["candidate_objects"].clear()
    transaction["decisions"][0]["before"].clear()
    history = service.history("synthetic")
    history[0]["before"]["candidate_objects"].clear()
    history.clear()
    assert service.history("synthetic") == [expected]
    assert records(service)["box"]["attributes"]["nested"] == {"tags": ["original"]}


@pytest.mark.parametrize("field,value", [
    ("expected_input_version", "stale"), ("expected_rule_version", "stale"),
    ("candidate_id", "missing"), ("scenario_id", "missing"),
    ("actor", ""), ("reason", " "), ("action", "PUBLISH"),
    ("proposed_changes", {"attributes": {"value": float("nan")}}),
    ("proposed_changes", {"attributes": {1: "not a string key"}}),
    ("missing_information", "not-a-list"),
])
def test_mutated_invalid_requests_are_revalidated_without_partial_changes(api, field, value):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario()])
    before = service.scenario("synthetic").to_record()
    intent = request()
    setattr(intent, field, value)
    for operation in (service.preview, lambda r: service.apply(r, expected_revision=0)):
        with pytest.raises(ReviewError):
            operation(intent)
        unchanged(service, before, [], 0)


@pytest.mark.parametrize("revision", [-1, 1, True, 0.0, None, "0"])
def test_revision_gate_is_strict_and_atomic(api, revision):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario()])
    before = service.scenario("synthetic").to_record()
    with pytest.raises(ReviewError, match="revision"):
        service.apply(request(), expected_revision=revision)
    unchanged(service, before, [], 0)


@pytest.mark.parametrize("status", ["FAIL", "UNVERIFIABLE", "ERROR", "EMPTY"])
def test_accept_blocks_missing_or_failed_hard_constraint_evidence(api, status):
    ReviewService, ReviewError = api()
    item = candidate()
    if status == "EMPTY":
        item.constraint_results = []
    else:
        item.constraint_results[0].status = ConstraintStatus(status)
    service = ReviewService([scenario([item])])
    before = service.scenario("synthetic").to_record()
    with pytest.raises(ReviewError, match="constraint"):
        service.apply(request(), expected_revision=0)
    unchanged(service, before, [], 0)


def test_approved_candidate_exhausts_shared_resource_budget_with_stable_code(api):
    ReviewService, ReviewError = api()
    budget = {
        "resource_type": "PORT",
        "resource_id": "BPE-1",
        "available_units": 1,
        "units_per_candidate": 1,
    }
    first = candidate("first", extensions={"resource_budget": budget})
    second = candidate("second", extensions={"resource_budget": budget})
    service = ReviewService([scenario([first, second])])
    service.apply(request(candidate_id="first"), expected_revision=0)

    with pytest.raises(ReviewError, match="resource budget") as captured:
        service.apply(request(candidate_id="second"), expected_revision=1)

    assert captured.value.code == "REVIEW_RESOURCE_CONFLICT"


def test_soft_failure_does_not_override_valid_hard_evidence(api):
    ReviewService, _ = api()
    item = candidate()
    item.constraint_results.append(ConstraintResult("SYNTHETIC_SOFT", "FAIL", False))
    service = ReviewService([scenario([item])])
    service.apply(request(), expected_revision=0)
    assert records(service)["box"]["design_status"] == "APPROVED"


@pytest.mark.parametrize("action,to_status,extra", [
    ("REJECT", "REJECTED", {}),
    ("NEEDS_INFORMATION", "NEEDS_INFORMATION", {
        "missing_information": ["confirmed capacity", "port evidence"],
        "responsible_role": "synthetic-GIS",
    }),
])
def test_reject_and_needs_information_keep_actor_evidence_and_legal_decisions(
    api, action, to_status, extra,
):
    ReviewService, _ = api()
    service = ReviewService([scenario()])
    transaction = service.apply(request(action, **extra), expected_revision=0)
    assert records(service)["box"]["design_status"] == to_status
    assert transaction["request"]["missing_information"] == extra.get("missing_information", [])
    assert transaction["request"]["responsible_role"] == extra.get("responsible_role")
    for decision in transaction["decisions"]:
        ReviewDecision.from_record(decision)


def test_needs_information_can_be_reviewed_again(api):
    ReviewService, _ = api()
    service = ReviewService([scenario()])
    service.apply(request("NEEDS_INFORMATION", missing_information=["synthetic evidence"],
                          responsible_role="synthetic-GIS"), expected_revision=0)
    transaction = service.apply(request("REJECT"), expected_revision=1)
    assert [(d["from_status"], d["to_status"]) for d in transaction["decisions"]] == [
        ("NEEDS_INFORMATION", "REVIEWED"), ("REVIEWED", "REJECTED"),
    ]


@pytest.mark.parametrize("status", ["APPROVED", "PUBLISHED", "REJECTED"])
@pytest.mark.parametrize("action", ["ACCEPT", "REJECT", "MODIFY", "NEEDS_INFORMATION"])
def test_terminal_candidates_require_undo_not_illegal_transitions(api, status, action):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario([candidate(design_status=status)])])
    kwargs = {}
    if action == "MODIFY":
        kwargs["proposed_changes"] = {"attributes": {"CAPACITE": 12}}
    if action == "NEEDS_INFORMATION":
        kwargs.update(missing_information=["synthetic input"], responsible_role="synthetic-GIS")
    before = service.scenario("synthetic").to_record()
    with pytest.raises(ReviewError):
        service.apply(request(action, **kwargs), expected_revision=0)
    unchanged(service, before, [], 0)


def test_alternative_container_cannot_be_accepted_but_specific_candidate_can(api):
    ReviewService, ReviewError = api()
    alternatives = {"synthetic": {"box": ["choice"]}}
    service = ReviewService([scenario([candidate(), candidate("choice")])],
                            alternatives=alternatives)
    alternatives["synthetic"]["box"].clear()
    with pytest.raises(ReviewError, match="AMBIGUOUS"):
        service.apply(request(), expected_revision=0)
    service.apply(request(candidate_id="choice"), expected_revision=0)
    assert records(service)["box"]["design_status"] == "CANDIDATE"
    assert records(service)["choice"]["design_status"] == "APPROVED"


@pytest.mark.parametrize("changes", [
    {"candidate_id": "new"}, {"scenario_id": "new"}, {"candidate_kind": "DERIVED_CANDIDATE"},
    {"feature_type": "SITE"}, {"input_version": "new"}, {"rule_version": "new"},
    {"source_objects": ["new"]}, {"original_geometry_wkb": Point(4, 5).wkb_hex},
    {"code": "invented"}, {"CODE": "invented"}, {"design_status": "APPROVED"},
    {"constraint_results": []}, {"review_required": False}, {"extensions": {}},
    {"attributes": {"CODE": "invented"}}, {"attributes": {"code": "invented"}},
    {"attributes": []}, {"proposed_geometry_wkb": "not-wkb"},
    {"source_object_id": "cable"},
])
def test_modify_whitelist_rejects_identity_evidence_gate_and_invalid_geometry_changes(api, changes):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario()])
    before = service.scenario("synthetic").to_record()
    with pytest.raises(ReviewError):
        service.apply(request("MODIFY", proposed_changes=changes), expected_revision=0)
    unchanged(service, before, [], 0)


def network():
    # same-location "nearby" has no reference and must not be swept into impact.
    return scenario([
        candidate(), candidate("cable", feature_type="CABLE"),
        candidate("carrier", feature_type="INFRASTRUCTURE", source_objects=["source-cable"]),
        candidate("dependent", source_objects=["carrier"]), candidate("nearby"),
    ], [relation()])


@pytest.mark.parametrize("changes", [
    {"proposed_geometry_wkb": Point(3.1234567890123, 4.9876543210987).wkb_hex},
    {"attributes": {"CAPACITE": 12}},
])
def test_modify_invalidates_explicit_transitive_impacts_without_spatial_guessing(api, changes):
    ReviewService, ReviewError = api()
    source = network()
    before = source.to_record()
    service = ReviewService([source])
    intent = request("MODIFY", proposed_changes=changes)
    preview = service.preview(intent)
    assert set(preview["affected_object_ids"]) == {"box", "link", "cable", "carrier", "dependent"}
    assert preview["requires_revalidation"] is True
    unchanged(service, before, [], 0)
    transaction = service.apply(intent, expected_revision=0)
    actual = records(service)
    assert source.to_record() == before
    assert actual["box"]["design_status"] == "REVIEWED"
    assert actual["box"]["code"] is None
    assert actual["box"]["original_geometry_wkb"] == Point(1.125, 2.25).wkb_hex
    assert actual["box"]["extensions"]["source_ports"] == ["port-1"]
    assert actual["box"]["attributes"]["nested"] == {"tags": ["original"]}
    for cid in ("box", "link", "cable", "carrier", "dependent"):
        result = actual[cid]["constraint_results"][0]
        assert result["status"] == "UNVERIFIABLE"
        assert result["details"]["review_invalidation"]["previous_result"]["status"] == "PASS"
        assert result["details"]["evidence_ref"] == "synthetic-only"
    assert actual["nearby"]["constraint_results"][0]["status"] == "PASS"
    assert actual["nearby"]["design_status"] == "CANDIDATE"
    assert transaction["after"] == preview["after"]
    with pytest.raises(ReviewError, match="revalid|constraint"):
        service.apply(request(), expected_revision=1)


def test_modify_reviewed_candidate_is_journaled_without_illegal_self_decision(api):
    ReviewService, ReviewError = api()
    item = candidate(design_status="REVIEWED")
    item.constraint_results[0].hard_constraint = False
    service = ReviewService([scenario([item])])
    intent = request("MODIFY", proposed_changes={"attributes": {"CAPACITE": None}})
    transaction = service.apply(intent, expected_revision=0)
    intent.proposed_changes["attributes"]["CAPACITE"] = 999
    assert transaction["decisions"] == []
    assert transaction["decision_id"]
    assert records(service)["box"]["attributes"]["CAPACITE"] is None
    with pytest.raises(ReviewError, match="revalid|constraint"):
        service.apply(request(), expected_revision=1)


def test_reject_infrastructure_invalidates_source_referenced_candidates(api):
    ReviewService, _ = api()
    source = scenario([
        candidate("inf", feature_type="INFRASTRUCTURE"),
        candidate("cable", source_objects=["source-inf"]), candidate("nearby"),
    ])
    service = ReviewService([source])
    transaction = service.apply(request("REJECT", "inf"), expected_revision=0)
    assert set(transaction["affected_object_ids"]) == {"inf", "cable"}
    assert records(service)["inf"]["design_status"] == "REJECTED"
    assert records(service)["cable"]["constraint_results"][0]["status"] == "UNVERIFIABLE"
    assert records(service)["nearby"]["constraint_results"][0]["status"] == "PASS"


@pytest.mark.parametrize("status", ["APPROVED", "PUBLISHED"])
def test_impact_on_final_dependency_is_blocked_before_any_mutation(api, status):
    ReviewService, ReviewError = api()
    source = network()
    source.candidate_objects[3].design_status = DesignStatus(status)
    service = ReviewService([source])
    before = source.to_record()
    for operation in (service.preview, lambda r: service.apply(r, expected_revision=0)):
        with pytest.raises(ReviewError, match="UNDO|undo|撤销"):
            operation(request("MODIFY", proposed_changes={"attributes": {"CAPACITE": 12}}))
        unchanged(service, before, [], 0)


def test_relation_endpoint_edit_invalidates_old_and_new_explicit_neighbors_and_undo_restores_all(api):
    ReviewService, _ = api()
    source = scenario([candidate(), candidate("cable"), candidate("new-box")], [relation()])
    before = source.to_record()
    service = ReviewService([source])
    transaction = service.apply(request("MODIFY", "link", proposed_changes={
        "source_object_id": "new-box", "target_object_id": "box",
        "attributes": {"port": "SYNTHETIC_PORT"},
    }), expected_revision=0)
    assert set(transaction["affected_object_ids"]) == {"box", "cable", "new-box", "link"}
    assert records(service)["link"]["source_object_id"] == "new-box"
    assert records(service)["link"]["target_object_id"] == "box"
    undo_intent = request("UNDO", "link", decision_id=transaction["decision_id"])
    preview = service.preview(undo_intent)
    undo = service.apply(undo_intent, expected_revision=1)
    assert undo["after"] == preview["after"] == before
    assert service.scenario("synthetic").to_record() == before
    assert undo["undo_of"] == transaction["decision_id"]
    assert undo["decisions"] == []
    assert undo["revision_before"] == 1
    assert undo["revision_after"] == 2
    assert service.history("synthetic") == [transaction, undo]


@pytest.mark.parametrize("changes", [
    {"source_object_id": ""}, {"source_object_id": "invented-endpoint"},
    {"source_object_id": "cable"}, {"proposed_geometry_wkb": Point(1, 2).wkb_hex},
])
def test_relation_modify_rejects_invalid_endpoints_and_object_only_fields(api, changes):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario([candidate(), candidate("cable")], [relation()])])
    before = service.scenario("synthetic").to_record()
    with pytest.raises(ReviewError):
        service.apply(request("MODIFY", "link", proposed_changes=changes), expected_revision=0)
    unchanged(service, before, [], 0)


def test_undo_is_lifo_matching_candidate_and_revision_with_append_only_history(api):
    ReviewService, ReviewError = api()
    source = scenario([candidate(), candidate("other")])
    service = ReviewService([source])
    first = service.apply(request(), expected_revision=0)
    second = service.apply(request("REJECT", "other"), expected_revision=1)
    before = service.scenario("synthetic").to_record()
    history = service.history("synthetic")
    for candidate_id, decision_id, revision in [
        ("box", first["decision_id"], 2), ("box", second["decision_id"], 2),
        ("other", "unknown", 2), ("other", second["decision_id"], 1),
    ]:
        with pytest.raises(ReviewError):
            service.apply(request("UNDO", candidate_id, decision_id=decision_id),
                          expected_revision=revision)
        unchanged(service, before, history, 2)
    service.apply(request("UNDO", "other", decision_id=second["decision_id"]), expected_revision=2)
    with pytest.raises(ReviewError):
        service.apply(request("UNDO", "other", decision_id=second["decision_id"]), expected_revision=3)
    service.apply(request("UNDO", decision_id=first["decision_id"]), expected_revision=3)
    assert service.scenario("synthetic").to_record() == source.to_record()
    assert service.revision("synthetic") == 4
    assert len(service.history("synthetic")) == 4
    assert service.history("synthetic")[:2] == [first, second]
    with pytest.raises(ReviewError):
        service.apply(request("UNDO", decision_id=first["decision_id"]), expected_revision=4)


def test_session_rejects_duplicate_versions_schema_and_bad_alternatives(api):
    ReviewService, ReviewError = api()
    with pytest.raises(ReviewError):
        ReviewService([scenario(), scenario()])
    for field, value in (("input_version", "stale"), ("rule_version", "stale")):
        source = scenario()
        setattr(source.candidate_objects[0], field, value)
        with pytest.raises(ReviewError):
            ReviewService([source])
    source = scenario()
    source.schema_version = "unknown"
    with pytest.raises(ReviewError):
        ReviewService([source])
    source = scenario()
    source.candidate_objects.append(candidate())
    with pytest.raises(ReviewError):
        ReviewService([source])
    for alternatives in (
        {"missing": {"box": []}}, {"synthetic": {"missing": ["box"]}},
        {"synthetic": {"box": ["missing"]}}, {"synthetic": {"box": ["box"]}},
    ):
        with pytest.raises(ReviewError):
            ReviewService([scenario()], alternatives=alternatives)


def test_revisions_and_undo_stacks_are_per_scenario(api):
    ReviewService, _ = api()
    other_record = scenario().to_record()
    other_record["scenario_id"] = "other-scenario"
    other_record["candidate_objects"][0]["scenario_id"] = "other-scenario"
    service = ReviewService([scenario(), Scenario.from_record(other_record)])
    first = service.apply(request(), expected_revision=0)
    service.apply(request(scenario_id="other-scenario"), expected_revision=0)
    service.apply(request("UNDO", decision_id=first["decision_id"]), expected_revision=1)
    assert service.revision("synthetic") == 2
    assert service.revision("other-scenario") == 1
    assert service.scenario("other-scenario").candidate_objects[0].design_status is DesignStatus.APPROVED


@pytest.mark.parametrize("choices", [{"choice": "not-a-sequence"}, None, "choice", ["choice", "choice"]])
def test_alternative_lists_reject_malformed_or_duplicate_entries(api, choices):
    ReviewService, ReviewError = api()
    with pytest.raises(ReviewError):
        ReviewService([scenario([candidate(), candidate("choice")])],
                      alternatives={"synthetic": {"box": choices}})


def test_missing_information_mapping_is_not_silently_coerced_into_a_list(api):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario()])
    intent = request("NEEDS_INFORMATION", missing_information=["capacity"],
                     responsible_role="synthetic-GIS")
    intent.missing_information = {"capacity": "invalid mapping"}
    with pytest.raises(ReviewError):
        service.apply(intent, expected_revision=0)
    assert service.history("synthetic") == []


def test_relation_candidate_identity_is_not_an_object_endpoint(api):
    ReviewService, ReviewError = api()
    source = scenario([candidate(), candidate("cable")], [relation(), relation("other-link")])
    service = ReviewService([source])
    with pytest.raises(ReviewError):
        service.apply(request("MODIFY", "link", proposed_changes={"source_object_id": "other-link"}),
                      expected_revision=0)
    unchanged(service, source.to_record(), [], 0)


def test_reject_infrastructure_is_blocked_by_approved_relation_dependency(api):
    ReviewService, ReviewError = api()
    source = scenario([candidate("inf", feature_type="INFRASTRUCTURE"), candidate("cable")],
                      [relation(source="source-inf", design_status="APPROVED")])
    service = ReviewService([source])
    with pytest.raises(ReviewError, match="UNDO|undo"):
        service.apply(request("REJECT", "inf"), expected_revision=0)
    unchanged(service, source.to_record(), [], 0)


def test_undo_approved_dependency_unblocks_modification(api):
    ReviewService, ReviewError = api()
    service = ReviewService([network()])
    first = service.apply(request(candidate_id="dependent"), expected_revision=0)
    modify = request("MODIFY", proposed_changes={"attributes": {"CAPACITE": 12}})
    with pytest.raises(ReviewError):
        service.apply(modify, expected_revision=1)
    service.apply(request("UNDO", "dependent", decision_id=first["decision_id"]), expected_revision=1)
    service.apply(modify, expected_revision=2)
    assert records(service)["dependent"]["constraint_results"][0]["status"] == "UNVERIFIABLE"


def test_modify_to_unknown_geometry_preserves_null_and_undo_restores_exact_wkb(api):
    ReviewService, _ = api()
    source = scenario([candidate(proposed_geometry=Point(3.1234567890123, 4.9876543210987))])
    service = ReviewService([source])
    first = service.apply(request("MODIFY", proposed_changes={"proposed_geometry_wkb": None}),
                          expected_revision=0)
    assert records(service)["box"]["proposed_geometry_wkb"] is None
    service.apply(request("UNDO", decision_id=first["decision_id"]), expected_revision=1)
    assert service.scenario("synthetic").to_record() == source.to_record()


def test_relationship_can_be_accepted_without_object_geometry(api):
    ReviewService, _ = api()
    service = ReviewService([scenario([], [relation(source="source-a", target="source-b")])])
    transaction = service.apply(request(candidate_id="link"), expected_revision=0)
    assert records(service)["link"]["design_status"] == "APPROVED"
    assert transaction["after"]["candidate_objects"] == []
    assert json.loads(json.dumps(service.history("synthetic"), allow_nan=False)) == [transaction]


@pytest.mark.parametrize("kwargs", [
    {"proposed_changes": {"attributes": {"CAPACITE": 12}}},
    {"decision_id": "caller-supplied-id"},
    {"missing_information": ["capacity"], "responsible_role": "synthetic-GIS"},
])
def test_accept_rejects_payload_fields_from_other_actions(api, kwargs):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario()])
    with pytest.raises(ReviewError):
        service.apply(request(**kwargs), expected_revision=0)
    assert service.revision("synthetic") == 0


def test_stale_second_request_cannot_overwrite_committed_transaction(api):
    ReviewService, ReviewError = api()
    service = ReviewService([scenario([candidate(), candidate("other")])])
    service.apply(request(), expected_revision=0)
    before = service.scenario("synthetic").to_record()
    history = service.history("synthetic")
    with pytest.raises(ReviewError, match="revision"):
        service.apply(request("REJECT", "other"), expected_revision=0)
    unchanged(service, before, history, 1)


@pytest.mark.parametrize("value", [None, "not a scenario list", [None]])
def test_invalid_session_inputs_raise_review_error(api, value):
    ReviewService, ReviewError = api()
    with pytest.raises(ReviewError):
        ReviewService(value)


@pytest.mark.parametrize("method", ["scenario", "revision", "history"])
def test_unknown_scenario_queries_raise_review_error(api, method):
    ReviewService, ReviewError = api()
    with pytest.raises(ReviewError):
        getattr(ReviewService([]), method)("missing")


def test_raw_source_string_cannot_bypass_approved_dependency_gate(api):
    ReviewService, ReviewError = api()
    inf = candidate("inf", feature_type="INFRASTRUCTURE", source_objects=["source-inf"])
    cable = candidate("cable", design_status="APPROVED", source_objects=["source-inf"])
    source = scenario([inf, cable])
    before = source.to_record()
    control = ReviewService([source])
    intent = request("MODIFY", "inf", proposed_changes={"attributes": {"note": "synthetic edit"}})
    with pytest.raises(ReviewError, match="UNDO"):
        control.apply(intent, expected_revision=0)
    unchanged(control, before, [], 0)

    inf.source_objects = "source-inf"
    with pytest.raises(ReviewError, match="source_objects"):
        ReviewService([source])
    assert inf.source_objects == "source-inf"  # No in-place repair of caller evidence.
    assert cable.to_record() == before["candidate_objects"][1]


@pytest.mark.parametrize("kind", ["object", "relation"])
@pytest.mark.parametrize("bad_refs", [
    "source-inf", {"source-inf": "metadata"}, {"source-inf"},
    ["source-inf", ["nested"]], [["source-inf"]], [None], [True], [1], [" "], None,
])
def test_raw_candidate_source_references_reject_coercible_or_nested_values(api, kind, bad_refs):
    ReviewService, ReviewError = api()
    item = candidate() if kind == "object" else relation()
    source = scenario([item], []) if kind == "object" else scenario([], [item])
    item.source_objects = deepcopy(bad_refs)
    with pytest.raises(ReviewError, match="source_objects"):
        ReviewService([source])
    assert item.source_objects == bad_refs


@pytest.mark.parametrize("field", ["candidate_objects", "candidate_relations"])
@pytest.mark.parametrize("bad_collection", ["", {}, iter(())])
def test_raw_scenario_collections_are_checked_before_serialization(api, field, bad_collection):
    ReviewService, ReviewError = api()
    source = scenario()
    setattr(source, field, bad_collection)
    with pytest.raises(ReviewError, match=field):
        ReviewService([source])
    assert getattr(source, field) is bad_collection


@pytest.mark.parametrize("field", ["candidate_objects", "candidate_relations"])
def test_raw_scenario_collection_members_are_model_instances(api, field):
    ReviewService, ReviewError = api()
    source = scenario()
    setattr(source, field, [candidate().to_record()])
    with pytest.raises(ReviewError, match=field):
        ReviewService([source])


@pytest.mark.parametrize("kind", ["object", "relation"])
@pytest.mark.parametrize("bad_constraints", ["", {}, [None]])
def test_raw_constraint_collections_are_checked_before_serialization(api, kind, bad_constraints):
    ReviewService, ReviewError = api()
    item = candidate() if kind == "object" else relation()
    source = scenario([item], []) if kind == "object" else scenario([], [item])
    item.constraint_results = bad_constraints
    with pytest.raises(ReviewError, match="constraint_results"):
        ReviewService([source])


@pytest.mark.parametrize("bad_refs", ["box", {"box": True}, {"box"}, [["box"]], [None]])
def test_raw_constraint_candidate_references_are_checked_before_serialization(api, bad_refs):
    ReviewService, ReviewError = api()
    source = scenario()
    source.candidate_objects[0].constraint_results[0].candidate_ids = bad_refs
    with pytest.raises(ReviewError, match="candidate_ids"):
        ReviewService([source])


@pytest.mark.parametrize("owner,field", [
    ("scenario", "metadata"), ("object", "attributes"), ("object", "extensions"),
    ("relation", "attributes"), ("relation", "extensions"), ("constraint", "details"),
])
def test_raw_record_mappings_are_not_coerced_from_pairs(api, owner, field):
    ReviewService, ReviewError = api()
    source = scenario([candidate()], [relation()])
    target = {
        "scenario": source, "object": source.candidate_objects[0],
        "relation": source.candidate_relations[0],
        "constraint": source.candidate_objects[0].constraint_results[0],
    }[owner]
    setattr(target, field, [["source-inf", "synthetic value"]])
    with pytest.raises(ReviewError, match=field):
        ReviewService([source])


def test_raw_cyclic_scenario_data_is_rejected_as_review_error(api):
    ReviewService, ReviewError = api()
    source = scenario()
    attributes = source.candidate_objects[0].attributes
    attributes["cycle"] = attributes
    with pytest.raises(ReviewError):
        ReviewService([source])
    assert attributes["cycle"] is attributes


def test_valid_raw_tuple_containers_preserve_references_and_protection(api):
    ReviewService, ReviewError = api()
    inf = candidate("inf", feature_type="INFRASTRUCTURE")
    inf.source_objects = ("source-inf",)
    inf.constraint_results = tuple(inf.constraint_results)
    inf.constraint_results[0].candidate_ids = ("inf",)
    inf.constraint_results[0].details["owned_ports"] = ["synthetic-port"]
    cable = candidate("cable", design_status="APPROVED", source_objects=["source-inf"])
    source = scenario([inf, cable])
    source.candidate_objects = (inf, cable)
    source.candidate_relations = ()
    service = ReviewService((source,))
    assert records(service)["inf"]["source_objects"] == ["source-inf"]
    with pytest.raises(ReviewError, match="UNDO"):
        service.apply(request("MODIFY", "inf", proposed_changes={"attributes": {"note": "edit"}}),
                      expected_revision=0)
    assert inf.source_objects == ("source-inf",)


def test_repeated_invalidation_keeps_original_evidence_without_nested_history(api):
    ReviewService, ReviewError = api()
    source = scenario()
    original_result = source.candidate_objects[0].constraint_results[0].to_record()
    service = ReviewService([source])
    first = service.apply(request("MODIFY", proposed_changes={"attributes": {"edit": 1}}),
                          expected_revision=0)
    second = service.apply(request("MODIFY", proposed_changes={"attributes": {"edit": 2}}),
                           expected_revision=1)
    result = records(service)["box"]["constraint_results"][0]
    assert result["status"] == "UNVERIFIABLE"
    assert result["details"]["review_invalidation"]["previous_result"] == original_result
    assert result["details"]["review_invalidation"]["revision"] == 2
    assert service.history("synthetic") == [first, second]
    assert second["before"] == first["after"]
    with pytest.raises(ReviewError, match="revalidation"):
        service.apply(request(), expected_revision=2)


@pytest.mark.parametrize("connected", [False, True])
def test_400_edits_preserve_snapshot_access_history_and_lifo_undo(api, connected):
    ReviewService, ReviewError = api()
    source = scenario([candidate(), candidate("other")], [relation(target="other")]) if connected else scenario()
    initial = source.to_record()
    recursion_limit = sys.getrecursionlimit()
    service = ReviewService([source])
    transactions = []
    # Above the reviewer's 327 successful edits; never raise the recursion limit.
    for revision in range(400):
        candidate_id = "other" if connected and revision % 2 else "box"
        try:
            transaction = service.apply(request("MODIFY", candidate_id, proposed_changes={
                "attributes": {"edit": revision},
            }), expected_revision=revision)
        except (RecursionError, ReviewError) as exc:
            pytest.fail(f"Valid edit failed after {service.revision('synthetic')} commits: {type(exc).__name__}")
        transactions.append(transaction)
    assert service.revision("synthetic") == 400
    assert sys.getrecursionlimit() == recursion_limit
    latest = service.scenario("synthetic").to_record()
    assert latest == transactions[-1]["after"]
    journal = service.history("synthetic")
    assert json.loads(json.dumps(journal, allow_nan=False)) == transactions
    assert [entry["revision_after"] for entry in journal] == list(range(1, 401))
    for key in ("candidate_objects", "candidate_relations"):
        for original, current in zip(initial[key], latest[key]):
            result = current["constraint_results"][0]
            assert result["status"] == "UNVERIFIABLE"
            assert result["details"]["review_invalidation"]["previous_result"] == original["constraint_results"][0]
    with pytest.raises(ReviewError, match="revalidation"):
        service.apply(request(), expected_revision=400)
    detached = service.scenario("synthetic")
    detached.candidate_objects[0].constraint_results.clear()
    journal[-1]["after"]["candidate_objects"].clear()
    assert service.scenario("synthetic").to_record() == latest

    for offset, transaction in enumerate(reversed(transactions)):
        undo = service.apply(request("UNDO", transaction["candidate_id"],
                                     decision_id=transaction["decision_id"]),
                             expected_revision=400 + offset)
        assert undo["after"] == transaction["before"]
        assert undo["decisions"] == []
        assert service.scenario("synthetic").to_record() == transaction["before"]
    assert service.revision("synthetic") == 800
    assert service.scenario("synthetic").to_record() == initial
    assert source.to_record() == initial
    journal = service.history("synthetic")
    assert len(journal) == 800
    assert journal[:400] == transactions
    assert [event["undo_of"] for event in journal[400:]] == [
        transaction["decision_id"] for transaction in reversed(transactions)
    ]
    assert sys.getrecursionlimit() == recursion_limit
