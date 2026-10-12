from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import write_engineering_workspace
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.models import ConstraintResult, ConstraintStatus, Scenario
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from tests.design.test_candidate_evidence import (
    CONFIG,
    NOW,
    eja02_reuse_scenario,
)
from tests.design.workspace_source_fixture import create_bound_public_source

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = PROJECT_ROOT / "config" / "design" / "eja02_candidate_scoring_v1.yaml"


def _adapter_api():
    try:
        from qgis_plugin.cad2gis_design.engineering_adapter import (
            EngineeringWorkspaceSession,
        )
    except ModuleNotFoundError:
        pytest.fail("Task 5 QGIS-free engineering adapter is not implemented")
    return EngineeringWorkspaceSession


@pytest.fixture(scope="module")
def eja02_design():
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    options = build_engineering_options(
        result, load_candidate_scoring_policy(POLICY_PATH)
    )
    shared = set.intersection(
        *(
            {candidate.candidate_id for candidate in item.scenario.candidate_objects}
            for item in options
        )
    )
    selected = set(sorted(shared)[:3])
    prepared = []
    for artifacts in options:
        scenario = Scenario.from_record(artifacts.scenario.to_record())
        scenario.candidate_objects = [
            item for item in scenario.candidate_objects if item.candidate_id in selected
        ]
        scenario.candidate_relations = [
            item
            for item in scenario.candidate_relations
            if item.source_object_id in selected
        ]
        for index, candidate in enumerate(scenario.candidate_objects):
            candidate.source_objects = [f"QGIS-FIXTURE:{index}"]
            candidate.constraint_results = [
                ConstraintResult(
                    rule_id="QGIS-FIXTURE-GATE",
                    status=ConstraintStatus.PASS,
                    hard_constraint=True,
                )
            ]
        prepared.append(replace(artifacts, scenario=scenario))
    return result, tuple(prepared)


def _workspace(
    tmp_path: Path,
    eja02_design,
    name: str,
    *,
    output_crs: str | None = "EPSG:4326",
    missing_geometry: bool = False,
) -> Path:
    result, options = eja02_design
    if missing_geometry:
        first = options[0]
        scenario = Scenario.from_record(first.scenario.to_record())
        candidate = scenario.candidate_objects[0]
        candidate.original_geometry = None
        candidate.proposed_geometry = None
        candidate.attributes["geometry_status"] = "GEOMETRY_UNAVAILABLE"
        options = (replace(first, scenario=scenario), *options[1:])
    result, source = create_bound_public_source(
        result, tmp_path / f"{name}_source.gpkg"
    )
    return write_engineering_workspace(
        result,
        options,
        source,
        tmp_path / name,
        output_crs=output_crs,
        generated_at=datetime(2026, 10, 12, 11, 0, tzinfo=timezone.utc),
    ).path


def test_adapter_exposes_deep_copied_workbench_views_and_stable_layer_specs(
    tmp_path: Path, eja02_design
) -> None:
    session_type = _adapter_api()
    session = session_type()
    workspace = _workspace(tmp_path, eja02_design, "views")
    assert session.load(workspace)

    overview = session.overview()
    assert overview["project_id"] == "EJA02-MRJ02"
    assert overview["publication_status"] == "NOT_PUBLISHED"
    assert overview["construction_grade"] is False
    assert overview["source_read_only"] is True
    options = session.options()
    assert len(options) == 3
    assert all("score" in item and "unavailable_codes" in item for item in options)
    first_option, second_option = options[0]["option_key"], options[1]["option_key"]
    session.select_option(first_option)
    first_specs = session.layer_specs()
    source_spec = next(item for item in first_specs if item["role"] == "SOURCE_FACTS")
    assert source_spec["layer_name"] == "IMB"
    session.select_option(second_option)
    second_specs = session.layer_specs()
    assert [item for item in first_specs if item["role"] == "SOURCE_FACTS"] == [
        item for item in second_specs if item["role"] == "SOURCE_FACTS"
    ]
    assert len([item for item in first_specs if item["role"] == "SOURCE_FACTS"]) == 1
    assert {
        item["subset_filter"] for item in first_specs if item["role"] == "CANDIDATE"
    } != {
        item["subset_filter"] for item in second_specs if item["role"] == "CANDIDATE"
    }

    candidates = session.candidates()
    assert candidates
    assert all(item["option_key"] == second_option for item in candidates)
    selected = session.select_candidate(candidates[0]["candidate_id"])
    assert selected["candidate_key"] == {
        "option_key": second_option,
        "candidate_id": candidates[0]["candidate_id"],
    }
    assert set(selected["evidence_groups"]) == {
        "SOURCE_FACT",
        "RULE_DERIVATION",
        "DESIGN_ASSUMPTION",
        "UNKNOWN_OR_CONFIRM",
    }
    assert "MODIFY" not in selected["actions"]
    selected["candidate"]["attributes"]["tamper"] = True
    assert "tamper" not in session.payload()["candidate"]["attributes"]

    assignments = session.premise_assignments()
    assert assignments
    first_assignment = assignments[0]
    assert session.premise_assignments(first_assignment["premise_id"]) == [
        first_assignment
    ]


