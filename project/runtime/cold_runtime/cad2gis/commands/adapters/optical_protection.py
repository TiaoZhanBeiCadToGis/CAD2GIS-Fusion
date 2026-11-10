"""Authentic optical locks: fixed solver choices plus exact engineering values."""

from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .working_state import state_of


def guard_changes(before, after):
    selected = before.stage_reviews.get("installed_optical")
    if not selected:
        return
    owned = set(selected["record_digests"])
    old = {str(r.fw_uuid): r for r in [*before.objects, *before.topology]}
    new = {str(r.fw_uuid): r for r in [*after.objects, *after.topology]}

    def references(value):
        if isinstance(value, dict):
            return any(references(v) for v in value.values())
        if isinstance(value, list):
            return any(references(v) for v in value)
        return isinstance(value, str) and value in owned

    changed = {key for key in old.keys() | new.keys()
               if fingerprint(old.get(key)) != fingerprint(new.get(key))}
    if (selected != after.stage_reviews.get("installed_optical")
            or any(key not in new or fingerprint(new[key]) != digest
                   for key, digest in selected["record_digests"].items())
            or any(references(row.to_record()) for key in changed
                   for row in (old.get(key), new.get(key)) if row is not None)):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_MANUAL_EDIT_ADAPTER_REQUIRED")


def protected_value(row):
    record = row.to_record()
    record.pop("evidence_uuids", None)
    props = record.get("properties", record)
    for key in ("optical_problem_digest", "optical_solution_digest", "optical_view_ref"):
        props.pop(key, None)
    return fingerprint(record)


def locked_branches(snapshot, projection, rules):
    state = state_of(snapshot)
    records = {str(r.fw_uuid): r for r in [*snapshot.package.objects, *snapshot.package.topology]}
    specs = {s.spec_id: s for s in rules.branch_specs}
    branches = {b.node_id for b in projection.flow_controls.branches} if projection.flow_controls else set()
    fixed = {}
    for key, lock in state.locks.items():
        row = records.get(key)
        if row is None or lock.get("value_digest") != fingerprint(row):
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCK_VALUE_CHANGED")
        props = getattr(row, "properties", {})
        node, spec = props.get("model_node_id"), specs.get(props.get("specification"))
        if props.get("device_role") != "BPE" or not props.get("optical_identity_key"):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_LOCK_TARGET_ADAPTER_REQUIRED")
        if (node not in branches or spec is None or spec.capacity != props["model_service_capacity"]
                or fingerprint(row.geometry) != fingerprint(projection.points[node])):
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCK_RULE_OR_POSITION_CONFLICT")
        fixed[node] = spec.spec_id
    return fixed


def locked_constraints(snapshot, projection, rules):
    state = state_of(snapshot)
    selected = state.stage_reviews.get("installed_optical", {})
    owned = selected.get("identity_map", {})
    records = {str(r.fw_uuid): r for r in [*snapshot.package.objects, *snapshot.package.topology]}
    branches, cables, loads = {}, {}, {}
    specs = {s.spec_id: s for s in rules.cable_specs}
    for key, lock in state.locks.items():
        row = records.get(key)
        props = getattr(row, "properties", {})
        identity = props.get("optical_identity_key")
        if (row is None or not identity or owned.get(identity) != key
                or selected.get("record_digests", {}).get(key) != fingerprint(row)
                or lock.get("value_digest") != fingerprint(row)):
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCK_VALUE_CHANGED")
        if props.get("device_role") == "BPE":
            from types import SimpleNamespace

            single = SimpleNamespace(package=snapshot.package,
                source_binding={"working_state": {"locks": {key: lock}}})
            branches.update(locked_branches(single, projection, rules))
        elif props.get("device_role") == "PBO":
            # The indoor layout is already fixed by the authenticated carrier
            # baseline. Reconstructed layer comparison below verifies it in full.
            continue
        elif props.get("route_usage") == "OPTICAL_COMPLETE_CABLE_PROPOSAL":
            spec = specs.get(props.get("specification"))
            if spec is None or spec.capacity != props.get("model_service_capacity"):
                raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCK_CABLE_SPECIFICATION_CHANGED")
            cables[props["optical_arc_id"]] = spec.spec_id
            loads[props["optical_arc_id"]] = props["model_service_flow"]
        elif props.get("route_usage") != "INDOOR_CABLE_PROPOSAL":
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_LOCK_TARGET_ADAPTER_REQUIRED")
    return {"fixed_branches": branches, "fixed_cables": cables, "fixed_cable_loads": loads}


def check_layer_locks(snapshot, layer):
    records = {str(r.fw_uuid): r for r in [*snapshot.package.objects, *snapshot.package.topology]}
    incoming = {str(r.fw_uuid): r for r in [*layer.objects, *layer.topology]}
    for key, lock in state_of(snapshot).locks.items():
        old, new = records.get(key), incoming.get(key)
        if (old is None or new is None or fingerprint(old) != lock.get("value_digest")
                or protected_value(old) != protected_value(new)):
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCK_VALUE_CONFLICT")
