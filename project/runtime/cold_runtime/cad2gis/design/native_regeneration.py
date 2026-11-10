"""Publish staged results as a new, auditable native engineering workspace."""

import hashlib
import json
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from cad2gis.scene.models import fingerprint

from .engineering_workspace import (
    EngineeringWorkspaceError,
    _validate_public_source_binding,
    load_engineering_workspace,
    write_engineering_workspace,
)
from .engineering_workspace_adapter import build_engineering_options
from .engineering_workspace_review import (
    EngineeringReviewSession,
    _read_events,
    read_engineering_review_snapshot,
)
from .locking import interprocess_lock
from .staged_generation import StagedCheckpoint, record

MAX_LINEAGE_BYTES = 32 * 1024 * 1024


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _root(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(
            part.lstat(), "st_file_attributes", 0
        ) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise EngineeringWorkspaceError("REGENERATION_PATH_UNSAFE")
    if not path.is_dir():
        raise EngineeringWorkspaceError("REGENERATION_ROOT_NOT_REGISTERED")
    return path.resolve(strict=True)


def _target(root, name):
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", name)
        or PureWindowsPath(name).is_reserved()
    ):
        raise EngineeringWorkspaceError("REGENERATION_NAME_UNSAFE")
    return _root(root) / name


def _parent(path):
    snapshot = read_engineering_review_snapshot(path)
    journal = snapshot.workspace.path / "review/review_journal.jsonl"
    events, digest = _read_events(journal, snapshot.workspace)
    if digest != snapshot.journal_digest:
        raise EngineeringWorkspaceError("REGENERATION_PARENT_CHANGED")
    return snapshot, events


def _standalone(path):
    marker = Path(path) / "review/command_execution.sqlite"
    if marker.exists() or marker.is_symlink():
        raise EngineeringWorkspaceError("REGENERATION_COMMAND_ADAPTER_REQUIRED")


def _project_stage_locks(checkpoint, options):
    latest = {}
    for decision in checkpoint.decisions:
        latest[(decision.stage_run_id, decision.candidate_id)] = decision
    if any(
        x.decision.value in {"REJECT", "NEEDS_INFORMATION"} for x in latest.values()
    ):
        # The native workflow has distinct decision/undo semantics. Do not
        # reinterpret these stage choices or resurrect a suppressed proposal.
        raise EngineeringWorkspaceError("REGENERATION_STAGE_DECISION_ADAPTER_REQUIRED")
    locks = {x.candidate_id: x for x in latest.values() if x.decision.value == "LOCK"}
    matched = set()
    for option in options:
        protected = {}
        for candidate in (
            *option.scenario.candidate_objects,
            *option.scenario.candidate_relations,
        ):
            decision = locks.get(candidate.candidate_id)
            if decision:
                protected[candidate.candidate_id] = {
                    "actor": decision.actor,
                    "reason": decision.reason,
                    "stage_run_id": decision.stage_run_id,
                    "value_digest": fingerprint(candidate.to_record()),
                }
                matched.add(candidate.candidate_id)
        if protected:
            option.scenario.metadata["staged_manual_locks"] = protected
    if matched != set(locks):
        raise EngineeringWorkspaceError("REGENERATION_STAGE_LOCK_REFERENCE_UNSUPPORTED")


