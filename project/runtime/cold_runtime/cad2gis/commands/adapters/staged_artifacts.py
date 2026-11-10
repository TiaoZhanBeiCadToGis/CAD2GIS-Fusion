"""Frozen effective-input jobs; executable stages are reconstructed, not unpickled."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pyogrio

from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.real import ReadSnapshot
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.native_regeneration import _prepare_regeneration
from cad2gis.design.staged_generation import generate_staged
from cad2gis.design.stages import StageDecision
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .generation_input import bindings_for, project_working_input
from .survey import _sha


def configuration_files(template):
    try:
        root = Path(template.config_root).resolve(strict=True)
        if not root.is_dir():
            raise OSError("configuration directory unavailable")
        return {
            path.relative_to(root).as_posix(): _sha(path)
            for path in sorted(root.rglob("*"))
            if path.is_file()
            and path.suffix.casefold() in {".yaml", ".yml", ".json", ".csv"}
        }
    except OSError as exc:
        raise SceneError(
            "VERSION_CONFLICT", reason="REGISTERED_GENERATION_CONFIG_CHANGED"
        ) from exc


def registration(template):
    return fingerprint(
        {
            "project": template.project_id,
            "scenario": template.scenario.scenario_id,
            "profile": template.scenario.profile_id,
            "seed": template.scenario.random_seed,
            "masked_fields": list(template.scenario.masked_fields),
            "config": str(template.config_root),
            "configuration_files": configuration_files(template),
            "columns": {
                k: list(v.columns) for k, v in template.scenario.public_layers.items()
            },
            "evidence": [
                {
                    "layer": x.layer,
                    "code": x.object_code,
                    "field": x.field,
                    "status": x.status.value,
                    "source_ref": x.source_ref,
                    "rule": x.rule_id,
                    "visibility": x.visibility,
                }
                for x in template.scenario.evidence
                if x.visibility == "PUBLIC"
            ],
        }
    )


def _path(host, key):
    parent = host.scratch_root / "generation_jobs"
    parent.mkdir(exist_ok=True)
    target = parent / str(UUID(str(key)))
    if parent.is_symlink() or target.is_symlink():
        raise SceneError("INVALID_REQUEST", reason="GENERATION_JOB_PATH_UNSAFE")
    return target


def open_job(host, key, expected_sha=None):
    root = _path(host, key)
    if (
        expected_sha
        and _sha(relative_file(root, "conversion_bundle.json")) != expected_sha
    ):
        raise SceneError("PREVIEW_MISMATCH", reason="GENERATION_JOB_CHANGED")
    pins = verify_artifacts(root)
    job = _read_json(relative_file(root, "generation.json"))
    if pins["metadata"].get("job_digest") != fingerprint(job) or pins["metadata"].get(
        "generation_id"
    ) != str(key):
        raise SceneError("PREVIEW_MISMATCH", reason="GENERATION_JOB_CHANGED")
    return root, job, _sha(root / "conversion_bundle.json")


def _source(projected, path):
    by_code = {
        (v["object_type"], v.get("projected_code")): key
        for key, v in projected.identity_map.items()
        if v["input"]
    }
    for name, source in projected.request.scenario.public_layers.items():
        frame = source.copy(deep=True)
        frame["FW_UUID"] = [
            by_code[(name, str(row.CODE))] for _, row in frame.iterrows()
        ]
        for column in frame.columns:
            if column == frame.geometry.name:
                continue
            frame[column] = frame[column].map(
                lambda x: (
                    json.dumps(x, ensure_ascii=False, sort_keys=True)
                    if isinstance(x, (dict, list))
                    else x
                )
            )
        storage_fid = "__fw_storage_fid"
        occupied = {str(x).casefold() for x in frame.columns}
        while storage_fid.casefold() in occupied:
            storage_fid += "_"
        try:
            pyogrio.write_dataframe(
                frame,
                path,
                layer=name,
                driver="GPKG",
                layer_options={"FID": storage_fid},
                geometry_type={
                    "SITE": "Point",
                    "BOITE": "Point",
                    "PTECH": "Point",
                    "IMB": "Point",
                    "CABLE": "LineString",
                    "INFRASTRUCTURE": "LineString",
                    "ZPM": "Polygon",
                    "ZNRO": "Polygon",
                }[name],
            )
        except (
            pyogrio.errors.CRSError,
            pyogrio.errors.DataLayerError,
            pyogrio.errors.DataSourceError,
            pyogrio.errors.FeatureError,
            pyogrio.errors.FieldError,
            pyogrio.errors.GeometryError,
        ) as exc:
            raise SceneError(
                "INVALID_REQUEST", reason="EFFECTIVE_SOURCE_WRITE_FAILED"
            ) from exc


def _candidate_binding(host, projected, checkpoint, generation_id, *, generator=generate_staged, scoped_locks=False):
    options = build_engineering_options(checkpoint.result, host.scoring_policy)
    canonical = {
        f"{x['object_type']}:{x.get('projected_code')}": key
        for key, x in projected.identity_map.items()
        if x["input"]
    }
    generated_bindings = IdentityBindings(
        host.bindings.project_uuid,
        host.bindings.dataset_id + ":generation:" + str(generation_id),
    )
    parent = host._generation_workspace() if scoped_locks else host._native().workspace
    native_base = {x.option_key: x.scenario for x in parent.options}
    by_option = {x.candidate_package.option_key: x.scenario for x in options}
    locks = []
    scoped = []
    for key, lock in projected.locks.items():
        original = projected.identity_map.get(key, {})
        candidate_id = original.get("native_candidate_id")
        option = original.get("native_option")
        if not candidate_id:
            continue
        old = {
            x.candidate_id: x
            for x in (
                *native_base[option].candidate_objects,
                *native_base[option].candidate_relations,
            )
        }
        new = (
            {
                x.candidate_id: x
                for x in (
                    *by_option[option].candidate_objects,
                    *by_option[option].candidate_relations,
                )
            }
            if option in by_option
            else {}
        )
        if (
            candidate_id not in old
            or candidate_id not in new
            or old[candidate_id].to_record() != new[candidate_id].to_record()
        ):
            raise SceneError(
                "VERSION_CONFLICT", reason="MANUAL_LOCK_REGENERATION_CONFLICT"
            )
        run = next(
            (
                x
                for x in (
                    *checkpoint.result.native_result.common_stage_runs,
                    *(
                        run
                        for branch in checkpoint.result.native_result.options
                        for run in branch.stage_runs
                    ),
                )
                if candidate_id in x.candidate_ids
            ),
            None,
        )
        if run is None:
            raise SceneError(
                "VERSION_CONFLICT", reason="MANUAL_LOCK_REGENERATION_CONFLICT"
            )
        if scoped_locks:
            scoped.append({
                "option_key": option, "candidate_id": candidate_id, "object_uuid": key,
                "stage_run_id": run.stage_run_id, "value_digest": fingerprint(new[candidate_id].to_record()),
                "lock": lock,
            })
            continue
        decision = StageDecision(
            run.stage_run_id,
            candidate_id,
            "LOCK",
            lock["actor_id"],
            lock["reason"],
            checkpoint.result.request.generated_at,
        )
        if not any(x.business_digest == decision.business_digest for x in locks):
            locks.append(decision)
    if locks:
        executed = checkpoint.executed_stages
        checkpoint = generator(
            checkpoint.result.request, previous=checkpoint, decisions=locks
        )
        checkpoint = replace(checkpoint, executed_stages=executed, content_digest="")
        checkpoint = replace(checkpoint, content_digest=fingerprint(checkpoint.basis()))
    mapping = {}
    for option, scenario in by_option.items():
        entries = {}
        for kind, items in [
            ("candidate", scenario.candidate_objects),
            ("candidate-relation", scenario.candidate_relations),
        ]:
            for candidate in items:
                entries[candidate.candidate_id] = {
                    "candidate_uuid": str(
                        generated_bindings.resolve(
                            kind, candidate.candidate_id, scope=option
                        )
                    ),
                    "source_uuids": sorted(
                        {
                            canonical[x]
                            for x in candidate.source_objects
                            if x in canonical
                        }
                    ),
                    "unresolved_source_refs": sorted(
                        {x for x in candidate.source_objects if x not in canonical}
                    ),
                }
        mapping[option] = entries
    binding = {
        "schema_version": "1.0",
        "generation_ref": str(generation_id),
        "project_uuid": str(host.bindings.project_uuid),
        "dataset_id": generated_bindings.dataset_id,
        "effective_snapshot": projected.snapshot.to_record(),
        "effective_input_digest": projected.content_digest,
        "identity_map": projected.identity_map,
        "candidate_identity_map": mapping,
        "locks": projected.locks,
        "identity_mapping_count": projected.identity_mapping_count,
        "configuration_files": configuration_files(host.generation_template),
        "publication_status": "NOT_PUBLISHED",
        "construction_grade": False,
    }
    if scoped_locks:
        binding["scoped_native_locks"] = scoped
    return checkpoint, binding


def reconstruct(host, root, job):
    if job.get("generator_contract") in {"1.9", "1.10", "1.11"}:
        handler = getattr(host, "_reconstruct_incremental", None)
        if handler is None:
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="INCREMENTAL_ADAPTER_REQUIRED")
        return handler(root, job)
    if (
        job["registration"] != registration(host.generation_template)
        or job["engine_digest"] != host._engine()
    ):
        raise SceneError("VERSION_CONFLICT", reason="STAGED_GENERATOR_CHANGED")
    snapshot = ReadSnapshot.model_validate(
        _read_json(relative_file(root, "working_snapshot.json"))
    )
    template = replace(
        host.generation_template,
        generated_at=datetime.fromisoformat(job["generated_at"]),
    )
    projected = project_working_input(
        snapshot,
        template,
        bindings=bindings_for(host),
        native_workspace=host._generation_workspace(),
    )
    projected.verify()
    if projected.content_digest != job["effective_input_digest"]:
        raise SceneError("PREVIEW_MISMATCH", reason="WORKING_INPUT_CHANGED")
    source = relative_file(root, "effective_input.gpkg")
    scenario = replace(
        projected.request.scenario,
        source_fingerprints={
            **projected.request.scenario.source_fingerprints,
            "PUBLIC_SURVEY_GPKG": _sha(source).upper(),
        },
    )
    checkpoint = generate_staged(replace(projected.request, scenario=scenario))
    if checkpoint.result.option_count == 0:
        raise SceneError(
            "CAPABILITY_UNAVAILABLE",
            reason="STAGED_GENERATION_BLOCKED",
            blocked_reason_codes=list(checkpoint.result.blocked_reason_codes),
        )
    checkpoint, binding = _candidate_binding(
        host, projected, checkpoint, job["generation_id"]
    )
    preview = _prepare_regeneration(
        checkpoint,
        host.workspace_path,
        source,
        host.scoring_policy,
        output_root=host.generation_root,
        output_name=job["params"]["output_name"],
        actor=host.actor_id,
        reason=job["params"]["reason"],
        output_crs=snapshot.package.manifest.project_crs,
        expires_at=datetime.fromisoformat(job["generated_at"]) + timedelta(hours=1),
        working_input_binding=binding,
        guard_parent=host._managed_parent,
    )
    return preview


def prepare_job(host, req, snapshot, params):
    root = _path(host, req.request_id)
    with interprocess_lock(root):
        if root.exists():
            root, job, sha = open_job(host, req.request_id)
            if job["request_digest"] != fingerprint(req) or job[
                "snapshot_digest"
            ] != fingerprint(snapshot):
                raise SceneError(
                    "IDEMPOTENCY_CONFLICT", reason="GENERATION_REQUEST_CHANGED"
                )
            preview = reconstruct(host, root, job)
            if preview.content_digest != job["generation_digest"]:
                raise SceneError(
                    "PREVIEW_MISMATCH", reason="GENERATION_APPROVAL_CHANGED"
                )
        else:
            if (host.generation_root / params["output_name"]).exists():
                raise SceneError(
                    "INVALID_REQUEST", reason="GENERATION_DESTINATION_EXISTS"
                )
            with TemporaryDirectory(
                prefix=".fw-generation-", dir=root.parent
            ) as temporary:
                staging = Path(temporary) / "job"
                staging.mkdir()
                now = datetime.now(timezone.utc)
                template = replace(host.generation_template, generated_at=now)
                projected = project_working_input(
                    snapshot,
                    template,
                    bindings=bindings_for(host),
                    native_workspace=host._generation_workspace(),
                )
                _source(projected, staging / "effective_input.gpkg")
                (staging / "working_snapshot.json").write_text(
                    json.dumps(
                        snapshot.to_record(), ensure_ascii=False, allow_nan=False
                    ),
                    encoding="utf-8",
                )
                job = {
                    "generation_id": str(req.request_id),
                    "request_digest": fingerprint(req),
                    "snapshot_digest": fingerprint(snapshot),
                    "effective_input_digest": projected.content_digest,
                    "generated_at": now.isoformat(),
                    "registration": registration(host.generation_template),
                    "configuration_files": configuration_files(
                        host.generation_template
                    ),
                    "engine_digest": host._engine(),
                    "params": params,
                }
                preview = reconstruct(host, staging, job)
                # Seal the final path, but publish only a complete frozen job.
                preview = replace(
                    preview,
                    source_path=root / "effective_input.gpkg",
                    content_digest="",
                )
                preview = replace(preview, content_digest=fingerprint(preview.basis()))
                job["generation_digest"] = preview.content_digest
                job["option_count"] = preview.checkpoint.result.option_count
                job["source_object_count"] = sum(
                    x["input"] for x in projected.identity_map.values()
                )
                job["identity_mapping_count"] = projected.identity_mapping_count
                job["locked_object_count"] = len(projected.locks)
                (staging / "generation.json").write_text(
                    json.dumps(job, ensure_ascii=False, allow_nan=False),
                    encoding="utf-8",
                )
                (staging / "generation_preview.json").write_text(
                    json.dumps(preview.basis(), ensure_ascii=False, allow_nan=False),
                    encoding="utf-8",
                )
                freeze_artifacts(
                    staging,
                    {
                        "artifact_kind": "STAGED_GENERATION_INPUT",
                        "generation_id": str(req.request_id),
                        "job_digest": fingerprint(job),
                    },
                )
                staging.rename(root)
            root, job, sha = open_job(host, req.request_id)
    host._generation_cache[str(req.request_id)] = preview
    return {
        "generation_ref": str(req.request_id),
        "generation_manifest_sha256": sha,
        **{
            key: job[key]
            for key in (
                "generation_digest",
                "effective_input_digest",
                "option_count",
                "source_object_count",
                "identity_mapping_count",
                "locked_object_count",
            )
        },
        "output_name": params["output_name"],
        "registry_digest": fingerprint(host.generation_root.as_posix()),
    }
