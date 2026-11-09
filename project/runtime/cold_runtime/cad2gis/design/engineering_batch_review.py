"""Human-approved, atomic batches over the existing native ReviewService."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from cad2gis.scene.models import fingerprint

from .engineering_workspace_review import (
    EngineeringReviewSession,
    _event_digest,
    _file_digest,
    _json_copy,
    _read_events,
    _write_events,
)
from .locking import InterprocessLockError, interprocess_lock
from .qgis_adapter import QgisReviewRequest
from .review import ReviewError, ReviewService


@dataclass(frozen=True)
class BatchReviewPreview:
    batch_id: UUID
    workspace_id: str
    workspace_business_digest: str
    journal_digest: str
    option_key: str
    actor: str
    reason: str
    expires_at: datetime
    transactions: tuple
    content_digest: str

    def basis(self):
        return {
            "batch_id": str(self.batch_id),
            "workspace_id": self.workspace_id,
            "workspace_business_digest": self.workspace_business_digest,
            "journal_digest": self.journal_digest,
            "option_key": self.option_key,
            "actor": self.actor,
            "reason": self.reason,
            "expires_at": self.expires_at.isoformat(),
            "transactions": list(self.transactions),
        }

    def to_record(self):
        return {**self.basis(), "content_digest": self.content_digest}

    @classmethod
    def from_record(cls, value):
        value = _json_copy(value)
        value["batch_id"] = UUID(value["batch_id"])
        value["expires_at"] = datetime.fromisoformat(value["expires_at"])
        value["transactions"] = tuple(value["transactions"])
        return cls(**value)


def _current(session):
    if not isinstance(session, EngineeringReviewSession):
        raise ReviewError("Invalid batch session", code="REVIEW_PREVIEW_INVALID")
    if (session.workspace.path / "review/command_execution.sqlite").exists():
        raise ReviewError(
            "Registered command projects require a command transaction adapter",
            code="REVIEW_COMMAND_TRANSACTION_REQUIRED",
        )
    return _replay_current(session)


def _replay_current(session):
    """Internal replay kernel; command coordinators own their authorization."""
    workspace = session._assert_workspace_unchanged()
    events, digest = _read_events(session._journal_path, workspace)
    service = ReviewService(tuple(option.scenario for option in workspace.options))
    scoped = {
        option.scenario.scenario_id: option.option_key for option in workspace.options
    }
    for event in events:
        transaction = event["transaction"]
        if scoped.get(transaction.get("scenario_id")) != event["option_key"]:
            raise ReviewError("Journal option mismatch", code="REVIEW_JOURNAL_INVALID")
        service.restore(transaction)
    return workspace, events, digest, service


def preview_batch(
    session, option_key, intents, *, batch_id, actor, reason, expires_at=None
):
    """Validate the whole ordered batch without writing journal or caches."""
    return _preview_batch(
        session,
        option_key,
        intents,
        batch_id=batch_id,
        actor=actor,
        reason=reason,
        expires_at=expires_at,
        current=_current,
    )


def _preview_batch(
    session, option_key, intents, *, batch_id, actor, reason, expires_at=None, current
):
    if (
        not isinstance(actor, str)
        or not actor.strip()
        or not isinstance(reason, str)
        or not reason.strip()
    ):
        raise ReviewError(
            "Batch actor and reason required", code="REVIEW_PREVIEW_INVALID"
        )
    if not isinstance(intents, (list, tuple)) or not 1 <= len(intents) <= 200:
        raise ReviewError("Batch size must be 1..200", code="REVIEW_PREVIEW_INVALID")
    try:
        batch_id = UUID(str(batch_id))
    except (ValueError, TypeError) as exc:
        raise ReviewError(
            "Invalid batch identity", code="REVIEW_PREVIEW_INVALID"
        ) from exc
    expires_at = expires_at or datetime.now(timezone.utc) + timedelta(minutes=15)
    if (
        not isinstance(expires_at, datetime)
        or expires_at.tzinfo is None
        or expires_at.utcoffset() is None
    ):
        raise ReviewError(
            "Batch expiry must have timezone", code="REVIEW_PREVIEW_INVALID"
        )
    workspace, _, digest, service = current(session)
    scenario_id = session._scenario_id(option_key)
    if digest != session._journal_digest:
        raise ReviewError("Journal changed", code="REVIEW_JOURNAL_CONFLICT")
    transactions, seen = [], set()
    for index, intent in enumerate(intents):
        if not isinstance(intent, dict) or set(intent) - {
            "candidate_id",
            "action",
            "proposed_changes",
            "missing_information",
            "responsible_role",
        }:
            raise ReviewError(
                "Unknown batch intent field", code="REVIEW_PREVIEW_INVALID"
            )
        candidate = intent.get("candidate_id")
        if candidate in seen or intent.get("action") not in {
            "ACCEPT",
            "REJECT",
            "MODIFY",
            "NEEDS_INFORMATION",
        }:
            raise ReviewError(
                "Duplicate candidate or unsupported batch action",
                code="REVIEW_PREVIEW_INVALID",
            )
        seen.add(candidate)
        scenario = service.scenario(scenario_id)
        request = QgisReviewRequest(
            scenario_id=scenario_id,
            actor=actor,
            reason=reason,
            expected_input_version=scenario.input_version,
            expected_rule_version=scenario.rule_version,
            **intent,
        )
        # ReviewService derives all state transitions and resource checks.
        semantic = service.apply(
            request, expected_revision=service.revision(scenario_id)
        )
        decision_id = f"BATCH/{batch_id}/{len(intents)}/{index}"
        semantic["decision_id"] = decision_id
        for ordinal, decision in enumerate(semantic["decisions"]):
            decision["decision_id"] = (
                decision_id
                if ordinal == len(semantic["decisions"]) - 1
                else f"{decision_id}/transition/{ordinal}"
            )
        transactions.append(semantic)
    preview = BatchReviewPreview(
        batch_id,
        workspace.workspace_id,
        workspace.business_digest,
        digest,
        option_key,
        actor,
        reason,
        expires_at,
        tuple(transactions),
        "",
    )
    return BatchReviewPreview(
        **{**preview.__dict__, "content_digest": fingerprint(preview.basis())}
    )


def _refresh(session, service, events, digest, option_key):
    session._service = service
    session._events = events
    session._journal_digest = digest
    session._selected_option_key = option_key


def apply_batch(session, preview, *, approved_digest, approved_by, failure_hook=None):
    """Publish every prepared native event in one replacement, or publish none."""
    return _apply_batch(
        session,
        preview,
        approved_digest=approved_digest,
        approved_by=approved_by,
        failure_hook=failure_hook,
        current=_current,
    )


def _apply_batch(
    session,
    preview,
    *,
    approved_digest,
    approved_by,
    failure_hook=None,
    current,
    journal_lock=interprocess_lock,
    publication_guard=None,
):
    if (
        not isinstance(preview, BatchReviewPreview)
        or fingerprint(preview.basis()) != preview.content_digest
        or approved_digest != preview.content_digest
        or approved_by != preview.actor
    ):
        raise ReviewError(
            "Batch approval or payload changed", code="REVIEW_PREVIEW_INVALID"
        )
    if not session.workspace.writable:
        raise ReviewError("Read-only workspace", code="REVIEW_WORKSPACE_READ_ONLY")
    if (preview.workspace_id, preview.workspace_business_digest) != (
        session.workspace.workspace_id,
        session.workspace.business_digest,
    ):
        raise ReviewError(
            "Batch belongs to another workspace", code="REVIEW_VERSION_CONFLICT"
        )
    if not 1 <= len(preview.transactions) <= 200:
        raise ReviewError("Invalid prepared batch", code="REVIEW_PREVIEW_INVALID")
    ids = []
    for index, transaction in enumerate(preview.transactions):
        expected = f"BATCH/{preview.batch_id}/{len(preview.transactions)}/{index}"
        request = transaction.get("request", {})
        if (
            transaction.get("decision_id") != expected
            or (transaction.get("actor"), transaction.get("reason"))
            != (preview.actor, preview.reason)
            or request.get("action")
            not in {"ACCEPT", "REJECT", "MODIFY", "NEEDS_INFORMATION"}
        ):
            raise ReviewError(
                "Prepared batch identity changed", code="REVIEW_PREVIEW_INVALID"
            )
        ids.append(expected)
    try:
        with journal_lock(session._journal_path):
            workspace, events, digest, service = current(session)
            positions = {
                event["transaction"]["decision_id"]: i for i, event in enumerate(events)
            }
            published = [positions[key] for key in ids if key in positions]
            batch_events = [
                key for key in positions if key.startswith(f"BATCH/{preview.batch_id}/")
            ]
            if batch_events:
                if (
                    len(batch_events) != len(ids)
                    or set(batch_events) != set(ids)
                    or len(published) != len(ids)
                    or published != list(range(published[0], published[0] + len(ids)))
                    or [events[i]["transaction"] for i in published]
                    != list(preview.transactions)
                    or any(
                        events[i]["option_key"] != preview.option_key for i in published
                    )
                ):
                    raise ReviewError(
                        "Batch ID conflicts with journal", code="REVIEW_STATE_CONFLICT"
                    )
                _refresh(session, service, events, digest, preview.option_key)
                session._write_state_caches(session._state_record())
                return _json_copy(list(preview.transactions))
            if digest != preview.journal_digest:
                raise ReviewError(
                    "Batch journal is stale", code="REVIEW_JOURNAL_CONFLICT"
                )
            if preview.expires_at <= datetime.now(timezone.utc):
                raise ReviewError(
                    "Batch preview expired", code="REVIEW_PREVIEW_EXPIRED"
                )
            scenario_id = session._scenario_id(preview.option_key)
            appended = list(events)
            for transaction in preview.transactions:
                if transaction.get("scenario_id") != scenario_id:
                    raise ReviewError(
                        "Batch option changed", code="REVIEW_PREVIEW_INVALID"
                    )
                service.restore(transaction)
                event = {
                    "schema_version": "1.0",
                    "sequence": len(appended) + 1,
                    "workspace_id": workspace.workspace_id,
                    "workspace_business_digest": workspace.business_digest,
                    "option_key": preview.option_key,
                    "previous_event_digest": appended[-1]["event_digest"]
                    if appended
                    else "0" * 64,
                    "transaction": transaction,
                }
                event["event_digest"] = _event_digest(event)
                appended.append(event)
            if failure_hook:
                failure_hook("before_journal")
            if publication_guard:
                publication_guard()
            session._assert_workspace_unchanged()
            if _file_digest(
                session._journal_path
            ) != digest or preview.expires_at <= datetime.now(timezone.utc):
                raise ReviewError(
                    "Batch context changed before publication",
                    code="REVIEW_VERSION_CONFLICT",
                )
            new_digest = _write_events(session._journal_path, appended)
            _refresh(session, service, appended, new_digest, preview.option_key)
            if failure_hook:
                failure_hook("after_journal")
                failure_hook("before_cache")
            session._write_state_caches(session._state_record())
            return _json_copy(list(preview.transactions))
    except InterprocessLockError as exc:
        raise ReviewError(
            "Batch journal lock timed out", code="REVIEW_LOCK_CONFLICT"
        ) from exc
