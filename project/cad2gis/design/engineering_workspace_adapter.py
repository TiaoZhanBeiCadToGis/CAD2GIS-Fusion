"""Bridge immutable unified-design artifacts into review workspace records."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from shapely.geometry.base import BaseGeometry

from .candidate_evaluation import (
    CandidateEngineeringScorecard,
    CandidateScoringPolicy,
    evaluate_candidate_engineering,
    rank_candidate_scorecards,
)
from .candidate_evidence import (
    CandidateEngineeringSnapshot,
    freeze_candidate_engineering_snapshot,
)
from .candidate_freeze import (
    AssignmentScope,
    FrozenCandidatePackage,
    freeze_unified_option,
)
from .models import (
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    Scenario,
    SpatialStatus,
)
from .stages import StageContractError
from .unified_pipeline import UnifiedAssistedDesignResult

_PHYSICAL_ROUTE_GATE_CODES = frozenset(
    {"ROOT_REACHABILITY", "ROUTE_COMPLETENESS"}
)


@dataclass(frozen=True)
class EngineeringOptionArtifacts:
    candidate_package: FrozenCandidatePackage
    engineering_snapshot: CandidateEngineeringSnapshot
    scorecard: CandidateEngineeringScorecard
    scenario: Scenario


def _option_key(option: object) -> str:
    if hasattr(option, "option_key"):
        return str(option.option_key)
    objective = getattr(option, "objective", "")
    return str(getattr(objective, "value", objective))


def _options(result: UnifiedAssistedDesignResult) -> tuple[object, ...]:
    native_options = tuple(getattr(result.native_result, "options", ()))
    if len(native_options) != result.option_count:
        raise StageContractError("ENGINEERING_WORKSPACE_OPTION_SET_MISMATCH")
    keys = tuple(_option_key(option) for option in native_options)
    if any(not key for key in keys) or len(keys) != len(set(keys)):
        raise StageContractError("ENGINEERING_WORKSPACE_OPTION_SET_INVALID")
    return native_options


def _selected_option(result: UnifiedAssistedDesignResult, option_key: str) -> object:
    matches = [item for item in _options(result) if _option_key(item) == option_key]
    if len(matches) != 1:
        raise StageContractError(
            "ENGINEERING_WORKSPACE_OPTION_INVALID", option_key=option_key
        )
    return matches[0]


def _native_candidates(
    result: UnifiedAssistedDesignResult, option_key: str
) -> tuple[object, ...]:
    selected = _selected_option(result, option_key)
    owners = [selected]
    for name in ("aggregation", "access", "routing", "corridor", "scheme"):
        owner = getattr(selected, name, None)
        if owner is not None:
            owners.append(owner)
    if result.request.project_id == "HCA03" and result.request.detail_level.value == "DETAILED":
        access_key = option_key.split(":", 1)[0]
        base = getattr(result.native_result, "base", None)
        owners.extend(
            item
            for item in getattr(base, "options", ())
            if _option_key(item) == access_key
        )
    candidates: dict[str, object] = {}
    for owner in owners:
        for candidate in getattr(owner, "candidate_objects", ()):
            candidate_id = str(getattr(candidate, "candidate_id", "")).strip()
            if candidate_id:
                candidates.setdefault(candidate_id, candidate)
    return tuple(candidates[key] for key in sorted(candidates))


def _matching_box_candidate(
    native_candidates: Iterable[object], box_candidate_id: str
) -> object | None:
    exact: object | None = None
    attributed: object | None = None
    for candidate in native_candidates:
        if str(getattr(candidate, "candidate_id", "")) == box_candidate_id:
            exact = candidate
        attributes = getattr(candidate, "attributes", {})
        if str(attributes.get("pbo_candidate_id", "")) == box_candidate_id:
            attributed = candidate
    return attributed or exact


def _matching_route_candidate(
    native_candidates: Iterable[object], route_id: str
) -> object | None:
    return next(
        (
            candidate
            for candidate in native_candidates
            if str(getattr(candidate, "candidate_id", "")) == route_id
        ),
        None,
    )


def _geometry(candidate: object | None, *, line_only: bool = False) -> BaseGeometry | None:
    if candidate is None:
        return None
    geometry = getattr(candidate, "proposed_geometry", None)
    if geometry is None:
        geometry = getattr(candidate, "original_geometry", None)
    if geometry is None:
        return None
    if line_only and geometry.geom_type not in {"LineString", "MultiLineString"}:
        return None
    return geometry


def _source_objects(candidate: object | None, fallback: Iterable[str]) -> list[str]:
    native = getattr(candidate, "source_objects", ()) if candidate is not None else ()
    values = sorted(
        {
            str(value).strip()
            for value in (*tuple(native), *tuple(fallback))
            if str(value).strip()
        }
    )
    return values or ["PUBLIC_INPUT:UNRESOLVED_SOURCE"]


def _constraints(
    scorecard: CandidateEngineeringScorecard,
    *,
    include_physical_route_gates: bool = True,
) -> list[ConstraintResult]:
    failures = set(scorecard.hard_failure_codes)
    unverifiable = set(scorecard.hard_unverifiable_codes)
    codes = failures | unverifiable
    if not include_physical_route_gates:
        codes -= _PHYSICAL_ROUTE_GATE_CODES
    return [
        ConstraintResult(
            rule_id=code,
            status=(
                ConstraintStatus.FAIL
                if code in failures
                else ConstraintStatus.UNVERIFIABLE
            ),
            hard_constraint=True,
            message=(
                "Candidate evaluation reported a hard engineering failure."
                if code in failures
                else "Required engineering evidence is unavailable or not verifiable."
            ),
            details={
                "scorecard_digest": scorecard.scorecard_digest,
                "option_key": scorecard.option_key,
            },
        )
        for code in sorted(codes)
    ]


def _logical_assignment_constraints(
    scorecard: CandidateEngineeringScorecard,
) -> list[ConstraintResult]:
    return [
        *_constraints(scorecard, include_physical_route_gates=False),
        ConstraintResult(
            rule_id="LOGICAL_ASSIGNMENT_SCOPE",
            status=ConstraintStatus.PASS,
            hard_constraint=True,
            message=(
                "Acceptance is limited to the logical building-to-box assignment; "
                "it does not approve the box, route, or construction design."
            ),
            details={
                "scorecard_digest": scorecard.scorecard_digest,
                "option_key": scorecard.option_key,
                "excluded_physical_gate_codes": sorted(
                    _PHYSICAL_ROUTE_GATE_CODES
                ),
                "publication_status": "NOT_PUBLISHED",
                "construction_grade": False,
            },
        ),
    ]


def _spatial_status(result: UnifiedAssistedDesignResult) -> SpatialStatus:
    layers = tuple(result.request.scenario.public_layers.values())
    if layers and all(getattr(layer, "crs", None) is not None for layer in layers):
        return SpatialStatus.GEOREFERENCED
    return SpatialStatus.RELATIVE_SPACE


def _scenario_id(package: FrozenCandidatePackage) -> str:
    return f"{package.scenario_id}__{package.option_key}"


def _build_scenario(
    result: UnifiedAssistedDesignResult,
    package: FrozenCandidatePackage,
    snapshot: CandidateEngineeringSnapshot,
    scorecard: CandidateEngineeringScorecard,
) -> Scenario:
    scenario_id = _scenario_id(package)
    native_candidates = _native_candidates(result, package.option_key)
    constraints = _constraints(scorecard)
    logical_assignment_constraints = _logical_assignment_constraints(scorecard)
    assignments_by_box: dict[str, list[object]] = {}
    for assignment in package.assignments:
        assignments_by_box.setdefault(assignment.box_candidate_id, []).append(assignment)

    candidate_objects: list[CandidateObject] = []
    for fact in snapshot.boxes:
        native = _matching_box_candidate(native_candidates, fact.box_candidate_id)
        geometry = _geometry(native)
        assigned = assignments_by_box.get(fact.box_candidate_id, [])
        candidate_objects.append(
            CandidateObject(
                scenario_id=scenario_id,
                candidate_id=fact.box_candidate_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                feature_type="BOITE",
                source_objects=_source_objects(
                    native, (f"IMB:{item.premise_id}" for item in assigned)
                ),
                generation_rule=str(
                    getattr(native, "generation_rule", fact.rule_refs[0])
                ),
                design_reason=str(
                    getattr(
                        native,
                        "design_reason",
                        "Candidate box derived from frozen demand allocation.",
                    )
                ),
                input_version=package.public_digest,
                rule_version=scorecard.policy_digest or "UNSCORED",
                confidence=float(getattr(native, "confidence", 1.0)),
                constraint_results=list(constraints),
                original_geometry=None,
                proposed_geometry=geometry,
                code=fact.box_candidate_id,
                attributes={
                    **fact.to_record(),
                    "option_key": package.option_key,
                    "geometry_status": (
                        "SOURCE_GEOMETRY" if geometry is not None else "GEOMETRY_UNAVAILABLE"
                    ),
                    "evidence_status": fact.capacity_status.value,
                },
            )
        )

    route_groups: dict[str, list[object]] = {}
    for fact in snapshot.routes:
        route_groups.setdefault(fact.route_id, []).append(fact)
    for route_id in sorted(route_groups):
        facts = route_groups[route_id]
        native = _matching_route_candidate(native_candidates, route_id)
        geometry = _geometry(native, line_only=True)
        source_refs = sorted(
            {
                ref
                for fact in facts
                for ref in (*fact.source_refs, *fact.rule_refs)
            }
        )
        candidate_objects.append(
            CandidateObject(
                scenario_id=scenario_id,
                candidate_id=route_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                feature_type="CABLE",
                source_objects=_source_objects(native, source_refs),
                generation_rule=str(
                    getattr(native, "generation_rule", facts[0].rule_refs[0])
                ),
                design_reason=str(
                    getattr(
                        native,
                        "design_reason",
                        "Candidate carrier route referenced by frozen engineering evidence.",
                    )
                ),
                input_version=package.public_digest,
                rule_version=scorecard.policy_digest or "UNSCORED",
                confidence=float(getattr(native, "confidence", 1.0)),
                constraint_results=list(constraints),
                original_geometry=None,
                proposed_geometry=geometry,
                code=route_id,
                attributes={
                    "route_facts": [fact.to_record() for fact in facts],
                    "box_candidate_ids": sorted(
                        {fact.box_candidate_id for fact in facts}
                    ),
                    "option_key": package.option_key,
                    "geometry_status": (
                        "SOURCE_GEOMETRY" if geometry is not None else "GEOMETRY_UNAVAILABLE"
                    ),
                    "evidence_status": sorted(
                        {fact.route_status.value for fact in facts}
                    ),
                },
            )
        )

    candidate_relations = [
        CandidateRelation(
            scenario_id=scenario_id,
            candidate_id=assignment.source_relation_id,
            candidate_kind=CandidateKind.DESIGN_CANDIDATE,
            relation_type="SERVES_PREMISE",
            source_object_id=assignment.box_candidate_id,
            target_object_id=f"IMB:{assignment.premise_id}",
            source_objects=[
                assignment.box_candidate_id,
                f"IMB:{assignment.premise_id}",
            ],
            generation_rule=assignment.generation_rule,
            design_reason="Frozen building-to-box service assignment.",
            input_version=package.public_digest,
            rule_version=scorecard.policy_digest or "UNSCORED",
            confidence=1.0,
            constraint_results=list(logical_assignment_constraints),
            attributes={
                **assignment.to_record(),
                "option_key": package.option_key,
                "geometry_role": "LOGICAL_ASSOCIATION",
            },
        )
        for assignment in package.assignments
    ]
    return Scenario(
        scenario_id=scenario_id,
        mode=(
            DesignMode.NEW_BUILD
            if package.project_id == "EJA02-MRJ02"
            else DesignMode.COMPLETION
        ),
        spatial_status=_spatial_status(result),
        input_version=package.public_digest,
        rule_version=scorecard.policy_digest or "UNSCORED",
        input_manifest_ref=f"PUBLIC_SCENARIO:{package.scenario_id}",
        profile=package.project_id,
        candidate_objects=sorted(
            candidate_objects, key=lambda item: item.candidate_id
        ),
        candidate_relations=sorted(
            candidate_relations, key=lambda item: item.candidate_id
        ),
        metadata={
            "option_key": package.option_key,
            "candidate_package_digest": package.package_digest,
            "engineering_snapshot_digest": snapshot.snapshot_digest,
            "scorecard_digest": scorecard.scorecard_digest,
            "policy_id": scorecard.policy_id,
            "policy_digest": scorecard.policy_digest,
            "publication_status": "NOT_PUBLISHED",
            "construction_grade": False,
            "option_hard_failure_codes": list(scorecard.hard_failure_codes),
            "option_hard_unverifiable_codes": list(
                scorecard.hard_unverifiable_codes
            ),
        },
    )


def build_engineering_scenario(
    result: UnifiedAssistedDesignResult, artifacts: EngineeringOptionArtifacts
) -> Scenario:
    """Rebuild one review scenario from its digest-bound option artifacts."""

    if not isinstance(result, UnifiedAssistedDesignResult) or not isinstance(
        artifacts, EngineeringOptionArtifacts
    ):
        raise StageContractError("ENGINEERING_WORKSPACE_ARTIFACTS_INVALID")
    return _build_scenario(
        result,
        artifacts.candidate_package,
        artifacts.engineering_snapshot,
        artifacts.scorecard,
    )


def build_engineering_options(
    result: UnifiedAssistedDesignResult, policy: CandidateScoringPolicy
) -> tuple[EngineeringOptionArtifacts, ...]:
    """Freeze, evaluate, rank, and bridge every option in a unified result."""

    if not isinstance(result, UnifiedAssistedDesignResult):
        raise StageContractError("CANDIDATE_UNIFIED_RESULT_REQUIRED")
    if not isinstance(policy, CandidateScoringPolicy):
        raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
    expected_scope = (
        AssignmentScope.FULL_DEMAND
        if result.request.project_id == "EJA02-MRJ02"
        else AssignmentScope.INCREMENTAL_TARGET
    )
    if (
        policy.project_id != result.request.project_id
        or policy.detail_level != result.request.detail_level.value
        or policy.assignment_scope is not expected_scope
    ):
        raise StageContractError("CANDIDATE_SCORING_POLICY_SCOPE_MISMATCH")

    frozen: dict[
        str, tuple[FrozenCandidatePackage, CandidateEngineeringSnapshot]
    ] = {}
    unranked: list[CandidateEngineeringScorecard] = []
    for native_option in _options(result):
        option_key = _option_key(native_option)
        package = freeze_unified_option(result, option_key)
        snapshot = freeze_candidate_engineering_snapshot(result, package)
        scorecard = evaluate_candidate_engineering(package, snapshot, policy)
        frozen[option_key] = (package, snapshot)
        unranked.append(scorecard)
    ranked = rank_candidate_scorecards(tuple(unranked))
    artifacts: list[EngineeringOptionArtifacts] = []
    for scorecard in ranked:
        package, snapshot = frozen[scorecard.option_key]
        scenario = _build_scenario(result, package, snapshot, scorecard)
        artifacts.append(
            EngineeringOptionArtifacts(
                candidate_package=package,
                engineering_snapshot=snapshot,
                scorecard=scorecard,
                scenario=scenario,
            )
        )
    return tuple(artifacts)