def _inherit_parent_locks(parent, checkpoint, options):
    """Fresh executable caches cannot remove persisted manual protection."""
    generated = {x.candidate_package.option_key: x.scenario for x in options}
    latest = {}
    for decision in checkpoint.decisions:
        latest[(decision.stage_run_id, decision.candidate_id)] = decision
    reviewed = {x.scenario_id: x for x in parent.scenarios}
    for original in parent.workspace.options:
        current = reviewed[original.scenario.scenario_id]
        locks = current.metadata.get("staged_manual_locks", {})
        if not isinstance(locks, Mapping):
            raise EngineeringWorkspaceError("REGENERATION_PERSISTED_LOCK_CONFLICT")
        scenario = generated.get(original.option_key)
        if scenario is None:
            if locks:
                raise EngineeringWorkspaceError("REGENERATION_PERSISTED_LOCK_CONFLICT")
            continue
        releases = current.metadata.get("staged_lock_releases", [])
        if not isinstance(releases, list):
            raise EngineeringWorkspaceError("REGENERATION_PERSISTED_LOCK_CONFLICT")
        if releases:
            for release in releases:
                if (
                    not isinstance(release, Mapping)
                    or not isinstance(release.get("lock"), Mapping)
                    or release.get("lock_digest") != fingerprint(release["lock"])
                    or release.get("actor") != release["lock"].get("actor")
                ):
                    raise EngineeringWorkspaceError("REGENERATION_PERSISTED_LOCK_CONFLICT")
            scenario.metadata["staged_lock_releases"] = json.loads(json.dumps(releases))
        if not locks:
            continue
        old = {
            x.candidate_id: x
            for x in (
                *current.candidate_objects,
                *current.candidate_relations,
            )
        }
        new = {
            x.candidate_id: x
            for x in (*scenario.candidate_objects, *scenario.candidate_relations)
        }
        projected = scenario.metadata.setdefault("staged_manual_locks", {})
        for candidate_id, lock in locks.items():
            if (
                not isinstance(lock, Mapping)
                or not all(
                    isinstance(lock.get(k), str) and lock[k].strip()
                    for k in ("actor", "reason", "stage_run_id", "value_digest")
                )
                or candidate_id not in old
                or candidate_id not in new
                or fingerprint(old[candidate_id].to_record()) != lock["value_digest"]
                or fingerprint(new[candidate_id].to_record()) != lock["value_digest"]
                or (
                    candidate_id in projected
                    and any(
                        projected[candidate_id].get(key) != lock.get(key)
                        for key in ("actor", "reason", "stage_run_id", "value_digest")
                    )
                )
            ):
                raise EngineeringWorkspaceError("REGENERATION_PERSISTED_LOCK_CONFLICT")
            if any(
                x.candidate_id == candidate_id and x.decision.value != "LOCK"
                for x in latest.values()
            ):
                raise EngineeringWorkspaceError(
                    "REGENERATION_PERSISTED_LOCK_UNLOCK_ADAPTER_REQUIRED"
                )
            projected[candidate_id] = dict(lock)


@dataclass(frozen=True)
class NativeRegenerationPreview:
    checkpoint: StagedCheckpoint
    options: tuple
    parent_path: Path
    source_path: Path
    output_root: Path
    output_name: str
    actor: str
    reason: str
    output_crs: str | None
    parent_binding: dict
    parent_events: tuple
    source_sha256: str
    expires_at: datetime
    content_digest: str
    working_input_binding: dict = field(default_factory=dict)

    def basis(self):
        return {
            "checkpoint": self.checkpoint.basis(),
            "options": record(self.options),
            "parent_path": str(self.parent_path),
            "source_path": str(self.source_path),
            "output_root": str(self.output_root),
            "output_name": self.output_name,
            "actor": self.actor,
            "reason": self.reason,
            "output_crs": self.output_crs,
            "parent": self.parent_binding,
            "parent_review_events": list(self.parent_events),
            "source_sha256": self.source_sha256,
            "expires_at": self.expires_at.isoformat(),
            "publication_status": "NOT_PUBLISHED",
            "construction_grade": False,
            "working_input_binding": record(self.working_input_binding),
        }


def prepare_regeneration(
    checkpoint,
    parent_path,
    source_path,
    policy,
    *,
    output_root,
    output_name,
    actor,
    reason,
    output_crs=None,
    expires_at=None,
):
    """Prepare the full native artifact and lineage without writing any files."""
    return _prepare_regeneration(
        checkpoint,
        parent_path,
        source_path,
        policy,
        output_root=output_root,
        output_name=output_name,
        actor=actor,
        reason=reason,
        output_crs=output_crs,
        expires_at=expires_at,
        guard_parent=_standalone,
    )


def prepare_reviewed_regeneration(
    checkpoint, parent_path, source_path, policy, *, stage_decision_contexts, **kwargs
):
    """Explicitly adapt stage choices, retaining the standalone write guard."""
    return _prepare_regeneration(
        checkpoint, parent_path, source_path, policy,
        stage_decision_contexts=stage_decision_contexts,
        guard_parent=_standalone, **kwargs,
    )


