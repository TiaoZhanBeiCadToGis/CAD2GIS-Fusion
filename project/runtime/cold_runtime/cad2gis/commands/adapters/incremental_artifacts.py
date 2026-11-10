"""Sealed typed checkpoints and exact input jobs for managed stage reuse."""

import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from cad2gis.commands.execution_store import stored_result
from cad2gis.commands.real import ReadSnapshot
from cad2gis.design.checkpoint_storage import read_checkpoint, write_checkpoint
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.engineering_workspace_review import read_engineering_review_snapshot
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.native_regeneration import (
    _carry_intents,
    _prepare_regeneration,
    load_regeneration,
)
from cad2gis.design.staged_generation import (
    effective_input_binding,
    generate_effective_staged,
)
from cad2gis.scene.conversion_artifacts import freeze_artifacts, relative_file
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .generation_input import bindings_for, project_working_input
from .staged_artifacts import (
    _candidate_binding,
    _path,
    _source,
    configuration_files,
    open_job,
    registration,
)
from .survey import _sha

GENERATION_COMMANDS = {"design.regenerate_working_copy", "design.regenerate_affected", "design.apply_pbo_location"}


@dataclass(frozen=True)
class GenerationSource:
    record: dict
    root: Path
    job: dict
    checkpoint: object
    workspace: object
    lineage: dict
    binding: dict
    raw_scenarios: dict
    reviewed: object
    coordinated_event_count: int = 0


def open_generation(host, execution_id):
    record = host.store.get(UUID(str(execution_id)))
    if (
        record is None or record["state"] != "COMPLETED"
        or stored_result(record["result"]).status != "SUCCEEDED"
        or record["intent"]["request"]["command_id"] not in GENERATION_COMMANDS
        or record["intent"]["request"]["context"]["project_uuid"] != str(host.bindings.project_uuid)
    ):
        raise SceneError("NOT_FOUND", reason="COMPLETED_GENERATION_REQUIRED")
    expected = record["plan"]["native_semantic"]["regeneration"]
    root, job, _ = open_job(host, expected["generation_ref"], expected["generation_manifest_sha256"])
    supported = {'1.9', '1.10', '1.11'} if getattr(host, 'supports_planning_controls', False) else {'1.9'}
    if job.get("generator_contract") not in supported:
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="INCREMENTAL_CHECKPOINT_REQUIRED")
    checkpoint = read_checkpoint(
        relative_file(root, "result_checkpoint.json"), expected_digest=expected["checkpoint_digest"],
        config_root=host.generation_template.config_root,
    )
    workspace, lineage = load_regeneration(host._generation_target(expected),
                                          expected_digest=expected["generation_digest"])
    binding = lineage["working_input_binding"]
    if binding["project_uuid"] != str(host.bindings.project_uuid):
        raise SceneError("CONTEXT_MISMATCH")
    raw = _read_json(relative_file(root, "review_base_scenarios.json"))
    controlled = getattr(host, '_known_generation_events', lambda *_: 0)(execution_id, workspace)
    return GenerationSource(record, root, job, checkpoint, workspace, lineage, binding, raw,
                            read_engineering_review_snapshot(workspace.path), controlled)


def source_pointer(source):
    expected = source.record["plan"]["native_semantic"]["regeneration"]
    return {
        "execution_id": source.record["execution_id"],
        "generation_ref": expected["generation_ref"],
        "generation_manifest_sha256": expected["generation_manifest_sha256"],
        "generation_digest": expected["generation_digest"],
        "checkpoint_digest": source.checkpoint.content_digest,
        "native_journal_digest": source.reviewed.journal_digest,
    }


def check_source_pointer(host, pointer):
    actual = open_generation(host, pointer["execution_id"])
    if source_pointer(actual) != pointer:
        raise SceneError("VERSION_CONFLICT", reason="STAGED_SOURCE_REVIEW_CHANGED")
    return actual


def source_reviews_require_adapter(source):
    return source.reviewed.event_count != len(_carry_intents(source.lineage)[0]) + source.coordinated_event_count


def ensure_source_reviews_supported(source):
    if source_reviews_require_adapter(source):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGED_SOURCE_NATIVE_REVIEW_ADAPTER_REQUIRED")


