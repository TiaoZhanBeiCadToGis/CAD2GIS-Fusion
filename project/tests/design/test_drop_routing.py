from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pytest
import yaml
from shapely.geometry import Point

from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.gaps import GapDecision, GapDecisionStatus, GapKind
from cad2gis.design.models import ConstraintStatus
from cad2gis.design.drop_routing import DropRoutingError, generate_drop_scenario
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.design.review import ReviewError, ReviewService
from cad2gis.design.versioning import DesignVersionError
from cad2gis.design.workspace import DesignWorkspace
from cad2gis.design.writers import load_candidate_package

from .test_network_graph import routing_profile, supported_package


def _only_gap(inventory, kind):
    matches = [gap for gap in inventory.gaps if gap.kind is GapKind(kind)]
    assert len(matches) == 1
    return matches[0]


def _constraints(candidate):
    return {item.rule_id: item for item in candidate.constraint_results}


def _decision(inventory, gap, status, *, sequence=1, missing_information=()):
    return GapDecision.create(
        inventory,
        gap,
        status,
        actor="GIS-A",
        reason="Checked against the source drawing for this design session.",
        missing_information=missing_information,
        sequence=sequence,
        decided_at=datetime(2026, 9, 9, tzinfo=timezone.utc),
    )


def _accept_request(scenario, candidate):
    return QgisReviewRequest(
        scenario_id=scenario.scenario_id,
        candidate_id=candidate.candidate_id,
        action="ACCEPT",
        actor="TL",
        reason="Candidate evidence and resource budget reviewed.",
        expected_input_version=scenario.input_version,
        expected_rule_version=scenario.rule_version,
    )


def test_selected_premise_generates_traceable_unpublished_candidate():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)

    assert len(scenario.candidate_objects) == 1
    cable = scenario.candidate_objects[0]
    assert cable.feature_type == "CABLE"
    assert cable.code is None
    assert cable.attributes == {
        "design_role": "CUSTOMER_DROP",
        "service_boite": "BOITE:B-1",
        "premise": "IMB:I-1",
        "ROUTE_POLICY": "REUSE_FIRST",
    }
    assert "TYPE_CABLE" not in cable.attributes
    assert set(cable.source_objects) >= {
        "SITE:S-1",
        "CABLE:C-ROOT",
        "BOITE:B-1",
        "IMB:I-1",
        "INFRASTRUCTURE:INF-A",
        "INFRASTRUCTURE:INF-B",
    }
    assert cable.review_required is True
    assert cable.design_status.value == "CANDIDATE"
    assert cable.confidence == 0.0
    assert cable.extensions["confidence_status"] == "NOT_CALIBRATED"
    assert cable.extensions["publication_status"] == "NOT_PUBLISHED"
    assert not Path(scenario.input_manifest_ref).is_absolute()
    assert scenario.metadata["source_gpkg_sha256"] == inventory.source_gpkg_sha256
    assert scenario.metadata["inventory_business_digest"] == inventory.business_digest
    assert scenario.metadata["profile_digest"] == inventory.profile_digest
    assert list(cable.proposed_geometry.coords)[-1] == (10.0, 2.0)
    constraints = _constraints(cable)
    for rule_id in (
        "SCENARIO_VERSION_MATCH",
        "NO_ZERO_LENGTH_LINEAR_GEOMETRY",
        "EXPLICIT_SERVICE_RELATION",
        "SERVICE_ROOT_REACHABLE",
        "SUPPORTED_CARRIER_PATH",
        "CAPACITY_PORT_EVIDENCE",
    ):
        assert constraints[rule_id].status is ConstraintStatus.PASS


def test_unselected_gaps_create_no_candidate_and_do_not_mutate_facts():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    before = {name: frame.to_json() for name, frame in package.layers.items()}

    first = generate_drop_scenario(package, inventory, [], profile)
    second = generate_drop_scenario(package, inventory, [], profile)

    assert first.to_record() == second.to_record()
    assert first.candidate_objects == []
    assert first.metadata["selected_gap_ids"] == []
    assert before == {name: frame.to_json() for name, frame in package.layers.items()}


