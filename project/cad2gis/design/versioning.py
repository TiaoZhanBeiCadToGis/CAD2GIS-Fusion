"""Create immutable draft design versions from reviewed candidate overlays."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from typing import Any

from .models import CandidateObject, CandidateRelation, DesignStatus, Scenario
from .session import PersistentReviewSession
from .writers import CandidatePackage, load_candidate_package, write_candidate_package


DESIGN_VERSION_SCHEMA_VERSION = "1.0"


class DesignVersionError(ValueError):
    """Approved selections cannot form a trustworthy immutable version."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = dict(context)
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True)
class DesignVersion:
    version_id: str
    path: Path
    manifest: dict[str, Any]


Candidate = CandidateObject | CandidateRelation

_CANDIDATE_PACKAGE_FILES = (
    "proposed_design.gpkg",
    "design_summary.json",
    "run_manifest.json",
)

_LEGACY_VERSION_MANIFEST_KEYS = {
    "schema_version",
    "version_id",
    "status",
    "publication_status",
    "created_at",
    "created_by",
    "source_gpkg_sha256",
    "candidate_package_identity",
    "approved_content_sha256",
    "review_journal_sha256",
    "input_versions",
    "rule_versions",
    "selected_candidate_ids",
    "included_candidate_ids",
    "files",
}
_AI_VERSION_KEYS = {"ai_run_ids", "model_digests", "knowledge_index_digests"}
_VERSION_MANIFEST_KEYS = _LEGACY_VERSION_MANIFEST_KEYS | _AI_VERSION_KEYS


def _ai_provenance(scenarios: Sequence[Scenario]) -> dict[str, list[str]]:
    run_ids: set[str] = set()
    model_digests: set[str] = set()
    index_digests: set[str] = set()
    for scenario in scenarios:
        for candidate in [*scenario.candidate_objects, *scenario.candidate_relations]:
            intent_id = candidate.attributes.get("AI_INTENT_ID")
            if not intent_id:
                continue
            if candidate.attributes.get("ACTUAL_MODEL_INFERENCE") is not True:
                raise DesignVersionError(
                    "AI_PROVENANCE_INVALID",
                    "AI-generated candidates require actual model inference",
                )
            values = {
                "ai_run_ids": candidate.attributes.get("AI_RUN_ID"),
                "model_digests": candidate.attributes.get("MODEL_DIGEST"),
                "knowledge_index_digests": candidate.attributes.get("KNOWLEDGE_INDEX_DIGEST"),
            }
            if any(not isinstance(value, str) or not value.strip() for value in values.values()):
                raise DesignVersionError(
                    "AI_PROVENANCE_INVALID", "AI candidate provenance is incomplete"
                )
            run_ids.add(values["ai_run_ids"].strip())
            model_digests.add(values["model_digests"].strip())
            index_digests.add(values["knowledge_index_digests"].strip())
    return {
        "ai_run_ids": sorted(run_ids),
        "model_digests": sorted(model_digests),
        "knowledge_index_digests": sorted(index_digests),
    }


