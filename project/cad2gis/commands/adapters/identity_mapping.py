"""Detached identity references; never merge canonical attributes or demand."""

from uuid import uuid5

from pydantic import ValidationError

from cad2gis.commands.archive_models import IdentityMapping
from cad2gis.scene.models import IssueRecord, fingerprint
from cad2gis.scene.service import SceneError


def map_conversion(snapshot, incoming, mappings, *, locked_uuids):
    try:
        pairs = [IdentityMapping.model_validate(x) for x in mappings]
    except (ValidationError, ValueError, TypeError) as exc:
        raise SceneError("INVALID_REQUEST", reason="IDENTITY_MAPPING_INVALID") from exc
    if (
        not pairs
        or len(pairs) > 200
        or len({x.source_uuid for x in pairs}) != len(pairs)
        or len({x.target_uuid for x in pairs}) != len(pairs)
    ):
        raise SceneError("INVALID_REQUEST", reason="IDENTITY_MAPPING_NOT_ONE_TO_ONE")
    if (
        incoming.manifest.project_uuid,
        incoming.manifest.scene_uuid,
        incoming.manifest.sample_kind,
    ) != (
        snapshot.package.manifest.project_uuid,
        snapshot.package.manifest.scene_uuid,
        snapshot.package.manifest.sample_kind,
    ):
        raise SceneError("CONTEXT_MISMATCH")
    sources = {x.fw_uuid: x for x in incoming.objects}
    targets = {x.fw_uuid: x for x in snapshot.package.objects}
    lookup, audit = {}, []
    for pair in pairs:
        if pair.source_uuid not in sources or pair.target_uuid not in targets:
            raise SceneError("NOT_FOUND", reason="IDENTITY_MAPPING_OBJECT_UNKNOWN")
        original, target = sources[pair.source_uuid], targets[pair.target_uuid]
        if pair.source_uuid in targets and pair.source_uuid != pair.target_uuid:
            raise SceneError(
                "INVALID_REQUEST", reason="IDENTITY_MAPPING_EXISTING_UUID_CONFLICT"
            )
        if (
            str(pair.target_uuid) in locked_uuids
            or str(pair.source_uuid) in locked_uuids
        ):
            raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")
        if fingerprint(target) != pair.target_digest:
            raise SceneError(
                "VERSION_CONFLICT", reason="IDENTITY_MAPPING_TARGET_CHANGED"
            )
        if not original.code or (original.object_type, original.code) != (
            target.object_type,
            target.code,
        ):
            raise SceneError(
                "INVALID_REQUEST", reason="IDENTITY_MAPPING_TYPE_OR_CODE_MISMATCH"
            )
        lookup[pair.source_uuid] = pair.target_uuid
        audit.append(
            {
                **pair.to_record(),
                "mode": "REFERENCE_ONLY",
                "source_object": original.to_record(),
                "target_object": target.to_record(),
            }
        )
    delta = incoming.model_copy(deep=True)
    delta.objects = [x for x in delta.objects if x.fw_uuid not in lookup]
    for obj in delta.objects:
        obj.derived_from_uuid = lookup.get(obj.derived_from_uuid, obj.derived_from_uuid)
    for edge in delta.topology:
        if edge.from_uuid in lookup or edge.to_uuid in lookup:
            edge.from_uuid = lookup.get(edge.from_uuid, edge.from_uuid)
            edge.to_uuid = lookup.get(edge.to_uuid, edge.to_uuid)
            if edge.from_uuid == edge.to_uuid:
                raise SceneError("INVALID_REQUEST", reason="IDENTITY_MAPPING_SELF_LOOP")
            edge.state = "CANDIDATE"
            edge.requires_human_review = True
    string_lookup = {str(k): str(v) for k, v in lookup.items()}
    for evidence in delta.evidence:
        changed = evidence.object_uuid in lookup
        evidence.object_uuid = lookup.get(evidence.object_uuid, evidence.object_uuid)
        if evidence.field_name == "connection" and isinstance(
            evidence.normalized_value, dict
        ):
            for key in ("from_uuid", "to_uuid"):
                value = evidence.normalized_value.get(key)
                if isinstance(value, str) and value in string_lookup:
                    evidence.normalized_value[key] = string_lookup[value]
                    changed = True
        if changed:
            evidence.confirmed = False
            evidence.identity_reference_only = True
    for issue in delta.issues:
        issue.object_uuids = [lookup.get(x, x) for x in issue.object_uuids]
    for pair in pairs:
        delta.issues.append(
            IssueRecord(
                fw_uuid=uuid5(
                    pair.source_uuid,
                    "identity-reference:"
                    + str(pair.target_uuid)
                    + ":"
                    + pair.target_digest,
                ),
                rule_id="IDENTITY_MAPPED_OBSERVATIONS_REQUIRE_REVIEW",
                severity="BLOCKER",
                object_uuids=[pair.target_uuid],
                evidence_uuids=list(sources[pair.source_uuid].evidence_uuids),
                blocks_publication=True,
                message_key="conversion.identity_observations_require_review",
            )
        )
    return delta, audit
