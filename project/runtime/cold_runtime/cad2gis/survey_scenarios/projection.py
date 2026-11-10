from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import asdict
from datetime import date, datetime
from enum import Enum
from types import MappingProxyType
from typing import Any

import geopandas as gpd
import pandas as pd
from shapely.geometry.base import BaseGeometry

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    EvidenceRecord,
    FactStatus,
    FieldAction,
    LayerAction,
    ObjectCorrespondence,
    ProjectedSurveyScenario,
    ScenarioError,
    SurveyScenarioPolicy,
)
from .sources import SurveySourcePair


def _fail(code: str, message: str, **context: object) -> ScenarioError:
    return ScenarioError(code, message, context=context)


def _is_present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError):
        pass
    return True


def _object_code(row: pd.Series, index: object) -> str:
    code = row.get("CODE")
    if _is_present(code) and str(code).strip():
        return str(code).strip()
    return f"ROW:{index}"


def _canonical_value(value: object) -> object:
    if not _is_present(value):
        return None
    if isinstance(value, BaseGeometry):
        return {"wkb_hex": value.wkb_hex}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        try:
            value = value.item()  # type: ignore[assignment]
        except (TypeError, ValueError):
            pass
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _canonical_frame(frame: gpd.GeoDataFrame) -> list[dict[str, object]]:
    records = [
        {str(field): _canonical_value(value) for field, value in row.items()}
        for _, row in frame.iterrows()
    ]
    return sorted(records, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))


def _canonical_policy(policy: SurveyScenarioPolicy) -> dict[str, object]:
    return {
        "schema_version": policy.schema_version,
        "policy_version": policy.policy_version,
        "scenario_id": policy.scenario_id,
        "profile_id": policy.profile_id,
        "business_layers": list(policy.business_layers),
        "random_seed": policy.random_seed,
        "expected_survey_counts": dict(policy.expected_survey_counts),
        "expected_full_counts": dict(policy.expected_full_counts),
        "layer_actions": {key: value.value for key, value in policy.layer_actions.items()},
        "field_rules": {
            key: {
                "action": value.action.value,
                "status": value.status.value,
                "reason": value.reason,
            }
            for key, value in policy.field_rules.items()
        },
        "demand_rule": asdict(policy.demand_rule),
        "capacity_rules": [asdict(item) for item in policy.capacity_rules],
    }


