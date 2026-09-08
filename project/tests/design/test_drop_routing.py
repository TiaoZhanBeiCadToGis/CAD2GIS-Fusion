from __future__ import annotations

from dataclasses import replace
import hashlib
import json

import yaml

from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.gaps import GapKind
from cad2gis.design.models import ConstraintStatus
from cad2gis.design.drop_routing import generate_drop_scenario
from cad2gis.design.workspace import DesignWorkspace
from cad2gis.design.writers import load_candidate_package

from .test_network_graph import routing_profile, supported_package


def _only_gap(inventory, kind):
    matches = [gap for gap in inventory.gaps if gap.kind is GapKind(kind)]
    assert len(matches) == 1
    return matches[0]


def _constraints(candidate):
    return {item.rule_id: item for item in candidate.constraint_results}


def test_selected_premise_generates_traceable_unpublished_candidate():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(
        package, inventory, [gap.gap_id], profile
    )

    assert len(scenario.candidate_objects) == 1
    cable = scenario.candidate_objects[0]
    assert cable.feature_type == "CABLE"
    assert cable.code is None
    assert cable.attributes == {
        "design_role": "CUSTOMER_DROP",
        "service_boite": "BOITE:B-1",
        "premise": "IMB:I-1",
    }
    assert "TYPE_CABLE" not in cable.attributes
    assert set(cable.source_objects) >= {
        "SITE:S-1", "CABLE:C-ROOT", "BOITE:B-1", "IMB:I-1",
        "INFRASTRUCTURE:INF-A", "INFRASTRUCTURE:INF-B",
    }
    assert cable.review_required is True
    assert cable.design_status.value == "CANDIDATE"
    assert cable.confidence == 0.0
    assert cable.extensions["confidence_status"] == "NOT_CALIBRATED"
    assert cable.extensions["publication_status"] == "NOT_PUBLISHED"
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


def test_missing_authorized_carrier_reports_blocker_without_drawing_geometry():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    profile["carrier"]["allowed_types"] = []
    profile["carrier"]["allowed_source_subtypes"] = []

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"] == [{
        "gap_id": gap.gap_id,
        "blocking_inputs": ["SUPPORTED_CARRIER_PATH"],
    }]


def test_suspect_root_cable_requires_explicit_input_qualification_decision():
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    premise_gap = _only_gap(inventory, "UNCONNECTED_PREMISE")
    cable_gap = _only_gap(inventory, "SUSPECT_CABLE")

    blocked = generate_drop_scenario(
        package, inventory, [premise_gap.gap_id], profile
    )
    qualified = generate_drop_scenario(
        package,
        inventory,
        [premise_gap.gap_id],
        profile,
        gap_decisions={cable_gap.gap_id: "CONFIRMED_VALID"},
    )

    assert blocked.candidate_objects == []
    assert blocked.metadata["blocked_gaps"][0]["blocking_inputs"] == [
        "SERVICE_ROOT_REACHABILITY"
    ]
    assert len(qualified.candidate_objects) == 1
    assert qualified.candidate_objects[0].extensions["qualified_gap_decisions"] == [
        cable_gap.gap_id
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


def test_drawing_scoped_premise_mode_rule_blocks_incompatible_route():
    package = supported_package()
    package.layers["IMB"].loc[0, "RACCORDEMENT"] = "SOUTERRAIN"
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    gap = _only_gap(inventory, "UNCONNECTED_PREMISE")

    scenario = generate_drop_scenario(package, inventory, [gap.gap_id], profile)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_gaps"] == [{
        "gap_id": gap.gap_id,
        "blocking_inputs": ["PREMISE_CONNECTION_MODE"],
    }]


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
            "engine": "test", "version": "test", "rule_version": "conversion-v1",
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
    profile_path.write_text(
        yaml.safe_dump(routing_profile(), sort_keys=False), encoding="utf-8"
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
    assert summary["scenarios"] == [{
        "scenario_id": first.scenario_id,
        "path": f"design/scenarios/{first.scenario_id}",
        "candidate_count": 1,
        "blocked_gap_count": 0,
    }]