def test_adapter_delegates_review_undo_and_draft_commands(
    tmp_path: Path, eja02_design
) -> None:
    session = _adapter_api()()
    workspace = _workspace(tmp_path, eja02_design, "commands")
    session.load(workspace)
    option_key = session.options()[0]["option_key"]
    session.select_option(option_key)
    candidate_id = session.candidates()[0]["candidate_id"]
    session.select_candidate(candidate_id)

    preview = session.preview_action(
        "ACCEPT", actor="designer-a", reason="Checked in QGIS-free adapter test."
    )
    assert session.has_pending_preview is True
    applied = session.apply_action(preview)
    assert applied["revision_after"] == 1
    assert session.has_pending_preview is False
    undone = session.undo(
        actor="designer-a", reason="Undo the adapter test decision."
    )
    assert undone["undo_of"] == applied["decision_id"]

    accepted = session.apply_action(
        session.preview_action(
            "ACCEPT", actor="designer-a", reason="Accept for draft export."
        )
    )
    assert accepted["action"] == "ACCEPT"
    draft = session.create_draft((candidate_id,), actor="designer-a")
    assert draft["publication_status"] == "NOT_PUBLISHED"
    assert draft["selected_candidate_ids"] == [candidate_id]
    assert Path(draft["draft_path"]).is_dir()


def test_bad_reload_cancel_and_close_preserve_old_session_and_pending_preview(
    tmp_path: Path, eja02_design
) -> None:
    session = _adapter_api()()
    first = _workspace(tmp_path, eja02_design, "first")
    second = _workspace(tmp_path, eja02_design, "second")
    session.load(first)
    option_key = session.options()[0]["option_key"]
    session.select_option(option_key)
    session.select_candidate(session.candidates()[0]["candidate_id"])
    session.preview_action(
        "REJECT", actor="designer-a", reason="Keep this pending preview."
    )
    before = session.payload()

    with pytest.raises(Exception):
        session.load(tmp_path / "missing", confirm_discard=lambda: True)
    assert session.payload() == before
    assert not session.load(second, confirm_discard=lambda: False)
    assert not session.close(confirm_discard=lambda: False)
    assert session.payload() == before
    assert session.close(confirm_discard=lambda: True)
    assert session.loaded is False


@pytest.mark.parametrize(
    ("output_crs", "missing_geometry"),
    [(None, False), ("EPSG:4326", True)],
)
def test_map_permission_keeps_text_payload_when_crs_or_geometry_is_unavailable(
    tmp_path: Path, eja02_design, output_crs: str | None, missing_geometry: bool
) -> None:
    session = _adapter_api()()
    workspace = _workspace(
        tmp_path,
        eja02_design,
        f"map_{'unknown' if output_crs is None else 'known'}_{missing_geometry}",
        output_crs=output_crs,
        missing_geometry=missing_geometry,
    )
    session.load(workspace)
    option_key = session.options()[0]["option_key"]
    session.select_option(option_key)
    candidate = session.candidates()[0]
    session.select_candidate(candidate["candidate_id"])
    payload = session.payload()

    assert payload["candidate"]
    assert payload["map_allowed"] is False
    assert payload["map_block_reason"] in {
        "WORKSPACE_CRS_UNAVAILABLE",
        "GEOMETRY_UNAVAILABLE",
    }


def test_engineering_adapter_has_no_qgis_or_qt_imports() -> None:
    from qgis_plugin.cad2gis_design import engineering_adapter

    source = inspect.getsource(engineering_adapter)
    assert "from qgis" not in source
    assert "PyQt" not in source