def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _fingerprint(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise DesignVersionError("VERSION_FILE_INVALID", f"unsafe file: {path}")
    return {"sha256": _sha256_file(path), "size": path.stat().st_size}


def _same_path(first: Path, second: Path) -> bool:
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def _is_link_like(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def _assert_no_link_components(path: Path, *, code: str) -> None:
    current = path
    while True:
        if (current.exists() or current.is_symlink()) and _is_link_like(current):
            raise DesignVersionError(
                code, f"path contains a symlink or junction: {current}"
            )
        if current.parent == current:
            break
        current = current.parent


def _safe_output_root(
    value: str | Path,
    *,
    allowed_root: str | Path | None,
    create: bool,
) -> Path:
    root = Path(os.path.abspath(os.fspath(value)))
    _assert_no_link_components(root, code="OUTPUT_ROOT_UNSAFE")
    try:
        prospective_root = root.resolve(strict=False)
    except OSError as exc:
        raise DesignVersionError("OUTPUT_ROOT_UNSAFE", str(exc)) from exc
    if not _same_path(root, prospective_root):
        raise DesignVersionError(
            "OUTPUT_ROOT_UNSAFE", "output root resolves through a symlink or junction"
        )
    allowed_resolved: Path | None = None
    if allowed_root is not None:
        allowed = Path(os.path.abspath(os.fspath(allowed_root)))
        _assert_no_link_components(allowed, code="OUTPUT_ROOT_UNSAFE")
        try:
            allowed_resolved = allowed.resolve(strict=True)
            if not allowed.is_dir() or not _same_path(allowed, allowed_resolved):
                raise ValueError("allowed root resolves through a link")
            relative_root = prospective_root.relative_to(allowed_resolved)
            if not relative_root.parts:
                raise ValueError("output root must be a strict child")
        except (OSError, ValueError) as exc:
            raise DesignVersionError(
                "OUTPUT_ROOT_UNSAFE",
                "output root must be a strict child of the allowed job directory",
            ) from exc
    if root.exists() and not root.is_dir():
        raise DesignVersionError(
            "OUTPUT_ROOT_UNSAFE", "output root must be a directory"
        )
    if create:
        root.mkdir(parents=True, exist_ok=True)
    if not root.is_dir():
        raise DesignVersionError("OUTPUT_ROOT_UNSAFE", "output root does not exist")
    _assert_no_link_components(root, code="OUTPUT_ROOT_UNSAFE")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise DesignVersionError("OUTPUT_ROOT_UNSAFE", str(exc)) from exc
    if not _same_path(root, resolved):
        raise DesignVersionError(
            "OUTPUT_ROOT_UNSAFE", "output root resolves through a symlink or junction"
        )
    if allowed_resolved is not None:
        try:
            relative_root = resolved.relative_to(allowed_resolved)
            if not relative_root.parts:
                raise ValueError("output root must be a strict child")
        except ValueError as exc:
            raise DesignVersionError(
                "OUTPUT_ROOT_UNSAFE",
                "output root must be a strict child of the allowed job directory",
            ) from exc
    return resolved


def _copy_stable_file(
    source: Path,
    destination: Path,
    *,
    changed_code: str,
) -> dict[str, Any]:
    before = _fingerprint(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    frozen = _fingerprint(destination)
    after = _fingerprint(source)
    if before != frozen or before != after:
        raise DesignVersionError(
            changed_code, f"input changed while freezing: {source}"
        )
    return before


def _assert_live_inputs_unchanged(
    fingerprints: Mapping[Path, tuple[Mapping[str, Any], str]],
) -> None:
    for path, (expected, changed_code) in fingerprints.items():
        try:
            actual = _fingerprint(path)
        except (OSError, DesignVersionError) as exc:
            raise DesignVersionError(
                changed_code, f"version input changed: {path}"
            ) from exc
        if actual != expected:
            raise DesignVersionError(changed_code, f"version input changed: {path}")


def _guard_fingerprint(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise DesignVersionError(
            "REVIEW_CONTEXT_UNSAFE", f"context guard must not be a symlink: {path}"
        )
    if not path.exists():
        return {"kind": "ABSENT"}
    if path.is_file():
        return {"kind": "FILE", **_fingerprint(path)}
    if not path.is_dir() or not _same_path(path, path.resolve(strict=True)):
        raise DesignVersionError(
            "REVIEW_CONTEXT_UNSAFE", f"context guard is unsafe: {path}"
        )
    entries: list[dict[str, Any]] = []
    for child in sorted(
        path.rglob("*"), key=lambda item: item.relative_to(path).as_posix()
    ):
        relative = child.relative_to(path).as_posix()
        if child.is_symlink() or not _same_path(child, child.resolve(strict=True)):
            raise DesignVersionError(
                "REVIEW_CONTEXT_UNSAFE",
                f"context guard contains a symlink or junction: {child}",
            )
        if child.is_dir():
            entries.append({"path": relative, "kind": "DIRECTORY"})
        elif child.is_file():
            entries.append({"path": relative, "kind": "FILE", **_fingerprint(child)})
        else:
            raise DesignVersionError(
                "REVIEW_CONTEXT_UNSAFE", f"unsupported context entry: {child}"
            )
    return {"kind": "DIRECTORY", "entries": entries}


def _capture_version_guards(paths: Sequence[str | Path]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for value in paths:
        path = Path(os.path.abspath(os.fspath(value)))
        key = os.path.normcase(str(path))
        if key not in result:
            result[key] = _guard_fingerprint(path)
    return result


def _assert_version_guards(
    expected: Mapping[str, Mapping[str, Any]],
) -> None:
    try:
        actual = _capture_version_guards(list(expected))
    except (OSError, DesignVersionError) as exc:
        raise DesignVersionError(
            "REVIEW_CONTEXT_CHANGED", f"validated design context changed: {exc}"
        ) from exc
    if actual != {key: dict(value) for key, value in expected.items()}:
        raise DesignVersionError(
            "REVIEW_CONTEXT_CHANGED",
            "profile, gap decisions, inventory, or frozen evidence changed",
        )


def _canonical_digest(value: Any, prefix: str = "") -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return prefix + hashlib.sha256(encoded).hexdigest().upper()


def _selected_ids(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise DesignVersionError(
            "SELECTION_INVALID", "selected_candidate_ids must be a sequence"
        )
    normalized = tuple(values)
    if not normalized or any(
        not isinstance(item, str) or not item.strip() for item in normalized
    ):
        raise DesignVersionError(
            "SELECTION_INVALID", "selected_candidate_ids must contain non-empty IDs"
        )
    if len(normalized) != len(set(normalized)):
        raise DesignVersionError(
            "SELECTION_INVALID", "selected_candidate_ids must not contain duplicates"
        )
    return tuple(sorted(normalized))


def _candidate_index(scenarios: Sequence[Scenario]) -> dict[str, Candidate]:
    result: dict[str, Candidate] = {}
    for scenario in scenarios:
        for candidate in [*scenario.candidate_objects, *scenario.candidate_relations]:
            if candidate.candidate_id in result:
                raise DesignVersionError(
                    "CANDIDATE_ID_AMBIGUOUS",
                    "candidate IDs must be unique across a version source package",
                    candidate_id=candidate.candidate_id,
                )
            result[candidate.candidate_id] = candidate
    return result


def _dependency_ids(candidate: Candidate, known_ids: set[str]) -> set[str]:
    references = set(candidate.source_objects)
    if isinstance(candidate, CandidateRelation):
        references.update((candidate.source_object_id, candidate.target_object_id))
    references.discard(candidate.candidate_id)
    return references & known_ids


def _approved_audit_ids(
    session: PersistentReviewSession, scenarios: Sequence[Scenario]
) -> set[str]:
    result: set[str] = set()
    for scenario in scenarios:
        for transaction in session.history(scenario.scenario_id):
            if transaction.get("action") == "ACCEPT":
                candidate_id = transaction.get("candidate_id")
                if isinstance(candidate_id, str):
                    result.add(candidate_id)
    return result


def _approved_dependency_closure(
    session: PersistentReviewSession,
    selected: tuple[str, ...],
) -> tuple[list[Scenario], tuple[str, ...]]:
    scenarios = session.scenarios()
    candidates = _candidate_index(scenarios)
    unknown = sorted(set(selected) - set(candidates))
    if unknown:
        raise DesignVersionError(
            "CANDIDATE_NOT_FOUND", f"unknown candidate IDs: {unknown}"
        )
    closure = set(selected)
    pending = deque(selected)
    while pending:
        for dependency in sorted(
            _dependency_ids(candidates[pending.popleft()], set(candidates))
        ):
            if dependency not in closure:
                closure.add(dependency)
                pending.append(dependency)
    audited = _approved_audit_ids(session, scenarios)
    not_approved = sorted(
        candidate_id
        for candidate_id in closure
        if candidates[candidate_id].design_status is not DesignStatus.APPROVED
        or candidate_id not in audited
    )
    if not_approved:
        raise DesignVersionError(
            "DEPENDENCY_NOT_APPROVED",
            f"selected candidates and every dependency must be APPROVED: {not_approved}",
        )
    _validate_resource_budgets([candidates[item] for item in sorted(closure)])
    return scenarios, tuple(sorted(closure))


def _validate_resource_budgets(candidates: Sequence[Candidate]) -> None:
    groups: defaultdict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for candidate in candidates:
        budget = candidate.extensions.get("resource_budget")
        if budget is None:
            continue
        if not isinstance(budget, Mapping):
            raise DesignVersionError(
                "RESOURCE_BUDGET_INVALID", "resource budget is invalid"
            )
        resource_type = budget.get("resource_type")
        resource_id = budget.get("resource_id")
        available = budget.get("available_units")
        units = budget.get("units_per_candidate")
        if (
            not isinstance(resource_type, str)
            or not resource_type.strip()
            or not isinstance(resource_id, str)
            or not resource_id.strip()
            or isinstance(available, bool)
            or not isinstance(available, int)
            or available < 0
            or isinstance(units, bool)
            or not isinstance(units, int)
            or units < 1
        ):
            raise DesignVersionError(
                "RESOURCE_BUDGET_INVALID", "resource budget is invalid"
            )
        groups[(resource_type, resource_id)].append(budget)
    for (_resource_type, resource_id), budgets in groups.items():
        availability = {item["available_units"] for item in budgets}
        if len(availability) != 1:
            raise DesignVersionError(
                "RESOURCE_BUDGET_CONFLICT",
                f"resource evidence conflicts: {resource_id}",
            )
        requested = sum(item["units_per_candidate"] for item in budgets)
        available = next(iter(availability))
        if requested > available:
            raise DesignVersionError(
                "RESOURCE_BUDGET_EXCEEDED",
                f"selected candidates exceed available port budget: {resource_id}",
            )


def _approved_scenarios(
    scenarios: Sequence[Scenario], included_ids: set[str]
) -> list[Scenario]:
    result: list[Scenario] = []
    for scenario in scenarios:
        record = scenario.to_record()
        record["candidate_objects"] = [
            item
            for item in record["candidate_objects"]
            if item["candidate_id"] in included_ids
        ]
        record["candidate_relations"] = [
            item
            for item in record["candidate_relations"]
            if item["candidate_id"] in included_ids
        ]
        if not record["candidate_objects"] and not record["candidate_relations"]:
            continue
        record["metadata"] = {
            **record["metadata"],
            "included_candidate_ids": sorted(
                item["candidate_id"]
                for key in ("candidate_objects", "candidate_relations")
                for item in record[key]
            ),
            "publication_status": "NOT_PUBLISHED",
            "score_status": "NOT_RECOMPUTED_FOR_VERSION_SELECTION",
        }
        result.append(Scenario.from_record(record))
    return result


def _filtered_package_values(
    source: CandidatePackage,
    scenarios: Sequence[Scenario],
    included_ids: set[str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    scenario_ids = {item.scenario_id for item in scenarios}
    evidence = {
        scenario_id: {
            candidate_id: records
            for candidate_id, records in source.evidence.get(scenario_id, {}).items()
            if candidate_id in included_ids
        }
        for scenario_id in sorted(scenario_ids)
        if scenario_id in source.evidence
    }
    # Whole-scenario scores are not valid after publishing only a reviewed subset.
    scores: dict[str, Any] = {}
    alternatives: dict[str, dict[str, list[str]]] = {}
    for scenario_id in sorted(scenario_ids):
        groups: dict[str, list[str]] = {}
        for candidate_id, choices in source.alternatives.get(scenario_id, {}).items():
            if candidate_id not in included_ids:
                continue
            retained = [item for item in choices if item in included_ids]
            if retained:
                groups[candidate_id] = retained
        if groups:
            alternatives[scenario_id] = groups
    return evidence, scores, alternatives


def _approved_content_digest(
    *,
    scenarios: Sequence[Scenario],
    sample_kind: str,
    output_crs: str | None,
    evidence: Mapping[str, Any],
    scores: Mapping[str, Any],
    alternatives: Mapping[str, Any],
) -> str:
    score_records = {
        key: value.to_record() if hasattr(value, "to_record") else value
        for key, value in scores.items()
    }
    return _canonical_digest(
        {
            "sample_kind": sample_kind,
            "output_crs": output_crs,
            "scenarios": [item.to_record() for item in scenarios],
            "evidence": evidence,
            "scores": score_records,
            "alternatives": alternatives,
        }
    )


def _manifest_files(directory: Path) -> dict[str, dict[str, Any]]:
    names = (
        "source_facts.gpkg",
        "review_journal.json",
        "source_candidates/proposed_design.gpkg",
        "source_candidates/design_summary.json",
        "source_candidates/run_manifest.json",
        "approved_candidates/proposed_design.gpkg",
        "approved_candidates/design_summary.json",
        "approved_candidates/run_manifest.json",
    )
    return {name: _fingerprint(directory / name) for name in names}


def _read_manifest(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise DesignVersionError("VERSION_MANIFEST_INVALID", "manifest is unsafe")

    def reject_constant(value: str) -> None:
        raise DesignVersionError(
            "VERSION_MANIFEST_INVALID", f"non-finite JSON value: {value}"
        )

    def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DesignVersionError(
                    "VERSION_MANIFEST_INVALID", f"duplicate manifest key: {key}"
                )
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=reject_constant,
            object_pairs_hook=unique_keys,
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DesignVersionError("VERSION_MANIFEST_INVALID", str(exc)) from exc
    if not isinstance(value, dict):
        raise DesignVersionError(
            "VERSION_MANIFEST_INVALID", "manifest must be an object"
        )
    return value


def _load_existing(
    destination: Path,
    *,
    version_id: str,
    source_hash: str,
    package_identity: str,
    approved_content_hash: str,
    journal_hash: str,
    selected: tuple[str, ...],
    included: tuple[str, ...],
    expected_scenarios: Sequence[Scenario],
    expected_evidence: Mapping[str, Any],
    expected_scores: Mapping[str, Any],
    expected_alternatives: Mapping[str, Any],
    ai_provenance: Mapping[str, list[str]],
) -> DesignVersion:
    loaded = load_design_version(destination)
    manifest = loaded.manifest
    fixed = {
        "schema_version": DESIGN_VERSION_SCHEMA_VERSION,
        "version_id": version_id,
        "status": "DESIGN_DRAFT",
        "publication_status": "NOT_PUBLISHED",
        "source_gpkg_sha256": source_hash,
        "candidate_package_identity": package_identity,
        "approved_content_sha256": approved_content_hash,
        "review_journal_sha256": journal_hash,
        "selected_candidate_ids": list(selected),
        "included_candidate_ids": list(included),
        **dict(ai_provenance),
    }
    if any(manifest.get(key) != value for key, value in fixed.items()):
        raise DesignVersionError(
            "VERSION_INVALID", "version manifest identity mismatch"
        )
    try:
        approved = load_candidate_package(destination / "approved_candidates")
    except (OSError, TypeError, ValueError) as exc:
        raise DesignVersionError(
            "VERSION_INVALID", f"approved package invalid: {exc}"
        ) from exc
    if [item.to_record() for item in approved.scenarios] != [
        item.to_record() for item in expected_scenarios
    ]:
        raise DesignVersionError(
            "VERSION_INVALID", "approved scenario content mismatch"
        )
    if (
        approved.evidence != expected_evidence
        or approved.scores != expected_scores
        or approved.alternatives != expected_alternatives
    ):
        raise DesignVersionError(
            "VERSION_INVALID", "approved package metadata mismatch"
        )
    return DesignVersion(version_id, destination, manifest)


def load_design_version(directory: str | Path) -> DesignVersion:
    """Validate a self-contained draft version and every declared artifact."""

    destination = Path(directory).absolute()
    if (
        destination.is_symlink()
        or not destination.is_dir()
        or not _same_path(destination, destination.resolve(strict=True))
    ):
        raise DesignVersionError("VERSION_INVALID", "version target is unsafe")
    expected_top = {
        "source_facts.gpkg",
        "review_journal.json",
        "source_candidates",
        "approved_candidates",
        "design_version_manifest.json",
    }
    if {item.name for item in destination.iterdir()} != expected_top:
        raise DesignVersionError("VERSION_INVALID", "version file set is incomplete")
    for package_name in ("source_candidates", "approved_candidates"):
        package_directory = destination / package_name
        if (
            package_directory.is_symlink()
            or not package_directory.is_dir()
            or not _same_path(package_directory, package_directory.resolve(strict=True))
            or {item.name for item in package_directory.iterdir()}
            != {"proposed_design.gpkg", "design_summary.json", "run_manifest.json"}
        ):
            raise DesignVersionError(
                "VERSION_INVALID", f"{package_name} file set is invalid"
            )
    manifest = _read_manifest(destination / "design_version_manifest.json")
    if (
        set(manifest) not in (_VERSION_MANIFEST_KEYS, _LEGACY_VERSION_MANIFEST_KEYS)
        or manifest.get("schema_version") != DESIGN_VERSION_SCHEMA_VERSION
        or manifest.get("status") != "DESIGN_DRAFT"
        or manifest.get("publication_status") != "NOT_PUBLISHED"
        or manifest.get("version_id") != destination.name
    ):
        raise DesignVersionError("VERSION_INVALID", "unsupported version manifest")
    if manifest.get("files") != _manifest_files(destination):
        raise DesignVersionError("VERSION_INVALID", "version file hash mismatch")
    if manifest.get("source_gpkg_sha256") != _sha256_file(
        destination / "source_facts.gpkg"
    ):
        raise DesignVersionError("VERSION_INVALID", "source fact hash mismatch")
    if manifest.get("review_journal_sha256") != _sha256_file(
        destination / "review_journal.json"
    ):
        raise DesignVersionError("VERSION_INVALID", "review journal hash mismatch")
    try:
        package = load_candidate_package(destination / "approved_candidates")
        source_package = load_candidate_package(destination / "source_candidates")
        review_session = PersistentReviewSession.open(
            destination / "source_candidates",
            destination / "review_journal.json",
        )
    except (OSError, TypeError, ValueError) as exc:
        raise DesignVersionError(
            "VERSION_INVALID", f"review package invalid: {exc}"
        ) from exc
    if review_session.package_identity != manifest.get(
        "candidate_package_identity"
    ) or _canonical_digest(source_package.manifest) != manifest.get(
        "candidate_package_identity"
    ):
        raise DesignVersionError(
            "VERSION_INVALID", "source candidate identity mismatch"
        )
    candidates = _candidate_index(package.scenarios)
    if any(
        item.design_status is not DesignStatus.APPROVED for item in candidates.values()
    ):
        raise DesignVersionError(
            "VERSION_INVALID", "version contains a non-approved candidate"
        )
    observed_ai = _ai_provenance(package.scenarios)
    manifest_ai = {
        key: manifest.get(key, []) for key in sorted(_AI_VERSION_KEYS)
    }
    if any(
        not isinstance(value, list)
        or value != sorted(set(value))
        or not all(isinstance(item, str) and item.strip() for item in value)
        for value in manifest_ai.values()
    ) or manifest_ai != observed_ai:
        raise DesignVersionError("VERSION_INVALID", "AI provenance mismatch")
    selected = manifest.get("selected_candidate_ids")
    included = manifest.get("included_candidate_ids")
    if (
        not isinstance(selected, list)
        or not isinstance(included, list)
        or not all(isinstance(item, str) and item.strip() for item in selected)
        or not all(isinstance(item, str) and item.strip() for item in included)
        or selected != sorted(set(selected))
        or included != sorted(set(included))
        or not selected
        or not set(selected) <= set(included)
        or set(included) != set(candidates)
    ):
        raise DesignVersionError(
            "VERSION_INVALID", "candidate selection manifest mismatch"
        )
    try:
        replayed_scenarios, replayed_closure = _approved_dependency_closure(
            review_session, tuple(selected)
        )
    except DesignVersionError as exc:
        raise DesignVersionError(
            "VERSION_INVALID", f"reviewed selection is no longer valid: {exc}"
        ) from exc
    if replayed_closure != tuple(included):
        raise DesignVersionError(
            "VERSION_INVALID", "reviewed dependency closure does not match the version"
        )
    expected_approved_scenarios = _approved_scenarios(replayed_scenarios, set(included))
    if [item.to_record() for item in package.scenarios] != [
        item.to_record() for item in expected_approved_scenarios
    ]:
        raise DesignVersionError(
            "VERSION_INVALID", "approved scenarios do not match replayed review state"
        )
    expected_evidence, expected_scores, expected_alternatives = (
        _filtered_package_values(
            source_package, expected_approved_scenarios, set(included)
        )
    )
    if (
        package.sample_kind != source_package.sample_kind
        or package.output_crs != source_package.output_crs
        or package.evidence != expected_evidence
        or package.scores != expected_scores
        or package.alternatives != expected_alternatives
    ):
        raise DesignVersionError(
            "VERSION_INVALID", "approved package provenance or metadata mismatch"
        )
    reviewed_candidates = _candidate_index(review_session.scenarios())
    if any(
        candidate_id not in reviewed_candidates
        or reviewed_candidates[candidate_id].to_record()
        != candidates[candidate_id].to_record()
        for candidate_id in included
    ):
        raise DesignVersionError(
            "VERSION_INVALID", "approved candidates do not match replayed review state"
        )
    approved_content_hash = _approved_content_digest(
        scenarios=package.scenarios,
        sample_kind=package.sample_kind,
        output_crs=package.output_crs,
        evidence=package.evidence,
        scores=package.scores,
        alternatives=package.alternatives,
    )
    if manifest.get("approved_content_sha256") != approved_content_hash:
        raise DesignVersionError(
            "VERSION_INVALID", "approved package semantic content mismatch"
        )
    relevant_review_scenarios = [
        scenario
        for scenario in review_session.scenarios()
        if any(
            candidate.candidate_id in set(included)
            for candidate in [
                *scenario.candidate_objects,
                *scenario.candidate_relations,
            ]
        )
    ]
    if {
        str(scenario.metadata.get("source_gpkg_sha256") or "").strip().upper()
        for scenario in relevant_review_scenarios
    } != {manifest["source_gpkg_sha256"]}:
        raise DesignVersionError(
            "VERSION_INVALID", "reviewed source fact binding mismatch"
        )
    if (
        not isinstance(manifest.get("created_by"), str)
        or not manifest["created_by"].strip()
        or not isinstance(manifest.get("created_at"), str)
    ):
        raise DesignVersionError("VERSION_INVALID", "version audit metadata is invalid")
    try:
        created_at = datetime.fromisoformat(manifest["created_at"])
    except ValueError as exc:
        raise DesignVersionError("VERSION_INVALID", "created_at is invalid") from exc
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise DesignVersionError("VERSION_INVALID", "created_at must be timezone-aware")
    input_versions = sorted({item.input_version for item in package.scenarios})
    rule_versions = sorted({item.rule_version for item in package.scenarios})
    if (
        manifest.get("input_versions") != input_versions
        or manifest.get("rule_versions") != rule_versions
        or not isinstance(manifest.get("candidate_package_identity"), str)
    ):
        raise DesignVersionError("VERSION_INVALID", "version provenance mismatch")
    identity_payload = {
        "source_gpkg_sha256": manifest["source_gpkg_sha256"],
        "candidate_package_identity": manifest["candidate_package_identity"],
        "approved_content_sha256": approved_content_hash,
        "review_journal_sha256": manifest["review_journal_sha256"],
        "input_versions": input_versions,
        "rule_versions": rule_versions,
        "selected_candidate_ids": selected,
        "included_candidate_ids": included,
    }
    if _AI_VERSION_KEYS <= set(manifest):
        identity_payload.update(manifest_ai)
    expected_id = _canonical_digest(identity_payload, "DVER-")[:29]
    if expected_id != destination.name:
        raise DesignVersionError(
            "VERSION_INVALID", "version ID does not match provenance"
        )
    return DesignVersion(destination.name, destination, manifest)


def create_design_version(
    *,
    source_gpkg: str | Path,
    candidate_package: str | Path,
    journal_path: str | Path,
    selected_candidate_ids: Sequence[str],
    output_root: str | Path,
    actor: str,
    allowed_root: str | Path | None = None,
    context_guard_fingerprints: Mapping[str, Mapping[str, Any]] | None = None,
) -> DesignVersion:
    """Create or validate one immutable, unpublished reviewed design draft."""

    if not isinstance(actor, str) or not actor.strip():
        raise DesignVersionError("ACTOR_INVALID", "actor must be a non-empty string")
    selected = _selected_ids(selected_candidate_ids)
    source = Path(source_gpkg).absolute()
    if source.is_symlink() or not source.is_file():
        raise DesignVersionError(
            "SOURCE_GPKG_INVALID", "source GPKG must be a regular file"
        )
    candidate_path = Path(candidate_package).absolute()
    journal = Path(journal_path).absolute()
    try:
        context_guards = json.loads(
            json.dumps(
                dict(context_guard_fingerprints or {}),
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
        )
    except (TypeError, ValueError) as exc:
        raise DesignVersionError(
            "REVIEW_CONTEXT_INVALID", "context guards must be JSON-safe mappings"
        ) from exc
    if not isinstance(context_guards, dict) or any(
        not isinstance(key, str) or not isinstance(value, dict)
        for key, value in context_guards.items()
    ):
        raise DesignVersionError(
            "REVIEW_CONTEXT_INVALID", "context guards must be path mappings"
        )
    _assert_version_guards(context_guards)
    root = _safe_output_root(output_root, allowed_root=allowed_root, create=True)

    # Keep incomplete trees outside ``versions`` so readers only see published IDs.
    with TemporaryDirectory(
        prefix=".design-version-staging-", dir=root.parent
    ) as temporary:
        temporary_root = Path(temporary)
        frozen = temporary_root / "frozen-inputs"
        frozen.mkdir()
        frozen_source = frozen / "source_facts.gpkg"
        frozen_candidates = frozen / "source_candidates"
        frozen_candidates.mkdir()
        frozen_journal = frozen / "review_journal.json"
        live_fingerprints: dict[Path, tuple[dict[str, Any], str]] = {}
        live_fingerprints[source] = (
            _copy_stable_file(
                source,
                frozen_source,
                changed_code="SOURCE_FACTS_CHANGED",
            ),
            "SOURCE_FACTS_CHANGED",
        )
        for name in _CANDIDATE_PACKAGE_FILES:
            live_path = candidate_path / name
            live_fingerprints[live_path] = (
                _copy_stable_file(
                    live_path,
                    frozen_candidates / name,
                    changed_code="REVIEW_SOURCE_CHANGED",
                ),
                "REVIEW_SOURCE_CHANGED",
            )
        if journal.exists() or journal.is_symlink():
            live_fingerprints[journal] = (
                _copy_stable_file(
                    journal,
                    frozen_journal,
                    changed_code="REVIEW_SOURCE_CHANGED",
                ),
                "REVIEW_SOURCE_CHANGED",
            )

        try:
            source_package = load_candidate_package(frozen_candidates)
            session = PersistentReviewSession.open(frozen_candidates, frozen_journal)
        except (OSError, TypeError, ValueError) as exc:
            raise DesignVersionError("REVIEW_SOURCE_INVALID", str(exc)) from exc
        if _canonical_digest(source_package.manifest) != session.package_identity:
            raise DesignVersionError(
                "REVIEW_SOURCE_CHANGED",
                "candidate package changed while freezing review state",
            )
        scenarios, included = _approved_dependency_closure(session, selected)
        included_set = set(included)
        relevant_scenarios = [
            scenario
            for scenario in scenarios
            if any(
                candidate.candidate_id in included_set
                for candidate in [
                    *scenario.candidate_objects,
                    *scenario.candidate_relations,
                ]
            )
        ]
        source_hash = _sha256_file(frozen_source)
        bound_source_hashes = {
            str(scenario.metadata.get("source_gpkg_sha256") or "").strip().upper()
            for scenario in relevant_scenarios
        }
        if bound_source_hashes != {source_hash}:
            raise DesignVersionError(
                "SOURCE_GPKG_MISMATCH",
                "fact source hash does not match the reviewed candidate package",
            )
        if not frozen_journal.is_file():
            raise DesignVersionError(
                "REVIEW_SOURCE_INVALID", "approved candidates require a review journal"
            )
        journal_hash = _sha256_file(frozen_journal)
        approved_scenarios = _approved_scenarios(relevant_scenarios, included_set)
        ai_provenance = _ai_provenance(approved_scenarios)
        evidence, scores, alternatives = _filtered_package_values(
            source_package, approved_scenarios, included_set
        )
        approved_content_hash = _approved_content_digest(
            scenarios=approved_scenarios,
            sample_kind=source_package.sample_kind,
            output_crs=source_package.output_crs,
            evidence=evidence,
            scores=scores,
            alternatives=alternatives,
        )
        version_payload = {
            "source_gpkg_sha256": source_hash,
            "candidate_package_identity": session.package_identity,
            "approved_content_sha256": approved_content_hash,
            "review_journal_sha256": journal_hash,
            "input_versions": sorted(
                {item.input_version for item in relevant_scenarios}
            ),
            "rule_versions": sorted({item.rule_version for item in relevant_scenarios}),
            "selected_candidate_ids": list(selected),
            "included_candidate_ids": list(included),
            **ai_provenance,
        }
        version_id = _canonical_digest(version_payload, "DVER-")[:29]
        destination = root / version_id
        load_kwargs = {
            "version_id": version_id,
            "source_hash": source_hash,
            "package_identity": session.package_identity,
            "approved_content_hash": approved_content_hash,
            "journal_hash": journal_hash,
            "selected": selected,
            "included": included,
            "expected_scenarios": approved_scenarios,
            "expected_evidence": evidence,
            "expected_scores": scores,
            "expected_alternatives": alternatives,
            "ai_provenance": ai_provenance,
        }

        _assert_live_inputs_unchanged(live_fingerprints)
        _safe_output_root(root, allowed_root=allowed_root, create=False)
        if destination.exists() or destination.is_symlink():
            return _load_existing(destination, **load_kwargs)

        staging = temporary_root / version_id
        staging.mkdir()
        shutil.copyfile(frozen_source, staging / "source_facts.gpkg")
        shutil.copyfile(frozen_journal, staging / "review_journal.json")
        source_candidate_copy = staging / "source_candidates"
        source_candidate_copy.mkdir()
        for name in _CANDIDATE_PACKAGE_FILES:
            shutil.copyfile(frozen_candidates / name, source_candidate_copy / name)
        write_candidate_package(
            approved_scenarios,
            staging / "approved_candidates",
            sample_kind=source_package.sample_kind,
            output_crs=source_package.output_crs,
            evidence=evidence,
            scores=scores,
            alternatives=alternatives,
        )
        manifest = {
            "schema_version": DESIGN_VERSION_SCHEMA_VERSION,
            "version_id": version_id,
            "status": "DESIGN_DRAFT",
            "publication_status": "NOT_PUBLISHED",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "created_by": actor.strip(),
            "source_gpkg_sha256": source_hash,
            "candidate_package_identity": session.package_identity,
            "approved_content_sha256": approved_content_hash,
            "review_journal_sha256": journal_hash,
            "input_versions": version_payload["input_versions"],
            "rule_versions": version_payload["rule_versions"],
            "selected_candidate_ids": list(selected),
            "included_candidate_ids": list(included),
            **ai_provenance,
            "files": _manifest_files(staging),
        }
        (staging / "design_version_manifest.json").write_text(
            json.dumps(
                manifest,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
            encoding="utf-8",
        )

        # Nothing becomes visible until the complete staging tree validates itself.
        _load_existing(staging, **load_kwargs)
        _assert_live_inputs_unchanged(live_fingerprints)
        _assert_version_guards(context_guards)
        if not _same_path(
            root,
            _safe_output_root(root, allowed_root=allowed_root, create=False),
        ):
            raise DesignVersionError(
                "OUTPUT_ROOT_UNSAFE", "output root changed while creating version"
            )
        if destination.exists() or destination.is_symlink():
            return _load_existing(destination, **load_kwargs)
        try:
            staging.rename(destination)
        except OSError as exc:
            if destination.exists() or destination.is_symlink():
                return _load_existing(destination, **load_kwargs)
            raise DesignVersionError("VERSION_PUBLISH_FAILED", str(exc)) from exc
    return _load_existing(destination, **load_kwargs)


__all__ = [
    "DESIGN_VERSION_SCHEMA_VERSION",
    "DesignVersion",
    "DesignVersionError",
    "create_design_version",
    "load_design_version",
]
