"""Deterministic mixed-building incremental candidates for the HCA02 research MVP."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import LineString, Point

from .hca02_planner import Hca02Demand, Hca02DemandResult, Hca02PlannerInput
from .models import (
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
)
from .rule_authority import RuleAuthorityLevel, RuleExecutionContext, RuleExecutionMode
from .rule_registry import EngineeringRuleRegistry
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_PBO_RULE_REF = "MRC-HCA02-PBO8-001@1.0.0"
_MIXED_RULE_REF = "MRC-HCA02-MIXED-ACCESS-001@1.0.0"
_DROP_RULE_REF = "MRC-HCA02-VILLA-DROP-TEST-001@1.0.0"


class Hca02Objective(str, Enum):
    REUSE_FIRST = "REUSE_FIRST"
    FEWER_NEW_DEVICES = "FEWER_NEW_DEVICES"
    DISTANCE_BALANCED = "DISTANCE_BALANCED"


@dataclass(frozen=True)
class Hca02IncrementalOption:
    objective: Hca02Objective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_objects: tuple[CandidateObject, ...]
    candidate_relations: tuple[CandidateRelation, ...]
    metrics: Mapping[str, object]


@dataclass(frozen=True)
class _PremisePoint:
    demand: Hca02Demand
    original: Point
    metric: Point


@dataclass(frozen=True)
class _CarrierAnchor:
    code: str
    original: Point
    metric: Point


def _load_config(path: Path) -> Mapping[str, object]:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise StageContractError("HCA02_MVP_CONFIG_INVALID") from exc
    if not isinstance(raw, Mapping) or raw.get("config_id") != "hca02_mvp_v1":
        raise StageContractError("HCA02_MVP_CONFIG_INVALID")
    objectives = raw.get("objectives")
    if not isinstance(objectives, list):
        raise StageContractError("HCA02_MVP_CONFIG_INVALID")
    try:
        parsed = tuple(Hca02Objective(item["objective_id"]) for item in objectives)
        factors = {Hca02Objective(item["objective_id"]): float(item["villa_radius_factor"]) for item in objectives}
    except (KeyError, TypeError, ValueError) as exc:
        raise StageContractError("HCA02_MVP_CONFIG_INVALID") from exc
    if parsed != tuple(Hca02Objective) or any(value <= 0 or value > 1 for value in factors.values()):
        raise StageContractError("HCA02_MVP_CONFIG_INVALID")
    return raw


def _active_rules(registry: EngineeringRuleRegistry, context: RuleExecutionContext):
    if context.mode is not RuleExecutionMode.SCENARIO or context.scenario_id != "hca02_mvp_v1":
        raise StageContractError("TEST_ASSUMPTION_REQUIRED")
    active = {rule.rule_id: rule for rule in registry.active_rules(execution_context=context)}
    required = {
        "MRC-HCA02-MIXED-ACCESS-001",
        "MRC-HCA02-INCREMENTAL-001",
        "MRC-HCA02-PBO8-001",
        "MRC-HCA02-VILLA-DROP-TEST-001",
    }
    if not required <= set(active):
        raise StageContractError("HCA02_RULE_PACK_INCOMPLETE")
    if active["MRC-HCA02-VILLA-DROP-TEST-001"].authority_level is not RuleAuthorityLevel.TEST_ONLY:
        raise StageContractError("TEST_ASSUMPTION_REQUIRED")
    return active


def _finding(
    code: str,
    *,
    rule_ref: str,
    message: str,
    action: str,
    severity: StageFindingSeverity,
    blocking: bool,
    object_ref: str | None = None,
) -> StageFinding:
    return StageFinding(
        code=code,
        severity=severity,
        rule_ref=rule_ref,
        message=message,
        suggested_action=action,
        blocking=blocking,
        object_ref=object_ref,
    )


def _point_maps(
    planner_input: Hca02PlannerInput,
    demands: Sequence[Hca02Demand],
) -> tuple[dict[str, Point], dict[str, Point], object]:
    imb = planner_input.public_layers["IMB"]
    source = {
        str(row["CODE"]): row.geometry
        for _, row in imb.iterrows()
        if row.geometry is not None and not row.geometry.is_empty
    }
    ordered = [item.premise_id for item in demands]
    original = gpd.GeoSeries([source[code] for code in ordered], crs=imb.crs)
    metric_crs = original.estimate_utm_crs() if original.crs is not None else None
    if metric_crs is None:
        raise StageContractError("HCA02_METRIC_CRS_UNAVAILABLE")
    metric = original.to_crs(metric_crs)
    return source, dict(zip(ordered, metric, strict=True)), metric_crs


def _carrier_anchors(
    planner_input: Hca02PlannerInput,
    metric_crs: object,
) -> tuple[_CarrierAnchor, ...]:
    ptech = planner_input.public_layers["PTECH"]
    infra = planner_input.public_layers["INFRASTRUCTURE"]
    if ptech.empty or infra.empty or not {"ORIGINE", "EXTREMITE"}.issubset(infra.columns):
        return ()
    adjacency: dict[str, set[str]] = {}

    def add_edge(left: object, right: object) -> None:
        start = str(left).strip() if left is not None else ""
        end = str(right).strip() if right is not None else ""
        if not start or not end:
            return
        adjacency.setdefault(start, set()).add(end)
        adjacency.setdefault(end, set()).add(start)

    for layer in ("CABLE", "INFRASTRUCTURE"):
        frame = planner_input.public_layers[layer]
        if {"ORIGINE", "EXTREMITE"}.issubset(frame.columns):
            for _, row in frame.iterrows():
                add_edge(row.get("ORIGINE"), row.get("EXTREMITE"))
    boite = planner_input.public_layers["BOITE"]
    if {"CODE", "CODE_PTC"}.issubset(boite.columns):
        for _, row in boite.iterrows():
            add_edge(row.get("CODE"), row.get("CODE_PTC"))

    roots = {
        str(value).strip()
        for value in planner_input.public_layers["SITE"].get("CODE", ())
        if value is not None and str(value).strip()
    }
    reachable = set(roots)
    pending = sorted(roots, reverse=True)
    while pending:
        current = pending.pop()
        for neighbor in sorted(adjacency.get(current, ()), reverse=True):
            if neighbor not in reachable:
                reachable.add(neighbor)
                pending.append(neighbor)
    rows = [
        (str(row["CODE"]).strip(), row.geometry)
        for _, row in ptech.iterrows()
        if str(row.get("CODE") or "").strip() in reachable
        and str(row.get("STATUT") or "").strip().upper() == "DEPLOYE"
        and row.geometry is not None
        and not row.geometry.is_empty
    ]
    rows.sort(key=lambda item: item[0])
    if not rows:
        return ()
    metric = gpd.GeoSeries([item[1] for item in rows], crs=ptech.crs).to_crs(metric_crs)
    return tuple(
        _CarrierAnchor(code, geometry, metric_geometry)
        for (code, geometry), metric_geometry in zip(rows, metric, strict=True)
    )


def _nearest_anchor(point: Point, anchors: Sequence[_CarrierAnchor]) -> tuple[str | None, float | None, Point | None]:
    if not anchors:
        return None, None, None
    selected = min(anchors, key=lambda item: (point.distance(item.metric), item.code))
    return selected.code, float(point.distance(selected.metric)), selected.original


def _medoid(values: Sequence[_PremisePoint]) -> _PremisePoint:
    return min(
        values,
        key=lambda candidate: (
            max(candidate.metric.distance(item.metric) for item in values),
            sum(candidate.metric.distance(item.metric) for item in values),
            candidate.demand.premise_id,
        ),
    )


def _cluster_villas(
    values: Sequence[_PremisePoint],
    *,
    capacity: int,
    maximum_m: float,
    objective: Hca02Objective,
    anchors: Sequence[_CarrierAnchor],
) -> tuple[tuple[_PremisePoint, ...], ...]:
    remaining = list(values)
    if objective is Hca02Objective.REUSE_FIRST and anchors:
        remaining.sort(
            key=lambda item: (
                min(item.metric.distance(anchor.metric) for anchor in anchors),
                item.demand.premise_id,
            )
        )
    else:
        remaining.sort(key=lambda item: item.demand.premise_id)
    groups: list[tuple[_PremisePoint, ...]] = []
    while remaining:
        seed = remaining.pop(0)
        group = [seed]
        candidates = sorted(
            remaining,
            key=lambda item: (seed.metric.distance(item.metric), item.demand.premise_id),
        )
        for candidate in candidates:
            total = sum(int(item.demand.total_demand or 0) for item in group) + int(
                candidate.demand.total_demand or 0
            )
            proposed = [*group, candidate]
            center = _medoid(proposed)
            if total <= capacity and max(center.metric.distance(item.metric) for item in proposed) <= maximum_m:
                group.append(candidate)
                remaining.remove(candidate)
        groups.append(tuple(sorted(group, key=lambda item: item.demand.premise_id)))
    return tuple(groups)


def _constraint(
    candidate_id: str,
    *,
    allocated: int,
    capacity: int,
    max_drop_m: float,
    limit_m: float,
) -> list[ConstraintResult]:
    return [
        ConstraintResult(
            rule_id="HCA02_PBO8_CAPACITY",
            status=ConstraintStatus.PASS if allocated <= capacity else ConstraintStatus.FAIL,
            hard_constraint=True,
            message="Allocated target demand is within the observed PBO8 capacity.",
            candidate_ids=[candidate_id],
            details={"allocated_demand": allocated, "capacity": capacity},
        ),
        ConstraintResult(
            rule_id="HCA02_VILLA_DROP_TEST_LIMIT",
            status=ConstraintStatus.PASS if max_drop_m <= limit_m else ConstraintStatus.FAIL,
            hard_constraint=True,
            message="Candidate Drop distance is within the scenario-only limit.",
            candidate_ids=[candidate_id],
            details={"max_drop_distance_m": round(max_drop_m, 6), "maximum_m": limit_m},
        ),
    ]


def _candidate_bundle(
    planner_input: Hca02PlannerInput,
    *,
    objective: Hca02Objective,
    sequence: int,
    members: Sequence[_PremisePoint],
    capacity: int,
    drop_limit_m: float,
    anchors: Sequence[_CarrierAnchor],
    access_strategy: str,
) -> tuple[list[CandidateObject], list[CandidateRelation], list[float]]:
    center = _medoid(members)
    distances = [float(center.metric.distance(item.metric)) for item in members]
    premise_ids = tuple(item.demand.premise_id for item in members)
    allocated = sum(int(item.demand.total_demand or 0) for item in members)
    source_objects = tuple(f"IMB:{value}" for value in premise_ids)
    pbo_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.PBO_PLANNING,
        f"{_PBO_RULE_REF}:{objective.value}",
        source_objects,
        sequence,
    )
    anchor_code, gap_m, anchor_geometry = _nearest_anchor(center.metric, anchors)
    building_type = members[0].demand.building_type or "UNKNOWN"
    pbo = CandidateObject(
        scenario_id=planner_input.scenario_id,
        candidate_id=pbo_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type="BOITE",
        source_objects=list(source_objects),
        generation_rule="MRC-HCA02-PBO8-001",
        design_reason=f"Incremental PBO8 candidate for {building_type} under {objective.value}.",
        input_version=planner_input.public_digest,
        rule_version="1.0.0",
        confidence=0.72 if building_type == "IMMEUBLE COLLECTIF" else 0.62,
        constraint_results=_constraint(
            pbo_id,
            allocated=allocated,
            capacity=capacity,
            max_drop_m=max(distances, default=0.0),
            limit_m=drop_limit_m,
        ),
        proposed_geometry=center.original,
        attributes={
            "TYPE": "PBO",
            "capacity": capacity,
            "allocated_demand": allocated,
            "building_type": building_type,
            "premise_ids": list(premise_ids),
            "access_strategy": access_strategy,
            "objective": objective.value,
            "max_drop_distance_m": round(max(distances, default=0.0), 6),
            "carrier_anchor_code": anchor_code,
            "carrier_gap_m": round(gap_m, 6) if gap_m is not None else None,
            "logical_location_only": True,
            "construction_grade": False,
        },
        extensions={"test_assumption_rule_refs": [_DROP_RULE_REF]},
    )
    ptech_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.ACCESS_AND_PTECH,
        f"{_MIXED_RULE_REF}:{objective.value}:PTECH",
        (pbo_id,),
        sequence,
    )
    ptech = CandidateObject(
        scenario_id=planner_input.scenario_id,
        candidate_id=ptech_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type="PTECH",
        source_objects=[pbo_id, *source_objects],
        generation_rule="MRC-HCA02-MIXED-ACCESS-001",
        design_reason=f"Logical {access_strategy} technical point for the PBO candidate.",
        input_version=planner_input.public_digest,
        rule_version="1.0.0",
        confidence=0.68,
        proposed_geometry=center.original,
        attributes={
            "TYPE": "IMMEUBLE" if access_strategy == "INDOOR_VERTICAL" else "AUTRE",
            "access_strategy": access_strategy,
            "objective": objective.value,
            "logical_location_only": True,
            "construction_grade": False,
        },
    )
    infra_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.ACCESS_AND_PTECH,
        f"{_MIXED_RULE_REF}:{objective.value}:INFRA",
        (ptech_id, anchor_code or "UNRESOLVED_CARRIER"),
        sequence,
    )
    infrastructure = CandidateObject(
        scenario_id=planner_input.scenario_id,
        candidate_id=infra_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type="INFRASTRUCTURE",
        source_objects=[ptech_id, *( [f"PTECH:{anchor_code}"] if anchor_code else [])],
        generation_rule="MRC-HCA02-MIXED-ACCESS-001",
        design_reason="Review-only access infrastructure candidate; not a construction route.",
        input_version=planner_input.public_digest,
        rule_version="1.0.0",
        confidence=0.45 if anchor_geometry is not None else 0.25,
        proposed_geometry=(
            LineString([anchor_geometry, center.original])
            if anchor_geometry is not None and not anchor_geometry.equals(center.original)
            else None
        ),
        attributes={
            "TYPE": "COLONNE MONTANTE" if access_strategy == "INDOOR_VERTICAL" else "SOUTERRAIN",
            "access_strategy": access_strategy,
            "objective": objective.value,
            "carrier_anchor_code": anchor_code,
            "carrier_gap_m": round(gap_m, 6) if gap_m is not None else None,
            "route_role": "REVIEW_GAP" if anchor_code else "UNRESOLVED_CARRIER",
            "construction_grade": False,
        },
    )
    objects = [pbo, ptech, infrastructure]
    relations: list[CandidateRelation] = []
    for relation_sequence, member in enumerate(members, start=1):
        relation_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.PBO_PLANNING,
            f"{_PBO_RULE_REF}:{objective.value}:SERVES",
            (pbo_id, f"IMB:{member.demand.premise_id}"),
            relation_sequence,
        )
        relations.append(
            CandidateRelation(
                scenario_id=planner_input.scenario_id,
                candidate_id=relation_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                relation_type="PBO_TO_IMB",
                source_object_id=pbo_id,
                target_object_id=f"IMB:{member.demand.premise_id}",
                source_objects=[pbo_id, f"IMB:{member.demand.premise_id}"],
                generation_rule="MRC-HCA02-PBO8-001",
                design_reason="Incremental target is assigned once to a candidate PBO.",
                input_version=planner_input.public_digest,
                rule_version="1.0.0",
                confidence=0.7,
                attributes={
                    "allocated_demand": int(member.demand.total_demand or 0),
                    "drop_distance_m": round(center.metric.distance(member.metric), 6),
                    "objective": objective.value,
                },
            )
        )
    host_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.ACCESS_AND_PTECH,
        f"{_MIXED_RULE_REF}:{objective.value}:HOSTS",
        (ptech_id, pbo_id),
        1,
    )
    relations.append(
        CandidateRelation(
            scenario_id=planner_input.scenario_id,
            candidate_id=host_id,
            candidate_kind=CandidateKind.DESIGN_CANDIDATE,
            relation_type="PTECH_HOSTS_PBO",
            source_object_id=ptech_id,
            target_object_id=pbo_id,
            source_objects=[ptech_id, pbo_id],
            generation_rule="MRC-HCA02-MIXED-ACCESS-001",
            design_reason="Technical point hosts the candidate PBO logically.",
            input_version=planner_input.public_digest,
            rule_version="1.0.0",
            confidence=0.65,
            attributes={"objective": objective.value},
        )
    )
    return objects, relations, distances


def plan_hca02_incremental_options(
    planner_input: Hca02PlannerInput,
    demand_result: Hca02DemandResult,
    *,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
    config_path: Path,
    generated_at: datetime,
) -> tuple[Hca02IncrementalOption, ...]:
    if demand_result.stage_run.stage is not AssistedDesignStage.DEMAND_NORMALIZATION:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if demand_result.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if demand_result.stage_run.blocked_reason_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    config = _load_config(config_path)
    active = _active_rules(registry, execution_context)
    capacity = int(active["MRC-HCA02-PBO8-001"].parameters["observed_capacity"])
    maximum_drop = float(active["MRC-HCA02-VILLA-DROP-TEST-001"].parameters["maximum_m"])
    factors = {
        Hca02Objective(item["objective_id"]): float(item["villa_radius_factor"])
        for item in config["objectives"]
    }
    original, metric, metric_crs = _point_maps(planner_input, demand_result.target_demands)
    points = {
        item.premise_id: _PremisePoint(item, original[item.premise_id], metric[item.premise_id])
        for item in demand_result.target_demands
    }
    anchors = _carrier_anchors(planner_input, metric_crs)
    collective = sorted(
        (item for item in demand_result.target_demands if item.building_type == "IMMEUBLE COLLECTIF"),
        key=lambda item: item.premise_id,
    )
    villas = tuple(
        points[item.premise_id]
        for item in sorted(
            (value for value in demand_result.target_demands if value.building_type == "VILLA"),
            key=lambda item: item.premise_id,
        )
    )
    access_mismatches: list[Hca02Demand] = []
    access_unknown: list[Hca02Demand] = []
    for item in demand_result.target_demands:
        expected = "COLONNE MONTANTE" if item.building_type == "IMMEUBLE COLLECTIF" else "SOUTERRAIN"
        actual = str(item.surveyed_access_mode or "").strip().upper()
        if not actual:
            access_unknown.append(item)
        elif actual != expected:
            access_mismatches.append(item)
    options: list[Hca02IncrementalOption] = []
    for objective in Hca02Objective:
        bundles: list[tuple[tuple[_PremisePoint, ...], str]] = []
        for item in collective:
            if item.total_demand is None:
                raise StageContractError("UPSTREAM_BLOCKED")
            count = math.ceil(item.total_demand / capacity)
            remaining = item.total_demand
            for _ in range(count):
                allocated = min(capacity, remaining)
                remaining -= allocated
                original_demand = points[item.premise_id]
                split_demand = Hca02Demand(
                    **{
                        **original_demand.demand.__dict__,
                        "residential_demand": allocated,
                        "commercial_demand": 0,
                        "total_demand": allocated,
                    }
                )
                bundles.append(
                    ((_PremisePoint(split_demand, original_demand.original, original_demand.metric),), "INDOOR_VERTICAL")
                )
        villa_groups = _cluster_villas(
            villas,
            capacity=capacity,
            maximum_m=maximum_drop * factors[objective],
            objective=objective,
            anchors=anchors,
        )
        bundles.extend((group, "UNDERGROUND") for group in villa_groups)
        objects: list[CandidateObject] = []
        relations: list[CandidateRelation] = []
        drop_distances: list[float] = []
        for sequence, (members, strategy) in enumerate(bundles, start=1):
            created, linked, distances = _candidate_bundle(
                planner_input,
                objective=objective,
                sequence=sequence,
                members=members,
                capacity=capacity,
                drop_limit_m=maximum_drop,
                anchors=anchors,
                access_strategy=strategy,
            )
            objects.extend(created)
            relations.extend(linked)
            drop_distances.extend(distances)
        pbo_objects = [item for item in objects if item.feature_type == "BOITE"]
        ptech_objects = [item for item in objects if item.feature_type == "PTECH"]
        infrastructure_objects = [
            item for item in objects if item.feature_type == "INFRASTRUCTURE"
        ]
        villa_pbos = [item for item in pbo_objects if item.attributes["building_type"] == "VILLA"]
        carrier_covered_pbo_count = sum(
            item.attributes["carrier_anchor_code"] is not None for item in pbo_objects
        )
        review_gap_total_m = sum(
            float(item.attributes["carrier_gap_m"] or 0.0) for item in pbo_objects
        )
        findings = [
            _finding(
                "BPE_CAPACITY_UNCONFIRMED",
                rule_ref="MRC-HCA02-PBO8-001",
                message="Recorded BPE 72/32 capacity semantics and port structure are unconfirmed.",
                action="Confirm product, splitter, port, and spare-capacity rules before approval.",
                severity=StageFindingSeverity.UNVERIFIABLE,
                blocking=False,
                object_ref="BOITE:BPE",
            )
        ]
        findings.extend(
            _finding(
                "ACCESS_STRATEGY_MISMATCH",
                rule_ref="MRC-HCA02-MIXED-ACCESS-001",
                message="Surveyed access mode differs from the building-type candidate strategy.",
                action="Review the surveyed access evidence before accepting the candidate.",
                severity=StageFindingSeverity.WARNING,
                blocking=False,
                object_ref=f"IMB:{item.premise_id}",
            )
            for item in access_mismatches
        )
        findings.extend(
            _finding(
                "ACCESS_EVIDENCE_MISSING",
                rule_ref="MRC-HCA02-MIXED-ACCESS-001",
                message="Surveyed access mode is missing; the proposed strategy is inferred from building type.",
                action="Confirm the building entrance and permitted access method.",
                severity=StageFindingSeverity.UNVERIFIABLE,
                blocking=False,
                object_ref=f"IMB:{item.premise_id}",
            )
            for item in access_unknown
        )
        if not anchors:
            findings.append(
                _finding(
                    "CARRIER_ROUTE_MISSING",
                    rule_ref="SHARED-ROUTE-EVIDENCE-001",
                    message="No public root-connected deployed carrier anchor is available.",
                    action="Provide reference-closed deployed carrier resources or design a reviewed new route.",
                    severity=StageFindingSeverity.UNVERIFIABLE,
                    blocking=False,
                    object_ref="INFRASTRUCTURE",
                )
            )
        metrics = MappingProxyType(
            {
                "objective": objective.value,
                "target_count": len(demand_result.target_demands),
                "target_demand": sum(int(item.total_demand or 0) for item in demand_result.target_demands),
                "collective_pbo_count": len(pbo_objects) - len(villa_pbos),
                "villa_pbo_count": len(villa_pbos),
                "total_pbo_count": len(pbo_objects),
                "new_ptech_count": len(ptech_objects),
                "new_infrastructure_count": len(infrastructure_objects),
                "logical_uplink_count": len(infrastructure_objects),
                "max_drop_distance_m": round(max(drop_distances, default=0.0), 6),
                "mean_drop_distance_m": round(sum(drop_distances) / len(drop_distances), 6) if drop_distances else 0.0,
                "p95_drop_distance_m": round(float(pd.Series(drop_distances).quantile(0.95)), 6) if drop_distances else 0.0,
                "drop_distance_variance_m2": round(
                    float(pd.Series(drop_distances).var(ddof=0)), 6
                )
                if drop_distances
                else 0.0,
                "carrier_anchor_count": len(anchors),
                "carrier_covered_pbo_count": carrier_covered_pbo_count,
                "carrier_uncovered_pbo_count": len(pbo_objects) - carrier_covered_pbo_count,
                "review_gap_total_m": round(review_gap_total_m, 6),
                "access_mismatch_count": len(access_mismatches),
                "access_unknown_count": len(access_unknown),
                "construction_grade": False,
            }
        )
        report = build_stage_review_report(
            stage=AssistedDesignStage.PBO_PLANNING,
            findings=findings,
            metrics=dict(metrics),
            generated_at=generated_at,
        )
        run = StageRun.create(
            scenario_id=planner_input.scenario_id,
            stage=AssistedDesignStage.PBO_PLANNING,
            input_digest=planner_input.public_digest,
            rule_digest=registry.digest,
            execution_context=planner_input.execution_mode,
            upstream_decision_digest=demand_result.stage_run.business_digest,
            candidate_ids=tuple(
                item.candidate_id for item in [*objects, *relations]
            ),
            review_report_digest=report.report_digest,
            blocked_reason_codes=report.hard_failure_codes,
            generated_at=generated_at,
        )
        options.append(
            Hca02IncrementalOption(
                objective=objective,
                stage_run=run,
                report=report,
                findings=tuple(findings),
                candidate_objects=tuple(objects),
                candidate_relations=tuple(relations),
                metrics=metrics,
            )
        )
    return tuple(options)


__all__ = [
    "Hca02IncrementalOption",
    "Hca02Objective",
    "plan_hca02_incremental_options",
]
