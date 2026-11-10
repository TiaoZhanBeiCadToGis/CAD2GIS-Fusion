"""Pure lock and affected-network evaluation plans; no publication authority."""

from collections import defaultdict, deque

from cad2gis.design.stages import (
    DEFAULT_STAGE_DEPENDENCIES,
    AssistedDesignStage,
    plan_stage_recompute,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from cad2gis.topology.assembly import build_network_snapshot
from cad2gis.topology.issues import analyze_network_issues
from cad2gis.topology.preview import NetworkPolicy


def evaluation_basis(package):
    value = package.to_record()
    fields = {
        name: sorted(value[name], key=lambda x: x["fw_uuid"])
        for name in (
            "objects",
            "topology",
            "evidence",
            "issues",
            "carriers",
            "ports",
            "fibres",
            "splices",
        )
    }
    fields["sources"] = sorted(
        value["manifest"]["sources"], key=lambda x: x["source_uuid"]
    )
    fields["missing_items"] = sorted(
        set(value["manifest"]["missing_items"]) - {"WORKING_DESIGN_RECOMPUTE_REQUIRED"}
    )
    fields["project_crs"] = value["manifest"]["project_crs"]
    return fingerprint(fields)


def plan_lock(req, snapshot, params, state):
    records = {
        str(x.fw_uuid): x
        for x in [*snapshot.package.objects, *snapshot.package.topology]
    }
    if not set(params["object_uuids"]) <= records.keys():
        raise SceneError("NOT_FOUND", reason="MANUAL_LOCK_TARGET_UNKNOWN")
    for key in params["object_uuids"]:
        if params["locked"]:
            if key in state.locks:
                raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_ALREADY_SET")
            state.locks[key] = {
                "object_uuid": key,
                "actor_id": req.actor_id,
                "reason": params["reason"],
                "request_id": str(req.request_id),
                "value_digest": fingerprint(records[key]),
            }
        else:
            previous = state.locks.get(key)
            if previous is None:
                raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_NOT_SET")
            if previous["actor_id"] != req.actor_id:
                raise SceneError("AGENT_FORBIDDEN", reason="MANUAL_LOCK_OWNER_REQUIRED")
            del state.locks[key]
    return state


def plan_recompute(req, snapshot, params, state, policy):
    policy = NetworkPolicy.model_validate(policy.to_record())
    objects = {str(x.fw_uuid): x for x in snapshot.package.objects}
    if not set(params["changed_object_uuids"]) <= objects.keys() | set(
        state.dirty_uuids
    ):
        raise SceneError("NOT_FOUND", reason="RECOMPUTE_TARGET_UNKNOWN")
    package = snapshot.package.model_copy(deep=True)
    package.manifest.missing_items = [
        x
        for x in package.manifest.missing_items
        if x != "WORKING_DESIGN_RECOMPUTE_REQUIRED"
    ]
    network = build_network_snapshot(package, policy.assembly_rules)
    inventory = analyze_network_issues(network, policy.issue_rules)
    neighbors = defaultdict(set)
    for edge in [*package.topology, *network.proposed_relations]:
        a, b = str(edge.from_uuid), str(edge.to_uuid)
        neighbors[a].add(b)
        neighbors[b].add(a)
    changed_seeds = set(params["changed_object_uuids"]) | set(state.dirty_uuids)
    affected = set(changed_seeds)
    pending = deque(affected)
    while pending:
        key = pending.popleft()
        for other in neighbors[key] - affected:
            affected.add(other)
            pending.append(other)
    records = {
        str(x.fw_uuid): x
        for x in [*snapshot.package.objects, *snapshot.package.topology]
    }
    for key, lock in state.locks.items():
        if key not in records or fingerprint(records[key]) != lock["value_digest"]:
            raise SceneError("VERSION_CONFLICT", reason="MANUAL_LOCK_VALUE_CHANGED")
    stages = {
        AssistedDesignStage.INPUT_AUDIT
        if key not in objects
        else AssistedDesignStage.DEMAND_NORMALIZATION
        if objects[key].object_type == "IMB"
        else AssistedDesignStage.PBO_PLANNING
        if objects[key].object_type == "BOITE"
        else AssistedDesignStage.CARRIER_ROUTING
        if objects[key].object_type == "CABLE"
        else AssistedDesignStage.INPUT_AUDIT
        for key in changed_seeds
    }
    stage_plan = plan_stage_recompute(
        stage_runs=(),
        dependencies=DEFAULT_STAGE_DEPENDENCIES,
        changed_stages=tuple(stages),
    )
    state.recomputation = {
        "request_id": str(req.request_id),
        "actor_id": req.actor_id,
        "reason": params["reason"],
        "input_basis": evaluation_basis(package),
        "policy_ref": params["policy_ref"],
        "policy_digest": fingerprint(policy.canonical_record()),
        "affected_object_uuids": sorted(affected),
        "preserved_locked_uuids": sorted(state.locks),
        "stage_dependency_plan": stage_plan.to_record(),
        "evaluated_scope": "NETWORK_CONSTRAINTS",
        "unevaluated_scope": [
            "LEGACY_STAGE_CANDIDATE_REGENERATION",
            "PHYSICAL_FIBRE_PORTS",
            "ENGINEERING_CERTIFICATION",
        ],
        "status": inventory.validation.status,
        "network_fingerprint": network.topology_fingerprint,
        "inventory": inventory.to_record(),
    }
    state.dirty_uuids = sorted(set(state.dirty_uuids) - affected)
    return state
