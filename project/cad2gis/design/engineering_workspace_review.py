"""Option-scoped, append-only review commands for engineering workspaces."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from uuid import uuid4

from .engineering_workspace import (
    EngineeringWorkspaceError,
    EngineeringWorkspacePackage,
    WorkspaceState,
    load_engineering_workspace,
)
from .locking import InterprocessLockError, interprocess_lock
from .models import DesignStatus, Scenario
from .qgis_adapter import QgisReviewAction, QgisReviewRequest
from .review import ReviewError, ReviewService

_REVIEW_SCHEMA_VERSION = "1.0"
_TERMINAL_REVIEW_STATUSES = {
    DesignStatus.APPROVED,
    DesignStatus.REJECTED,
    DesignStatus.NEEDS_INFORMATION,
}


def _json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _json_copy(value: object):
    return json.loads(_json(value))


def _digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest().upper()


def _file_digest(path: Path) -> str:
    return _digest_bytes(path.read_bytes())


def _event_digest(record: Mapping[str, object]) -> str:
    payload = {key: value for key, value in record.items() if key != "event_digest"}
    return _digest_bytes(_json(payload).encode("utf-8"))


def _atomic_text(path: Path, text: str) -> None:
    if path.is_symlink():
        raise ReviewError("Review state path must not be a symlink")
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
            temporary_name = stream.name
        os.replace(temporary_name, path)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()


def _atomic_json(path: Path, value: Mapping[str, object]) -> None:
    _atomic_text(path, _json(value))


def _read_json(path: Path) -> dict[str, object]:
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ReviewError(
                    "Duplicate review-state key", code="REVIEW_STATE_INVALID"
                )
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)),
            object_pairs_hook=unique_keys,
        )
    except (OSError, UnicodeError, ValueError) as exc:
        raise ReviewError(
            "Invalid review-state JSON", code="REVIEW_STATE_INVALID"
        ) from exc
    if not isinstance(value, dict):
        raise ReviewError("Invalid review-state JSON", code="REVIEW_STATE_INVALID")
    return value


def _read_events(
    path: Path, workspace: EngineeringWorkspacePackage
) -> tuple[list[dict[str, object]], str]:
    if path.is_symlink() or not path.is_file():
        raise ReviewError("Review journal is unsafe", code="REVIEW_JOURNAL_INVALID")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        raise ReviewError(
            "Review journal is not UTF-8", code="REVIEW_JOURNAL_INVALID"
        ) from exc
    events: list[dict[str, object]] = []
    previous = "0" * 64
    for index, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            raise ReviewError(
                "Review journal contains a blank event",
                code="REVIEW_JOURNAL_INVALID",
            )
        try:
            event = json.loads(line)
        except (TypeError, ValueError) as exc:
            raise ReviewError(
                "Review journal event is invalid", code="REVIEW_JOURNAL_INVALID"
            ) from exc
        if not isinstance(event, dict) or set(event) != {
            "schema_version",
            "sequence",
            "workspace_id",
            "workspace_business_digest",
            "option_key",
            "previous_event_digest",
            "transaction",
            "event_digest",
        }:
            raise ReviewError(
                "Review journal event structure is invalid",
                code="REVIEW_JOURNAL_INVALID",
            )
        if (
            event["schema_version"] != _REVIEW_SCHEMA_VERSION
            or event["sequence"] != index
            or event["workspace_id"] != workspace.workspace_id
            or event["workspace_business_digest"] != workspace.business_digest
            or event["previous_event_digest"] != previous
            or event["event_digest"] != _event_digest(event)
        ):
            raise ReviewError(
                "Review journal identity or digest mismatch",
                code="REVIEW_JOURNAL_INVALID",
            )
        previous = str(event["event_digest"])
        events.append(event)
    return events, _digest_bytes(raw)


def _write_events(path: Path, events: Sequence[Mapping[str, object]]) -> str:
    text = "".join(f"{_json(event)}\n" for event in events)
    _atomic_text(path, text)
    return _file_digest(path)


@dataclass(frozen=True)
class EngineeringReviewSnapshot:
    """Detached journal projection; reading never repairs caches or writes locks."""

    workspace: EngineeringWorkspacePackage
    scenarios: tuple[Scenario, ...]
    option_revisions: Mapping[str, int]
    event_count: int
    journal_digest: str


def read_engineering_review_snapshot(path: str | Path) -> EngineeringReviewSnapshot:
    workspace = load_engineering_workspace(Path(path), writable=False)
    base = tuple(
        Scenario.from_record(option.scenario.to_record())
        for option in workspace.options
    )
    service = ReviewService(base)
    journal = workspace.path / "review" / "review_journal.jsonl"
    events, digest = _read_events(journal, workspace)
    option_by_scenario = {
        option.scenario.scenario_id: option.option_key for option in workspace.options
    }
    for event in events:
        transaction = event["transaction"]
        if (
            not isinstance(transaction, Mapping)
            or option_by_scenario.get(str(transaction.get("scenario_id", "")))
            != event["option_key"]
        ):
            raise ReviewError(
                "Review option scope mismatch", code="REVIEW_JOURNAL_INVALID"
            )
        try:
            service.restore(transaction)
        except ReviewError as exc:
            raise ReviewError(
                "Review journal replay failed", code="REVIEW_JOURNAL_INVALID"
            ) from exc
    current = load_engineering_workspace(Path(path), writable=False)
    if (
        current.business_digest != workspace.business_digest
        or current.manifest != workspace.manifest
        or _file_digest(journal) != digest
    ):
        raise ReviewError(
            "Workspace changed during read", code="REVIEW_VERSION_CONFLICT"
        )
    return EngineeringReviewSnapshot(
        workspace=workspace,
        scenarios=tuple(
            service.scenario(option.scenario.scenario_id)
            for option in workspace.options
        ),
        option_revisions=MappingProxyType(
            {
                option.option_key: service.revision(option.scenario.scenario_id)
                for option in workspace.options
            }
        ),
        event_count=len(events),
        journal_digest=digest,
    )


@dataclass(frozen=True)
class EngineeringReviewPreview:
    session_id: str
    workspace_id: str
    workspace_business_digest: str
    option_key: str
    candidate_id: str
    expected_revision: int
    journal_digest: str
    request: Mapping[str, object]
    transaction: Mapping[str, object]


@dataclass
class EngineeringReviewSession:
    workspace: EngineeringWorkspacePackage
    session_id: str
    _service: ReviewService
    _base_scenarios: tuple[Scenario, ...]
    _events: list[dict[str, object]]
    _journal_digest: str
    _selected_option_key: str | None
    _warnings: list[str]

    @classmethod
    def open(
        cls, path: str | Path, *, writable: bool = True
    ) -> EngineeringReviewSession:
        if type(writable) is not bool:
            raise ValueError("writable must be a bool")
        workspace = load_engineering_workspace(Path(path), writable=writable)
        base = tuple(
            Scenario.from_record(option.scenario.to_record())
            for option in workspace.options
        )
        service = ReviewService(base)
        journal = workspace.path / "review" / "review_journal.jsonl"
        events, journal_digest = _read_events(journal, workspace)
        option_by_scenario = {
            option.scenario.scenario_id: option.option_key
            for option in workspace.options
        }
        for event in events:
            transaction = event["transaction"]
            if not isinstance(transaction, Mapping):
                raise ReviewError(
                    "Review transaction is invalid", code="REVIEW_JOURNAL_INVALID"
                )
            scenario_id = str(transaction.get("scenario_id", ""))
            if option_by_scenario.get(scenario_id) != event["option_key"]:
                raise ReviewError(
                    "Review option scope mismatch", code="REVIEW_JOURNAL_INVALID"
                )
            try:
                service.restore(transaction)
            except ReviewError as exc:
                raise ReviewError(
                    "Review journal replay failed", code="REVIEW_JOURNAL_INVALID"
                ) from exc
        state_path = workspace.path / "review" / "review_state.json"
        cached = _read_json(state_path)
        selected = cached.get("selected_option_key")
        option_keys = {option.option_key for option in workspace.options}
        if selected not in option_keys:
            selected = None
        if events:
            selected = str(events[-1]["option_key"])
        session = cls(
            workspace=workspace,
            session_id=str(uuid4()),
            _service=service,
            _base_scenarios=base,
            _events=events,
            _journal_digest=journal_digest,
            _selected_option_key=selected,
            _warnings=[],
        )
        expected_cache = session._state_record()
        manifest_state = workspace.manifest.get("workspace_state")
        if (
            cached != expected_cache
            or manifest_state != expected_cache["workspace_state"]
        ):
            session._warnings.append("REVIEW_STATE_CACHE_REPAIRED")
            if workspace.writable:
                session._write_state_caches(expected_cache)
        return session

    @property
    def _journal_path(self) -> Path:
        return self.workspace.path / "review" / "review_journal.jsonl"

    def options(self) -> tuple[str, ...]:
        return tuple(option.option_key for option in self.workspace.options)

    def _scenario_id(self, option_key: str) -> str:
        matches = [
            option.scenario.scenario_id
            for option in self.workspace.options
            if option.option_key == option_key
        ]
        if len(matches) != 1:
            raise ReviewError(
                "Unknown option_key",
                code="REVIEW_OPTION_NOT_FOUND",
                option_key=option_key,
            )
        return matches[0]

    def select_option(self, option_key: str) -> None:
        self._scenario_id(option_key)
        self._selected_option_key = option_key

    def scenario(self, option_key: str) -> Scenario:
        return self._service.scenario(self._scenario_id(option_key))

    def _revision(self, option_key: str) -> int:
        return self._service.revision(self._scenario_id(option_key))

    def preview_decision(
        self,
        option_key: str,
        candidate_id: str,
        action: QgisReviewAction | str,
        *,
        actor: str,
        reason: str,
        expected_revision: int | None = None,
        missing_information: Sequence[str] = (),
        responsible_role: str | None = None,
        decision_id: str | None = None,
        proposed_changes: Mapping[str, object] | None = None,
        lock_digest: str | None = None,
    ) -> EngineeringReviewPreview:
        if QgisReviewAction(action) is QgisReviewAction.UNLOCK:
            self._guard_standalone_unlock()
        scenario_id = self._scenario_id(option_key)
        scenario = self._service.scenario(scenario_id)
        revision = self._service.revision(scenario_id)
        if expected_revision is not None and expected_revision != revision:
            raise ReviewError(
                "Review revision changed",
                code="REVIEW_REVISION_CONFLICT",
                expected=revision,
                actual=expected_revision,
            )
        request = QgisReviewRequest(
            scenario_id=scenario_id,
            candidate_id=candidate_id,
            action=QgisReviewAction(action),
            actor=actor,
            reason=reason,
            expected_input_version=scenario.input_version,
            expected_rule_version=scenario.rule_version,
            missing_information=list(missing_information),
            responsible_role=responsible_role,
            decision_id=decision_id,
            proposed_changes=_json_copy(proposed_changes or {}),
            lock_digest=lock_digest,
        )
        transaction = self._service.preview(request)
        return EngineeringReviewPreview(
            session_id=self.session_id,
            workspace_id=self.workspace.workspace_id,
            workspace_business_digest=self.workspace.business_digest,
            option_key=option_key,
            candidate_id=candidate_id,
            expected_revision=revision,
            journal_digest=self._journal_digest,
            request=_json_copy(request.to_record()),
            transaction=_json_copy(transaction),
        )

    def _assert_workspace_unchanged(self) -> EngineeringWorkspacePackage:
        try:
            current = load_engineering_workspace(self.workspace.path, writable=True)
        except EngineeringWorkspaceError as exc:
            raise ReviewError(
                "Engineering workspace changed or is invalid",
                code="REVIEW_WORKSPACE_CONFLICT",
            ) from exc
        if (
            current.workspace_id != self.workspace.workspace_id
            or current.business_digest != self.workspace.business_digest
        ):
            raise ReviewError(
                "Engineering workspace identity changed",
                code="REVIEW_WORKSPACE_CONFLICT",
            )
        if not current.writable:
            raise ReviewError(
                "Engineering workspace is read-only",
                code="REVIEW_WORKSPACE_READ_ONLY",
            )
        return current

    def _fresh_service(self) -> ReviewService:
        service = ReviewService(self._base_scenarios)
        for event in self._events:
            service.restore(event["transaction"])
        return service

    def prepare_transaction(
        self, preview: EngineeringReviewPreview
    ) -> dict[str, object]:
        """Build complete audit identities in memory, before a durable reservation."""
        self._check_preview(preview)
        service = self._fresh_service()
        request = QgisReviewRequest(**dict(preview.request))
        return service.apply(request, expected_revision=preview.expected_revision)

    def _check_preview(self, preview: EngineeringReviewPreview) -> None:
        if not isinstance(preview, EngineeringReviewPreview):
            raise ReviewError("Invalid review preview", code="REVIEW_PREVIEW_INVALID")
        if preview.session_id != self.session_id:
            raise ReviewError(
                "Preview belongs to another session",
                code="REVIEW_PREVIEW_SESSION_MISMATCH",
            )
        if (
            preview.workspace_id != self.workspace.workspace_id
            or preview.workspace_business_digest != self.workspace.business_digest
        ):
            raise ReviewError(
                "Preview workspace or journal identity changed",
                code="REVIEW_VERSION_CONFLICT",
            )
        scenario_id = self._scenario_id(preview.option_key)
        if preview.expected_revision != self._service.revision(scenario_id):
            raise ReviewError(
                "Review revision changed", code="REVIEW_REVISION_CONFLICT"
            )
        if preview.journal_digest != self._journal_digest:
            raise ReviewError(
                "Preview journal identity changed",
                code="REVIEW_VERSION_CONFLICT",
            )
        request = QgisReviewRequest(**dict(preview.request))
        if (
            request.scenario_id != scenario_id
            or request.candidate_id != preview.candidate_id
            or self._fresh_service().preview(request) != preview.transaction
        ):
            raise ReviewError("Preview intent changed", code="REVIEW_PREVIEW_INVALID")

    def apply_decision(
        self,
        preview: EngineeringReviewPreview,
        *,
        prepared_transaction: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        if (
            isinstance(preview, EngineeringReviewPreview)
            and preview.request.get("action") == "UNLOCK"
        ):
            self._guard_standalone_unlock()
        return self._apply_decision(preview, prepared_transaction=prepared_transaction)

    def _guard_standalone_unlock(self):
        marker = self.workspace.path / "review/command_execution.sqlite"
        if marker.exists() or marker.is_symlink():
            raise ReviewError(
                "Managed lock release requires its coordinated command",
                code="REVIEW_UNLOCK_COMMAND_ADAPTER_REQUIRED",
            )

    def _apply_decision(
        self, preview, *, prepared_transaction=None, publication_guard=None,
    ):
        if not self.workspace.writable:
            raise ReviewError(
                "Review session is read-only", code="REVIEW_WORKSPACE_READ_ONLY"
            )
        self._check_preview(preview)
        try:
            with interprocess_lock(self._journal_path):
                self._assert_workspace_unchanged()
                if _file_digest(self._journal_path) != self._journal_digest:
                    raise ReviewError(
                        "Review journal changed",
                        code="REVIEW_JOURNAL_CONFLICT",
                    )
                service = self._fresh_service()
                request = QgisReviewRequest(**dict(preview.request))
                if prepared_transaction is None:
                    transaction = service.apply(
                        request, expected_revision=preview.expected_revision
                    )
                else:
                    if prepared_transaction.get("request") != request.to_record():
                        raise ReviewError(
                            "Prepared intent changed", code="REVIEW_PREVIEW_INVALID"
                        )
                    transaction = service.restore(prepared_transaction)
                previous = (
                    str(self._events[-1]["event_digest"]) if self._events else "0" * 64
                )
                event: dict[str, object] = {
                    "schema_version": _REVIEW_SCHEMA_VERSION,
                    "sequence": len(self._events) + 1,
                    "workspace_id": self.workspace.workspace_id,
                    "workspace_business_digest": self.workspace.business_digest,
                    "option_key": preview.option_key,
                    "previous_event_digest": previous,
                    "transaction": transaction,
                }
                event["event_digest"] = _event_digest(event)
                events = [*self._events, event]
                if publication_guard is not None:
                    publication_guard()
                journal_digest = _write_events(self._journal_path, events)
                self._service = service
                self._events = events
                self._journal_digest = journal_digest
                self._selected_option_key = preview.option_key
                self._write_state_caches(self._state_record())
                return _json_copy(transaction)
        except InterprocessLockError as exc:
            raise ReviewError(
                "Review journal lock timed out", code="REVIEW_LOCK_CONFLICT"
            ) from exc

    def undo_decision(
        self,
        option_key: str,
        candidate_id: str,
        decision_id: str,
        *,
        actor: str,
        reason: str,
        expected_revision: int | None = None,
    ) -> dict[str, object]:
        preview = self.preview_decision(
            option_key,
            candidate_id,
            QgisReviewAction.UNDO,
            actor=actor,
            reason=reason,
            expected_revision=expected_revision,
            decision_id=decision_id,
        )
        return self.apply_decision(preview)

    def _derived_state(self) -> WorkspaceState:
        if not self._events:
            return WorkspaceState.GENERATED
        versions_root = self.workspace.path / "versions"
        if versions_root.is_dir():
            for manifest_path in versions_root.glob("*/version_manifest.json"):
                try:
                    version = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, ValueError):
                    continue
                if (
                    isinstance(version, dict)
                    and version.get("workspace_id") == self.workspace.workspace_id
                    and version.get("workspace_business_digest")
                    == self.workspace.business_digest
                    and version.get("review_journal_digest") == self._journal_digest
                ):
                    return WorkspaceState.DRAFT_VERSIONED
        if self._selected_option_key is None:
            return WorkspaceState.IN_REVIEW
        scenario = self.scenario(self._selected_option_key)
        candidates = [*scenario.candidate_objects, *scenario.candidate_relations]
        if candidates and all(
            candidate.design_status in _TERMINAL_REVIEW_STATUSES
            for candidate in candidates
        ):
            return WorkspaceState.REVIEWED
        return WorkspaceState.IN_REVIEW

    def _state_record(self) -> dict[str, object]:
        revisions = {
            option_key: self._revision(option_key) for option_key in self.options()
        }
        return {
            "workspace_id": self.workspace.workspace_id,
            "workspace_business_digest": self.workspace.business_digest,
            "workspace_state": self._derived_state().value,
            "selected_option_key": self._selected_option_key,
            "journal_digest": self._journal_digest,
            "journal_event_count": len(self._events),
            "revisions": revisions,
        }

    def _write_state_caches(self, record: Mapping[str, object]) -> None:
        if not self.workspace.writable:
            raise ReviewError(
                "Review session is read-only", code="REVIEW_WORKSPACE_READ_ONLY"
            )
        state_path = self.workspace.path / "review" / "review_state.json"
        _atomic_json(state_path, record)
        manifest_path = self.workspace.path / "workspace_manifest.json"
        manifest = _read_json(manifest_path)
        manifest["workspace_state"] = record["workspace_state"]
        _atomic_json(manifest_path, manifest)

    def save_review_state(self) -> Path:
        self._assert_workspace_unchanged()
        self._write_state_caches(self._state_record())
        return self.workspace.path / "review" / "review_state.json"

    def summary(self) -> dict[str, object]:
        counts: Counter[str] = Counter()
        for option_key in self.options():
            scenario = self.scenario(option_key)
            for candidate in [
                *scenario.candidate_objects,
                *scenario.candidate_relations,
            ]:
                counts[candidate.design_status.value] += 1
        active_by_option: dict[str, list[dict[str, object]]] = {
            option_key: [] for option_key in self.options()
        }
        for event in self._events:
            option_key = str(event["option_key"])
            transaction = event["transaction"]
            if not isinstance(transaction, dict):
                continue
            active = active_by_option[option_key]
            undo_of = transaction.get("undo_of")
            if undo_of:
                if active and active[-1].get("decision_id") == undo_of:
                    active.pop()
            else:
                active.append(transaction)
        undoable = {
            option_key: (
                {
                    "candidate_id": active[-1]["candidate_id"],
                    "decision_id": active[-1]["decision_id"],
                }
                if active
                else None
            )
            for option_key, active in active_by_option.items()
        }
        return {
            **self._state_record(),
            "publication_status": "NOT_PUBLISHED",
            "construction_grade": False,
            "status_counts": dict(sorted(counts.items())),
            "undoable_decisions": undoable,
            "warnings": tuple(self._warnings),
        }
