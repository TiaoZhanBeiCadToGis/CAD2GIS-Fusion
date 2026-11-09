"""Fold an already verified hypothetical change into working-owned records only."""

from cad2gis.scene.service import SceneError


def plan_working_changes(snapshot, state, changeset, impact):
    owned = {str(x.fw_uuid) for x in [*state.objects, *state.topology]}
    known = {
        str(x.fw_uuid) for x in [*snapshot.package.objects, *snapshot.package.topology]
    }
    touched = {str(x.target.fw_uuid) for x in changeset.changes}
    if (known - owned) & touched:
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="NATIVE_REVIEW_REQUIRED")
    added = {
        str(x.target.fw_uuid)
        for x in changeset.changes
        if x.operation == "ADD" and x.field == "$record"
    }
    if not touched <= owned | added:
        raise SceneError("NOT_FOUND", reason="WORKING_CHANGE_TARGET_UNKNOWN")
    endpoints = set()
    for relation in [
        *snapshot.package.topology,
        *impact.working_snapshot.package.topology,
    ]:
        if str(relation.fw_uuid) in touched:
            endpoints.update((str(relation.from_uuid), str(relation.to_uuid)))
    if (touched | endpoints) & state.locks.keys():
        raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")

    before = state.model_copy(deep=True)
    for name in ("objects", "topology", "evidence", "issues"):
        own_ids = {str(x.fw_uuid) for x in getattr(before, name)}
        native = {
            str(x.fw_uuid): x.to_record()
            for x in getattr(snapshot.package, name)
            if str(x.fw_uuid) not in own_ids
        }
        projected = getattr(impact.working_snapshot.package, name)
        current = {
            str(x.fw_uuid): x.to_record() for x in projected if str(x.fw_uuid) in native
        }
        if current != native:
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="NATIVE_REVIEW_REQUIRED")
        setattr(
            state,
            name,
            [
                x.model_copy(deep=True)
                for x in projected
                if str(x.fw_uuid) not in native
            ],
        )

    spatial = {
        str(x.target.fw_uuid)
        for x in changeset.changes
        if x.field in {"geometry", "code"}
    }
    for obj in state.objects:
        if str(obj.fw_uuid) in spatial:
            obj.state = "CANDIDATE"
    for relation in state.topology:
        if str(relation.fw_uuid) in touched:
            relation.state = "CANDIDATE"
    report = impact.report
    seeds = {
        str(x)
        for x in [
            *report.added_object_uuids,
            *report.removed_object_uuids,
            *report.changed_object_uuids,
            *report.before_downstream_premise_uuids,
            *report.after_downstream_premise_uuids,
            *report.spatial_premise_uuids,
        ]
    }
    state.dirty_uuids = sorted(set(state.dirty_uuids) | seeds | endpoints)
    return state