def _latest_generation(host):
    rows = [x for x in host.store.records()
            if x["intent"]["request"]["command_id"] in GENERATION_COMMANDS
            and stored_result(x["result"]).status == "SUCCEEDED"
            and x["plan"].get("native_semantic", {}).get("regeneration", {}).get("generator_contract") in
            ({'1.9', '1.10', '1.11'} if getattr(host, 'supports_planning_controls', False) else {'1.9'})]
    return max(rows, key=lambda x: x["result"]["receipt"]["revision_after"]) if rows else None


def _active_modifications(host):
    stacks = {}
    for event in host._native()._events:
        stack = stacks.setdefault(event["option_key"], [])
        if event["transaction"]["action"] == "UNDO":
            stack.pop()
        else:
            stack.append(event)
    if any(x["transaction"]["action"] == "MODIFY" for stack in stacks.values() for x in stack):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGED_MANUAL_MODIFICATION_ADAPTER_REQUIRED")


def reconstruct_incremental(host, root, job):
    if job["registration"] != registration(host.generation_template) or job["engine_digest"] != host._engine():
        raise SceneError("VERSION_CONFLICT", reason="STAGED_GENERATOR_CHANGED")
    if job["base_source"] is not None:
        check_source_pointer(host, job["base_source"])
    checkpoint = read_checkpoint(relative_file(root, "result_checkpoint.json"),
                                 expected_digest=job["checkpoint_digest"],
                                 config_root=host.generation_template.config_root)
    checkpoint.verify_current()
    snapshot = ReadSnapshot.model_validate(_read_json(relative_file(root, "working_snapshot.json")))
    template = replace(host.generation_template, generated_at=datetime.fromisoformat(job["generated_at"]))
    projected = project_working_input(snapshot, template, bindings=bindings_for(host),
                                     native_workspace=host._generation_workspace())
    if projected.content_digest != job["effective_input_digest"]:
        raise SceneError("PREVIEW_MISMATCH", reason="WORKING_INPUT_CHANGED")
    binding = _read_json(relative_file(root, "working_input_binding.json"))
    if binding["effective_snapshot"] != snapshot.to_record() or binding["effective_input_digest"] != projected.content_digest:
        raise SceneError("PREVIEW_MISMATCH", reason="WORKING_INPUT_CHANGED")
    preview = _prepare_regeneration(
        checkpoint, host.workspace_path, relative_file(root, "effective_input.gpkg"), host.scoring_policy,
        output_root=host.generation_root, output_name=job["params"]["output_name"],
        actor=host.actor_id, reason=job["params"]["reason"],
        output_crs=snapshot.package.manifest.project_crs,
        expires_at=datetime.fromisoformat(job["generated_at"]) + timedelta(hours=1),
        working_input_binding=binding, stage_decision_contexts=job["stage_decision_contexts"],
        guard_parent=host._managed_parent,
    )
    return preview