def _prepare_regeneration(
    checkpoint,
    parent_path,
    source_path,
    policy,
    *,
    output_root,
    output_name,
    actor,
    reason,
    output_crs=None,
    expires_at=None,
    working_input_binding=None,
    stage_decision_contexts=None,
    guard_parent,
):
    if not isinstance(checkpoint, StagedCheckpoint):
        raise EngineeringWorkspaceError("REGENERATION_CHECKPOINT_INVALID")
    checkpoint.verify_current()
    guard_parent(parent_path)
    if (
        not isinstance(actor, str)
        or not actor.strip()
        or not isinstance(reason, str)
        or not reason.strip()
    ):
        raise EngineeringWorkspaceError("REGENERATION_ACTOR_REASON_REQUIRED")
    target = _target(output_root, output_name)
    parent, events = _parent(parent_path)
    source = Path(source_path).absolute()
    if source.is_symlink() or not source.is_file():
        raise EngineeringWorkspaceError("REGENERATION_SOURCE_UNSAFE")
    for protected in (parent.workspace.path, source.parent.resolve(strict=True)):
        if target.parent == protected or protected in target.parent.parents:
            raise EngineeringWorkspaceError("REGENERATION_ROOT_OVERLAPS_INPUT")
    if (parent.workspace.project_id, parent.workspace.scenario_id) != (
        checkpoint.result.request.project_id,
        checkpoint.result.request.scenario.scenario_id,
    ):
        raise EngineeringWorkspaceError("REGENERATION_SCOPE_MISMATCH")
    _validate_public_source_binding(checkpoint.result, source)
    options = build_engineering_options(checkpoint.result, policy)
    if stage_decision_contexts is None:
        _project_stage_locks(checkpoint, options)
    else:
        from .stage_decisions import inherit_stage_decisions, project_stage_decisions

        options = project_stage_decisions(
            checkpoint, options, contexts=stage_decision_contexts
        )
        options = inherit_stage_decisions(parent, checkpoint, options)
    _inherit_parent_locks(parent, checkpoint, options)
    if working_input_binding is not None:
        from .scoped_locks import project_scoped_locks

        options = project_scoped_locks(options, working_input_binding)
    expires_at = expires_at or datetime.now(timezone.utc) + timedelta(minutes=15)
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise EngineeringWorkspaceError("REGENERATION_EXPIRY_INVALID")
    binding = {
        "workspace_id": parent.workspace.workspace_id,
        "business_digest": parent.workspace.business_digest,
        "journal_digest": parent.journal_digest,
        "option_revisions": dict(parent.option_revisions),
        "immutable_files": dict(parent.workspace.manifest["files"]),
        "base_scenarios": {
            x.option_key: x.scenario.to_record() for x in parent.workspace.options
        },
    }
    preview = NativeRegenerationPreview(
        checkpoint,
        options,
        parent.workspace.path,
        source.resolve(strict=True),
        target.parent,
        output_name,
        actor,
        reason,
        output_crs or parent.workspace.output_crs,
        binding,
        tuple(events),
        _sha(source),
        expires_at,
        "",
        working_input_binding or {},
    )
    basis = preview.basis()
    if (
        len(json.dumps(basis, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        > MAX_LINEAGE_BYTES
    ):
        raise EngineeringWorkspaceError("REGENERATION_LINEAGE_SIZE_LIMIT")
    return replace(preview, content_digest=fingerprint(basis))


def _active_parent_events(basis):
    active = {}
    for event in basis["parent_review_events"]:
        stack = active.setdefault(event["option_key"], [])
        if event["transaction"]["action"] == "UNDO":
            stack.pop()
        else:
            stack.append(event)
    return sorted(
        (x for stack in active.values() for x in stack), key=lambda x: x["sequence"]
    )


def _projected_control_ids(basis):
    generated = {
        x["candidate_package"]["option_key"]: x["scenario"] for x in basis["options"]
    }
    result = []
    for event in _active_parent_events(basis):
        transaction = event["transaction"]
        if transaction["action"] != "UNLOCK":
            continue
        request = transaction["request"]
        lock = transaction["before"]["metadata"]["staged_manual_locks"][request["candidate_id"]]
        proof = {
            "candidate_id": request["candidate_id"], "lock": lock,
            "lock_digest": request["lock_digest"], "actor": request["actor"],
            "reason": request["reason"],
        }
        scenario = generated.get(event["option_key"], {})
        if proof in scenario.get("metadata", {}).get("staged_lock_releases", []):
            result.append(transaction["decision_id"])
    return result


def _carry_intents(basis):
    """Carry exact proposal decisions; releases already projected stay audit-only."""
    generated = {
        x["candidate_package"]["option_key"]: x["scenario"] for x in basis["options"]
    }

    def candidates(scenario):
        return {
            x["candidate_id"]: x
            for name in ("candidate_objects", "candidate_relations")
            for x in scenario[name]
        }

    carried, invalidated = [], []
    projected_controls = set(_projected_control_ids(basis))
    for event in _active_parent_events(basis):
        option, transaction = event["option_key"], event["transaction"]
        if transaction["decision_id"] in projected_controls:
            continue
        old = candidates(basis["parent"]["base_scenarios"][option])
        new = candidates(generated[option]) if option in generated else {}
        affected = {transaction["candidate_id"], *transaction["affected_object_ids"]}
        if all(key in old and old[key] == new.get(key) for key in affected):
            carried.append((option, transaction["request"]))
        else:
            invalidated.append(transaction["decision_id"])
    return carried, invalidated


def _bounded_record(lineage_path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate lineage key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("nonfinite lineage number")

    try:
        if lineage_path.is_symlink() or not lineage_path.is_file():
            raise ValueError("unsafe lineage path")
        with lineage_path.open("rb") as stream:
            payload = stream.read(MAX_LINEAGE_BYTES + 1)
        if len(payload) > MAX_LINEAGE_BYTES:
            raise ValueError("oversized lineage")
        lineage = json.loads(
            payload.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid
        )
        if not isinstance(lineage, dict):
            raise TypeError("invalid lineage record")
    except (OSError, ValueError, TypeError) as exc:
        raise EngineeringWorkspaceError("REGENERATION_LINEAGE_INVALID") from exc
    return lineage


def load_regeneration(path, *, expected_digest):
    """Validate a reopened native workspace against its approved lineage."""
    package = load_engineering_workspace(Path(path), writable=True)
    lineage = _bounded_record(package.path / "regeneration_lineage.json")
    basis = lineage["approval_basis"]
    if (
        fingerprint(basis) != expected_digest
        or lineage["approval_digest"] != expected_digest
    ):
        raise EngineeringWorkspaceError("REGENERATION_LINEAGE_CHANGED")
    binding = basis.get("working_input_binding", {})
    binding_path = package.path / "working_input_binding.json"
    if binding:
        if _bounded_record(binding_path) != binding:
            raise EngineeringWorkspaceError("REGENERATION_WORKING_BINDING_CHANGED")
    elif binding_path.exists():
        raise EngineeringWorkspaceError("REGENERATION_WORKING_BINDING_CHANGED")
    actual = {x.option_key: x for x in package.options}
    if (
        set(actual) != {x["candidate_package"]["option_key"] for x in basis["options"]}
        or _sha(package.source_gpkg) != basis["source_sha256"]
        or package.output_crs != basis["output_crs"]
    ):
        raise EngineeringWorkspaceError("REGENERATION_OUTPUT_CHANGED")
    for item in basis["options"]:
        option = actual[item["candidate_package"]["option_key"]]
        if (
            dict(option.candidate_package) != item["candidate_package"]
            or dict(option.engineering_snapshot) != item["engineering_snapshot"]
            or dict(option.scorecard) != item["scorecard"]
            or option.scenario.to_record() != item["scenario"]
        ):
            raise EngineeringWorkspaceError("REGENERATION_OUTPUT_CHANGED")
    snapshot, events = _parent(package.path)
    carried, invalidated = _carry_intents(basis)
    prefix = events[: len(carried)]
    if (
        len(prefix) != len(carried)
        or [(x["option_key"], x["transaction"]["request"]) for x in prefix] != carried
        or lineage["invalidated_parent_decision_ids"] != invalidated
        or lineage.get("projected_parent_control_decision_ids", [])
        != _projected_control_ids(basis)
    ):
        raise EngineeringWorkspaceError("REGENERATION_DECISION_LINEAGE_CHANGED")
    return snapshot.workspace, {
        **basis,
        "invalidated_parent_decision_ids": invalidated,
        "approval_digest": expected_digest,
    }


def persist_regeneration(preview, *, approved_digest, approved_by, failure_hook=None):
    """Build privately, preserve exact manual decisions, then publish one folder."""
    return _persist_regeneration(
        preview,
        approved_digest=approved_digest,
        approved_by=approved_by,
        failure_hook=failure_hook,
        guard_parent=_standalone,
    )


def _persist_regeneration(
    preview,
    *,
    approved_digest,
    approved_by,
    failure_hook=None,
    guard_parent,
    parent_lock=interprocess_lock,
):
    if (
        not isinstance(preview, NativeRegenerationPreview)
        or approved_digest != preview.content_digest
        or approved_by != preview.actor
        or fingerprint(preview.basis()) != preview.content_digest
    ):
        raise EngineeringWorkspaceError("REGENERATION_APPROVAL_CHANGED")
    preview.checkpoint.verify()
    target = _target(preview.output_root, preview.output_name)
    with (
        interprocess_lock(target),
        parent_lock(preview.parent_path / "review/review_journal.jsonl"),
    ):
        if target.exists() or target.is_symlink():
            return load_regeneration(target, expected_digest=preview.content_digest)[0]

        def guard():
            if fingerprint(preview.basis()) != preview.content_digest:
                raise EngineeringWorkspaceError("REGENERATION_APPROVAL_CHANGED")
            preview.checkpoint.verify_current()
            guard_parent(preview.parent_path)
            parent, _ = _parent(preview.parent_path)
            if (
                dict(parent.workspace.manifest["files"])
                != preview.parent_binding["immutable_files"]
            ):
                raise EngineeringWorkspaceError("REGENERATION_PARENT_CHANGED")
            if (
                parent.workspace.workspace_id,
                parent.workspace.business_digest,
                parent.journal_digest,
            ) != (
                preview.parent_binding["workspace_id"],
                preview.parent_binding["business_digest"],
                preview.parent_binding["journal_digest"],
            ):
                raise EngineeringWorkspaceError("REGENERATION_PARENT_CHANGED")
            if _sha(preview.source_path) != preview.source_sha256:
                raise EngineeringWorkspaceError("REGENERATION_SOURCE_CHANGED")
            if preview.expires_at <= datetime.now(timezone.utc):
                raise EngineeringWorkspaceError("REGENERATION_PREVIEW_EXPIRED")
            _target(preview.output_root, preview.output_name)

        guard()
        with TemporaryDirectory(
            prefix=".fw-regeneration-", dir=target.parent
        ) as temporary:
            child = write_engineering_workspace(
                preview.checkpoint.result,
                preview.options,
                preview.source_path,
                Path(temporary) / "workspace",
                output_crs=preview.output_crs,
                generated_at=preview.checkpoint.result.request.generated_at,
            )
            basis = preview.basis()
            if preview.working_input_binding:
                (child.path / "working_input_binding.json").write_text(
                    json.dumps(
                        preview.working_input_binding,
                        ensure_ascii=False,
                        sort_keys=True,
                        allow_nan=False,
                    ),
                    encoding="utf-8",
                )
            carried, invalidated = _carry_intents(basis)
            session = EngineeringReviewSession.open(child.path)
            for option, request in carried:
                decision = session.preview_decision(
                    option,
                    request["candidate_id"],
                    request["action"],
                    actor=request["actor"],
                    reason=request["reason"],
                    missing_information=request["missing_information"],
                    responsible_role=request["responsible_role"],
                    proposed_changes=request["proposed_changes"],
                    lock_digest=request.get("lock_digest"),
                )
                session.apply_decision(decision)
            lineage = {
                "approval_basis": basis,
                "approval_digest": preview.content_digest,
                "invalidated_parent_decision_ids": invalidated,
            }
            controls = _projected_control_ids(basis)
            if controls:
                lineage["projected_parent_control_decision_ids"] = controls
            (child.path / "regeneration_lineage.json").write_text(
                json.dumps(
                    lineage,
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                )
                + "\n",
                encoding="utf-8",
            )
            load_regeneration(child.path, expected_digest=preview.content_digest)
            if failure_hook:
                failure_hook("before_publish")
            guard()
            if target.exists() or target.is_symlink():
                raise EngineeringWorkspaceError("REGENERATION_OUTPUT_EXISTS")
            child.path.rename(target)
            if failure_hook:
                failure_hook("after_publish")
        return load_regeneration(target, expected_digest=preview.content_digest)[0]
