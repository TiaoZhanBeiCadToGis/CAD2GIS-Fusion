from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from types import MappingProxyType

import geopandas as gpd
import pandas as pd

from scripts.freeze_design_input import BUSINESS_LAYERS

from .demand_synthesis import normalize_homepass_demand, synthesize_building_access_demand
from .models import (
    EvidenceRecord,
    FactStatus,
    FullDesignSource,
    ObjectCorrespondence,
    PremiseModel,
    ProjectedSurveyScenario,
    PublicLayerAction,
    ScenarioError,
    SurveySynthesisPolicy,
    TransformationRecord,
)
from .projection import _canonical_frame
from .resource_synthesis import add_partial_resources
from .survey_enrichment import enrich_survey_register
from .transformations import apply_controlled_degradation


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError):
        pass
    return True


def _code(row: pd.Series, index: object) -> str:
    value = row.get("CODE")
    return str(value).strip() if _present(value) and str(value).strip() else f"ROW:{index}"


def _digest(
    source: FullDesignSource,
    policy: SurveySynthesisPolicy,
    public_layers: dict[str, gpd.GeoDataFrame],
    evidence: tuple[EvidenceRecord, ...],
    correspondences: tuple[ObjectCorrespondence, ...],
    transformations: tuple[TransformationRecord, ...],
) -> str:
    payload = {
        "source_name": source.source_name,
        "scenario_id": policy.scenario_id,
        "profile_id": policy.profile_id,
        "variant": policy.variant.value,
        "premise_model": policy.premise_model.value,
        "random_seed": policy.random_seed,
        "masked_fields": list(policy.masked_fields),
        "public_layers": {layer: _canonical_frame(public_layers[layer]) for layer in BUSINESS_LAYERS},
        "evidence": [{**asdict(item), "status": item.status.value} for item in evidence],
        "correspondences": [asdict(item) for item in correspondences],
        "transformations": [asdict(item) for item in transformations],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def synthesize_survey_scenario(
    source: FullDesignSource,
    policy: SurveySynthesisPolicy,
) -> ProjectedSurveyScenario:
    if dict(source.counts) != dict(policy.expected_full_counts):
        raise ScenarioError("SYNTHESIS_COUNT_MISMATCH", "source inventory does not match synthesis policy")
    public: dict[str, gpd.GeoDataFrame] = {}
    for layer in BUSINESS_LAYERS:
        action = policy.public_layer_actions[layer]
        if action in {PublicLayerAction.COPY_SOURCE, PublicLayerAction.FILTER_SOURCE}:
            public[layer] = source.layers[layer].copy(deep=True)
        else:
            public[layer] = source.layers[layer].iloc[0:0].copy(deep=True)

    if policy.premise_model is PremiseModel.BUILDING_ACCESS:
        public["IMB"], demand_evidence = synthesize_building_access_demand(public["IMB"], policy)
    elif policy.premise_model is PremiseModel.HOMEPASS_FAT:
        public["IMB"], demand_evidence = normalize_homepass_demand(public["IMB"], policy)
    else:  # pragma: no cover - strict policy parsing prevents this
        raise ScenarioError("SYNTHESIS_PREMISE_MODEL_INVALID", "unsupported premise model")

    public["IMB"], survey_evidence = enrich_survey_register(public["IMB"], public["SITE"], policy)

    resource_transformations = ()
    if policy.resources is not None:
        resource_layers, resource_evidence, resource_transformations = add_partial_resources(public, policy)
        public = {layer: resource_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    else:
        resource_evidence = ()

    if policy.degradation is not None:
        degraded_layers, degradation_evidence, degradation_transformations = apply_controlled_degradation(public, policy)
        public = {layer: degraded_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    else:
        degradation_evidence = ()
        degradation_transformations = ()

    transformations = tuple(
        sorted(
            [*resource_transformations, *degradation_transformations],
            key=lambda item: (item.layer, item.object_code, item.operation, item.rule_id),
        )
    )

    evidence: list[EvidenceRecord] = [
        *demand_evidence,
        *survey_evidence,
        *resource_evidence,
        *degradation_evidence,
    ]
    evidence_keys = {
        (item.layer, item.object_code, item.field, item.visibility)
        for item in evidence
    }
    for layer in BUSINESS_LAYERS:
        frame = public[layer]
        for index, row in frame.iterrows():
            object_code = _code(row, index)
            for field, value in row.items():
                key = (layer, object_code, str(field), "PUBLIC")
                if _present(value) and key not in evidence_keys:
                    evidence.append(
                        EvidenceRecord(
                            layer=layer,
                            object_code=object_code,
                            field=str(field),
                            status=FactStatus.SOURCE,
                            source_ref=f"full-design:{source.source_name}:{layer}",
                            rule_id=policy.public_layer_actions[layer].value,
                            visibility="PUBLIC",
                        )
                    )
                    evidence_keys.add(key)

    correspondences: list[ObjectCorrespondence] = []
    for layer in BUSINESS_LAYERS:
        public_frame = public[layer]
        hidden_frame = source.layers[layer]
        if "CODE" not in public_frame.columns or "CODE" not in hidden_frame.columns:
            continue
        public_codes = {str(value).strip() for value in public_frame["CODE"] if _present(value) and str(value).strip()}
        hidden_codes = {str(value).strip() for value in hidden_frame["CODE"] if _present(value) and str(value).strip()}
        correspondences.extend(
            ObjectCorrespondence(layer, code, code, "CODE")
            for code in sorted(public_codes & hidden_codes)
        )

    evidence_tuple = tuple(
        sorted(evidence, key=lambda item: (item.layer, item.object_code, item.field, item.visibility, item.rule_id))
    )
    correspondence_tuple = tuple(
        sorted(correspondences, key=lambda item: (item.layer, item.public_code, item.truth_code))
    )
    public_proxy = MappingProxyType({layer: public[layer].copy(deep=True) for layer in BUSINESS_LAYERS})
    hidden_proxy = MappingProxyType({layer: source.layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS})
    semantic_digest = _digest(source, policy, public, evidence_tuple, correspondence_tuple, transformations)
    return ProjectedSurveyScenario(
        scenario_id=policy.scenario_id,
        profile_id=policy.profile_id,
        random_seed=policy.random_seed,
        public_layers=public_proxy,
        hidden_layers=hidden_proxy,
        evidence=evidence_tuple,
        correspondences=correspondence_tuple,
        masked_fields=tuple(sorted(policy.masked_fields)),
        source_fingerprints=MappingProxyType({f"full-design/{source.source_name}": source.sha256}),
        semantic_digest=semantic_digest,
        transformations=transformations,
    )


__all__ = ["synthesize_survey_scenario"]