def test_drop_routing_options_change_geometry_identity_and_keep_auditable_costs():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    before = {name: frame.to_json() for name, frame in package.layers.items()}
    reused = generate_drop_scenario(package, inventory, [gap.gap_id], profile)
    shortest = generate_drop_scenario(package, inventory, [gap.gap_id], profile, routing_options={
        "route_policy": "SHORTEST_VALID", "max_free_span_m": 6,
    })
    candidate = shortest.candidate_objects[0]
    assert shortest.scenario_id != reused.scenario_id
    assert candidate.extensions["route_length_m"] == pytest.approx(5 + 29 ** .5)
    assert candidate.extensions["route_cost"]["existing_carrier_m"] == pytest.approx(5)
    assert candidate.attributes["ROUTE_POLICY"] == "SHORTEST_VALID"
    assert shortest.metadata["routing_options"]["max_free_span_m"] == 6
    assert shortest.metadata["route_evaluations"][gap.gap_id]["diagnostics"]
    assert candidate.code is None and candidate.review_required
    assert before == {name: frame.to_json() for name, frame in package.layers.items()}


def test_shortest_policy_does_not_bypass_missing_port_or_changed_service_relation():
    package = supported_package()
    package.layers["BOITE"].drop(columns=["AVAILABLE_PORTS"], inplace=True)
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    options = {"route_policy": "SHORTEST_VALID"}
    candidate = generate_drop_scenario(package, inventory, [gap.gap_id], profile, routing_options=options).candidate_objects[0]
    assert _constraints(candidate)["CAPACITY_PORT_EVIDENCE"].status is ConstraintStatus.UNVERIFIABLE
    package.layers["IMB"].loc[0, "BPE_CODE"] = "UNRELATED"
    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile, routing_options=options)
    assert not scenario.candidate_objects
    assert scenario.metadata["blocked_gaps"][0]["blocking_inputs"] == ["EXPLICIT_SERVICE_RELATION"]


def test_missing_authorized_carrier_reports_blocker_without_drawing_geometry():
    package = supported_package()
    profile = routing_profile()
    profile["carrier"]["allowed_types"] = []
    profile["carrier"]["allowed_source_subtypes"] = []
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"] == [
        {
            "gap_id": gap.gap_id,
            "blocking_inputs": ["SUPPORTED_CARRIER_PATH"],
        }
    ]


def test_review_flagged_root_cable_keeps_physical_reachability_but_stays_reviewed():
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    premise_gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    cable_gap = _only_gap(inventory, "SUSPECT_CABLE")

    scenario = generate_drop_scenario(package, inventory, [premise_gap.gap_id], profile)
    qualified = generate_drop_scenario(
        package,
        inventory,
        [premise_gap.gap_id],
        profile,
        gap_decisions={
            cable_gap.gap_id: _decision(inventory, cable_gap, "CONFIRMED_VALID")
        },
    )

    assert len(scenario.candidate_objects) == 1
    assert "SERVICE_ROOT_REACHABLE" in _constraints(scenario.candidate_objects[0])
    assert scenario.candidate_objects[0].extensions["root_route_review_cables"] == [
        "CABLE:C-ROOT"
    ]
    assert len(qualified.candidate_objects) == 1
    qualification = qualified.candidate_objects[0].extensions["qualified_gap_decisions"]
    assert [item["gap_id"] for item in qualification] == [cable_gap.gap_id]
    assert qualified.candidate_objects[0].extensions["root_route_review_cables"] == []
    assert qualified.metadata["gap_decision_revision"] == 1


def test_root_route_still_requires_recorded_endpoints():
    package = supported_package()
    package.layers["CABLE"].loc[0, "ORIGINE"] = None
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    premise_gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(package, inventory, [premise_gap.gap_id], profile)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"][0]["blocking_inputs"] == [
        "SERVICE_ROOT_REACHABILITY"
    ]


@pytest.mark.parametrize(
    "unsafe_decision",
    ["CONFIRMED_VALID", {"status": "CONFIRMED_VALID"}],
)
def test_root_qualification_rejects_bare_or_unpinned_decisions(unsafe_decision):
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    premise_gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    cable_gap = _only_gap(inventory, "SUSPECT_CABLE")

    with pytest.raises(DropRoutingError, match="GAP_DECISIONS_INVALID"):
        generate_drop_scenario(
            package,
            inventory,
            [premise_gap.gap_id],
            profile,
            gap_decisions={cable_gap.gap_id: unsafe_decision},
        )


