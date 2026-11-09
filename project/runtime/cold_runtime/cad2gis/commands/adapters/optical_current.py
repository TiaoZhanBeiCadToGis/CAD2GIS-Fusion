"""Detached optical current view and exact working-owned installation plans."""

import json
from uuid import uuid5

from cad2gis.commands.models import Change
from cad2gis.scene.models import EvidenceRecord, IssueRecord, SourceRecord, fingerprint
from cad2gis.scene.service import SceneError

from .current_projection import proposal_key
from .optical_protection import protected_value
from .working_state import overlay, state_of


def current_source(source, selected):
    result = source.model_copy(deep=True)
    removed = {o.fw_uuid for o in [*result.package.objects, *result.package.topology] if proposal_key(o)}
    result.package.objects = [o for o in result.package.objects if o.fw_uuid not in removed]
    result.package.topology = [r for r in result.package.topology if r.fw_uuid not in removed]
    result.package.evidence = [e for e in result.package.evidence if e.object_uuid not in removed]
    result.package.issues = [i for i in result.package.issues if not removed.intersection(i.object_uuids)]
    result.candidates = result.rich_candidates = result.native_topology = None
    result.project_validation.issue_uuids = [i for i in result.project_validation.issue_uuids if i in {r.fw_uuid for r in result.package.issues}]
    result.design_validation.issue_uuids = [i for i in result.design_validation.issue_uuids if i in {r.fw_uuid for r in result.package.issues}]
    result.source_binding["optical_current"] = selected
    return result


def install_plan(host, req, snapshot, params, layer, manifest_sha):
    before = state_of(snapshot)
    state = before.model_copy(deep=True)
    previous = state.stage_reviews.get("installed_optical")
    incoming = {str(r.fw_uuid): r for r in [*layer.objects, *layer.topology]}
    if previous:
        existing = {str(r.fw_uuid): r for r in [*state.objects, *state.topology]}
        if any(k not in existing or fingerprint(existing[k]) != v for k, v in previous["record_digests"].items()):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_MANUAL_EDIT_ADAPTER_REQUIRED")
        old_ids = set(previous["identity_map"].values())
        for key, lock in state.locks.items():
            old, new = existing.get(key), incoming.get(key)
            if (old is None or new is None or lock["value_digest"] != fingerprint(old)
                    or protected_value(old) != protected_value(new)):
                raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCK_VALUE_CONFLICT")
        for name in ("objects", "topology"):
            setattr(state, name, [r for r in getattr(state, name) if str(r.fw_uuid) not in old_ids])
        state.evidence = [r for r in state.evidence if str(r.fw_uuid) not in previous["evidence_uuids"]]
        state.issues = [r for r in state.issues if str(r.fw_uuid) not in previous["issue_uuids"]]
        state.sources = [s for s in state.sources if str(s.source_uuid) != previous["source_uuid"]]
    elif state.locks or state.stage_reviews.get("installed_generation"):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_PROTECTION_ADAPTER_REQUIRED")
    source_id = uuid5(req.request_id, "optical-working-source")
    state.sources.append(SourceRecord(
        source_uuid=source_id, identity={"provider": "OPTICAL_RESEARCH", "dataset_id": host.bindings.dataset_id,
        "native_id": str(req.request_id)}, sha256=manifest_sha, license="PROJECT_RESEARCH_OUTPUT",
        captured_at="NOT_RECORDED", transformation="OPTICAL_EXACT_WORKING_INSTALLATION", confirmed=True))
    rows = [*layer.objects, *layer.topology]
    evidence = []
    for row in rows:
        proof = uuid5(req.request_id, "optical-candidate:" + str(row.fw_uuid))
        row.evidence_uuids.append(proof)
        evidence.append(EvidenceRecord(fw_uuid=proof, object_uuid=row.fw_uuid, source_uuid=source_id,
            source_entity_id=layer.solution_digest, field_name="optical_working_installation",
            raw_value={"actor_id": req.actor_id, "reason": params["reason"]},
            normalized_value={"artifact_ref": params["artifact_ref"], "solution_digest": layer.solution_digest,
                                  "authority": "RESEARCH_ASSUMPTION", "engineering_approval": False},
            grade="DERIVED_RESEARCH", rule_id="OPTICAL_EXPLICIT_WORKING_INSTALLATION", rule_version="1.13", confirmed=False))
    state.objects.extend(layer.objects)
    state.topology.extend(layer.topology)
    state.evidence.extend(evidence)
    for key, lock in state.locks.items():
        state.locks[key] = {**lock, "value_digest": fingerprint(incoming[key]),
                            "optical_rebound_by_request": str(req.request_id)}
    missing = sorted({p for o in layer.objects for p in o.properties["pending_items"]})
    issues = [IssueRecord(fw_uuid=uuid5(req.request_id, "optical-missing:" + p), rule_id=p,
        severity="BLOCKER", object_uuids=[r.fw_uuid for r in rows], blocks_publication=True,
        message_key="optical." + p.lower()) for p in missing]
    state.issues.extend(issues)
    selected = {"artifact_ref": params["artifact_ref"], "artifact_manifest_sha256": manifest_sha,
        "solution_digest": layer.solution_digest, "identity_map": {k: str(v) for k, v in layer.identity_map.items()},
        "installation_request_id": str(req.request_id), "source_uuid": str(source_id),
        "evidence_uuids": [str(e.fw_uuid) for e in evidence], "issue_uuids": [str(i.fw_uuid) for i in issues],
        "record_digests": {str(r.fw_uuid): fingerprint(r) for r in rows},
        "missing_items": missing, "actor_id": req.actor_id, "reason": params["reason"]}
    state.stage_reviews["installed_optical"] = selected
    state.imports["OPTICAL:" + str(req.request_id)] = {
        "artifact_ref": params["artifact_ref"], "solution_digest": layer.solution_digest,
        "missing_items": missing, "construction_grade": False}
    state.dirty_uuids = sorted(set(state.dirty_uuids) | {str(r.fw_uuid) for r in rows})
    state.recomputation = None
    overlay(current_source(host._source(), selected), state)
    encoded = state.to_record()
    if len(json.dumps(encoded, allow_nan=False).encode("utf-8")) > 24 * 1024 * 1024:
        raise SceneError("INVALID_REQUEST", reason="WORKING_STATE_SIZE_LIMIT")
    semantic = {"working_state": encoded, "requires_revalidation": True,
                    "optical_installation": {"artifact_ref": params["artifact_ref"], "artifact_manifest_sha256": manifest_sha,
                        "solution_digest": layer.solution_digest, "identity_map": selected["identity_map"],
                        "installed_object_count": len(layer.objects), "installed_relation_count": len(layer.topology)}}
    return semantic, [Change(operation="UPDATE", target={"fw_uuid": host.bindings.project_uuid, "object_type": "PROJECT"},
                             field="$optical_current", before=before.to_record(), after=encoded)]
