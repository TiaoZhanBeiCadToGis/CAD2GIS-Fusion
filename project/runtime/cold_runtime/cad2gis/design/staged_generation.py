"""Actual project stage execution with sealed, detached upstream checkpoints.

The EJA02 adapter reuses the existing generators. This is research assisted
design, and neither regeneration nor checkpoint persistence grants approval.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import datetime
from enum import Enum
from functools import partial
from importlib.metadata import version
from pathlib import Path

import geopandas as gpd
from shapely.geometry.base import BaseGeometry

from cad2gis.engine_identity import engine_identity
from cad2gis.scene.models import fingerprint
from cad2gis.survey_scenarios.projection import _canonical_frame

from .eja02_planner import (
    Eja02AssistedDesignResult,
    Eja02DesignOption,
    Eja02PlannerInput,
    audit_eja02_input,
    normalize_eja02_demands,
)
from .rule_authority import RuleExecutionContext, RuleExecutionMode
from .rule_registry import load_engineering_rule_registry
from .stages import (
    DEFAULT_STAGE_DEPENDENCIES,
    RecomputePlan,
    StageContractError,
    StageDecision,
    _digest,
    plan_stage_recompute,
)
from .stages import (
    AssistedDesignStage as S,
)
from .unified_pipeline import (
    _ADAPTERS,
    UnifiedAssistedDesignResult,
    UnifiedDesignRequest,
    _stage_runs,
    _summaries,
)

SUPPORTED = frozenset(_ADAPTERS["EJA02-MRJ02"].capabilities)


def producer_binding():
    return fingerprint(
        {
            "engine": engine_identity(),
            "python": sys.version,
            "libraries": {
                name: version(name)
                for name in (
                    "geopandas",
                    "shapely",
                    "pyogrio",
                    "pyproj",
                    "pandas",
                    "numpy",
                )
            },
        }
    )


def record(value):
    """JSON projection for sealing actual payloads, including geometry and frames."""
    if isinstance(value, gpd.GeoDataFrame):
        return {"crs": str(value.crs), "rows": _canonical_frame(value)}
    if isinstance(value, BaseGeometry):
        return {"geometry_wkb": value.wkb_hex}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, Path)):
        return str(value)
    if hasattr(value, "to_record"):
        return record(value.to_record())
    if is_dataclass(value):
        return {f.name: record(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): record(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [record(x) for x in value]
    return value


def detach(value):
    if isinstance(value, gpd.GeoDataFrame):
        return value.copy(deep=True)
    if is_dataclass(value):
        return type(value)(
            **{f.name: detach(getattr(value, f.name)) for f in fields(value) if f.init}
        )
    if isinstance(value, Mapping):
        return {k: detach(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(detach(x) for x in value)
    if isinstance(value, list):
        return [detach(x) for x in value]
    return value


@dataclass(frozen=True)
class StagedCheckpoint:
    result: UnifiedAssistedDesignResult
    nodes: Mapping
    input_binding: str
    rule_binding: str
    decisions: tuple
    superseded_decisions: tuple
    recompute_plan: object
    executed_stages: tuple[str, ...]
    producer_digest: str
    content_digest: str
    rejected_proposals: Mapping = field(default_factory=dict)
    pbo_overrides: tuple = ()

    def basis(self):
        scenario = self.result.request.scenario
        basis = {
            "result": self.result.to_record(),
            "native_result": record(self.result.native_result),
            "public_request": {
                "layers": record(scenario.public_layers),
                "evidence": record(scenario.evidence),
                "profile_id": scenario.profile_id,
                "source_fingerprints": dict(scenario.source_fingerprints),
                "masked_fields": list(scenario.masked_fields),
                "random_seed": scenario.random_seed,
                "transformations": record(scenario.transformations),
            },
            "nodes": record(self.nodes),
            "input_binding": self.input_binding,
            "rule_binding": self.rule_binding,
            "producer_digest": self.producer_digest,
            "decisions": record(self.decisions),
            "superseded_decisions": record(self.superseded_decisions),
            "recompute_plan": self.recompute_plan.to_record(),
            "executed_stages": list(self.executed_stages),
        }
        if self.rejected_proposals:
            basis["rejected_proposals"] = record(self.rejected_proposals)
        if self.pbo_overrides:
            basis["pbo_overrides"] = record(self.pbo_overrides)
        return basis

    def verify(self):
        if fingerprint(self.basis()) != self.content_digest:
            raise StageContractError("STAGED_CHECKPOINT_CHANGED")

    def verify_current(self):
        self.verify()
        if producer_binding() != self.producer_digest:
            raise StageContractError("STAGED_PRODUCER_CHANGED")


def _candidate_records(nodes):
    result = {}

    def visit(value):
        if hasattr(value, "candidate_id") and hasattr(value, "to_record"):
            candidate = value.to_record()
            key = value.candidate_id
            result.setdefault(key, []).append(candidate)
        elif is_dataclass(value):
            for f in fields(value):
                visit(getattr(value, f.name))
        elif isinstance(value, Mapping):
            for item in value.values():
                visit(item)
        elif isinstance(value, (tuple, list)):
            for item in value:
                visit(item)

    visit(nodes)
    return {key: sorted(values, key=fingerprint) for key, values in result.items()}


def _proposal_values(records):
    """Compare actual design values without audit versions or review telemetry."""
    fields = {
        "candidate_kind", "feature_type", "relation_type", "source_object_id", "target_object_id",
        "source_objects", "original_geometry_wkb", "proposed_geometry_wkb", "code", "attributes",
    }
    return {fingerprint({**{key: value for key, value in item.items() if key in fields},
                         "depends_on_candidate_ids": item.get("extensions", {}).get("depends_on_candidate_ids")})
            for item in records}


def _rejection_memory(previous, history, *, require_archived=True):
    memory = detach(previous.rejected_proposals) if previous else {}
    archived = previous.superseded_decisions if previous else ()
    rejected = {fingerprint(x.to_record()): x for x in (*archived, *history)
                if x.decision.value == "REJECT"}
    if not isinstance(memory, Mapping) or set(memory) - set(rejected):
        raise StageContractError("STAGED_REJECT_PROPOSAL_HISTORY_REQUIRED")
    archived_ids = {fingerprint(x.to_record()) for x in archived}
    before = _candidate_records(previous.nodes) if previous else {}
    for identity, decision in rejected.items():
        if identity not in memory:
            if identity in archived_ids:
                if require_archived:
                    raise StageContractError("STAGED_REJECT_PROPOSAL_HISTORY_REQUIRED")
                continue
            values = _proposal_values(before.get(decision.candidate_id, []))
            if not values and not require_archived:
                continue
            memory[identity] = {"candidate_id": decision.candidate_id,
                                "proposal_values": sorted(values)}
        origin = memory[identity]
        if (
            not isinstance(origin, Mapping)
            or set(origin) != {"candidate_id", "proposal_values"}
            or origin["candidate_id"] != decision.candidate_id
            or not isinstance(origin["proposal_values"], list) or not origin["proposal_values"]
            or any(not isinstance(x, str) or len(x) != 64
                   or any(c not in "0123456789abcdefABCDEF" for c in x)
                   for x in origin["proposal_values"])
        ):
            raise StageContractError("STAGED_REJECT_PROPOSAL_HISTORY_REQUIRED")
    return memory


def _recompute_plan(native, changed, history):
    # Native outputs carry the same candidate through multiple stages/options.
    # A13 validates unique candidates per planning scope, so evaluate original
    # runs separately and merge their dependency closures without rewriting IDs.
    runs = _stage_runs("EJA02-MRJ02", native) if native else ()
    groups = [(run,) for run in {x.stage_run_id: x for x in runs}.values()] or [()]
    known = {run.stage_run_id for group in groups for run in group}
    if any(item.stage_run_id not in known for item in history):
        raise StageContractError("STAGE_RUN_MISSING")
    plans = []
    for group in groups:
        ids = {run.stage_run_id for run in group}
        plans.append(
            plan_stage_recompute(
                stage_runs=group,
                dependencies=DEFAULT_STAGE_DEPENDENCIES,
                changed_stages=tuple(changed),
                decisions=tuple(x for x in history if x.stage_run_id in ids),
            )
        )
    payload = {"schema_version": "1.0"}
    for name in (
        "invalidated_stages",
        "invalidated_candidate_ids",
        "preserved_locked_candidate_ids",
        "suppressed_candidate_ids",
        "blocked_stages",
        "blocked_reason_codes",
    ):
        values = {item for plan in plans for item in getattr(plan, name)}
        payload[name] = (
            [x.value for x in S if x in values]
            if name.endswith("stages")
            else sorted(values)
        )
    locked = set(payload["preserved_locked_candidate_ids"])
    if locked & set(payload["suppressed_candidate_ids"]):
        raise StageContractError("LOCK_CONFLICT")
    payload["invalidated_candidate_ids"] = sorted(
        set(payload["invalidated_candidate_ids"]) - locked
    )
    return RecomputePlan.from_record({**payload, "business_digest": _digest(payload)})


def _decision_history(previous, supplied):
    archived = previous.superseded_decisions if previous else ()
    old = previous.decisions if previous else ()
    supplied = () if supplied is None else tuple(supplied)
    if not all(isinstance(x, StageDecision) for x in (*old, *supplied)):
        raise StageContractError("STAGE_DECISION_INVALID")
    archived_ids = {fingerprint(x.to_record()) for x in archived}
    history = list(old)
    latest = {(x.stage_run_id, x.candidate_id): x for x in old}
    seen = {fingerprint(x.to_record()) for x in old}
    for decision in sorted(
        supplied, key=lambda x: (x.decided_at, x.stage_run_id, x.candidate_id)
    ):
        identity = fingerprint(decision.to_record())
        if identity in archived_ids or identity in seen:
            continue
        key = (decision.stage_run_id, decision.candidate_id)
        prior = latest.get(key)
        # A retry of the current intent retains its original audit timestamp.
        # The same intent after an intervening transition is a new decision.
        if prior and decision.business_digest == prior.business_digest:
            continue
        if prior and prior.decision.value == "LOCK" and decision.actor != prior.actor:
            raise StageContractError(
                "LOCK_OWNER_CONFLICT", candidate_id=decision.candidate_id
            )
        if prior and decision.decided_at < prior.decided_at:
            raise StageContractError(
                "STAGE_DECISION_ORDER_CONFLICT", candidate_id=decision.candidate_id
            )
        history.append(decision)
        seen.add(identity)
        latest[key] = decision
    return tuple(
        sorted(history, key=lambda x: (x.decided_at, x.stage_run_id, x.candidate_id))
    )


def generate_staged(request, *, previous=None, changed_stages=(), decisions=None):
    """Execute only invalidated EJA02 stages; never change a prior checkpoint."""
    return _generate_staged(
        request, previous=previous, changed_stages=changed_stages, decisions=decisions,
        effective_business_input=False,
    )


def generate_effective_staged(request, *, previous=None, changed_stages=(), decisions=None):
    """Business-equivalent effective input may reuse sealed upstream payloads."""
    return _generate_staged(
        request, previous=previous, changed_stages=changed_stages, decisions=decisions,
        effective_business_input=True,
    )


def generate_overridden_staged(request, *, previous=None, changed_stages=(), decisions=None, overrides=()):
    """Explicit adapter: add audited locations to the shared real PBO node."""
    from .pbo_overrides import PboLocationOverride

    history = tuple(previous.pbo_overrides) if previous else ()
    seen = {fingerprint(x.to_record()) for x in history}
    for value in overrides:
        if not isinstance(value, PboLocationOverride):
            raise StageContractError('PBO_OVERRIDE_INVALID')
        if fingerprint(value.to_record()) in seen:
            continue
        if previous is None or value.source_checkpoint_digest != previous.content_digest:
            raise StageContractError('PBO_OVERRIDE_SOURCE_CHANGED')
        history += (value,)
        seen.add(fingerprint(value.to_record()))
    return _generate_staged(
        request, previous=previous, changed_stages=changed_stages, decisions=decisions,
        effective_business_input=True, pbo_overrides=history,
    )


def effective_input_binding(request):
    planner = Eja02PlannerInput.from_scenario(
        request.scenario, project_id=request.project_id,
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )
    return fingerprint({
        "public_digest": planner.public_digest, "evidence": record(planner.evidence),
        "random_seed": request.scenario.random_seed,
    })


def with_stage_decisions(checkpoint, *, decisions):
    """Pure detached review projection; never inspect current rules or execute stages."""
    checkpoint.verify()
    copied = detach(checkpoint)
    history = _decision_history(copied, decisions)
    plan = _recompute_plan(copied.result.native_result, (), history)
    memory = _rejection_memory(copied, history, require_archived=False)
    result = replace(copied, decisions=history, recompute_plan=plan,
                     executed_stages=(), content_digest="", rejected_proposals=memory)
    return replace(result, content_digest=fingerprint(result.basis()))


def _generate_staged(
    request, *, previous, changed_stages, decisions, effective_business_input, pbo_overrides=None,
):
    from .access_planning import plan_eja02_access_points, plan_eja02_carrier_routes
    from .aggregation import generate_eja02_aggregation_plans
    from .cable_planning import plan_eja02_cable_capacity
    from .final_review import finalize_eja02_option
    from .logical_tree import build_eja02_logical_tree
    from .option_scoring import score_eja02_options
    from .pbo_planning import plan_eja02_pbos, plan_eja02_service_domain

    if (
        not isinstance(request, UnifiedDesignRequest)
        or request.project_id != "EJA02-MRJ02"
        or request.detail_level.value != "BASE"
    ):
        raise StageContractError("STAGED_ADAPTER_UNSUPPORTED")
    # Never retain caller-owned frames or truth handles in an executable cache.
    request = replace(
        request,
        scenario=replace(
            request.scenario,
            public_layers=detach(request.scenario.public_layers),
            hidden_layers={},
            correspondences=(),
            evidence=detach(request.scenario.evidence),
            source_fingerprints=dict(request.scenario.source_fingerprints),
            transformations=detach(request.scenario.transformations),
        ),
    )
    try:
        changed = {S(x) for x in changed_stages}
    except (TypeError, ValueError) as exc:
        raise StageContractError("STAGED_STAGE_UNSUPPORTED") from exc
    if not changed <= SUPPORTED:
        raise StageContractError("STAGED_STAGE_UNSUPPORTED")
    if previous is not None:
        if not isinstance(previous, StagedCheckpoint):
            raise StageContractError("STAGED_CHECKPOINT_INVALID")
        previous.verify()
        if previous.pbo_overrides and pbo_overrides is None:
            raise StageContractError('PBO_OVERRIDE_ADAPTER_REQUIRED')
        if previous.result.request.scenario.scenario_id != request.scenario.scenario_id:
            raise StageContractError("STAGED_SCENARIO_CONFLICT")
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
        scenario_id="eja02_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        request.config_root / "engineering_rules/base.yaml",
        request.config_root / "engineering_rules/research/morocco_observed.yaml",
        execution_context=context,
    )
    config = request.config_root / "design/eja02_mvp.yaml"
    rule_binding = fingerprint(
        {"registry": registry.digest, "mvp": config.read_text(encoding="utf-8")}
    )
    planner = Eja02PlannerInput.from_scenario(
        request.scenario,
        project_id=request.project_id,
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT", "EXISTING_RESOURCE"),
    )
    input_basis = {
            "public_digest": planner.public_digest,
            "evidence": record(planner.evidence),
            "random_seed": request.scenario.random_seed,
    }
    if not effective_business_input:
        input_basis.update(
            source_fingerprints=dict(request.scenario.source_fingerprints),
            transformations=record(request.scenario.transformations),
        )
    input_binding = fingerprint(input_basis)
    producer = producer_binding()
    overrides = tuple(pbo_overrides or ())
    if overrides and previous and (
        previous.input_binding != input_binding or previous.rule_binding != rule_binding
        or previous.producer_digest != producer
    ):
        raise StageContractError('PBO_OVERRIDE_REBASE_REQUIRED')
    if overrides != (previous.pbo_overrides if previous else ()):
        changed.add(S.PBO_PLANNING)
    if (
        previous is None
        or previous.input_binding != input_binding
        or previous.rule_binding != rule_binding
        or previous.producer_digest != producer
    ):
        changed.add(S.INPUT_AUDIT)
    history = _decision_history(previous, decisions)
    plan = _recompute_plan(
        previous.result.native_result if previous else None, changed, history
    )
    memory = _rejection_memory(previous, history)
    affected = set(plan.invalidated_stages)
    if affected & set(plan.blocked_stages):
        raise StageContractError("STAGED_RECOMPUTE_BLOCKED")
    nodes = detach(previous.nodes) if previous else {}
    nodes["planner"] = planner
    executed = set()
    now = request.generated_at
    kwargs = {"rule_digest": registry.digest, "generated_at": now}

    def run(stage, key, build):
        if stage in affected or key not in nodes:
            nodes[key] = build()
            executed.add(stage)
        return nodes[key]

    audit = run(S.INPUT_AUDIT, "audit", lambda: audit_eja02_input(planner, **kwargs))
    demand = run(
        S.DEMAND_NORMALIZATION,
        "demand",
        lambda: normalize_eja02_demands(planner, audit.stage_run, **kwargs),
    )
    service = run(
        S.SERVICE_DOMAIN,
        "service",
        lambda: plan_eja02_service_domain(planner, demand, **kwargs),
    )
    def build_pbo():
        from .pbo_overrides import apply_pbo_overrides

        result = plan_eja02_pbos(
            planner, demand, service, registry=registry,
            execution_context=context, generated_at=now,
        )
        return apply_pbo_overrides(result, planner, input_binding, overrides, generated_at=now)

    pbo = run(
        S.PBO_PLANNING,
        "pbo",
        build_pbo,
    )
    common = (audit.stage_run, demand.stage_run, service.stage_run, pbo.stage_run)
    options = []
    if not pbo.stage_run.blocked_reason_codes:
        aggregations = run(
            S.BPE_AGGREGATION,
            "aggregations",
            lambda: generate_eja02_aggregation_plans(
                planner,
                pbo,
                registry=registry,
                execution_context=context,
                config_path=config,
                generated_at=now,
            ),
        )
        live = {"planner", "audit", "demand", "service", "pbo", "aggregations"}
        for aggregation in aggregations:
            prefix = aggregation.objective.value + ":"

            def branch(stage, build, prefix=prefix):
                key = prefix + stage.value
                live.add(key)
                return run(stage, key, build)

            tree = branch(
                S.LOGICAL_TREE,
                partial(build_eja02_logical_tree, planner, pbo, aggregation, **kwargs),
            )
            access = branch(
                S.ACCESS_AND_PTECH,
                partial(plan_eja02_access_points, planner, pbo, tree, **kwargs),
            )
            routing = branch(
                S.CARRIER_ROUTING,
                partial(
                    plan_eja02_carrier_routes, planner, aggregation, access, **kwargs
                ),
            )
            option_runs = [
                aggregation.stage_run,
                tree.stage_run,
                access.stage_run,
                routing.stage_run,
            ]
            capacity = final = None
            if not routing.stage_run.blocked_reason_codes:
                capacity = branch(
                    S.CABLE_CAPACITY,
                    partial(
                        plan_eja02_cable_capacity,
                        planner,
                        aggregation,
                        access,
                        routing,
                        **kwargs,
                    ),
                )
                option_runs.append(capacity.stage_run)
                if not capacity.stage_run.blocked_reason_codes:
                    final = branch(
                        S.FINAL_REVIEW,
                        partial(
                            finalize_eja02_option, planner, routing, capacity, **kwargs
                        ),
                    )
                    option_runs.append(final.stage_run)
            options.append(
                Eja02DesignOption(
                    aggregation.objective.value,
                    tuple(option_runs),
                    aggregation,
                    tree,
                    access,
                    routing,
                    capacity,
                    final,
                )
            )
        nodes = {key: value for key, value in nodes.items() if key in live}
    else:
        nodes = {
            key: nodes[key] for key in ("planner", "audit", "demand", "service", "pbo")
        }
    changed_rejected = set()
    if previous:
        before, after = _candidate_records(previous.nodes), _candidate_records(nodes)
        archived_rejections = {fingerprint(x.to_record()) for x in previous.superseded_decisions
                               if x.decision.value == "REJECT"}
        for identity in archived_rejections:
            origin = memory[identity]
            if set(origin["proposal_values"]) & _proposal_values(after.get(origin["candidate_id"], [])):
                raise StageContractError("STAGED_REJECT_REQUIRES_INPUT_CHANGE")
        for locked in plan.preserved_locked_candidate_ids:
            if locked not in before or before[locked] != after.get(locked):
                raise StageContractError("LOCK_CONFLICT", candidate_id=locked)
        rejected = (
            set(plan.suppressed_candidate_ids)
            & set(plan.invalidated_candidate_ids)
            & set(after)
        )
        for candidate in rejected:
            old_values, new_values = _proposal_values(before.get(candidate, [])), _proposal_values(after[candidate])
            if not effective_business_input or not old_values or old_values & new_values:
                raise StageContractError("STAGED_REJECT_REQUIRES_INPUT_CHANGE")
            changed_rejected.add(candidate)
    native = Eja02AssistedDesignResult(planner, common, tuple(options))
    native = replace(native, scores=score_eja02_options(native))
    all_runs = _stage_runs(request.project_id, native)
    current_keys = {
        (run.stage_run_id, candidate)
        for run in all_runs
        for candidate in run.candidate_ids
    }
    active_history = tuple(
        x for x in history if (x.stage_run_id, x.candidate_id) in current_keys and x.candidate_id not in changed_rejected
    )
    superseded = tuple(previous.superseded_decisions if previous else ()) + tuple(
        x for x in history if (x.stage_run_id, x.candidate_id) not in current_keys or x.candidate_id in changed_rejected
    )
    if changed_rejected:
        basis = {key: value for key, value in plan.to_record().items() if key != "business_digest"}
        basis["suppressed_candidate_ids"] = sorted(set(basis["suppressed_candidate_ids"]) - changed_rejected)
        plan = RecomputePlan.from_record({**basis, "business_digest": _digest(basis)})
    summaries, statuses = _summaries(all_runs, _ADAPTERS[request.project_id])
    result = UnifiedAssistedDesignResult(
        request=request,
        adapter_id="EJA02_ADAPTER_V1",
        public_digest=planner.public_digest,
        stage_summaries=summaries,
        capability_status=statuses,
        option_count=len(options),
        blocked_reason_codes=tuple(
            code for item in all_runs for code in item.blocked_reason_codes
        ),
        construction_grade=False,
        native_result=native,
    )
    checkpoint = StagedCheckpoint(
        result,
        nodes,
        input_binding,
        rule_binding,
        active_history,
        superseded,
        plan,
        tuple(x.value for x in S if x in executed),
        producer,
        "",
        rejected_proposals=memory,
        pbo_overrides=overrides,
    )
    return replace(checkpoint, content_digest=fingerprint(checkpoint.basis()))