def test_selected_premise_needing_information_is_not_generated():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    decision = _decision(
        inventory,
        gap,
        "NEEDS_INFORMATION",
        missing_information=["field survey"],
    )

    scenario = generate_drop_scenario(
        package,
        inventory,
        [gap.gap_id],
        profile,
        gap_decisions={gap.gap_id: decision},
    )

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"] == [
        {
            "gap_id": gap.gap_id,
            "blocking_inputs": ["GAP_DECISION_NEEDS_INFORMATION"],
        }
    ]


def test_missing_port_evidence_is_unverifiable_and_not_filled_from_capacity_guess():
    package = supported_package()
    package.layers["BOITE"].drop(columns=["AVAILABLE_PORTS"], inplace=True)
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)
    capacity = _constraints(scenario.candidate_objects[0])["CAPACITY_PORT_EVIDENCE"]

    assert capacity.status is ConstraintStatus.UNVERIFIABLE
    assert capacity.hard_constraint is True
    assert capacity.details == {"missing_input": "EXPLICIT_AVAILABLE_PORTS"}


@pytest.mark.parametrize("available_ports", [0.5, -1])
def test_non_integer_or_negative_port_evidence_is_unverifiable(available_ports):
    package = supported_package()
    package.layers["BOITE"]["AVAILABLE_PORTS"] = package.layers["BOITE"][
        "AVAILABLE_PORTS"
    ].astype(object)
    package.layers["BOITE"].loc[0, "AVAILABLE_PORTS"] = available_ports
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    candidate = generate_drop_scenario(
        package, inventory, [gap.gap_id], profile
    ).candidate_objects[0]
    capacity = _constraints(candidate)["CAPACITY_PORT_EVIDENCE"]

    assert capacity.status is ConstraintStatus.UNVERIFIABLE
    assert capacity.details["invalid_fields"] == ["AVAILABLE_PORTS"]


def test_one_available_port_allows_only_one_of_two_premise_candidates():
    package = supported_package()
    frame = package.layers["IMB"]
    frame.loc[len(frame)] = {
        "CODE": "I-2",
        "HANDLE": "HI-2",
        "BPE_CODE": "B-1",
        "BPE_CODE_STATUS": "CONFIRMED_SERVICE_RELATION",
        "RACCORDEMENT": "AERIEN",
        "geometry": Point(10, -2),
    }
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    premise_gaps = [
        gap for gap in inventory.gaps if gap.kind is GapKind.UNCONNECTED_PREMISE
    ]

    scenario = generate_drop_scenario(
        package,
        inventory,
        [gap.gap_id for gap in premise_gaps],
        profile,
    )
    assert len(scenario.candidate_objects) == 2
    for candidate in scenario.candidate_objects:
        capacity = _constraints(candidate)["CAPACITY_PORT_EVIDENCE"]
        assert capacity.details["scenario_candidate_demand"] == 2
        assert capacity.details["available_ports"] == 1

    service = ReviewService([scenario])
    first, second = scenario.candidate_objects
    service.apply(_accept_request(scenario, first), expected_revision=0)
    with pytest.raises(ReviewError, match="resource budget|available port"):
        service.apply(_accept_request(scenario, second), expected_revision=1)


def test_service_relation_is_revalidated_after_gap_scan():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    package.layers["IMB"].loc[0, "BPE_CODE"] = "OTHER-BOITE"

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"] == [
        {
            "gap_id": gap.gap_id,
            "blocking_inputs": ["EXPLICIT_SERVICE_RELATION"],
        }
    ]


def test_drawing_scoped_premise_mode_rule_blocks_incompatible_route():
    package = supported_package()
    package.layers["IMB"].loc[0, "RACCORDEMENT"] = "SOUTERRAIN"
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"] == [
        {
            "gap_id": gap.gap_id,
            "blocking_inputs": ["PREMISE_CONNECTION_MODE"],
        }
    ]


