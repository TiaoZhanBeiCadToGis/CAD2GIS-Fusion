from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import write_engineering_workspace
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from cad2gis.design.models import ConstraintResult, ConstraintStatus, Scenario
from cad2gis.design.review import ReviewError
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


def _versioning_api():
    try:
        from cad2gis.design.engineering_workspace_versioning import (
            EngineeringDraftVersion,
            create_engineering_draft,
            load_engineering_draft,
        )
    except ModuleNotFoundError:
        pytest.fail("Task 4 engineering draft versioning is not implemented")
    return EngineeringDraftVersion, create_engineering_draft, load_engineering_draft


@pytest.fixture(scope="module")
def eja02_design():
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    options = build_engineering_options(
        result, load_candidate_scoring_policy(POLICY_PATH)
    )
    shared_ids = set.intersection(
        *(
            {candidate.candidate_id for candidate in item.scenario.candidate_objects}
            for item in options
        )
    )
    selected = set(sorted(shared_ids)[:4])
    prepared = []
    for artifacts in options:
        scenario = Scenario.from_record(artifacts.scenario.to_record())
        scenario.candidate_objects = [
            candidate
            for candidate in scenario.candidate_objects
            if candidate.candidate_id in selected
        ]
        scenario.candidate_relations = []
        for index, candidate in enumerate(scenario.candidate_objects):
            candidate.source_objects = [f"VERSION-FIXTURE:{index}"]
            candidate.constraint_results = [
                ConstraintResult(
                    rule_id="VERSION-FIXTURE-GATE",
                    status=ConstraintStatus.PASS,
                    hard_constraint=True,
                )
            ]
        prepared.append(replace(artifacts, scenario=scenario))
    return result, tuple(prepared)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _workspace(tmp_path: Path, eja02_design, *, stale_score: bool = False) -> Path:
    result, options = eja02_design
    if stale_score:
        first = options[0]
        scenario = Scenario.from_record(first.scenario.to_record())
        scenario.metadata["scorecard_digest"] = "0" * 64
        options = (replace(first, scenario=scenario), *options[1:])
    result, source = create_bound_public_source(result, tmp_path / "source.gpkg")
    return write_engineering_workspace(
        result,
        options,
        source,
        tmp_path / "workspace",
        output_crs="EPSG:4326",
        generated_at=datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc),
    ).path


def _apply(session, option_key: str, candidate_id: str, action: str):
    kwargs = {}
    if action == "NEEDS_INFORMATION":
        kwargs = {
            "missing_information": ("PERMIT_INPUT",),
            "responsible_role": "SURVEY_TEAM",
        }
    return session.apply_decision(
        session.preview_decision(
            option_key,
            candidate_id,
            action,
            actor="designer-a",
            reason=f"{action} for immutable draft test.",
            **kwargs,
        )
    )


def test_draft_acceptance_gate_rejects_other_states_scope_and_empty_actor(
    tmp_path: Path, eja02_design
) -> None:
    _, create_draft, _ = _versioning_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(workspace)
    first_option, second_option = session.options()[:2]
    candidate_ids = [
        candidate.candidate_id
        for candidate in session.scenario(first_option).candidate_objects
    ]
    accepted, rejected, needs_information, unreviewed = candidate_ids
    _apply(session, first_option, accepted, "ACCEPT")
    _apply(session, first_option, rejected, "REJECT")
    _apply(session, first_option, needs_information, "NEEDS_INFORMATION")

    for candidate_id in (rejected, needs_information, unreviewed):
        with pytest.raises(ReviewError, match="DRAFT_CANDIDATE_NOT_ACCEPTED"):
            create_draft(session, (candidate_id,), actor="designer-a")
    with pytest.raises(ReviewError, match="DRAFT_ACTOR_REQUIRED"):
        create_draft(session, (accepted,), actor="")
    with pytest.raises(ReviewError, match="DRAFT_CANDIDATE_NOT_ACCEPTED"):
        session.select_option(second_option)
        create_draft(session, (accepted,), actor="designer-a")


def test_draft_rejects_stale_score_binding(tmp_path: Path, eja02_design) -> None:
    _, create_draft, _ = _versioning_api()
    workspace = _workspace(tmp_path, eja02_design, stale_score=True)
    session = EngineeringReviewSession.open(workspace)
    option_key = session.options()[0]
    session.select_option(option_key)
    candidate_id = session.scenario(option_key).candidate_objects[0].candidate_id
    _apply(session, option_key, candidate_id, "ACCEPT")

    with pytest.raises(ReviewError, match="DRAFT_EVIDENCE_BINDING_STALE"):
        create_draft(session, (candidate_id,), actor="designer-a")


