from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import threading

import geopandas as gpd
import pytest
import yaml
from shapely.geometry import LineString, Point, Polygon

from cad2gis.design.gaps import GapDecisionStatus
from cad2gis.design.models import DesignMode
from cad2gis.design.workspace import DesignWorkspace, DesignWorkspaceError
from cad2gis.design.writers import load_candidate_package


LAYER_RECORDS = {
    "SITE": [{"CODE": "S-1", "HANDLE": "HS1", "geometry": Point(0, 0)}],
    "BOITE": [{"CODE": "B-1", "HANDLE": "HB1", "geometry": Point(1, 0)}],
    "PTECH": [{"CODE": "P-1", "HANDLE": "HP1", "geometry": Point(1, 0)}],
    "IMB": [{
        "CODE": "I-1", "HANDLE": "HI1", "BPE_CODE": "B-1",
        "BPE_CODE_STATUS": "CONFIRMED_SERVICE_RELATION",
        "geometry": Point(2, 0),
    }],
    "CABLE": [{
        "CODE": "C-1", "HANDLE": "HC1", "TYPE_CABLE": "DISTRIBUTION",
        "ORIGINE": "S-1", "EXTREMITE": "B-1", "TOPOLOGY_STATUS": "PARTIAL",
        "DELIVERY_STATUS": "CONFIRMED", "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
        "geometry": LineString([(0, 0), (1, 0)]),
    }],
    "INFRASTRUCTURE": [{
        "CODE": "INF-1", "HANDLE": "HINF1", "TYPE": "AERIEN",
        "TOPOLOGY_STATUS": "SNAPPED", "geometry": LineString([(0, 0), (2, 0)]),
    }],
    "ZPM": [{
        "CODE": "ZPM-1", "HANDLE": "HZPM1",
        "geometry": Polygon([(-1, -1), (3, -1), (3, 1), (-1, 1)]),
    }],
    "ZNRO": [{
        "CODE": "ZNRO-1", "HANDLE": "HZNRO1",
        "geometry": Polygon([(-2, -2), (4, -2), (4, 2), (-2, 2)]),
    }],
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _write_gpkg(path: Path) -> None:
    for index, (layer, records) in enumerate(LAYER_RECORDS.items()):
        frame = gpd.GeoDataFrame(records, geometry="geometry", crs="EPSG:32631")
        frame.to_file(path, layer=layer, driver="GPKG", mode="w" if index == 0 else "a")


@pytest.fixture
def job_dir(tmp_path):
    root = tmp_path / "completed-job"
    gpkg = root / "gpkg" / "facts.gpkg"
    gpkg.parent.mkdir(parents=True)
    _write_gpkg(gpkg)
    report = root / "audit_report.json"
    report.write_text(json.dumps({"converter_version": "test-converter"}), encoding="utf-8")
    manifest = {
        "contract_version": "1.0",
        "conversion_run_id": "completed-job",
        "source": {"name": "synthetic.dwg", "sha256": "B" * 64},
        "converter": {
            "engine": "test-engine",
            "version": "test-converter",
            "rule_version": "conversion-rules-v1",
            "semantic_profile": "",
        },
        "crs": {"source_epsg": 32631, "target_epsg": 32631},
        "layer_counts": {layer: len(records) for layer, records in LAYER_RECORDS.items()},
        "layer_absence_reasons": {},
        "artifacts": {
            "geopackage": "gpkg/facts.gpkg",
            "audit_report_json": "audit_report.json",
        },
        "quality_gate": {"passed": True, "error_count": 0},
        "unresolved": {"review_feature_count": 0, "review_queue_count": 0},
        "publication_status": "STAGING",
    }
    (root / "conversion_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return root


def test_workspace_analyze_freezes_one_primary_gpkg_without_mutating_it(job_dir):
    source = job_dir / "gpkg" / "facts.gpkg"
    before = _sha256(source)
    workspace = DesignWorkspace.open(job_dir)

    first = workspace.analyze()
    first_bytes = workspace.inventory_path.read_bytes()
    second = DesignWorkspace.open(job_dir).analyze()

    assert first.to_record() == second.to_record()
    assert workspace.inventory_path.read_bytes() == first_bytes
    assert _sha256(source) == before
    assert workspace.input_manifest_path.is_file()
    assert first.counts == {"SUSPECT_CABLE": 1, "UNCONNECTED_PREMISE": 1}


def test_workspace_summary_exposes_stage_actions_and_artifacts(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()

    summary = workspace.summary()

    assert summary["stage"] == "GAPS_ANALYZED"
    assert summary["input_version"] == "completed-job"
    assert summary["counts"] == {"SUSPECT_CABLE": 1, "UNCONNECTED_PREMISE": 1}
    assert summary["available_actions"] == ["REVIEW_GAPS", "GENERATE_SCENARIO"]
    assert summary["artifacts"]["gap_inventory"] == "design/gap_inventory.json"
    assert len(summary["gaps"]) == 2


def test_workspace_rejects_manifest_artifact_path_escape(job_dir, tmp_path):
    outside = tmp_path / "outside.gpkg"
    outside.write_bytes(b"outside")
    path = job_dir / "conversion_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["artifacts"]["geopackage"] = "../outside.gpkg"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DesignWorkspaceError, match="ARTIFACT_PATH_ESCAPE"):
        DesignWorkspace.open(job_dir).analyze()


def test_workspace_rejects_failed_conversion_quality_gate(job_dir):
    path = job_dir / "conversion_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["quality_gate"]["passed"] = False
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DesignWorkspaceError, match="CONVERSION_QUALITY_GATE_FAILED"):
        DesignWorkspace.open(job_dir).analyze()


def test_workspace_requires_exactly_one_primary_geopackage(job_dir):
    second = job_dir / "gpkg" / "second.gpkg"
    second.write_bytes((job_dir / "gpkg" / "facts.gpkg").read_bytes())
    path = job_dir / "conversion_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["artifacts"]["another"] = "gpkg/second.gpkg"
    del manifest["artifacts"]["geopackage"]
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DesignWorkspaceError, match="PRIMARY_GPKG_AMBIGUOUS"):
        DesignWorkspace.open(job_dir).analyze()


def test_gap_decision_is_version_pinned_append_only_and_reloaded(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    inventory = workspace.analyze()
    cable_gap = next(gap for gap in inventory.gaps if gap.kind.value == "SUSPECT_CABLE")

    first = workspace.record_gap_decision(
        cable_gap.gap_id,
        GapDecisionStatus.CONFIRMED_VALID,
        actor="GIS-A",
        reason="Compared with source topology sheet.",
    )
    second = DesignWorkspace.open(job_dir).record_gap_decision(
        cable_gap.gap_id,
        "EXCLUDED",
        actor="GIS-A",
        reason="Later field record supersedes the first review.",
    )
    summary = DesignWorkspace.open(job_dir).summary()

    assert first.sequence == 1 and second.sequence == 2
    assert summary["gap_decision_count"] == 2
    assert summary["gap_decisions"][cable_gap.gap_id]["status"] == "EXCLUDED"
    journal = json.loads(workspace.gap_decisions_path.read_text(encoding="utf-8"))
    assert [item["decision_id"] for item in journal["decisions"]] == [
        first.decision_id, second.decision_id,
    ]


def test_simultaneous_gap_decisions_are_serialized_without_lost_updates(
    job_dir, monkeypatch
):
    workspace = DesignWorkspace.open(job_dir)
    inventory = workspace.analyze()
    cable_gap = next(gap for gap in inventory.gaps if gap.kind.value == "SUSPECT_CABLE")
    first_workspace = DesignWorkspace.open(job_dir)
    second_workspace = DesignWorkspace.open(job_dir)
    write_barrier = threading.Barrier(2)

    from cad2gis.design import workspace as workspace_module

    original_atomic_json = workspace_module._atomic_json

    def delayed_atomic_json(path, payload):
        try:
            write_barrier.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass
        original_atomic_json(path, payload)

    monkeypatch.setattr(workspace_module, "_atomic_json", delayed_atomic_json)

    def record(target, status):
        return target.record_gap_decision(
            cable_gap.gap_id,
            status,
            actor="GIS-A",
            reason="Concurrent qualification from separate API workers.",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(record, first_workspace, "CONFIRMED_VALID"),
            executor.submit(record, second_workspace, "EXCLUDED"),
        ]
        decisions = [future.result() for future in futures]

    journal = json.loads(workspace.gap_decisions_path.read_text(encoding="utf-8"))
    assert {decision.sequence for decision in decisions} == {1, 2}
    assert [item["sequence"] for item in journal["decisions"]] == [1, 2]
    assert {item["decision_id"] for item in journal["decisions"]} == {
        decision.decision_id for decision in decisions
    }


def test_gap_decision_rejects_action_not_allowed_for_gap(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    inventory = workspace.analyze()
    premise_gap = next(
        gap for gap in inventory.gaps if gap.kind.value == "UNCONNECTED_PREMISE"
    )

    with pytest.raises(DesignWorkspaceError, match="GAP_ACTION_NOT_ALLOWED"):
        workspace.record_gap_decision(
            premise_gap.gap_id,
            "CONFIRMED_VALID",
            actor="GIS-A",
            reason="This action belongs to component qualification only.",
        )


def test_existing_frozen_input_is_not_silently_replaced_after_source_change(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    workspace.analyze()
    with (job_dir / "gpkg" / "facts.gpkg").open("ab") as stream:
        stream.write(b"changed")

    with pytest.raises(DesignWorkspaceError, match="STALE_DESIGN_INPUT"):
        DesignWorkspace.open(job_dir).analyze()


def test_workspace_writes_idempotent_optimization_candidate_without_mutating_facts(
    job_dir,
):
    source = job_dir / "gpkg" / "facts.gpkg"
    before = _sha256(source)
    workspace = DesignWorkspace.open(job_dir)
    inventory = workspace.analyze()
    cable_gap = next(gap for gap in inventory.gaps if gap.kind.value == "SUSPECT_CABLE")

    first = workspace.generate_optimization_scenario([cable_gap.gap_id])
    second = DesignWorkspace.open(job_dir).generate_optimization_scenario(
        [cable_gap.gap_id]
    )
    candidate_package = load_candidate_package(
        workspace.scenarios_dir / first.scenario_id
    )

    assert first.to_record() == second.to_record()
    assert first.mode is DesignMode.UPGRADE_OPTIMIZATION
    assert candidate_package.scenarios[0].to_record() == first.to_record()
    assert first.candidate_objects[0].extensions["purpose"] == "INPUT_QUALIFICATION"
    assert candidate_package.manifest["scenarios"][0]["source_bindings"] == {
        "gap_decision_digest": first.metadata["gap_decision_digest"],
        "gap_decision_revision": first.metadata["gap_decision_revision"],
        "inventory_business_digest": first.metadata["inventory_business_digest"],
        "profile_digest": first.metadata["profile_digest"],
        "source_gpkg_sha256": first.metadata["source_gpkg_sha256"],
    }
    assert _sha256(source) == before


def _write_scoped_profile(path, source_digest, *, available_port_fields=None):
    payload = {
        "schema_version": "1.0",
        "name": "scoped-test",
        "rule_version": "DESIGN-GAPS-SCOPED-1",
        "source_scope": {
            "reviewed_drawing_sha256": source_digest,
            "review_status": "REVIEWED_FOR_DESIGN",
            "reviewed_decisions": ["SYNTHETIC_TEST_SCOPE"],
        },
    }
    if available_port_fields is not None:
        payload["capacity"] = {"available_port_fields": available_port_fields}
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def test_explicit_drawing_profile_must_match_conversion_source_hash(job_dir, tmp_path):
    profile_path = tmp_path / "wrong-drawing.yaml"
    _write_scoped_profile(profile_path, "C" * 64)

    with pytest.raises(DesignWorkspaceError, match="DESIGN_PROFILE_SCOPE_MISMATCH"):
        DesignWorkspace.open(job_dir, profile_path=profile_path).analyze()


def test_same_rule_version_profile_content_change_invalidates_frozen_workflow(
    job_dir, tmp_path
):
    profile_path = tmp_path / "scoped.yaml"
    _write_scoped_profile(profile_path, "B" * 64)
    workspace = DesignWorkspace.open(job_dir, profile_path=profile_path)
    inventory = workspace.analyze()
    original_digest = inventory.profile_digest
    _write_scoped_profile(
        profile_path,
        "B" * 64,
        available_port_fields=["DIFFERENT_AVAILABLE_PORT_FIELD"],
    )

    with pytest.raises(DesignWorkspaceError, match="STALE_DESIGN_INPUT|STALE_GAP_INVENTORY"):
        DesignWorkspace.open(
            job_dir, profile_path=profile_path
        ).generate_optimization_scenario([
            next(
                gap.gap_id
                for gap in inventory.gaps
                if gap.kind.value == "SUSPECT_CABLE"
            )
        ])

    assert len(original_digest) == 64


def test_review_session_rejects_scenario_after_qualification_journal_changes(job_dir):
    workspace = DesignWorkspace.open(job_dir)
    inventory = workspace.analyze()
    cable_gap = next(
        gap for gap in inventory.gaps if gap.kind.value == "SUSPECT_CABLE"
    )
    scenario = workspace.generate_optimization_scenario([cable_gap.gap_id])

    session = workspace.open_review_session(scenario.scenario_id)
    assert session.summary()["candidate"] == 1
    workspace.record_gap_decision(
        cable_gap.gap_id,
        "CONFIRMED_VALID",
        actor="GIS-A",
        reason="Source drawing and topology ledger checked.",
    )

    with pytest.raises(DesignWorkspaceError, match="STALE_SCENARIO"):
        DesignWorkspace.open(job_dir).open_review_session(scenario.scenario_id)


def test_review_session_rejects_unsafe_scenario_id(job_dir):
    with pytest.raises(DesignWorkspaceError, match="SCENARIO_ID_INVALID"):
        DesignWorkspace.open(job_dir).open_review_session("../escape")