def test_drop_scenario_rejects_inventory_from_another_input_version():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    mismatched = replace(
        package, manifest=replace(package.manifest, conversion_run_id="input-v2")
    )

    try:
        generate_drop_scenario(mismatched, inventory, [], profile)
    except ValueError as exc:
        assert "INPUT_VERSION_MISMATCH" in str(exc)
    else:
        raise AssertionError("mismatched inventory was accepted")


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _completed_job(tmp_path):
    package = supported_package()
    root = tmp_path / "completed-job"
    gpkg = root / "facts.gpkg"
    root.mkdir()
    for index, (layer, frame) in enumerate(package.layers.items()):
        frame.to_file(gpkg, layer=layer, driver="GPKG", mode="w" if index == 0 else "a")
    report = root / "audit_report.json"
    report.write_text(json.dumps({"converter_version": "test"}), encoding="utf-8")
    manifest = {
        "contract_version": "1.0",
        "conversion_run_id": "input-v1",
        "source": {"name": "synthetic.dwg", "sha256": "B" * 64},
        "converter": {
            "engine": "test",
            "version": "test",
            "rule_version": "conversion-v1",
            "semantic_profile": "",
        },
        "crs": {"source_epsg": 32631, "target_epsg": 32631},
        "layer_counts": {name: len(frame) for name, frame in package.layers.items()},
        "layer_absence_reasons": {},
        "artifacts": {"geopackage": "facts.gpkg", "audit_report": "audit_report.json"},
        "quality_gate": {"passed": True, "error_count": 0},
        "unresolved": {"review_feature_count": 0, "review_queue_count": 0},
        "publication_status": "STAGING",
    }
    (root / "conversion_manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    profile_path = tmp_path / "routing-profile.yaml"
    profile_payload = routing_profile()
    profile_payload["source_scope"] = {
        "reviewed_drawing_sha256": "B" * 64,
        "review_status": "REVIEWED_FOR_DESIGN",
        "reviewed_decisions": ["SYNTHETIC_SUPPORTED_ROUTE"],
    }
    profile_path.write_text(
        yaml.safe_dump(profile_payload, sort_keys=False), encoding="utf-8"
    )
    return root, profile_path


def test_workspace_writes_idempotent_candidate_package_without_mutating_facts(tmp_path):
    root, profile_path = _completed_job(tmp_path)
    source = root / "facts.gpkg"
    before = _sha256(source)
    workspace = DesignWorkspace.open(root, profile_path=profile_path)
    inventory = workspace.analyze()
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    first = workspace.generate_drop_scenario([gap.gap_id])
    second = DesignWorkspace.open(
        root, profile_path=profile_path
    ).generate_drop_scenario([gap.gap_id])
    candidate_package = load_candidate_package(
        workspace.scenarios_dir / first.scenario_id
    )
    summary = workspace.summary()

    assert first.to_record() == second.to_record()
    assert candidate_package.scenarios[0].to_record() == first.to_record()
    assert _sha256(source) == before
    assert summary["scenario_count"] == 1
    scenario_summary = summary["scenarios"][0]
    assert scenario_summary["scenario_id"] == first.scenario_id
    assert scenario_summary["path"] == f"design/scenarios/{first.scenario_id}"
    assert scenario_summary["mode"] == "COMPLETION"
    assert scenario_summary["input_version"] == first.input_version
    assert scenario_summary["rule_version"] == first.rule_version
    assert scenario_summary["candidate_count"] == 1
    assert scenario_summary["blocked_gap_count"] == 0
    assert scenario_summary["current_scenario"] == first.to_record()
    assert scenario_summary["review_session"]["revisions"] == {
        first.scenario_id: 0
    }
    assert scenario_summary["review_session"]["undoable_decisions"] == {
        first.scenario_id: None
    }


def test_new_routing_version_round_trips_diagnostics_in_independent_candidate_layer(tmp_path):
    import sqlite3
    root, profile_path = _completed_job(tmp_path)
    workspace = DesignWorkspace.open(root, profile_path=profile_path)
    gap = _only_gap(workspace.analyze(), "UNCONNECTED_PREMISE")
    before = _sha256(workspace.fact_gpkg)
    scenario = workspace.generate_drop_scenario([gap.gap_id], routing_options={
        "route_policy": "SHORTEST_VALID", "max_free_span_m": 6,
    })
    folder = workspace.scenarios_dir / scenario.scenario_id
    with sqlite3.connect(folder / "proposed_design.gpkg") as conn:
        record = json.loads(conn.execute("select record_json from candidate_objects").fetchone()[0])
    assert record["attributes"]["premise"] == "IMB:I-1"
    assert record["attributes"]["service_boite"] == "BOITE:B-1"
    assert record["extensions"]["segment_sources"][0]["source_object_id"] == "INFRASTRUCTURE:INF-A"
    assert record["extensions"]["segment_sources"][-1]["segment_kind"] == "PROPOSED_PREMISE_SPAN"
    assert record["extensions"]["route_diagnostics"]
    assert record["extensions"]["route_cost"]["total_length_m"] == pytest.approx(5 + 29 ** .5)
    assert load_candidate_package(folder).scenarios[0].to_record() == scenario.to_record()
    assert _sha256(workspace.fact_gpkg) == before


def test_legacy_v1_candidate_package_without_routing_extensions_still_loads(tmp_path):
    from cad2gis.design.writers import write_candidate_package
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)
    scenario.metadata["generation_rule"] = "CUSTOMER_DROP_SUPPORTED_ROUTE_V1"
    scenario.metadata.pop("routing_options")
    scenario.metadata.pop("route_evaluations")
    candidate = scenario.candidate_objects[0]
    candidate.generation_rule = "CUSTOMER_DROP_SUPPORTED_ROUTE_V1"
    candidate.attributes.pop("ROUTE_POLICY")
    for name in ("route_cost", "routing_options", "route_diagnostics", "engineering_acceptance"):
        candidate.extensions.pop(name)
    folder = tmp_path / "legacy-package"
    write_candidate_package([scenario], folder, sample_kind="SYNTHETIC_TEST", output_crs="EPSG:32631")
    loaded = load_candidate_package(folder).scenarios[0]
    assert loaded.to_record() == scenario.to_record()
    assert loaded.candidate_objects[0].generation_rule == "CUSTOMER_DROP_SUPPORTED_ROUTE_V1"