def test_real_eja_logical_assignment_can_enter_nonconstruction_draft(
    tmp_path: Path,
) -> None:
    _, create_draft, _ = _versioning_api()
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    options = build_engineering_options(
        result, load_candidate_scoring_policy(POLICY_PATH)
    )
    result, source = create_bound_public_source(
        result, tmp_path / "real_eja_public_source.gpkg"
    )
    workspace = write_engineering_workspace(
        result,
        options,
        source,
        tmp_path / "real_eja_workspace",
        output_crs="EPSG:4326",
        generated_at=datetime(2026, 10, 12, 10, 0, tzinfo=timezone.utc),
    ).path
    session = EngineeringReviewSession.open(workspace)
    option_key = session.options()[0]
    session.select_option(option_key)
    relation = session.scenario(option_key).candidate_relations[0]

    assert next(
        item for item in session.workspace.options if item.option_key == option_key
    ).scorecard["engineering_eligible"] is False
    assert not any(
        constraint.hard_constraint
        and constraint.status
        in {
            ConstraintStatus.FAIL,
            ConstraintStatus.UNVERIFIABLE,
            ConstraintStatus.ERROR,
        }
        for constraint in relation.constraint_results
    )
    _apply(session, option_key, relation.candidate_id, "ACCEPT")
    draft = create_draft(session, (relation.candidate_id,), actor="designer-a")

    assert draft.selected_candidate_ids == (relation.candidate_id,)
    assert draft.manifest["publication_status"] == "NOT_PUBLISHED"
    assert draft.manifest["construction_grade"] is False


def test_draft_is_content_addressed_immutable_and_preserves_workspace_files(
    tmp_path: Path, eja02_design
) -> None:
    draft_type, create_draft, load_draft = _versioning_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(workspace)
    option_key = session.options()[0]
    session.select_option(option_key)
    first, second = [
        candidate.candidate_id
        for candidate in session.scenario(option_key).candidate_objects[:2]
    ]
    _apply(session, option_key, first, "ACCEPT")
    source = workspace / "facts" / "source_facts.gpkg"
    candidates = workspace / "candidates" / "candidate_preview.gpkg"
    journal = workspace / "review" / "review_journal.jsonl"
    protected_before = {path: _sha(path) for path in (source, candidates, journal)}

    draft = create_draft(session, (first,), actor="designer-a")
    same = create_draft(session, (first,), actor="designer-a")

    assert isinstance(draft, draft_type)
    assert same.version_id == draft.version_id
    assert same.path == draft.path
    assert draft.manifest["publication_status"] == "NOT_PUBLISHED"
    assert draft.manifest["construction_grade"] is False
    assert draft.selected_candidate_ids == (first,)
    assert {
        "version_manifest.json",
        "approved_candidates.json",
        "draft_preview.gpkg",
    } == {path.name for path in draft.path.iterdir() if path.is_file()}
    assert {path: _sha(path) for path in protected_before} == protected_before
    assert load_draft(draft.path).version_id == draft.version_id

    _apply(session, option_key, second, "ACCEPT")
    expanded = create_draft(session, (first, second), actor="designer-a")
    assert expanded.version_id != draft.version_id
    assert draft.path.is_dir()
    assert json.loads(
        (draft.path / "approved_candidates.json").read_text(encoding="utf-8")
    )["selected_candidate_ids"] == [first]
    reopened = EngineeringReviewSession.open(workspace)
    assert reopened.summary()["workspace_state"] == "DRAFT_VERSIONED"


def test_draft_loader_detects_tampering(tmp_path: Path, eja02_design) -> None:
    _, create_draft, load_draft = _versioning_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(workspace)
    option_key = session.options()[0]
    session.select_option(option_key)
    candidate_id = session.scenario(option_key).candidate_objects[0].candidate_id
    _apply(session, option_key, candidate_id, "ACCEPT")
    draft = create_draft(session, (candidate_id,), actor="designer-a")
    payload = draft.path / "approved_candidates.json"
    payload.write_text(payload.read_text(encoding="utf-8") + " ", encoding="utf-8")

    with pytest.raises(ReviewError, match="DRAFT_FILE_FINGERPRINT_MISMATCH"):
        load_draft(draft.path)


@pytest.mark.parametrize(
    ("field", "tampered_value"),
    [
        ("workspace_id", "FW-TAMPERED"),
        ("workspace_business_digest", "0" * 64),
        ("option_key", "TAMPERED_OPTION"),
        ("review_journal_digest", "1" * 64),
        ("actor", "mallory"),
    ],
)
def test_draft_loader_rejects_manifest_identity_spoofing(
    tmp_path: Path, eja02_design, field: str, tampered_value: str
) -> None:
    _, create_draft, load_draft = _versioning_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(workspace)
    option_key = session.options()[0]
    session.select_option(option_key)
    candidate_id = session.scenario(option_key).candidate_objects[0].candidate_id
    _apply(session, option_key, candidate_id, "ACCEPT")
    draft = create_draft(session, (candidate_id,), actor="designer-a")
    manifest_path = draft.path / "version_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[field] = tampered_value
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ReviewError) as exc_info:
        load_draft(draft.path)
    assert exc_info.value.code == "DRAFT_DIGEST_MISMATCH"

