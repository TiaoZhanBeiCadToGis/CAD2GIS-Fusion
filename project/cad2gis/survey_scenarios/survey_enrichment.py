from __future__ import annotations

import geopandas as gpd
import pandas as pd
from shapely import wkt
from shapely.errors import GEOSException
from shapely.geometry.base import BaseGeometry

from .models import EvidenceRecord, FactStatus, ScenarioError, SurveySynthesisPolicy


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        missing = pd.isna(value)
        if isinstance(missing, bool) and missing:
            return False
    except (TypeError, ValueError, GEOSException):
        pass
    return bool(str(value).strip()) if isinstance(value, str) else True


def _code(row: pd.Series, index: object) -> str:
    value = row.get("CODE")
    return str(value).strip() if _present(value) else f"ROW:{index}"


def _evidence(
    code: str,
    field: str,
    policy: SurveySynthesisPolicy,
    status: FactStatus,
    rule_id: str,
) -> EvidenceRecord:
    return EvidenceRecord(
        layer="IMB",
        object_code=code,
        field=field,
        status=status,
        source_ref=f"policy:{policy.scenario_id}",
        rule_id=rule_id,
        visibility="PUBLIC",
    )


def _required_columns(frame: gpd.GeoDataFrame, fields: set[str]) -> None:
    missing = sorted(fields - set(frame.columns))
    if missing:
        raise ScenarioError(
            "SYNTHESIS_SURVEY_FIELD_MISSING",
            "IMB schema is missing configured survey fields",
            context={"fields": missing},
        )


def _parse_footprint(value: object) -> BaseGeometry | None:
    if not _present(value):
        return None
    try:
        geometry = wkt.loads(str(value))
    except (TypeError, ValueError):
        return None
    if geometry.is_empty or not geometry.is_valid or geometry.area <= 0:
        return None
    return geometry


