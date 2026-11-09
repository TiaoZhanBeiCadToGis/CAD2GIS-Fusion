from __future__ import annotations

import math
from numbers import Real

import geopandas as gpd
import pandas as pd
from shapely import wkt
from shapely.errors import GEOSException

from .models import EvidenceRecord, FactStatus, ScenarioError, SurveySynthesisPolicy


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


def _object_code(row: pd.Series, index: object) -> str:
    value = row.get("CODE")
    return str(value).strip() if _present(value) and str(value).strip() else f"ROW:{index}"


def _evidence(
    code: str,
    field: str,
    policy: SurveySynthesisPolicy,
    status: FactStatus,
    rule_id: str,
    *,
    visibility: str = "PUBLIC",
) -> EvidenceRecord:
    return EvidenceRecord(
        layer="IMB",
        object_code=code,
        field=field,
        status=status,
        source_ref=f"policy:{policy.scenario_id}",
        rule_id=rule_id,
        visibility=visibility,
    )


def _mask_design_relations(
    frame: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> tuple[gpd.GeoDataFrame, list[EvidenceRecord]]:
    result = frame.copy(deep=True)
    records: list[EvidenceRecord] = []
    for field_ref in policy.masked_fields:
        layer, separator, field = field_ref.partition(".")
        if not separator or layer != "IMB" or field not in result.columns:
            raise ScenarioError(
                "SYNTHESIS_MASK_FIELD_INVALID",
                "configured IMB mask field is missing or invalid",
                context={"field": field_ref},
            )
        for index, row in result.iterrows():
            if _present(row[field]):
                records.append(
                    _evidence(
                        _object_code(row, index),
                        field,
                        policy,
                        FactStatus.UNRESOLVED,
                        "MASK_DESIGN_RELATION",
                        visibility="HIDDEN",
                    )
                )
        # Preserve a nullable representation compatible with the source dtype.
        # Assigning ``None`` directly to a NumPy float column is rejected by
        # current pandas, while ``mask`` selects NaN/pd.NA as appropriate.
        result[field] = result[field].mask(
            pd.Series(True, index=result.index, dtype="bool")
        )
    return result, records


def synthesize_building_access_demand(
    frame: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> tuple[gpd.GeoDataFrame, tuple[EvidenceRecord, ...]]:
    result, evidence = _mask_design_relations(frame, policy)
    rule = policy.demand
    if rule.strategy == "PRESERVE_SOURCE":
        fields = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
        missing = [field for field in fields if field not in result.columns]
        if missing:
            raise ScenarioError(
                "SYNTHESIS_DEMAND_FIELD_MISSING",
                "building-access IMB schema is missing source demand fields",
                context={"fields": missing},
            )
        for index, row in result.iterrows():
            code = _object_code(row, index)
            for field in fields:
                if not _valid_demand(row[field]):
                    raise ScenarioError(
                        "SYNTHESIS_DEMAND_INVALID",
                        "building-access source demand must be non-negative integers",
                        context={
                            "object_code": code,
                            "field": field,
                            "reason": "NOT_NON_NEGATIVE_INTEGER",
                        },
                    )
            residential, business, total = (int(row[field]) for field in fields)
            if residential + business != total:
                raise ScenarioError(
                    "SYNTHESIS_DEMAND_INVALID",
                    "building-access source demand balance is invalid",
                    context={
                        "object_code": code,
                        "residential": residential,
                        "business": business,
                        "total": total,
                        "reason": "DEMAND_BALANCE",
                    },
                )
            for field in fields:
                evidence.append(
                    _evidence(code, field, policy, FactStatus.SOURCE, "PRESERVE_SOURCE")
                )
        return result, tuple(
            sorted(evidence, key=lambda item: (item.object_code, item.field, item.visibility))
        )
    if rule.strategy != "BUILDING_TIERS" or not rule.residential_tiers:
        raise ScenarioError("SYNTHESIS_DEMAND_INVALID", "building-access demand tiers are missing")
    required = {
        "TYPE_CLIENT",
        "NB_LOC_RES",
        "NB_LOC_PRO",
        "NB_LOC_TOT",
        "NB_ETAGE",
        "COL_MONTANTE",
        "SOUS_SOL",
        "SOUS_SOL_COMMUN",
        "RACCORDEMENT",
    }
    missing = sorted(required - set(result.columns))
    if missing:
        raise ScenarioError(
            "SYNTHESIS_DEMAND_FIELD_MISSING",
            "building-access IMB schema is missing survey fields",
            context={"fields": missing},
        )

    register = policy.survey_register
    if (
        register is not None
        and register.strategy == "BUILDING_FOOTPRINT_REGISTER"
        and register.footprint_field in result.columns
    ):
        footprint_areas: dict[object, float] = {}
        for index in result.index:
            value = result.at[index, register.footprint_field]
            try:
                footprint = wkt.loads(str(value)) if _present(value) else None
                area = float(footprint.area) if footprint is not None and footprint.is_valid else math.nan
            except (TypeError, ValueError, GEOSException):
                area = math.nan
            if math.isfinite(area) and area > 0:
                footprint_areas[index] = area
        valid_order = sorted(
            footprint_areas,
            key=lambda index: (
                footprint_areas[index],
                _object_code(result.loc[index], index),
                str(index),
            ),
        )
        invalid_order = sorted(
            set(result.index) - set(valid_order),
            key=lambda index: (_object_code(result.loc[index], index), str(index)),
        )
        ordered = [*valid_order, *invalid_order]
        area_rank = {index: rank for rank, index in enumerate(valid_order)}
    else:
        ordered = sorted(result.index, key=lambda index: (_object_code(result.loc[index], index), str(index)))
    synthetic_fields = (
        "TYPE_CLIENT",
        "NB_LOC_RES",
        "NB_LOC_PRO",
        "NB_LOC_TOT",
        "NB_ETAGE",
        "COL_MONTANTE",
        "SOUS_SOL",
        "SOUS_SOL_COMMUN",
        "RACCORDEMENT",
    )
    for ordinal, index in enumerate(ordered, start=1):
        if (
            register is not None
            and register.strategy == "BUILDING_FOOTPRINT_REGISTER"
            and index in area_rank
        ):
            tier_index = min(
                len(rule.residential_tiers) - 1,
                (area_rank[index] * len(rule.residential_tiers)) // len(area_rank),
            )
            residential = rule.residential_tiers[tier_index]
        elif register is not None and register.strategy == "BUILDING_FOOTPRINT_REGISTER":
            residential = rule.residential_tiers[len(rule.residential_tiers) // 2]
        else:
            residential = rule.residential_tiers[(ordinal - 1) % len(rule.residential_tiers)]
        business = 1 if rule.commercial_every and ordinal % rule.commercial_every == 0 else 0
        values = {
            "TYPE_CLIENT": "MIXTE" if business else "RESIDENTIEL",
            "NB_LOC_RES": residential,
            "NB_LOC_PRO": business,
            "NB_LOC_TOT": residential + business,
            "NB_ETAGE": max(1, math.ceil(residential / rule.floors_divisor)),
            "COL_MONTANTE": "OUI",
            "SOUS_SOL": "OUI" if ordinal % 4 == 0 else "NON",
            "SOUS_SOL_COMMUN": "NON",
            "RACCORDEMENT": rule.access_mode,
        }
        code = _object_code(result.loc[index], index)
        for field in synthetic_fields:
            result.at[index, field] = values[field]
            evidence.append(_evidence(code, field, policy, FactStatus.SYNTHETIC, rule.strategy))
    return result, tuple(sorted(evidence, key=lambda item: (item.object_code, item.field, item.visibility)))


def _valid_demand(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    numeric = float(value)
    return math.isfinite(numeric) and numeric >= 0 and numeric.is_integer()


def normalize_homepass_demand(
    frame: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> tuple[gpd.GeoDataFrame, tuple[EvidenceRecord, ...]]:
    result, evidence = _mask_design_relations(frame, policy)
    if policy.demand.strategy != "PRESERVE_HOMEPASS":
        raise ScenarioError("SYNTHESIS_DEMAND_INVALID", "Homepass policy must preserve source demand")
    fields = ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT")
    missing = [field for field in (*fields, "TYPE_CLIENT") if field not in result.columns]
    if missing:
        raise ScenarioError(
            "SYNTHESIS_DEMAND_FIELD_MISSING",
            "Homepass IMB schema is missing demand fields",
            context={"fields": missing},
        )
    for index, row in result.iterrows():
        code = _object_code(row, index)
        values = [row[field] for field in fields]
        if not all(_valid_demand(value) for value in values):
            raise ScenarioError("SYNTHESIS_DEMAND_INVALID", "Homepass demand must be non-negative integers")
        residential, business, total = (int(value) for value in values)
        if residential + business != total:
            raise ScenarioError("SYNTHESIS_DEMAND_INVALID", "Homepass demand balance is invalid")
        for field in fields:
            evidence.append(_evidence(code, field, policy, FactStatus.SOURCE, "PRESERVE_HOMEPASS"))
        normalized_client = str(row["TYPE_CLIENT"]).strip().upper()
        result.at[index, "TYPE_CLIENT"] = normalized_client
        evidence.append(_evidence(code, "TYPE_CLIENT", policy, FactStatus.DERIVED, "NORMALIZE_CLIENT_TYPE"))
        if "RACCORDEMENT" in result.columns and not _present(row.get("RACCORDEMENT")):
            result.at[index, "RACCORDEMENT"] = policy.demand.access_mode
            evidence.append(
                _evidence(code, "RACCORDEMENT", policy, FactStatus.DERIVED, "PREMISE_MODEL_ACCESS_MODE")
            )
    return result, tuple(sorted(evidence, key=lambda item: (item.object_code, item.field, item.visibility)))


__all__ = ["normalize_homepass_demand", "synthesize_building_access_demand"]
