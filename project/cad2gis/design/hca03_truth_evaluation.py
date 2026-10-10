"""Post-freeze, aggregate-only HCA03 evaluation against isolated hidden truth."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

import pandas as pd

from .hca03_planner import Hca03DetailedDesignResult, Hca03DetailedOptionResult
from .stages import StageContractError
from .truth_evaluation import TruthEvaluationHandle


def _sha(value: object, field: str) -> str:
    normalized = str(value).upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=field)
    return normalized


def _digest(payload: object) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        if bool(pd.isna(value)):
            return False
    except (TypeError, ValueError):
        pass
    return bool(str(value).strip())


def _number(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0 or not number.is_integer():
        return None
    return int(number)


@dataclass(frozen=True)
class FrozenHca03Premise:
    premise_id: str
    pbo_candidate_id: str
    top3_bpes: tuple[str, ...]
    selected_bpe: str
    selected_support_ids: tuple[str, ...]
    selected_capacity: int | None
    module_size: int | None

    def to_record(self) -> dict[str, object]:
        return {
            "premise_id": self.premise_id,
            "pbo_candidate_id": self.pbo_candidate_id,
            "top3_bpes": list(self.top3_bpes),
            "selected_bpe": self.selected_bpe,
            "selected_support_ids": list(self.selected_support_ids),
            "selected_capacity": self.selected_capacity,
            "module_size": self.module_size,
        }


@dataclass(frozen=True)
class FrozenHca03CandidateSnapshot:
    scenario_id: str
    public_digest: str
    option_key: str
    premises: tuple[FrozenHca03Premise, ...]
    engineering_hard_failure_codes: tuple[str, ...]
    candidate_digest: str
    snapshot_digest: str

    def _candidate_record(self) -> dict[str, object]:
        return {
            "scenario_id": self.scenario_id,
            "public_digest": self.public_digest,
            "option_key": self.option_key,
            "premises": [item.to_record() for item in self.premises],
            "engineering_hard_failure_codes": list(self.engineering_hard_failure_codes),
        }

    def _business_record(self) -> dict[str, object]:
        return {**self._candidate_record(), "candidate_digest": self.candidate_digest}

    def __post_init__(self) -> None:
        _sha(self.public_digest, "public_digest")
        if _sha(self.candidate_digest, "candidate_digest") != _digest(
            self._candidate_record()
        ):
            raise StageContractError("TRUTH_CANDIDATE_DIGEST_MISMATCH")
        if _sha(self.snapshot_digest, "snapshot_digest") != _digest(self._business_record()):
            raise StageContractError("TRUTH_SNAPSHOT_DIGEST_MISMATCH")

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "snapshot_digest": self.snapshot_digest}


@dataclass(frozen=True)
class Hca03TruthEvaluationReport:
    snapshot_digest: str
    metrics: Mapping[str, object]
    engineering_hard_failure_codes: tuple[str, ...]
    truth_difference_codes: tuple[str, ...]
    unavailable_metrics: tuple[str, ...]


def freeze_hca03_option(
    result: Hca03DetailedDesignResult,
    option: Hca03DetailedOptionResult,
) -> FrozenHca03CandidateSnapshot:
    if not isinstance(result, Hca03DetailedDesignResult) or not isinstance(
        option, Hca03DetailedOptionResult
    ):
        raise StageContractError("STAGE_OPTION_INVALID")
    if option not in result.options:
        raise StageContractError("STAGE_OPTION_INVALID")
    alternatives: dict[str, list[object]] = defaultdict(list)
    by_id = {}
    for item in option.corridor.alternatives:
        alternatives[item.pbo_candidate_id].append(item)
        by_id[item.alternative_id] = item
    requirements = {item.pbo_candidate_id: item for item in option.capacity.requirements}
    premises: list[FrozenHca03Premise] = []
    for assignment in sorted(option.scheme.assignments, key=lambda item: item.pbo_candidate_id):
        ranked = sorted(
            alternatives[assignment.pbo_candidate_id],
            key=lambda item: (
                item.total_estimated_length_m,
                item.carrier_core_length_m,
                item.bpe_code,
                item.alternative_id,
            ),
        )
        selected = by_id[assignment.route_alternative_id]
        requirement = requirements[assignment.pbo_candidate_id]
        premises.append(
            FrozenHca03Premise(
                premise_id=assignment.premise_id,
                pbo_candidate_id=assignment.pbo_candidate_id,
                top3_bpes=tuple(item.bpe_code for item in ranked[:3]),
                selected_bpe=assignment.bpe_code,
                selected_support_ids=tuple(sorted(selected.support_ids)),
                selected_capacity=requirement.selected_capacity,
                module_size=requirement.module_size,
            )
        )
    runs = (
        option.corridor.stage_run,
        option.scheme.stage_run,
        option.capacity.stage_run,
        option.fibre_draft.stage_run,
        option.final_review.stage_run,
    )
    hard = tuple(sorted({code for run in runs for code in run.blocked_reason_codes}))
    candidate_record = {
        "scenario_id": result.base.planner_input.scenario_id,
        "public_digest": result.base.planner_input.public_digest,
        "option_key": option.option_key,
        "premises": [item.to_record() for item in premises],
        "engineering_hard_failure_codes": list(hard),
    }
    candidate_digest = _digest(candidate_record)
    business = {**candidate_record, "candidate_digest": candidate_digest}
    return FrozenHca03CandidateSnapshot(
        scenario_id=result.base.planner_input.scenario_id,
        public_digest=result.base.planner_input.public_digest,
        option_key=option.option_key,
        premises=tuple(premises),
        engineering_hard_failure_codes=hard,
        candidate_digest=candidate_digest,
        snapshot_digest=_digest(business),
    )


@dataclass(frozen=True)
class _TruthPath:
    bpe_code: str
    cable_indices: tuple[int, ...]
    support_ids: tuple[str, ...] | None
    capacity: int | None


def _support_ids(row: object) -> tuple[str, ...] | None:
    for field in ("SUPPORT_IDS", "CODE_INFRA", "INFRA_CODE", "CODE_INFRASTRUCTURE"):
        value = row.get(field)
        if not _present(value):
            continue
        return tuple(sorted({item.strip() for item in str(value).replace(",", "|").split("|") if item.strip()}))
    return None


def _capacity(row: object) -> int | None:
    values = [
        _number(row.get(field))
        for field in ("CAPACITE", "NB_FIBRE_U", "NB_FIBRE_D", "NB_FIBRE")
    ]
    known = [value for value in values if value is not None]
    return max(known) if known else None


def _truth_path(start: str, boite_types: Mapping[str, str], cable) -> tuple[_TruthPath | None, str | None]:
    if start not in boite_types:
        return None, "INVALID_BOITE_REFERENCE"
    if boite_types[start] == "BPE":
        return _TruthPath(start, (), None, None), None
    adjacency: dict[str, list[tuple[str, int]]] = defaultdict(list)
    rows = list(cable.iterrows())
    for position, (_, row) in enumerate(rows):
        origin = str(row.get("ORIGINE") or "").strip()
        extremity = str(row.get("EXTREMITE") or "").strip()
        if origin in boite_types and extremity in boite_types and origin != extremity:
            adjacency[origin].append((extremity, position))
            adjacency[extremity].append((origin, position))
    queue = deque([(start, (), frozenset({start}))])
    found: list[tuple[str, tuple[int, ...]]] = []
    while queue:
        node, path, visited = queue.popleft()
        for neighbor, index in sorted(adjacency.get(node, ()), key=lambda item: (item[0], item[1])):
            if neighbor in visited:
                continue
            next_path = (*path, index)
            if boite_types.get(neighbor) == "BPE":
                found.append((neighbor, next_path))
                continue
            queue.append((neighbor, next_path, visited | {neighbor}))
    unique = {(bpe, path) for bpe, path in found}
    if not unique:
        return None, "BPE_PATH_MISSING"
    if len(unique) != 1:
        return None, "AMBIGUOUS_BPE_PATH"
    bpe, path = next(iter(unique))
    path_rows = [rows[index][1] for index in path]
    supports: set[str] = set()
    supports_known = True
    capacities: list[int] = []
    for row in path_rows:
        row_supports = _support_ids(row)
        if row_supports is None:
            supports_known = False
        else:
            supports.update(row_supports)
        value = _capacity(row)
        if value is not None:
            capacities.append(value)
    return (
        _TruthPath(
            bpe,
            path,
            tuple(sorted(supports)) if supports_known and supports else None,
            min(capacities) if capacities else None,
        ),
        None,
    )


def _jaccard(left: Sequence[str], right: Sequence[str]) -> float | None:
    left_set, right_set = set(left), set(right)
    if not left_set or not right_set:
        return None
    return len(left_set & right_set) / len(left_set | right_set)


def evaluate_hca03_truth(
    snapshot: FrozenHca03CandidateSnapshot,
    truth: TruthEvaluationHandle,
) -> Hca03TruthEvaluationReport:
    if not isinstance(snapshot, FrozenHca03CandidateSnapshot):
        raise StageContractError("TRUTH_SNAPSHOT_REQUIRED")
    if not isinstance(truth, TruthEvaluationHandle):
        raise StageContractError("TRUTH_HANDLE_REQUIRED")
    if snapshot.public_digest != truth.public_scenario_digest:
        raise StageContractError("TRUTH_SCENARIO_MISMATCH")
    if _digest(snapshot._candidate_record()) != snapshot.candidate_digest:
        raise StageContractError("TRUTH_CANDIDATE_DIGEST_MISMATCH")
    if _digest(snapshot._business_record()) != snapshot.snapshot_digest:
        raise StageContractError("TRUTH_SNAPSHOT_DIGEST_MISMATCH")

    layers = truth.layers_copy()
    imb = layers["IMB"]
    boite = layers["BOITE"]
    cable = layers["CABLE"]
    imb_rows: dict[str, list[object]] = defaultdict(list)
    for _, row in imb.iterrows():
        if _present(row.get("CODE")):
            imb_rows[str(row.get("CODE")).strip()].append(row)
    boite_rows: dict[str, list[object]] = defaultdict(list)
    for _, row in boite.iterrows():
        if _present(row.get("CODE")):
            boite_rows[str(row.get("CODE")).strip()].append(row)
    boite_types = {
        code: str(rows[0].get("TYPE") or "").strip().upper()
        for code, rows in boite_rows.items()
        if len(rows) == 1 and str(rows[0].get("TYPE") or "").strip().upper() in {"BPE", "PBO"}
    }

    comparable = 0
    top1_hits = 0
    top3_hits = 0
    unavailable = Counter()
    jaccards: list[float] = []
    capacity_checks: list[bool] = []
    for item in snapshot.premises:
        rows = imb_rows.get(item.premise_id, [])
        if len(rows) != 1:
            unavailable["IMB_IDENTITY_UNAVAILABLE"] += 1
            continue
        value = rows[0].get("BPE_CODE")
        if not _present(value):
            unavailable["MISSING_BPE_CODE"] += 1
            continue
        start = str(value).strip()
        if start.upper() == "NR":
            unavailable["NR"] += 1
            continue
        path, reason = _truth_path(start, boite_types, cable)
        if path is None:
            unavailable[reason or "BPE_PATH_MISSING"] += 1
            continue
        comparable += 1
        top1_hits += bool(item.top3_bpes and path.bpe_code == item.top3_bpes[0])
        top3_hits += path.bpe_code in item.top3_bpes
        if path.support_ids is not None:
            value_jaccard = _jaccard(item.selected_support_ids, path.support_ids)
            if value_jaccard is not None:
                jaccards.append(value_jaccard)
        if (
            path.capacity is not None
            and item.selected_capacity is not None
            and item.module_size is not None
            and item.module_size > 0
        ):
            capacity_checks.append(
                item.selected_capacity == path.capacity
                and item.selected_capacity % item.module_size == 0
            )

    unavailable_metrics: list[str] = []
    top1 = top1_hits / comparable if comparable else None
    top3 = top3_hits / comparable if comparable else None
    if not comparable:
        unavailable_metrics.extend(["top1_bpe_hit_rate", "top3_bpe_hit_rate"])
    mean_jaccard = sum(jaccards) / len(jaccards) if jaccards else None
    if mean_jaccard is None:
        unavailable_metrics.append("selected_path_support_jaccard")
    capacity_rate = (
        sum(capacity_checks) / len(capacity_checks) if capacity_checks else None
    )
    if capacity_rate is None:
        unavailable_metrics.append("branch_capacity_modulo_conformity")
    metrics = MappingProxyType(
        {
            "premise_count": len(snapshot.premises),
            "comparable_count": comparable,
            "unavailable_count": sum(unavailable.values()),
            "unavailable_by_reason": MappingProxyType(dict(sorted(unavailable.items()))),
            "top1_bpe_hit_rate": top1,
            "top3_bpe_hit_rate": top3,
            "support_comparable_count": len(jaccards),
            "mean_support_jaccard": mean_jaccard,
            "capacity_comparable_count": len(capacity_checks),
            "branch_capacity_modulo_conformity": capacity_rate,
        }
    )
    differences = []
    if top1 is not None and top1 < 1:
        differences.append("TOP1_BPE_DIFFERS_FROM_TRUTH")
    if top3 is not None and top3 < 1:
        differences.append("TOP3_BPE_DIFFERS_FROM_TRUTH")
    if mean_jaccard is not None and mean_jaccard < 1:
        differences.append("SELECTED_SUPPORT_DIFFERS_FROM_TRUTH")
    if capacity_rate is not None and capacity_rate < 1:
        differences.append("BRANCH_CAPACITY_DIFFERS_FROM_TRUTH")
    return Hca03TruthEvaluationReport(
        snapshot.snapshot_digest,
        metrics,
        snapshot.engineering_hard_failure_codes,
        tuple(differences),
        tuple(sorted(unavailable_metrics)),
    )


__all__ = [
    "FrozenHca03CandidateSnapshot",
    "FrozenHca03Premise",
    "Hca03TruthEvaluationReport",
    "evaluate_hca03_truth",
    "freeze_hca03_option",
]