def test_workspace_reviews_candidate_and_creates_separate_design_version(tmp_path):
    root, profile_path = _completed_job(tmp_path)
    workspace = DesignWorkspace.open(root, profile_path=profile_path)
    inventory = workspace.analyze()
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    scenario = workspace.generate_drop_scenario([gap.gap_id])
    candidate = scenario.candidate_objects[0]
    session = workspace.open_review_session(scenario.scenario_id)
    session.apply(_accept_request(scenario, candidate), expected_revision=0)
    source_hash = _sha256(workspace.fact_gpkg)

    version = workspace.create_version([candidate.candidate_id], actor="TL")

    assert version.path.parent == workspace.design_dir / "versions"
    assert version.manifest["included_candidate_ids"] == [candidate.candidate_id]
    assert _sha256(workspace.fact_gpkg) == source_hash
    assert workspace.summary()["version_count"] == 1


def test_workspace_summary_ignores_non_version_staging_directories(tmp_path):
    root, profile_path = _completed_job(tmp_path)
    workspace = DesignWorkspace.open(root, profile_path=profile_path)
    workspace.analyze()
    transient = workspace.versions_dir / ".design-version-in-progress"
    transient.mkdir(parents=True)

    summary = workspace.summary()

    assert summary["version_count"] == 0
    assert summary["stage"] == "GAPS_ANALYZED"


def test_workspace_aborts_version_if_validated_profile_changes_before_publish(
    tmp_path, monkeypatch
):
    root, profile_path = _completed_job(tmp_path)
    workspace = DesignWorkspace.open(root, profile_path=profile_path)
    inventory = workspace.analyze()
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    scenario = workspace.generate_drop_scenario([gap.gap_id])
    candidate = scenario.candidate_objects[0]
    workspace.open_review_session(scenario.scenario_id).apply(
        _accept_request(scenario, candidate), expected_revision=0
    )
    import cad2gis.design.versioning as versioning

    real_write = versioning.write_candidate_package

    def write_then_change_profile(*args, **kwargs):
        result = real_write(*args, **kwargs)
        profile_path.write_text(
            profile_path.read_text(encoding="utf-8") + "\n# concurrent change\n",
            encoding="utf-8",
        )
        return result

    monkeypatch.setattr(
        versioning, "write_candidate_package", write_then_change_profile
    )

    with pytest.raises(DesignVersionError, match="REVIEW_CONTEXT_CHANGED|context"):
        workspace.create_version([candidate.candidate_id], actor="TL")

    assert not any(
        item.name.startswith("DVER-") for item in workspace.versions_dir.iterdir()
    )


def test_explicitly_excluded_cable_blocks_the_proposed_root_route():
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    suspect = _only_gap(inventory, "SUSPECT_CABLE")
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    decision = _decision(inventory, suspect, GapDecisionStatus.EXCLUDED)

    scenario = generate_drop_scenario(
        package, inventory, [gap.gap_id], profile,
        gap_decisions={suspect.gap_id: decision},
    )

    assert scenario.candidate_objects == []
    assert [item["blocking_inputs"] for item in scenario.metadata["blocked_gaps"]] == [
        ["SERVICE_ROOT_REACHABILITY"]
    ]
