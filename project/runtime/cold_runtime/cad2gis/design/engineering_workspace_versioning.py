"""Immutable, content-addressed draft versions from accepted review candidates."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

from .engineering_workspace import load_engineering_workspace
from .engineering_workspace_gpkg import (
    verify_engineering_preview_gpkg,
    write_engineering_preview_gpkg,
)
from .engineering_workspace_review import EngineeringReviewSession
from .models import ConstraintStatus, DesignStatus, Scenario
from .review import ReviewError

_DRAFT_SCHEMA_VERSION = "1.0"


def _json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest().upper()


def _fingerprint(path: Path) -> dict[str, object]:
    payload = path.read_bytes()
    return {
        "sha256": hashlib.sha256(payload).hexdigest().upper(),
        "size": len(payload),
    }


def _write_json(path: Path, value: object) -> None:
    path.write_text(_json(value), encoding="utf-8")


def _read_json(path: Path) -> dict[str, object]:
    if path.is_symlink() or not path.is_file():
        raise ReviewError("Draft file is unsafe", code="DRAFT_PATH_UNSAFE")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ReviewError("Draft JSON is invalid", code="DRAFT_JSON_INVALID") from exc
    if not isinstance(value, dict):
        raise ReviewError("Draft JSON is invalid", code="DRAFT_JSON_INVALID")
    return value


@dataclass(frozen=True)
class EngineeringDraftVersion:
    path: Path
    version_id: str
    workspace_id: str
    workspace_business_digest: str
    option_key: str
    selected_candidate_ids: tuple[str, ...]
    manifest: Mapping[str, object]
    approved_candidates: Mapping[str, object]


def _selected_candidates(
    session: EngineeringReviewSession,
    selected_candidate_ids: Sequence[str],
) -> tuple[str, Scenario, list[object]]:
    summary = session.summary()
    option_key = summary.get("selected_option_key")
    if not isinstance(option_key, str) or not option_key:
        raise ReviewError("Select an option first", code="DRAFT_OPTION_REQUIRED")
    if (
        isinstance(selected_candidate_ids, (str, bytes))
        or not isinstance(selected_candidate_ids, Sequence)
        or not selected_candidate_ids
    ):
        raise ReviewError(
            "Select at least one candidate", code="DRAFT_CANDIDATE_SELECTION_INVALID"
        )
    normalized = tuple(str(value).strip() for value in selected_candidate_ids)
    if any(not value for value in normalized) or len(normalized) != len(
        set(normalized)
    ):
        raise ReviewError(
            "Candidate selection is invalid", code="DRAFT_CANDIDATE_SELECTION_INVALID"
        )
    scenario = session.scenario(option_key)
    candidate_by_id = {
        candidate.candidate_id: candidate
        for candidate in [*scenario.candidate_objects, *scenario.candidate_relations]
    }
    if not set(normalized) <= set(candidate_by_id):
        raise ReviewError(
            "Candidate does not belong to the selected option",
            code="DRAFT_CANDIDATE_SCOPE_MISMATCH",
        )
    selected = [candidate_by_id[candidate_id] for candidate_id in normalized]
    for candidate in selected:
        if candidate.design_status is not DesignStatus.APPROVED:
            raise ReviewError(
                "DRAFT_CANDIDATE_NOT_ACCEPTED",
                code="DRAFT_CANDIDATE_NOT_ACCEPTED",
                candidate_id=candidate.candidate_id,
            )
        if any(
            constraint.hard_constraint
            and constraint.status
            in {
                ConstraintStatus.FAIL,
                ConstraintStatus.UNVERIFIABLE,
                ConstraintStatus.ERROR,
            }
            for constraint in candidate.constraint_results
        ):
            raise ReviewError(
                "DRAFT_CANDIDATE_HARD_BLOCKED",
                code="DRAFT_CANDIDATE_HARD_BLOCKED",
                candidate_id=candidate.candidate_id,
            )
    return option_key, scenario, selected


def _validate_evidence_binding(
    session: EngineeringReviewSession, option_key: str, scenario: Scenario
) -> None:
    option = next(
        item for item in session.workspace.options if item.option_key == option_key
    )
    expected = {
        "candidate_package_digest": option.candidate_package.get("package_digest"),
        "engineering_snapshot_digest": option.engineering_snapshot.get(
            "snapshot_digest"
        ),
        "scorecard_digest": option.scorecard.get("scorecard_digest"),
    }
    if any(scenario.metadata.get(key) != value for key, value in expected.items()):
        raise ReviewError(
            "DRAFT_EVIDENCE_BINDING_STALE",
            code="DRAFT_EVIDENCE_BINDING_STALE",
        )
    if scenario.input_version != session.workspace.manifest.get(
        "public_digest"
    ) or scenario.rule_version != option.scorecard.get("policy_digest"):
        raise ReviewError(
            "DRAFT_EVIDENCE_BINDING_STALE",
            code="DRAFT_EVIDENCE_BINDING_STALE",
        )


def _subset_scenario(scenario: Scenario, selected_candidate_ids: set[str]) -> Scenario:
    record = scenario.to_record()
    record["candidate_objects"] = [
        candidate
        for candidate in record["candidate_objects"]
        if candidate["candidate_id"] in selected_candidate_ids
    ]
    record["candidate_relations"] = [
        candidate
        for candidate in record["candidate_relations"]
        if candidate["candidate_id"] in selected_candidate_ids
    ]
    record["metadata"] = {
        **record["metadata"],
        "publication_status": "NOT_PUBLISHED",
        "construction_grade": False,
        "draft_candidate_subset": sorted(selected_candidate_ids),
    }
    return Scenario.from_record(record)


def prepare_engineering_draft(
    session: EngineeringReviewSession,
    selected_candidate_ids: Sequence[str],
    *,
    actor: str,
    scene_package: Path | None = None,
) -> dict[str, object]:
    """Derive the exact draft identity without creating files or repairing caches."""
    if not isinstance(session, EngineeringReviewSession):
        raise ReviewError("Draft session is invalid", code="DRAFT_SESSION_INVALID")
    if not isinstance(actor, str) or not actor.strip():
        raise ReviewError("DRAFT_ACTOR_REQUIRED", code="DRAFT_ACTOR_REQUIRED")
    option_key, scenario, selected = _selected_candidates(
        session, selected_candidate_ids
    )
    _validate_evidence_binding(session, option_key, scenario)
    selected_ids = tuple(sorted(candidate.candidate_id for candidate in selected))
    subset = _subset_scenario(scenario, set(selected_ids))
    content_basis = {
        "workspace_id": session.workspace.workspace_id,
        "workspace_business_digest": session.workspace.business_digest,
        "option_key": option_key,
        "review_journal_digest": str(session.summary()["journal_digest"]),
        "actor": actor.strip(),
        "output_crs": session.workspace.output_crs,
        "selected_candidate_ids": list(selected_ids),
        "candidate_records": [
            candidate.to_record()
            for candidate in sorted(selected, key=lambda item: item.candidate_id)
        ],
        "scenario": subset.to_record(),
        "publication_status": "NOT_PUBLISHED",
        "construction_grade": False,
    }
    if scene_package is not None:
        from .engineering_draft_scene import scene_basis

        content_basis["context_scene"] = scene_basis(scene_package, session.workspace.output_crs)
    content_digest = _digest(content_basis)
    return {
        "content_basis": content_basis,
        "content_digest": content_digest,
        "version_id": f"DRAFT-{content_digest[:20]}",
    }


def create_engineering_draft(
    session: EngineeringReviewSession,
    selected_candidate_ids: Sequence[str],
    *,
    actor: str,
    scene_package: Path | None = None,
) -> EngineeringDraftVersion:
    """Create or verify one immutable draft directory for accepted candidates."""

    if not isinstance(session, EngineeringReviewSession):
        raise ReviewError("Draft session is invalid", code="DRAFT_SESSION_INVALID")
    if not session.workspace.writable:
        raise ReviewError(
            "Draft session is read-only", code="REVIEW_WORKSPACE_READ_ONLY"
        )
    if not isinstance(actor, str) or not actor.strip():
        raise ReviewError("DRAFT_ACTOR_REQUIRED", code="DRAFT_ACTOR_REQUIRED")
    try:
        current_workspace = load_engineering_workspace(
            session.workspace.path, writable=True
        )
    except Exception as exc:
        raise ReviewError(
            "Draft workspace is invalid", code="DRAFT_WORKSPACE_CONFLICT"
        ) from exc
    if (
        current_workspace.workspace_id != session.workspace.workspace_id
        or current_workspace.business_digest != session.workspace.business_digest
    ):
        raise ReviewError(
            "Draft workspace identity changed", code="DRAFT_WORKSPACE_CONFLICT"
        )
    plan = prepare_engineering_draft(session, selected_candidate_ids, actor=actor,
                                     scene_package=scene_package)
    content_basis = plan["content_basis"]
    option_key = content_basis["option_key"]
    selected_ids = tuple(content_basis["selected_candidate_ids"])
    subset = Scenario.from_record(content_basis["scenario"])
    journal_digest = content_basis["review_journal_digest"]
    content_digest, version_id = plan["content_digest"], plan["version_id"]
    versions_root = session.workspace.path / "versions"
    destination = versions_root / version_id
    if destination.exists() or destination.is_symlink():
        existing = load_engineering_draft(destination)
        if existing.manifest.get("content_digest") != content_digest:
            raise ReviewError(
                "Existing draft identity conflicts", code="DRAFT_VERSION_CONFLICT"
            )
        session.save_review_state()
        return existing

    approved_payload = {
        "schema_version": _DRAFT_SCHEMA_VERSION,
        **content_basis,
    }
    versions_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".draft-", dir=versions_root) as temporary:
        staging = Path(temporary) / version_id
        staging.mkdir()
        approved_path = staging / "approved_candidates.json"
        preview_path = staging / "draft_preview.gpkg"
        _write_json(approved_path, approved_payload)
        write_engineering_preview_gpkg(
            preview_path,
            (subset,),
            {},
            session.workspace.output_crs,
            generated_at="1970-01-01T00:00:00+00:00",
        )
        files = {
            "approved_candidates.json": _fingerprint(approved_path),
            "draft_preview.gpkg": _fingerprint(preview_path),
        }
        if scene_package is not None:
            from .engineering_draft_scene import copy_scene

            copy_scene(scene_package, staging / "context", content_basis["context_scene"],
                       session.workspace.output_crs)
            files.update({"context/" + name: _fingerprint(staging / "context" / name)
                          for name in content_basis["context_scene"]["files"]})
        manifest = {
            "schema_version": _DRAFT_SCHEMA_VERSION,
            "version_id": version_id,
            "workspace_id": session.workspace.workspace_id,
            "workspace_business_digest": session.workspace.business_digest,
            "option_key": option_key,
            "selected_candidate_ids": list(selected_ids),
            "actor": actor.strip(),
            "output_crs": session.workspace.output_crs,
            "review_journal_digest": journal_digest,
            "content_digest": content_digest,
            "publication_status": "NOT_PUBLISHED",
            "construction_grade": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": files,
        }
        _write_json(staging / "version_manifest.json", manifest)
        load_engineering_draft(staging)
        if destination.exists() or destination.is_symlink():
            raise ReviewError(
                "Draft destination already exists", code="DRAFT_VERSION_CONFLICT"
            )
        staging.rename(destination)
    draft = load_engineering_draft(destination)
    session.save_review_state()
    return draft


def load_engineering_draft(path: str | Path) -> EngineeringDraftVersion:
    root_input = Path(path).absolute()
    if root_input.is_symlink():
        raise ReviewError("Draft path is unsafe", code="DRAFT_PATH_UNSAFE")
    try:
        root = root_input.resolve(strict=True)
    except OSError as exc:
        raise ReviewError("Draft path is missing", code="DRAFT_PATH_UNSAFE") from exc
    manifest = _read_json(root / "version_manifest.json")
    if (
        manifest.get("schema_version") != _DRAFT_SCHEMA_VERSION
        or manifest.get("publication_status") != "NOT_PUBLISHED"
        or manifest.get("construction_grade") is not False
    ):
        raise ReviewError("Draft manifest is invalid", code="DRAFT_MANIFEST_INVALID")
    approved = _read_json(root / "approved_candidates.json")
    expected_files = {
        "approved_candidates.json",
        "draft_preview.gpkg",
    }
    if "context_scene" in approved:
        from .engineering_draft_scene import verify_scene

        verify_scene(root, approved["context_scene"], approved.get("output_crs"))
        expected_files |= {"context/" + name for name in approved["context_scene"]["files"]}
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != expected_files:
        raise ReviewError("Draft manifest is invalid", code="DRAFT_MANIFEST_INVALID")
    for name, expected in files.items():
        payload = root / name
        if (
            payload.is_symlink()
            or not payload.is_file()
            or _fingerprint(payload) != expected
        ):
            raise ReviewError(
                "DRAFT_FILE_FINGERPRINT_MISMATCH",
                code="DRAFT_FILE_FINGERPRINT_MISMATCH",
            )
    scenario_record = approved.get("scenario")
    try:
        scenario = Scenario.from_record(scenario_record)
    except (TypeError, ValueError, KeyError) as exc:
        raise ReviewError(
            "Draft domain record is invalid", code="DRAFT_DOMAIN_RECORD_INVALID"
        ) from exc
    content_basis = {
        key: approved[key]
        for key in (
            "workspace_id",
            "workspace_business_digest",
            "option_key",
            "review_journal_digest",
            "actor",
            "output_crs",
            "selected_candidate_ids",
            "candidate_records",
            "scenario",
            "publication_status",
            "construction_grade",
        )
    }
    if "context_scene" in approved:
        content_basis["context_scene"] = approved["context_scene"]
    content_digest = _digest(content_basis)
    version_id = f"DRAFT-{content_digest[:20]}"
    selected_ids = approved.get("selected_candidate_ids")
    candidate_records = approved.get("candidate_records")
    if (
        not isinstance(selected_ids, list)
        or not isinstance(candidate_records, list)
        or not all(isinstance(item, dict) for item in candidate_records)
        or sorted(str(item.get("candidate_id", "")) for item in candidate_records)
        != sorted(selected_ids)
        or sorted(
            candidate.candidate_id
            for candidate in [
                *scenario.candidate_objects,
                *scenario.candidate_relations,
            ]
        )
        != sorted(selected_ids)
    ):
        raise ReviewError(
            "Draft candidate subset mismatch", code="DRAFT_DOMAIN_RECORD_INVALID"
        )
    if (
        manifest.get("content_digest") != content_digest
        or manifest.get("version_id") != version_id
        or root.name != version_id
        or any(
            manifest.get(field) != approved.get(field)
            for field in (
                "workspace_id",
                "workspace_business_digest",
                "option_key",
                "review_journal_digest",
                "actor",
                "selected_candidate_ids",
                "output_crs",
                "publication_status",
                "construction_grade",
            )
        )
    ):
        raise ReviewError("Draft digest mismatch", code="DRAFT_DIGEST_MISMATCH")
    try:
        verify_engineering_preview_gpkg(
            root / "draft_preview.gpkg", (scenario,), approved.get("output_crs")
        )
    except (TypeError, ValueError) as exc:
        raise ReviewError(
            "Draft GeoPackage cross-check failed",
            code="DRAFT_GPKG_CROSSCHECK_FAILED",
        ) from exc
    return EngineeringDraftVersion(
        path=root,
        version_id=version_id,
        workspace_id=str(manifest["workspace_id"]),
        workspace_business_digest=str(manifest["workspace_business_digest"]),
        option_key=str(manifest["option_key"]),
        selected_candidate_ids=tuple(manifest["selected_candidate_ids"]),
        manifest=MappingProxyType(manifest),
        approved_candidates=MappingProxyType(approved),
    )
