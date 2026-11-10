"""Post-freeze, aggregate-only evaluation against isolated EJA02 hidden truth."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

import geopandas as gpd
from shapely import wkb

from .eja02_planner import Eja02AssistedDesignResult, Eja02DesignOption
from .stages import StageContractError

_LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def _sha(value: object, field: str) -> str:
    normalized = str(value).upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=field)
    return normalized


def _digest(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


@dataclass(frozen=True)
class FrozenEja02CandidateSnapshot:
    scenario_id: str
    public_digest: str
    objective: str
    premise_pbo_counts: tuple[tuple[str, int], ...]
    bpe_count: int
    route_wkb_hex: tuple[str, ...]
    engineering_hard_failure_codes: tuple[str, ...]
    root_tree_valid: bool
    snapshot_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "scenario_id": self.scenario_id,
            "public_digest": self.public_digest,
            "objective": self.objective,
            "premise_pbo_counts": [list(item) for item in self.premise_pbo_counts],
            "bpe_count": self.bpe_count,
            "route_wkb_hex": list(self.route_wkb_hex),
            "engineering_hard_failure_codes": list(self.engineering_hard_failure_codes),
            "root_tree_valid": self.root_tree_valid,
        }

    def __post_init__(self) -> None:
        _sha(self.public_digest, "public_digest")
        if _sha(self.snapshot_digest, "snapshot_digest") != _digest(self._business_record()):
            raise StageContractError("TRUTH_SNAPSHOT_DIGEST_MISMATCH")

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "snapshot_digest": self.snapshot_digest}


class TruthEvaluationHandle:
    """Opaque copy of hidden layers bound to one public-scenario digest."""

    def __init__(self, layers: Mapping[str, gpd.GeoDataFrame], public_scenario_digest: str) -> None:
        self.public_scenario_digest = _sha(public_scenario_digest, "public_scenario_digest")
        self._layers = MappingProxyType({name: layers[name].copy(deep=True) for name in _LAYERS})

    @classmethod
    def from_layers(
        cls, layers: Mapping[str, gpd.GeoDataFrame], *, public_scenario_digest: str
    ) -> TruthEvaluationHandle:
        if tuple(layers) != _LAYERS or not all(isinstance(layers[name], gpd.GeoDataFrame) for name in _LAYERS):
            raise StageContractError("TRUTH_LAYER_SET_INVALID")
        return cls(layers, public_scenario_digest)

    def layers_copy(self) -> Mapping[str, gpd.GeoDataFrame]:
        return MappingProxyType({name: frame.copy(deep=True) for name, frame in self._layers.items()})


@dataclass(frozen=True)
class TruthEvaluationReport:
    snapshot_digest: str
    metrics: Mapping[str, object]
    engineering_hard_failure_codes: tuple[str, ...]
    truth_difference_codes: tuple[str, ...]
    unavailable_metrics: tuple[str, ...]


def freeze_eja02_option(
    result: Eja02AssistedDesignResult, option: Eja02DesignOption
) -> FrozenEja02CandidateSnapshot:
    if option not in result.options:
        raise StageContractError("STAGE_OPTION_INVALID")
    counts = Counter(
        str(item.attributes["premise_id"]) for item in option.access.candidate_objects
    )
    route_wkb = tuple(
        sorted(str(wkb.dumps(item.proposed_geometry, hex=True))
               for item in option.routing.candidate_objects if item.proposed_geometry is not None)
    )
    hard = tuple(sorted({code for run in (*result.common_stage_runs, *option.stage_runs)
                         for code in run.blocked_reason_codes}))
    payload = {
        "scenario_id": result.planner_input.scenario_id,
        "public_digest": result.planner_input.public_digest,
        "objective": option.objective,
        "premise_pbo_counts": [list(item) for item in sorted(counts.items())],
        "bpe_count": len(option.aggregation.candidate_objects),
        "route_wkb_hex": list(route_wkb),
        "engineering_hard_failure_codes": list(hard),
        "root_tree_valid": not option.logical_tree.stage_run.blocked_reason_codes,
    }
    return FrozenEja02CandidateSnapshot(
        scenario_id=str(payload["scenario_id"]),
        public_digest=str(payload["public_digest"]),
        objective=str(payload["objective"]),
        premise_pbo_counts=tuple((str(a), int(b)) for a, b in payload["premise_pbo_counts"]),
        bpe_count=int(payload["bpe_count"]),
        route_wkb_hex=tuple(route_wkb),
        engineering_hard_failure_codes=hard,
        root_tree_valid=bool(payload["root_tree_valid"]),
        snapshot_digest=_digest(payload),
    )


def _truth_pbo_counts(layers: Mapping[str, gpd.GeoDataFrame]) -> Counter[str]:
    imb = layers["IMB"]
    boite = layers["BOITE"]
    pbo = boite.loc[boite["TYPE"].astype(str).str.upper() == "PBO"] if "TYPE" in boite else boite.iloc[0:0]
    valid_imb = [
        (str(row.get("CODE")), row.geometry) for _, row in imb.iterrows()
        if row.get("CODE") is not None and row.geometry is not None and not row.geometry.is_empty
    ]
    counts: Counter[str] = Counter()
    for _, row in pbo.iterrows():
        geometry = row.geometry
        if geometry is None or geometry.is_empty or not valid_imb:
            continue
        nearest = min(valid_imb, key=lambda item: (float(geometry.distance(item[1])), item[0]))
        counts[nearest[0]] += 1
    return counts


def _geometry_metric(snapshot, layers):
    cable = layers["CABLE"]
    truth_lines = [row.geometry for _, row in cable.iterrows()
                   if row.geometry is not None and not row.geometry.is_empty]
    if not snapshot.route_wkb_hex or not truth_lines:
        return None
    candidates = [wkb.loads(value, hex=True) for value in snapshot.route_wkb_hex]
    return sum(min(float(item.hausdorff_distance(truth)) for truth in truth_lines)
               for item in candidates) / len(candidates)


def evaluate_eja02_truth(
    snapshot: FrozenEja02CandidateSnapshot,
    truth: TruthEvaluationHandle,
) -> TruthEvaluationReport:
    if not isinstance(snapshot, FrozenEja02CandidateSnapshot):
        raise StageContractError("TRUTH_SNAPSHOT_REQUIRED")
    if not isinstance(truth, TruthEvaluationHandle):
        raise StageContractError("TRUTH_HANDLE_REQUIRED")
    if snapshot.public_digest != truth.public_scenario_digest:
        raise StageContractError("TRUTH_SCENARIO_MISMATCH")
    if _digest(snapshot._business_record()) != snapshot.snapshot_digest:
        raise StageContractError("TRUTH_SNAPSHOT_DIGEST_MISMATCH")

    layers = truth._layers
    boite = layers["BOITE"]
    types = boite["TYPE"].astype(str).str.upper() if "TYPE" in boite else []
    truth_pbo_count = int(sum(value == "PBO" for value in types))
    truth_bpe_count = int(sum(value == "BPE" for value in types))
    candidate_counts = dict(snapshot.premise_pbo_counts)
    truth_counts = _truth_pbo_counts(layers)
    common = sorted(set(candidate_counts) & set(truth_counts))
    accuracy = (
        sum(candidate_counts[code] == truth_counts[code] for code in common) / len(common)
        if common else None
    )
    geometry_distance = _geometry_metric(snapshot, layers)
    unavailable = ["logical_edge_precision_recall"]
    if geometry_distance is None:
        unavailable.append("route_geometry_distance")
    metrics = {
        "candidate_pbo_count": sum(candidate_counts.values()),
        "truth_pbo_count": truth_pbo_count,
        "pbo_count_difference": sum(candidate_counts.values()) - truth_pbo_count,
        "candidate_bpe_count": snapshot.bpe_count,
        "truth_bpe_count": truth_bpe_count,
        "bpe_count_difference": snapshot.bpe_count - truth_bpe_count,
        "per_building_pbo_count_accuracy": accuracy,
        "per_building_comparable_count": len(common),
        "per_building_pbo_match_basis": "NEAREST_GEOMETRY_PROXY",
        "per_building_pbo_identity_confirmed": False,
        "root_tree_valid": snapshot.root_tree_valid,
        "topology_edit_count_proxy": abs(snapshot.bpe_count - truth_bpe_count)
        + abs(sum(candidate_counts.values()) - truth_pbo_count),
        "mean_route_hausdorff_source_units": geometry_distance,
        "edge_matching_basis": "UNAVAILABLE_WITHOUT_REVIEWED_IDENTITY_CORRESPONDENCE",
    }
    differences = []
    if metrics["pbo_count_difference"] != 0:
        differences.append("PBO_COUNT_DIFFERS_FROM_TRUTH")
    if metrics["bpe_count_difference"] != 0:
        differences.append("BPE_COUNT_DIFFERS_FROM_TRUTH")
    if accuracy is not None and accuracy < 1.0:
        differences.append("BUILDING_PBO_COUNTS_DIFFER_FROM_TRUTH")
    return TruthEvaluationReport(
        snapshot.snapshot_digest,
        MappingProxyType(metrics),
        snapshot.engineering_hard_failure_codes,
        tuple(differences),
        tuple(sorted(unavailable)),
    )


__all__ = [
    "FrozenEja02CandidateSnapshot", "TruthEvaluationHandle", "TruthEvaluationReport",
    "evaluate_eja02_truth", "freeze_eja02_option",
]
