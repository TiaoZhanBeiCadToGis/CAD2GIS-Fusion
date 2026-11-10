"""Audited research locations applied before actual downstream algorithms."""

import math
from dataclasses import dataclass, replace
from datetime import datetime

from pyproj import CRS
from pyproj.exceptions import CRSError
from shapely.geometry import Point

from cad2gis.scene.models import fingerprint

from .models import CandidateObject, ConstraintResult, ConstraintStatus
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import StageContractError, StageRun


@dataclass(frozen=True)
class PboLocationOverride:
    candidate_id: str
    before_proposal_digest: str
    source_input_binding: str
    source_checkpoint_digest: str
    crs: str
    x: float
    y: float
    actor: str
    reason: str
    decided_at: datetime

    def __post_init__(self):
        for key in ('candidate_id', 'crs', 'actor', 'reason'):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip():
                raise StageContractError('PBO_OVERRIDE_INVALID')
        for key in ('before_proposal_digest', 'source_input_binding', 'source_checkpoint_digest'):
            value = getattr(self, key)
            if not isinstance(value, str) or len(value) != 64 or any(
                char not in '0123456789abcdefABCDEF' for char in value
            ):
                raise StageContractError('PBO_OVERRIDE_INVALID')
        for key in ('x', 'y'):
            value = getattr(self, key)
            if type(value) not in (float, int) or not math.isfinite(value):
                raise StageContractError('PBO_OVERRIDE_INVALID')
            object.__setattr__(self, key, float(value))
        if not isinstance(self.decided_at, datetime) or self.decided_at.utcoffset() is None:
            raise StageContractError('PBO_OVERRIDE_INVALID')
        try:
            CRS.from_user_input(self.crs)
        except CRSError as exc:
            raise StageContractError('PBO_OVERRIDE_INVALID') from exc

    def to_record(self):
        return {key: (value.isoformat() if isinstance(value, datetime) else value)
                for key, value in vars(self).items()}


def apply_pbo_overrides(result, planner, input_binding, overrides, *, generated_at):
    """Revalidate invariant demand/capacity/service and the changed location basis."""
    if not overrides:
        return result
    objects = {x.candidate_id: CandidateObject.from_record(x.to_record()) for x in result.candidate_objects}
    for value in overrides:
        if value.source_input_binding != input_binding:
            raise StageContractError('PBO_OVERRIDE_INPUT_CHANGED')
        if CRS.from_user_input(value.crs) != planner.public_layers['IMB'].crs:
            raise StageContractError('PBO_OVERRIDE_CRS_MISMATCH')
        candidate = objects.get(value.candidate_id)
        if (candidate is None or candidate.feature_type != 'BOITE'
                or candidate.attributes.get('TYPE') != 'PBO'):
            raise StageContractError('PBO_OVERRIDE_TARGET_UNSUPPORTED')
        if fingerprint(candidate.to_record()) != value.before_proposal_digest:
            raise StageContractError('PBO_OVERRIDE_BEFORE_CHANGED')
        point = Point(value.x, value.y)
        if CRS.from_user_input(value.crs).is_geographic and (
            not -180 <= point.x <= 180 or not -90 <= point.y <= 90
        ):
            raise StageContractError('PBO_OVERRIDE_INVALID')
        if point.equals_exact(candidate.proposed_geometry, 0):
            raise StageContractError('PBO_OVERRIDE_UNCHANGED')
        candidate.proposed_geometry = point
        candidate.extensions.setdefault('pbo_location_overrides', []).append(value.to_record())
        candidate.constraint_results = [x for x in candidate.constraint_results
                                        if x.rule_id != 'PBO_RESEARCH_LOCATION'] + [ConstraintResult(
            rule_id='PBO_RESEARCH_LOCATION', status=ConstraintStatus.UNVERIFIABLE,
            hard_constraint=False, message='Manual research location requires engineering validation.',
            candidate_ids=[candidate.candidate_id], details={'override_digest': fingerprint(value.to_record())},
        )]
    values = tuple(objects[x.candidate_id] for x in result.candidate_objects)
    served = {x.source_object_id for x in result.candidate_relations if x.relation_type == 'SERVES_PREMISE'}
    if served != set(objects) or len(result.candidate_relations) != len(values) or any(
        not 0 < x.attributes['allocated_demand'] <= x.attributes['capacity'] for x in values
    ):
        raise StageContractError('PBO_OVERRIDE_INVARIANT_FAILED')
    findings = (*result.findings, StageFinding(
        code='PBO_MANUAL_LOCATION_REQUIRES_VALIDATION', severity=StageFindingSeverity.UNVERIFIABLE,
        rule_ref='PBO-RESEARCH-LOCATION', message='Manual locations are research proposals.',
        suggested_action='Validate site suitability, access and legal infrastructure.', blocking=False,
    ))
    total = sum(x.attributes['allocated_demand'] for x in values)
    capacity = sum(x.attributes['capacity'] for x in values)
    report = build_stage_review_report(
        stage=result.stage_run.stage, findings=findings, generated_at=generated_at,
        metrics={'pbo_count': len(values), 'service_relation_count': len(result.candidate_relations),
                 'allocated_demand': total, 'candidate_capacity': capacity,
                 'logical_reserve': capacity - total, 'capacity': result.capacity,
                 'manual_location_digest': fingerprint([x.to_record() for x in overrides])},
    )
    old = result.stage_run
    run = StageRun.create(
        scenario_id=old.scenario_id, stage=old.stage, input_digest=old.input_digest,
        rule_digest=old.rule_digest, execution_context=old.execution_context,
        upstream_decision_digest=old.upstream_decision_digest, candidate_ids=old.candidate_ids,
        review_report_digest=report.report_digest, blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return replace(result, stage_run=run, report=report, findings=findings, candidate_objects=values)