def _semantic_digest(
    policy: SurveyScenarioPolicy,
    public_layers: Mapping[str, gpd.GeoDataFrame],
    evidence: tuple[EvidenceRecord, ...],
    correspondences: tuple[ObjectCorrespondence, ...],
    masked_fields: tuple[str, ...],
    fingerprints: Mapping[str, str],
) -> str:
    payload = {
        "policy": _canonical_policy(policy),
        "public_layers": {layer: _canonical_frame(public_layers[layer]) for layer in BUSINESS_LAYERS},
        "public_crs": {
            layer: "UNKNOWN" if public_layers[layer].crs is None else public_layers[layer].crs.to_string().upper()
            for layer in BUSINESS_LAYERS
        },
        "evidence": [
            {
                **asdict(item),
                "status": item.status.value,
            }
            for item in evidence
        ],
        "correspondences": [asdict(item) for item in correspondences],
        "masked_fields": list(masked_fields),
        "source_fingerprints": dict(sorted(fingerprints.items())),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def project_source_pair(
    pair: SurveySourcePair, policy: SurveyScenarioPolicy
) -> ProjectedSurveyScenario:
    public_layers: dict[str, gpd.GeoDataFrame] = {}
    for layer in BUSINESS_LAYERS:
        source = pair.survey_layers[layer]
        action = policy.layer_actions[layer]
        if action is LayerAction.COPY_SURVEY:
            public_layers[layer] = source.copy(deep=True)
        elif action is LayerAction.EMPTY_SURVEY_SCHEMA:
            public_layers[layer] = source.iloc[0:0].copy(deep=True)
        else:  # pragma: no cover - policy loader prevents this branch
            raise _fail("PROJECTION_ACTION_INVALID", "unsupported layer action", layer=layer, action=str(action))

    hidden_layers = {layer: pair.full_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    evidence: list[EvidenceRecord] = []
    masked_fields: list[str] = []
    for field_ref, rule in policy.field_rules.items():
        try:
            layer, field = field_ref.split(".", 1)
        except ValueError as exc:
            raise _fail("PROJECTION_FIELD_INVALID", "field rule must use LAYER.FIELD", field=field_ref) from exc
        if layer not in public_layers or field not in public_layers[layer].columns:
            raise _fail("PROJECTION_FIELD_MISSING", "field rule refers to a missing field", field=field_ref)
        if rule.action is FieldAction.MASK_NULL:
            frame = public_layers[layer]
            for index, row in frame.iterrows():
                if _is_present(row[field]):
                    evidence.append(
                        EvidenceRecord(
                            layer=layer,
                            object_code=_object_code(row, index),
                            field=field,
                            status=rule.status,
                            source_ref=f"survey/{layer}.shp",
                            rule_id=rule.action.value,
                            visibility="HIDDEN",
                        )
                    )
            frame.loc[:, field] = None
            masked_fields.append(field_ref)

    for layer in BUSINESS_LAYERS:
        frame = public_layers[layer]
        for index, row in frame.iterrows():
            object_code = _object_code(row, index)
            for field, value in row.items():
                if _is_present(value):
                    evidence.append(
                        EvidenceRecord(
                            layer=layer,
                            object_code=object_code,
                            field=str(field),
                            status=FactStatus.SOURCE,
                            source_ref=f"survey/{layer}.shp",
                            rule_id=policy.layer_actions[layer].value,
                            visibility="PUBLIC",
                        )
                    )

    correspondences: list[ObjectCorrespondence] = []
    for layer in BUSINESS_LAYERS:
        public = public_layers[layer]
        hidden = hidden_layers[layer]
        if "CODE" not in public.columns or "CODE" not in hidden.columns:
            continue
        public_codes = {str(value).strip() for value in public["CODE"] if _is_present(value) and str(value).strip()}
        hidden_codes = {str(value).strip() for value in hidden["CODE"] if _is_present(value) and str(value).strip()}
        correspondences.extend(
            ObjectCorrespondence(layer=layer, public_code=code, truth_code=code, match_basis="CODE")
            for code in sorted(public_codes & hidden_codes)
        )

    evidence_tuple = tuple(
        sorted(
            evidence,
            key=lambda item: (
                item.layer,
                item.object_code,
                item.field,
                item.visibility,
                item.rule_id,
            ),
        )
    )
    correspondence_tuple = tuple(
        sorted(correspondences, key=lambda item: (item.layer, item.public_code, item.truth_code))
    )
    masked_tuple = tuple(sorted(masked_fields))
    fingerprints = MappingProxyType(
        {logical: item.sha256 for logical, item in sorted(pair.inventory.fingerprints.items())}
    )
    public_proxy = MappingProxyType(
        {layer: public_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    )
    hidden_proxy = MappingProxyType(
        {layer: hidden_layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    )
    digest = _semantic_digest(
        policy,
        public_proxy,
        evidence_tuple,
        correspondence_tuple,
        masked_tuple,
        fingerprints,
    )
    return ProjectedSurveyScenario(
        scenario_id=policy.scenario_id,
        profile_id=policy.profile_id,
        random_seed=policy.random_seed,
        public_layers=public_proxy,
        hidden_layers=hidden_proxy,
        evidence=evidence_tuple,
        correspondences=correspondence_tuple,
        masked_fields=masked_tuple,
        source_fingerprints=fingerprints,
        semantic_digest=digest,
    )


__all__ = ["project_source_pair"]