def _fill_fixed_fields(
    result: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> list[EvidenceRecord]:
    rule = policy.survey_register
    assert rule is not None
    records: list[EvidenceRecord] = []
    for index, row in result.iterrows():
        code = _code(row, index)
        for field, value in rule.fixed_fields.items():
            if not _present(row[field]):
                result.at[index, field] = value
                records.append(_evidence(code, field, policy, FactStatus.SYNTHETIC, "SURVEY_FIXED_CONTEXT"))
        for field in rule.unresolved_fields:
            if not _present(row[field]):
                records.append(_evidence(code, field, policy, FactStatus.UNRESOLVED, "SURVEY_EVIDENCE_MISSING"))
    return records


def _frontage_groups(
    frame: gpd.GeoDataFrame,
    footprint_field: str,
) -> dict[object, tuple[int, float]]:
    centroids: dict[object, tuple[float, float]] = {}
    for index, value in frame[footprint_field].items():
        footprint = _parse_footprint(value)
        if footprint is not None:
            centroids[index] = (float(footprint.centroid.x), float(footprint.centroid.y))
    if not centroids:
        for index, geometry in frame.geometry.items():
            point = geometry.representative_point()
            centroids[index] = (float(point.x), float(point.y))
    xs = [point[0] for point in centroids.values()]
    ys = [point[1] for point in centroids.values()]
    west, east, south, north = min(xs), max(xs), min(ys), max(ys)
    result: dict[object, tuple[int, float]] = {}
    fallback = sorted(set(frame.index) - set(centroids), key=str)
    for index, (x, y) in centroids.items():
        distances = (abs(north - y), abs(east - x), abs(y - south), abs(x - west))
        group = min(range(4), key=lambda candidate: (distances[candidate], candidate))
        along = x if group in {0, 2} else y
        result[index] = (group, along)
    for ordinal, index in enumerate(fallback):
        result[index] = (ordinal % 4, float(ordinal))
    return result


def _enrich_building_register(
    result: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> list[EvidenceRecord]:
    rule = policy.survey_register
    assert rule is not None
    fields = {"NUMERO_VOIE", "COMPLEMENT_NUM", "CODE_VOIE", "NOM_VOIE", rule.footprint_field}
    _required_columns(result, fields)
    assignments = _frontage_groups(result, rule.footprint_field)
    grouped: dict[int, list[tuple[float, str, object]]] = {index: [] for index in range(4)}
    for index, (group, along) in assignments.items():
        grouped[group].append((along, _code(result.loc[index], index), index))
    records: list[EvidenceRecord] = []
    for group in range(4):
        for number, (_, code, index) in enumerate(sorted(grouped[group]), start=1):
            values = {
                "NUMERO_VOIE": number,
                "COMPLEMENT_NUM": str(result.at[index, "NOM_BATIMENT"]) if "NOM_BATIMENT" in result and _present(result.at[index, "NOM_BATIMENT"]) else code,
                "CODE_VOIE": f"SURVEY-RD-{group + 1:02d}",
                "NOM_VOIE": rule.frontage_labels[group],
            }
            for field, value in values.items():
                result.at[index, field] = value
                status = FactStatus.DERIVED if field in {"NUMERO_VOIE", "COMPLEMENT_NUM"} else FactStatus.SYNTHETIC
                records.append(_evidence(code, field, policy, status, "BUILDING_FRONTAGE_REGISTER"))
    return records


def _enrich_homepass_register(
    result: gpd.GeoDataFrame,
    sites: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> list[EvidenceRecord]:
    rule = policy.survey_register
    assert rule is not None
    _required_columns(result, {"QUARTIER", "NB_ETAGE"})
    if sites.empty or "CODE" not in sites.columns:
        raise ScenarioError("SYNTHESIS_SURVEY_SITE_MISSING", "Homepass district derivation requires public SITE rows")
    ordered_sites = sorted(sites.index, key=lambda index: (str(sites.at[index, "CODE"]), str(index)))
    if len(rule.district_labels) != len(ordered_sites):
        raise ScenarioError(
            "SYNTHESIS_SURVEY_DISTRICT_INVALID",
            "district labels must match the public SITE count",
            context={"labels": len(rule.district_labels), "sites": len(ordered_sites)},
        )
    anchors = []
    for label, index in zip(rule.district_labels, ordered_sites, strict=True):
        point = sites.at[index, "geometry"].representative_point()
        anchors.append((label, float(point.x), float(point.y)))
    records: list[EvidenceRecord] = []
    for index, row in result.iterrows():
        point = row.geometry.representative_point()
        label, _, _ = min(
            anchors,
            key=lambda item: ((float(point.x) - item[1]) ** 2 + (float(point.y) - item[2]) ** 2, item[0]),
        )
        code = _code(row, index)
        result.at[index, "QUARTIER"] = label
        records.append(_evidence(code, "QUARTIER", policy, FactStatus.DERIVED, "NEAREST_PUBLIC_SITE_DISTRICT"))
        if not _present(row["NB_ETAGE"]):
            result.at[index, "NB_ETAGE"] = 1
            records.append(_evidence(code, "NB_ETAGE", policy, FactStatus.DERIVED, "HOMEPASS_SINGLE_PREMISE"))
    return records


def enrich_survey_register(
    frame: gpd.GeoDataFrame,
    sites: gpd.GeoDataFrame,
    policy: SurveySynthesisPolicy,
) -> tuple[gpd.GeoDataFrame, tuple[EvidenceRecord, ...]]:
    rule = policy.survey_register
    if rule is None:
        return frame.copy(deep=True), ()
    result = frame.copy(deep=True)
    _required_columns(
        result,
        set(rule.applicable_fields)
        | set(rule.fixed_fields)
        | set(rule.unresolved_fields)
        | set(rule.not_applicable_fields),
    )
    records = _fill_fixed_fields(result, policy)
    if rule.strategy == "BUILDING_FOOTPRINT_REGISTER":
        records.extend(_enrich_building_register(result, policy))
    elif rule.strategy == "HOMEPASS_SITE_REGISTER":
        records.extend(_enrich_homepass_register(result, sites, policy))
    else:  # pragma: no cover - strict loader prevents this
        raise ScenarioError("SYNTHESIS_SURVEY_REGISTER_INVALID", "unsupported survey register strategy")
    return result, tuple(sorted(records, key=lambda item: (item.object_code, item.field, item.rule_id)))


__all__ = ["enrich_survey_register"]