def prepare_incremental_job(host, req, snapshot, params):
    root = _path(host, req.request_id)
    with interprocess_lock(root):
        if root.exists():
            root, job, sha = open_job(host, req.request_id)
            if job["request_digest"] != fingerprint(req) or job["snapshot_digest"] != fingerprint(snapshot):
                raise SceneError("IDEMPOTENCY_CONFLICT", reason="GENERATION_REQUEST_CHANGED")
            preview = reconstruct_incremental(host, root, job)
            if preview.content_digest != job["generation_digest"]:
                raise SceneError("PREVIEW_MISMATCH", reason="GENERATION_APPROVAL_CHANGED")
        else:
            if (host.generation_root / params["output_name"]).exists():
                raise SceneError("INVALID_REQUEST", reason="GENERATION_DESTINATION_EXISTS")
            _active_modifications(host)
            previous_source = None
            if req.command_id in {"design.regenerate_affected", "design.apply_pbo_location"}:
                previous_source = open_generation(host, params["base_execution_id"])
            else:
                latest = _latest_generation(host)
                if latest:
                    previous_source = open_generation(host, latest["execution_id"])
            if previous_source is not None:
                ensure_source_reviews_supported(previous_source)
            with TemporaryDirectory(prefix=".fw-incremental-", dir=root.parent) as temporary:
                staging = Path(temporary) / "job"
                staging.mkdir()
                now = datetime.now(timezone.utc)
                projected = project_working_input(
                    snapshot, replace(host.generation_template, generated_at=now),
                    bindings=bindings_for(host), native_workspace=host._generation_workspace(),
                )
                _source(projected, staging / "effective_input.gpkg")
                scenario = replace(projected.request.scenario, source_fingerprints={
                    **projected.request.scenario.source_fingerprints,
                    "PUBLIC_SURVEY_GPKG": _sha(staging / "effective_input.gpkg").upper(),
                })
                request = replace(projected.request, scenario=scenario)
                previous = previous_source.checkpoint if previous_source else None
                decisions = host._review_decisions(previous, snapshot)
                changed = params["changed_stages"] if req.command_id == "design.regenerate_affected" else ["INPUT_AUDIT"]
                builder = getattr(host, '_build_incremental_checkpoint', None)
                checkpoint = (
                    builder(req, snapshot, previous_source, request, previous, changed, decisions, params, now)
                    if builder else generate_effective_staged(request, previous=previous,
                                                              changed_stages=changed, decisions=decisions)
                )
                if checkpoint.result.option_count == 0:
                    raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGED_GENERATION_BLOCKED",
                                     blocked_reason_codes=list(checkpoint.result.blocked_reason_codes))
                checkpoint, binding = _candidate_binding(host, projected, checkpoint, req.request_id,
                                                         generator=generate_effective_staged, scoped_locks=True)
                contexts = host._review_contexts(checkpoint, snapshot,
                                                  previous_source.job["stage_decision_contexts"] if previous_source else {})
                base = source_pointer(previous_source) if previous_source else None
                binding["incremental_basis"] = {
                    "base_source": base, "business_input_digest": checkpoint.input_binding,
                    "executed_stages": list(checkpoint.executed_stages),
                    "stage_reviews": snapshot.source_binding.get("working_state", {}).get("stage_reviews", {}),
                }
                (staging / "working_snapshot.json").write_text(json.dumps(snapshot.to_record(), ensure_ascii=False, allow_nan=False), encoding="utf-8")
                (staging / "working_input_binding.json").write_text(json.dumps(binding, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                raw = {x.candidate_package.option_key: x.scenario.to_record()
                       for x in build_engineering_options(checkpoint.result, host.scoring_policy)}
                (staging / "review_base_scenarios.json").write_text(json.dumps(raw, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                write_checkpoint(staging / "result_checkpoint.json", checkpoint)
                job = {
                    "generator_contract": getattr(host, "native_generator_contract", host.request_type.model_fields['contract_version'].default),
                    "generation_id": str(req.request_id),
                    "request_digest": fingerprint(req), "snapshot_digest": fingerprint(snapshot),
                    "effective_input_digest": projected.content_digest, "generated_at": now.isoformat(),
                    "registration": registration(host.generation_template),
                    "configuration_files": configuration_files(host.generation_template),
                    "engine_digest": host._engine(), "params": params, "base_source": base,
                    "stage_decision_contexts": contexts, "checkpoint_digest": checkpoint.content_digest,
                    "business_input_digest": effective_input_binding(request),
                    "base_execution_id": previous_source.record["execution_id"] if previous_source else None,
                    "executed_stages": list(checkpoint.executed_stages),
                    "stage_decision_count": len(checkpoint.decisions),
                    "superseded_stage_decision_count": len(checkpoint.superseded_decisions),
                    "option_count": checkpoint.result.option_count,
                    "source_object_count": sum(x["input"] for x in projected.identity_map.values()),
                    "identity_mapping_count": projected.identity_mapping_count,
                    "locked_object_count": len(projected.locks),
                }
                preview = reconstruct_incremental(host, staging, job)
                preview = replace(preview, source_path=root / "effective_input.gpkg", content_digest="")
                preview = replace(preview, content_digest=fingerprint(preview.basis()))
                job["generation_digest"] = preview.content_digest
                (staging / "generation.json").write_text(json.dumps(job, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                freeze_artifacts(staging, {"artifact_kind": "STAGED_GENERATION_INPUT",
                                          "generation_id": str(req.request_id), "job_digest": fingerprint(job)})
                staging.rename(root)
            root, job, sha = open_job(host, req.request_id)
    host._generation_cache[str(req.request_id)] = preview
    keys = (
        "generator_contract", "generation_digest", "effective_input_digest", "option_count",
        "source_object_count", "identity_mapping_count", "locked_object_count", "checkpoint_digest",
        "business_input_digest", "base_execution_id", "executed_stages", "stage_decision_count",
        "superseded_stage_decision_count",
    )
    return {"generation_ref": str(req.request_id), "generation_manifest_sha256": sha,
            **{key: job[key] for key in keys}, "output_name": params["output_name"],
            "registry_digest": fingerprint(host.generation_root.as_posix())}
