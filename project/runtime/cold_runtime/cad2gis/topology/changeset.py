"""Bounded, source-preserving edits to a detached hypothetical working copy."""

import json
from uuid import UUID

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import (
    EIGHT_LAYERS,
    EngineeringObject,
    Geometry,
    TopologyRelation,
    fingerprint,
)
from cad2gis.scene.service import SceneError, check_cancelled

from .change_models import ChangePolicy, ChangeSet

__all__ = ["ChangePolicy", "ChangeSet", "apply_changeset"]


def apply_changeset(snapshot, changeset, policy, *, cancelled=None):
    check_cancelled(cancelled)
    try:
        snapshot = ReadSnapshot.model_validate(
            snapshot.to_record() if isinstance(snapshot, ReadSnapshot) else snapshot
        )
        changeset = ChangeSet.model_validate(
            changeset.to_record() if isinstance(changeset, ChangeSet) else changeset
        )
        policy = ChangePolicy.model_validate(
            policy.to_record() if isinstance(policy, ChangePolicy) else policy
        )
        if (
            len(json.dumps(changeset.to_record(), allow_nan=False).encode("utf-8"))
            > 1024 * 1024
        ):
            raise SceneError("INVALID_REQUEST", reason="CHANGESET_SIZE_LIMIT")
        if fingerprint(snapshot) != changeset.base_fingerprint:
            raise SceneError("VERSION_CONFLICT", reason="CHANGESET_BASE_CHANGED")
        after = snapshot.model_copy(deep=True)
        package = after.package
        original_objects = {x.fw_uuid: x for x in snapshot.package.objects}
        original_relations = {x.fw_uuid: x for x in snapshot.package.topology}
        used = {
            x.fw_uuid
            for rows in (
                package.objects,
                package.context,
                package.planning,
                package.topology,
                package.carriers,
                package.ports,
                package.fibres,
                package.splices,
                package.evidence,
                package.issues,
                package.reviews,
                package.manifest.admin_areas,
            )
            for x in rows
        }
        used.update(x.source_uuid for x in package.manifest.sources)
        used.update(package.receipt_uuids)
        # The batch is declarative: every before value refers to the same base.
        for item in sorted(
            changeset.changes, key=lambda x: (x.target.fw_uuid, x.field)
        ):
            check_cancelled(cancelled)
            key, kind = item.target.fw_uuid, item.target.object_type
            if kind not in (*EIGHT_LAYERS, "TOPOLOGY_RELATION"):
                raise SceneError("INVALID_REQUEST", reason="CHANGE_TARGET_UNSUPPORTED")
            relation = kind == "TOPOLOGY_RELATION"
            original = (original_relations if relation else original_objects).get(key)
            rows = package.topology if relation else package.objects
            if item.field == "$record":
                if item.operation == "ADD":
                    if (
                        key in used
                        or item.before is not None
                        or not isinstance(item.after, dict)
                    ):
                        raise SceneError(
                            "INVALID_REQUEST", reason="CHANGE_ADD_CONFLICT"
                        )
                    allowed = (
                        {"from_uuid", "to_uuid", "relation_type"}
                        if relation
                        else {"code", "display_name", "geometry", "properties"}
                    )
                    if set(item.after) - allowed:
                        raise SceneError(
                            "INVALID_REQUEST", reason="CHANGE_RECORD_FIELDS_FORBIDDEN"
                        )
                    if relation:
                        if item.after.get("relation_type") not in policy.relation_types:
                            raise SceneError(
                                "INVALID_REQUEST",
                                reason="CHANGE_RELATION_TYPE_FORBIDDEN",
                            )
                        row = TopologyRelation(
                            fw_uuid=key, state="CANDIDATE", **item.after
                        )
                    else:
                        if set(item.after.get("properties", {})) - set(
                            policy.editable_properties
                        ):
                            raise SceneError(
                                "INVALID_REQUEST", reason="CHANGE_PROPERTY_FORBIDDEN"
                            )
                        row = EngineeringObject(
                            fw_uuid=key,
                            object_type=kind,
                            state="CANDIDATE",
                            **item.after,
                        )
                    rows.append(row)
                    used.add(key)
                elif item.operation == "REMOVE":
                    if original is None or (
                        not relation and original.object_type != kind
                    ):
                        raise SceneError("NOT_FOUND", reason="CHANGE_TARGET_MISSING")
                    if (
                        fingerprint({"value": original.to_record()})
                        != fingerprint({"value": item.before})
                        or item.after is not None
                    ):
                        raise SceneError(
                            "VERSION_CONFLICT", reason="CHANGE_BEFORE_MISMATCH"
                        )
                    rows[:] = [x for x in rows if x.fw_uuid != key]
                    if relation:
                        package.evidence = [
                            x for x in package.evidence if x.object_uuid != key
                        ]
                else:
                    raise SceneError(
                        "INVALID_REQUEST", reason="CHANGE_RECORD_OPERATION"
                    )
                continue
            if original is None or (not relation and original.object_type != kind):
                raise SceneError("NOT_FOUND", reason="CHANGE_TARGET_MISSING")
            row = next(x for x in rows if x.fw_uuid == key)
            property_name = (
                item.field.removeprefix("properties/")
                if item.field.startswith("properties/")
                else None
            )
            if property_name is not None:
                if relation or property_name not in policy.editable_properties:
                    raise SceneError(
                        "INVALID_REQUEST", reason="CHANGE_PROPERTY_FORBIDDEN"
                    )
                existed = property_name in original.properties
                value = original.properties.get(property_name)
            else:
                allowed = (
                    {"from_uuid", "to_uuid", "relation_type", "flow_direction"}
                    if relation
                    else {"code", "display_name", "geometry"}
                )
                if item.field not in allowed or item.operation != "UPDATE":
                    raise SceneError("INVALID_REQUEST", reason="CHANGE_FIELD_FORBIDDEN")
                existed, value = True, original.to_record().get(item.field)
            if fingerprint({"value": value}) != fingerprint({"value": item.before}):
                raise SceneError("VERSION_CONFLICT", reason="CHANGE_BEFORE_MISMATCH")
            if item.operation == "ADD" and (existed or item.before is not None):
                raise SceneError("INVALID_REQUEST", reason="CHANGE_PROPERTY_EXISTS")
            if item.operation in {"UPDATE", "REMOVE"} and not existed:
                raise SceneError("NOT_FOUND", reason="CHANGE_PROPERTY_MISSING")
            if item.operation == "REMOVE" and item.after is not None:
                raise SceneError(
                    "INVALID_REQUEST", reason="CHANGE_REMOVE_AFTER_REQUIRED_NULL"
                )
            if property_name is not None:
                if item.operation == "REMOVE":
                    del row.properties[property_name]
                else:
                    row.properties[property_name] = item.after
            else:
                if relation:
                    if (
                        item.field == "relation_type"
                        and item.after not in policy.relation_types
                    ):
                        raise SceneError(
                            "INVALID_REQUEST", reason="CHANGE_RELATION_TYPE_FORBIDDEN"
                        )
                    if item.field == "flow_direction" and item.after not in {
                        "FROM_TO",
                        "TO_FROM",
                        None,
                    }:
                        raise SceneError(
                            "INVALID_REQUEST", reason="CHANGE_DIRECTION_INVALID"
                        )
                    if item.field in {"from_uuid", "to_uuid"}:
                        item_value = UUID(item.after)
                    else:
                        item_value = item.after
                    setattr(row, item.field, item_value)
                    row.state = "CANDIDATE"
                else:
                    value = (
                        Geometry.model_validate(item.after)
                        if item.field == "geometry" and item.after is not None
                        else item.after
                    )
                    setattr(row, item.field, value)
        package.manifest.input_role = "WORKING_DESIGN"
        package.manifest.package_scope = "IMPACT_WORKING_COPY"
        package.manifest.frozen = False
        after.native_topology = None
        for rows in (package.objects, package.topology, package.evidence):
            rows.sort(key=lambda x: str(x.fw_uuid))
        check_cancelled(cancelled)
        return ReadSnapshot.model_validate(after.to_record())
    except SceneError:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise SceneError("INVALID_REQUEST", reason="CHANGESET_INVALID") from exc
