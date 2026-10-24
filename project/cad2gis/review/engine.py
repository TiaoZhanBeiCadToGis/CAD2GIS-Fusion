"""Deterministic, failure-isolated review rule execution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd
from pyproj import CRS
from pyproj.exceptions import CRSError
from shapely.geometry import Point
from shapely.validation import explain_validity

from .catalog import RuleCatalog, RuleSpec
from .models import (
    ReviewDataset,
    ReviewFinding,
    ReviewRun,
    ReviewSeverity,
    ReviewStatus,
    RuleEvaluation,
)


@dataclass(frozen=True)
class _RuleResult:
    status: ReviewStatus
    applicable_count: int
    evaluated_count: int
    findings: tuple[ReviewFinding, ...] = ()
    missing_evidence: tuple[str, ...] = ()


RuleEvaluator = Callable[[ReviewDataset, RuleCatalog, RuleSpec], _RuleResult]


def _feature_ref(layer: str, row_index: object, row: pd.Series) -> str:
    for field in ("HANDLE", "CODE"):
        if field in row and not _is_blank(row[field]):
            return f"{layer}:{str(row[field]).strip()}"
    return f"{layer}:ROW-{row_index}"


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    try:
        if bool(pd.isna(value)):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(value, str) and not value.strip()


def _has_reference_value(value: object) -> bool:
    if _is_blank(value):
        return False
    if isinstance(value, str) and value.strip().startswith(("[", "{")):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return True
        return bool(parsed)
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def _finding(
    dataset: ReviewDataset,
    catalog: RuleCatalog,
    spec: RuleSpec,
    *,
    status: ReviewStatus,
    summary: str,
    layer: str | None,
    feature_refs: tuple[str, ...] = (),
    discriminator: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
    evidence: tuple[dict[str, Any], ...] = (),
) -> ReviewFinding:
    return ReviewFinding.create(
        input_version=dataset.input_version,
        rule_version=catalog.rule_version,
        rule_id=spec.rule_id,
        status=status,
        severity=ReviewSeverity(spec.severity),
        category=spec.category,
        summary=summary,
        layer=layer,
        feature_refs=feature_refs,
        discriminator=discriminator,
        expected=expected,
        actual=actual,
        evidence=evidence,
        source_references=spec.source_references,
        remediation=spec.remediation,
    )


def _cmp_001(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    source_exists = Path(dataset.source_path).is_file()
    manifest_present = bool(dataset.manifest)
    if source_exists and manifest_present and dataset.input_sha256:
        return _RuleResult(ReviewStatus.PASS, 1, 1)
    finding = _finding(
        dataset,
        catalog,
        spec,
        status=ReviewStatus.FAIL,
        summary="输入文件或转换清单不可用。",
        layer=None,
        discriminator="input-contract",
        expected={"source_exists": True, "manifest_present": True},
        actual={"source_exists": source_exists, "manifest_present": manifest_present},
    )
    return _RuleResult(ReviewStatus.FAIL, 1, 1, (finding,))


def _cmp_002(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    required = tuple(catalog.settings.get("required_layers") or ())
    missing = sorted(set(required) - set(dataset.layers))
    if not missing:
        return _RuleResult(ReviewStatus.PASS, len(required), len(required))
    finding = _finding(
        dataset,
        catalog,
        spec,
        status=ReviewStatus.FAIL,
        summary=f"缺少 {len(missing)} 个标准业务图层。",
        layer=None,
        discriminator="missing-layers",
        expected={"required_layers": list(required)},
        actual={"missing_layers": missing},
    )
    return _RuleResult(
        ReviewStatus.FAIL, len(required), len(required) - len(missing), (finding,)
    )


def _cmp_003(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    present = tuple(sorted(dataset.layers))
    missing = tuple(f"{layer}.CRS" for layer in present if not dataset.crs_by_layer.get(layer))
    declared = {
        dataset.crs_by_layer.get(layer)
        for layer in present
        if dataset.crs_by_layer.get(layer)
    }
    if missing:
        finding = _finding(
            dataset,
            catalog,
            spec,
            status=ReviewStatus.UNVERIFIABLE,
            summary="部分业务图层未声明空间参考，无法验证一致性。",
            layer=None,
            discriminator="missing-crs",
            expected={"all_layers_have_crs": True},
            actual={"missing_evidence": list(missing)},
        )
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE,
            len(present),
            len(present) - len(missing),
            (finding,),
            missing,
        )
    if len(declared) > 1:
        finding = _finding(
            dataset,
            catalog,
            spec,
            status=ReviewStatus.FAIL,
            summary="业务图层空间参考不一致。",
            layer=None,
            discriminator="inconsistent-crs",
            expected={"unique_crs_count": 1},
            actual={"crs_by_layer": dict(dataset.crs_by_layer)},
        )
        return _RuleResult(ReviewStatus.FAIL, len(present), len(present), (finding,))
    return _RuleResult(ReviewStatus.PASS, len(present), len(present))


def _required_fields(catalog: RuleCatalog) -> dict[str, tuple[str, ...]]:
    raw = catalog.settings.get("required_fields") or {}
    if not isinstance(raw, dict):
        raise ValueError("required_fields must be a layer-to-fields mapping")
    return {
        str(layer): tuple(str(field) for field in fields)
        for layer, fields in raw.items()
    }


def _cmp_004(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    required = _required_fields(catalog)
    missing = sorted(
        f"{layer}.{field}"
        for layer, fields in required.items()
        if layer in dataset.layers
        for field in fields
        if field not in dataset.layers[layer].columns
    )
    expected_count = sum(len(fields) for fields in required.values())
    if not missing:
        return _RuleResult(ReviewStatus.PASS, expected_count, expected_count)
    finding = _finding(
        dataset,
        catalog,
        spec,
        status=ReviewStatus.FAIL,
        summary=f"缺少 {len(missing)} 个 profile 要求字段。",
        layer=None,
        discriminator="missing-fields",
        expected={"required_fields": [
            f"{layer}.{field}" for layer, fields in required.items() for field in fields
        ]},
        actual={"missing_fields": missing},
    )
    return _RuleResult(
        ReviewStatus.FAIL, expected_count, expected_count - len(missing), (finding,)
    )


def _cmp_005(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    required = _required_fields(catalog)
    findings: list[ReviewFinding] = []
    applicable = 0
    evaluated = 0
    missing_evidence: list[str] = []
    for layer, fields in sorted(required.items()):
        frame = dataset.layers.get(layer)
        if frame is None:
            continue
        for field in fields:
            if field not in frame.columns:
                continue
            rows = list(frame.iterrows())
            if layer == "INFRASTRUCTURE" and field == "COMPOSITION":
                # The field contract says "Si conduite". A confirmed aerial
                # physical support is not a duct. Deployment type alone (or
                # an unknown type) is insufficient to waive duct evidence.
                rows = [(index, row) for index, row in rows if not (
                    str(row.get("TYPE", "")).strip().upper() == "AERIEN"
                    and str(row.get("TOPOLOGY_ROLE", "")).strip().upper() == "PHYSICAL_SUPPORT"
                )]
            applicable += len(rows)
            blank_rows = [
                (index, row)
                for index, row in rows
                if _is_blank(row[field])
            ]
            evaluated += len(rows) - len(blank_rows)
            if not blank_rows:
                continue
            refs = tuple(_feature_ref(layer, index, row) for index, row in blank_rows)
            evidence_key = f"{layer}.{field}"
            missing_evidence.append(evidence_key)
            findings.append(_finding(
                dataset,
                catalog,
                spec,
                status=ReviewStatus.UNVERIFIABLE,
                summary=f"{evidence_key} 存在 {len(refs)} 个空值。",
                layer=layer,
                feature_refs=refs,
                discriminator=f"blank-values:{evidence_key}",
                expected={"blank_count": 0},
                actual={
                    "affected_count": len(refs),
                    "sample_feature_refs": list(refs[:10]),
                },
                evidence=({"field": evidence_key},),
            ))
    status = ReviewStatus.UNVERIFIABLE if findings else ReviewStatus.PASS
    return _RuleResult(
        status, applicable, evaluated, tuple(findings), tuple(missing_evidence)
    )


def _geo_001(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    findings: list[ReviewFinding] = []
    applicable = sum(len(frame) for frame in dataset.layers.values())
    invalid_count = 0
    for layer, frame in sorted(dataset.layers.items()):
        for index, row in frame.iterrows():
            geometry = row.geometry
            if geometry is not None and not geometry.is_empty:
                continue
            invalid_count += 1
            ref = _feature_ref(layer, index, row)
            findings.append(_finding(
                dataset,
                catalog,
                spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 的几何为空。",
                layer=layer,
                feature_refs=(ref,),
                discriminator=f"empty-geometry:{ref}",
                expected={"geometry_empty": False},
                actual={"geometry_empty": True},
            ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        applicable,
        applicable - invalid_count,
        tuple(findings),
    )


def _geo_002(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    findings: list[ReviewFinding] = []
    applicable = 0
    invalid_count = 0
    for layer, frame in sorted(dataset.layers.items()):
        for index, row in frame.iterrows():
            geometry = row.geometry
            if geometry is None or geometry.is_empty:
                continue
            applicable += 1
            if geometry.is_valid:
                continue
            invalid_count += 1
            ref = _feature_ref(layer, index, row)
            reason = explain_validity(geometry)
            findings.append(_finding(
                dataset,
                catalog,
                spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 的几何无效：{reason}",
                layer=layer,
                feature_refs=(ref,),
                discriminator=f"invalid-geometry:{ref}:{reason}",
                expected={"geometry_valid": True},
                actual={"reason": reason},
            ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        applicable,
        applicable - invalid_count,
        tuple(findings),
    )


def _geo_003(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    findings: list[ReviewFinding] = []
    applicable = 0
    for layer, frame in sorted(dataset.layers.items()):
        if "CODE" not in frame.columns:
            continue
        codes = frame["CODE"].map(lambda value: None if _is_blank(value) else str(value).strip())
        applicable += int(codes.notna().sum())
        for code, indices in codes.dropna().groupby(codes.dropna()).groups.items():
            if len(indices) < 2:
                continue
            refs = tuple(_feature_ref(layer, index, frame.loc[index]) for index in indices)
            findings.append(_finding(
                dataset,
                catalog,
                spec,
                status=ReviewStatus.FAIL,
                summary=f"{layer} 中标识 {code} 重复 {len(indices)} 次。",
                layer=layer,
                feature_refs=refs,
                discriminator=f"duplicate-code:{layer}:{code}",
                expected={"duplicate_count": 1},
                actual={"duplicate_code": code, "count": len(indices)},
            ))
    duplicate_objects = sum(len(item.feature_refs) for item in findings)
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        applicable,
        applicable - duplicate_objects,
        tuple(findings),
    )


def _line_endpoints(geometry: object) -> tuple[object, ...]:
    if geometry is None or getattr(geometry, "is_empty", True):
        return ()
    geom_type = getattr(geometry, "geom_type", "")
    if geom_type == "LineString":
        coordinates = list(geometry.coords)
        return (Point(coordinates[0]), Point(coordinates[-1]))
    if geom_type == "MultiLineString":
        endpoints: list[object] = []
        for part in geometry.geoms:
            endpoints.extend(_line_endpoints(part))
        return tuple(endpoints)
    return ()


def _shared_crs(dataset: ReviewDataset, layers: tuple[str, ...]) -> CRS | None:
    """Coordinate equality also requires a known common coordinate space."""
    declared: list[CRS] = []
    for layer in layers:
        value = dataset.crs_by_layer.get(layer)
        if not value:
            return None
        try:
            crs = CRS.from_user_input(value)
            frame_crs = getattr(dataset.layers.get(layer), "crs", None)
            if frame_crs is not None and CRS.from_user_input(frame_crs) != crs:
                return None
        except (CRSError, ValueError, TypeError):
            return None
        declared.append(crs)
    return declared[0] if declared and all(crs == declared[0] for crs in declared) else None


def _top_001(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    cable = dataset.layers.get("CABLE")
    if cable is None or cable.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    tolerance = catalog.settings.get("endpoint_tolerance_m")
    if tolerance is not None and (
        isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
        or not math.isfinite(tolerance) or tolerance < 0
    ):
        raise ValueError("endpoint_tolerance_m must be a finite non-negative number or null")
    allowed_layers = tuple(catalog.settings.get("allowed_node_layers") or ())
    node_geometries = []
    present_node_layers = []
    incomplete_nodes = False
    for layer in allowed_layers:
        frame = dataset.layers.get(layer)
        if frame is None or frame.empty or "geometry" not in frame:
            continue
        present_node_layers.append(layer)
        for geometry in frame.geometry:
            if geometry is not None and not geometry.is_empty and geometry.is_valid:
                node_geometries.append(geometry)
            else:
                incomplete_nodes = True
    if not node_geometries:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(cable) * 2, 0,
            missing_evidence=("allowed_node_layers",),
        )
    crs = _shared_crs(dataset, ("CABLE", *present_node_layers))
    if crs is None:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(cable) * 2, 0,
            missing_evidence=("consistent_layer_crs",),
        )
    # Projected axes may be metres or another declared linear unit (e.g. feet).
    factors = [axis.unit_conversion_factor for axis in crs.axis_info[:2]]
    metre_factor = (
        factors[0] if crs.is_projected and len(factors) == 2
        and all(factor is not None and math.isfinite(factor) and factor > 0 for factor in factors)
        and factors[0] == factors[1] else None
    )
    findings: list[ReviewFinding] = []
    applicable = 0
    evaluated = 0
    missing: set[str] = set()
    for index, row in cable.iterrows():
        cable_ref = _feature_ref("CABLE", index, row)
        geometry = row.get("geometry")
        endpoints = (_line_endpoints(geometry) if geometry is not None
                     and not geometry.is_empty and geometry.is_valid else ())
        if not endpoints:
            applicable += 2
            missing.add("CABLE.geometry")
            continue
        for endpoint_index, endpoint in enumerate(endpoints):
            applicable += 1
            distance = min(endpoint.distance(node) for node in node_geometries)
            if not math.isfinite(distance):
                missing.add("CABLE.geometry")
                continue
            if distance == 0:
                evaluated += 1
                continue
            if incomplete_nodes:
                missing.add("allowed_node_geometry")
                continue
            if tolerance is None:
                missing.add("endpoint_tolerance_m")
                continue
            if metre_factor is None:
                missing.add("metric_crs")
                continue
            distance *= metre_factor
            evaluated += 1
            if distance <= tolerance:
                continue
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"{cable_ref} 的端点未连接到允许节点。",
                layer="CABLE",
                feature_refs=(cable_ref,),
                discriminator=f"detached-endpoint:{cable_ref}:{endpoint_index}",
                expected={"maximum_distance_m": float(tolerance)},
                actual={"distance_m": float(distance), "endpoint_index": endpoint_index},
                evidence=({"endpoint_wkt": endpoint.wkt},),
            ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.UNVERIFIABLE if missing else ReviewStatus.PASS,
        applicable,
        evaluated,
        tuple(findings),
        tuple(sorted(missing)),
    )


def _top_002(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    key_layers = tuple(catalog.settings.get("allowed_node_layers") or ())
    nodes: list[tuple[str, object, pd.Series]] = []
    for layer in key_layers:
        frame = dataset.layers.get(layer)
        if frame is not None and "CODE" in frame.columns:
            nodes.extend((layer, index, row) for index, row in frame.iterrows()
                         if not _is_blank(row["CODE"]))
    if not nodes:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    cable = dataset.layers.get("CABLE")
    if cable is None or not {"ORIGINE", "EXTREMITE"}.issubset(cable.columns):
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(nodes), 0,
            missing_evidence=("CABLE.ORIGINE", "CABLE.EXTREMITE"),
        )
    referenced = {
        str(value).strip()
        for field in ("ORIGINE", "EXTREMITE")
        for value in cable[field]
        if not _is_blank(value)
    }
    for layer, fields in {
        "INFRASTRUCTURE": ("ORIGINE", "EXTREMITE"),
        "BOITE": ("CODE_PTC",),
    }.items():
        frame = dataset.layers.get(layer)
        if frame is None:
            continue
        referenced.update(
            str(value).strip()
            for field in fields if field in frame.columns
            for value in frame[field] if not _is_blank(value)
        )
    connected_statuses = {
        "CONNECTED", "SNAPPED", "ON_CABLE", "ON_INFRASTRUCTURE",
        "CONFIRMED", "CONTINUOUS",
    }
    connection_fields = (
        "CONNECTED_CABLE", "CONNECTED_CABLE_HANDLE", "CONNECTED_CABLE_HANDLES",
        "CONNECTED_INFRASTRUCTURE", "SUPPORT_POLE",
    )
    findings = []
    for layer, index, row in nodes:
        code = str(row["CODE"]).strip()
        status = str(row.get("TOPOLOGY_STATUS") or "").strip().upper()
        explicit_connection = any(
            field in row and _has_reference_value(row[field])
            for field in connection_fields
        )
        connected_count = row.get("CONNECTED_CABLE_COUNT")
        positive_count = False
        if not _is_blank(connected_count):
            try:
                positive_count = float(connected_count) > 0
            except (TypeError, ValueError):
                positive_count = False
        if (code in referenced or status in connected_statuses
                or explicit_connection or positive_count):
            continue
        ref = _feature_ref(layer, index, row)
        uncertain_support = (layer == "PTECH" and status == "REVIEW_SOURCE_WALK_OFFSET"
                             and row.get("TOPOLOGY_EVIDENCE") ==
                             "DISTINCT_SOURCE_TRACES_DO_NOT_PROVE_EXACT_SUPPORT_CONTACT")
        findings.append(_finding(
            dataset, catalog, spec,
            status=ReviewStatus.UNVERIFIABLE if uncertain_support else ReviewStatus.FAIL,
            summary=(f"物理支撑 {ref} 保留源图位置，源走线尚不能证明精确接触，需核验杆路连接证据。"
                     if uncertain_support else f"关键节点 {ref} 缺少可核验的端点或物理承载关联。"),
            layer=layer,
            feature_refs=(ref,),
            discriminator=f"isolated-node:{layer}:{code}",
            expected={"referenced_by_cable": True},
            actual={"referenced_by_cable": False, "code": code,
                    **({"topology_status": status, "source_evidence": row.get("TOPOLOGY_EVIDENCE"),
                        "source_walk_offset_distance": row.get("SOURCE_WALK_OFFSET_DISTANCE")}
                       if uncertain_support else {})},
        ))
    return _RuleResult(
        (ReviewStatus.FAIL if any(f.status == ReviewStatus.FAIL for f in findings)
         else ReviewStatus.UNVERIFIABLE if findings else ReviewStatus.PASS),
        len(nodes), len(nodes), tuple(findings),
    )


def _top_003(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    cable = dataset.layers.get("CABLE")
    if cable is None or cable.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    required = ("ORIGINE", "EXTREMITE")
    missing_fields = tuple(f"CABLE.{field}" for field in required if field not in cable.columns)
    if missing_fields:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(cable), 0, missing_evidence=missing_fields
        )
    findings: list[ReviewFinding] = []
    incomplete_refs: list[str] = []
    pairs: dict[tuple[str, str], list[tuple[object, pd.Series]]] = {}
    for index, row in cable.iterrows():
        origin, end = row["ORIGINE"], row["EXTREMITE"]
        ref = _feature_ref("CABLE", index, row)
        if _is_blank(origin) or _is_blank(end):
            incomplete_refs.append(ref)
            continue
        origin, end = str(origin).strip(), str(end).strip()
        if origin == end:
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 的上下游端点形成自环。",
                layer="CABLE", feature_refs=(ref,),
                discriminator=f"self-loop:{ref}",
                expected={"origin_differs_from_extremity": True},
                actual={"ORIGINE": origin, "EXTREMITE": end},
            ))
        pairs.setdefault(tuple(sorted((origin, end))), []).append((index, row))
    branch_fields = tuple(catalog.settings.get("branch_identity_fields") or
                          ("BRANCH_ID", "SOURCE_BRANCH_ID", "CAD_BRANCH_ID"))
    ambiguous_groups = [items for items in pairs.values() if len(items) > 1 and not any(
        field in cable.columns and all(not _is_blank(row[field]) for _, row in items)
        for field in branch_fields
    )]
    if ambiguous_groups:
        refs = tuple(
            _feature_ref("CABLE", index, row)
            for items in ambiguous_groups for index, row in items
        )
        findings.append(_finding(
            dataset, catalog, spec,
            status=ReviewStatus.UNVERIFIABLE,
            summary="存在端点相同但缺少来源分支身份的并行线缆。",
            layer="CABLE", feature_refs=refs,
            discriminator="ambiguous-parallel-branches",
            expected={"branch_identity_present": True},
            actual={"ambiguous_cable_count": len(refs)},
        ))
    missing_evidence: tuple[str, ...] = ()
    status = ReviewStatus.PASS
    if any(item.status is ReviewStatus.FAIL for item in findings):
        status = ReviewStatus.FAIL
    elif incomplete_refs or ambiguous_groups:
        status = ReviewStatus.UNVERIFIABLE
        missing_evidence = tuple(
            [*("CABLE.endpoint_relation" for _ in incomplete_refs),
             *("CABLE.branch_identity" for _ in ambiguous_groups)]
        )
        missing_evidence = tuple(sorted(set(missing_evidence)))
    return _RuleResult(status, len(cable), len(cable) - len(incomplete_refs),
                       tuple(findings), missing_evidence)


def _top_004(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    service = dataset.layers.get("IMB")
    if service is None or service.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)

    def reference(value: object) -> str:
        return "" if _is_blank(value) else str(value).strip()

    def code_index(layer: str) -> dict[str, list[tuple[object, pd.Series]]]:
        result: dict[str, list[tuple[object, pd.Series]]] = {}
        frame = dataset.layers.get(layer)
        if frame is None:
            return result
        for index, row in frame.iterrows():
            code = reference(row.get("CODE"))
            if code:
                result.setdefault(code, []).append((index, row))
        return result

    boxes = code_index("BOITE")
    sites = code_index("SITE")
    # REF_PM identifies a PM service area. Its enclosing NRO must not mask an
    # out-of-area service point. CODE and the formal root aliases are accepted.
    zone_index: dict[str, list[tuple[object, pd.Series]]] = {}
    zones = dataset.layers.get("ZPM")
    if zones is not None:
        for index, row in zones.iterrows():
            aliases = {reference(row.get(field)) for field in ("CODE", "REF_SRO", "REF_PM")} - {""}
            record = (index, row)
            for alias in aliases:
                zone_index.setdefault(alias, []).append(record)
    findings: list[ReviewFinding] = []
    missing: set[str] = set()
    evaluated = 0
    for index, row in service.iterrows():
        service_ref = _feature_ref("IMB", index, row)
        direct_pm = reference(row.get("REF_PM"))
        box_code = reference(row.get("BPE_CODE"))
        pm = ""
        relation_evidence: dict[str, Any] = {"BPE_CODE": box_code, "IMB.REF_PM": direct_pm}

        def unresolved(reason: str) -> None:
            missing.add(reason)
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.UNVERIFIABLE,
                summary=f"{service_ref} 的服务区域关系或空间证据无法唯一核验。",
                layer="IMB", feature_refs=(service_ref,),
                discriminator=f"unverifiable-service-zone:{service_ref}:{reason}",
                expected={"unique_verifiable_service_zone": True},
                actual={"reason": reason, **relation_evidence},
                evidence=({"service_relation": dict(relation_evidence)},),
            ))

        if box_code:
            candidates = boxes.get(box_code, [])
            if len(candidates) != 1:
                unresolved("BOITE.unique_service_reference")
                continue
            box_index, box = candidates[0]
            pm = reference(box.get("REF_PM"))
            relation_evidence.update({
                "BOITE": _feature_ref("BOITE", box_index, box), "BOITE.REF_PM": pm,
            })
            if not pm and not direct_pm:
                unresolved("BOITE.REF_PM")
                continue
        if not pm and not direct_pm:
            unresolved("IMB.service_zone_relation")
            continue
        # A direct zone reference is already formal evidence. Only the new
        # box-to-PM fallback requires an independently unique SITE root.
        if not direct_pm and len(sites.get(pm, [])) != 1:
            unresolved("SITE.unique_service_root")
            continue
        candidates = zone_index.get(direct_pm or pm, [])
        if len(candidates) != 1:
            unresolved("ZPM.unique_service_zone")
            continue
        if direct_pm and pm:
            chain_candidates = zone_index.get(pm, [])
            if len(chain_candidates) != 1:
                unresolved("ZPM.unique_service_zone")
                continue
            if candidates[0] is not chain_candidates[0]:
                unresolved("IMB.REF_PM_conflicts_with_service_box")
                continue
        zone_row_index, zone = candidates[0]
        root_aliases = {reference(zone.get(field)) for field in ("REF_SRO", "REF_PM")} - {""}
        if len(root_aliases) > 1 or (pm and root_aliases and root_aliases != {pm}):
            unresolved("ZPM.conflicting_service_root")
            continue
        if _shared_crs(dataset, ("IMB", "ZPM")) is None:
            unresolved("consistent_layer_crs")
            continue
        geometry, zone_geometry = row.get("geometry"), zone.get("geometry")
        if (geometry is None or geometry.is_empty or not geometry.is_valid
                or zone_geometry is None or zone_geometry.is_empty or not zone_geometry.is_valid
                or zone_geometry.geom_type not in {"Polygon", "MultiPolygon"}):
            unresolved("service_zone_geometry")
            continue
        evaluated += 1
        if zone_geometry.covers(geometry):
            continue
        zone_ref = _feature_ref("ZPM", zone_row_index, zone)
        zone_identity = direct_pm or pm
        findings.append(_finding(
            dataset, catalog, spec,
            status=ReviewStatus.FAIL,
            summary=f"{service_ref} 不在其证据关联的服务区域 {zone_identity} 内。",
            layer="IMB", feature_refs=(service_ref, zone_ref),
            discriminator=f"outside-zone:{service_ref}:{zone_identity}",
            expected={"inside_referenced_zone": True},
            actual={"inside_referenced_zone": False, "REF_PM": zone_identity},
            evidence=({"service_relation": relation_evidence},),
        ))
    return _RuleResult(
        ReviewStatus.FAIL if any(f.status == ReviewStatus.FAIL for f in findings)
        else ReviewStatus.UNVERIFIABLE if missing else ReviewStatus.PASS,
        len(service), evaluated, tuple(findings), tuple(sorted(missing)),
    )


def _res_001(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    demand = dataset.layers.get("IMB")
    if demand is None or demand.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    if "BPE_CODE" not in demand.columns:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(demand), 0,
            missing_evidence=("IMB.BPE_CODE",),
        )
    facilities = dataset.layers.get("BOITE")
    if facilities is None or "CODE" not in facilities.columns:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(demand), 0,
            missing_evidence=("BOITE.CODE",),
        )
    facility_codes = {str(value).strip() for value in facilities["CODE"] if not _is_blank(value)}
    findings: list[ReviewFinding] = []
    for index, row in demand.iterrows():
        value = row["BPE_CODE"]
        ref = _feature_ref("IMB", index, row)
        if _is_blank(value):
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 尚未建立入户服务关系。",
                layer="IMB", feature_refs=(ref,),
                discriminator=f"unconnected-demand:{ref}",
                expected={"BPE_CODE": "existing BOITE.CODE"},
                actual={"BPE_CODE": ""},
            ))
        elif str(value).strip() not in facility_codes:
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 的服务设备引用无法解析。",
                layer="IMB", feature_refs=(ref,),
                discriminator=f"unknown-service-facility:{ref}:{value}",
                expected={"BPE_CODE": "existing BOITE.CODE"},
                actual={"BPE_CODE": str(value).strip()},
            ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        len(demand), len(demand), tuple(findings),
    )


def _capacity_config(catalog: RuleCatalog) -> dict[str, str] | None:
    raw = catalog.settings.get("capacity_evidence")
    required = {
        "facility_layer", "capacity_field", "demand_layer", "demand_field",
        "relation_field", "unit",
    }
    if raw is None:
        return None
    if not isinstance(raw, dict) or not required.issubset(raw):
        raise ValueError("capacity_evidence must declare layers, fields, relation and unit")
    return {key: str(raw[key]).strip() for key in required}


def _res_002(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    config = _capacity_config(catalog)
    if config is None:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, 0, 0,
            missing_evidence=("profile.capacity_evidence",),
        )
    facility_layer, demand_layer = config["facility_layer"], config["demand_layer"]
    facility = dataset.layers.get(facility_layer)
    demand = dataset.layers.get(demand_layer)
    missing: list[str] = []
    if facility is None:
        missing.append(facility_layer)
    else:
        for field in ("CODE", config["capacity_field"]):
            if field not in facility.columns:
                missing.append(f"{facility_layer}.{field}")
    if demand is None:
        missing.append(demand_layer)
    else:
        for field in (config["relation_field"], config["demand_field"]):
            if field not in demand.columns:
                missing.append(f"{demand_layer}.{field}")
    if missing:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE,
            len(facility) if facility is not None else 0,
            0,
            missing_evidence=tuple(sorted(missing)),
        )
    assert facility is not None and demand is not None
    allocations: dict[str, float] = {}
    unverified = []
    for index, row in demand.iterrows():
        relation, amount = row[config["relation_field"]], row[config["demand_field"]]
        if _is_blank(relation) or _is_blank(amount):
            unverified.append(_feature_ref(demand_layer, index, row))
            continue
        try:
            numeric = float(amount)
        except (TypeError, ValueError):
            unverified.append(_feature_ref(demand_layer, index, row))
            continue
        if not math.isfinite(numeric) or numeric < 0:
            unverified.append(_feature_ref(demand_layer, index, row))
            continue
        code = str(relation).strip()
        allocations[code] = allocations.get(code, 0.0) + numeric
    findings: list[ReviewFinding] = []
    for index, row in facility.iterrows():
        code, capacity = row["CODE"], row[config["capacity_field"]]
        if _is_blank(code) or _is_blank(capacity):
            unverified.append(_feature_ref(facility_layer, index, row))
            continue
        try:
            numeric_capacity = float(capacity)
        except (TypeError, ValueError):
            unverified.append(_feature_ref(facility_layer, index, row))
            continue
        code = str(code).strip()
        allocated = allocations.get(code, 0.0)
        if not math.isfinite(numeric_capacity) or numeric_capacity < 0:
            unverified.append(_feature_ref(facility_layer, index, row))
        elif allocated > numeric_capacity:
            ref = _feature_ref(facility_layer, index, row)
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 的证据容量不足以覆盖已分配需求。",
                layer=facility_layer, feature_refs=(ref,),
                discriminator=f"capacity-exceeded:{facility_layer}:{code}",
                expected={"allocated_lte_capacity": True, "unit": config["unit"]},
                actual={"allocated_demand": allocated, "capacity": numeric_capacity,
                        "unit": config["unit"]},
            ))
    if findings:
        return _RuleResult(ReviewStatus.FAIL, len(facility), len(facility), tuple(findings))
    if unverified:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(facility), len(facility),
            missing_evidence=("capacity_or_demand_value",),
        )
    return _RuleResult(ReviewStatus.PASS, len(facility), len(facility))


def _candidate_ref(index: object, row: pd.Series) -> str:
    if "candidate_id" in row and not _is_blank(row["candidate_id"]):
        return f"CANDIDATE:{str(row['candidate_id']).strip()}"
    return f"CANDIDATE:ROW-{index}"


def _res_003(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    if dataset.target_type != "DESIGN_VERSION":
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    candidates = dataset.layers.get("candidate_objects")
    if candidates is None or candidates.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    if not {"generation_rule", "status"}.issubset(candidates.columns):
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(candidates), 0,
            missing_evidence=tuple(
                f"candidate_objects.{field}" for field in ("generation_rule", "status")
                if field not in candidates.columns
            ),
        )
    fallback = candidates[candidates["generation_rule"].astype(str).str.contains(
        "FALLBACK", case=False, na=False
    )]
    if fallback.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    reviewed_statuses = {"REVIEWED", "APPROVED", "REJECTED", "NEEDS_INFORMATION", "PUBLISHED"}
    findings = []
    for index, row in fallback.iterrows():
        if str(row["status"]).strip().upper() in reviewed_statuses:
            continue
        ref = _candidate_ref(index, row)
        findings.append(_finding(
            dataset, catalog, spec,
            status=ReviewStatus.FAIL,
            summary=f"几何兜底候选 {ref} 尚未进入人工复核。",
            layer="candidate_objects", feature_refs=(ref,),
            discriminator=f"fallback-unreviewed:{ref}",
            expected={"human_review_completed": True},
            actual={"status": str(row["status"]).strip()},
        ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        len(fallback), len(fallback), tuple(findings),
    )


def _res_004(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    cable = dataset.layers.get("CABLE")
    if cable is None or cable.empty:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    required = ("ORIGINE", "EXTREMITE")
    missing_fields = tuple(f"CABLE.{field}" for field in required if field not in cable.columns)
    if missing_fields:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(cable), 0, missing_evidence=missing_fields
        )
    node_codes = {
        str(value).strip()
        for layer in tuple(catalog.settings.get("allowed_node_layers") or ())
        for value in (dataset.layers[layer]["CODE"] if layer in dataset.layers
                      and "CODE" in dataset.layers[layer].columns else ())
        if not _is_blank(value)
    }
    findings: list[ReviewFinding] = []
    missing_values: list[str] = []
    for index, row in cable.iterrows():
        ref = _feature_ref("CABLE", index, row)
        values = {field: row[field] for field in required}
        if any(_is_blank(value) for value in values.values()):
            missing_values.extend(f"{ref}.{field}" for field, value in values.items()
                                  if _is_blank(value))
            continue
        unknown = sorted(str(value).strip() for value in values.values()
                         if str(value).strip() not in node_codes)
        if unknown:
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"{ref} 的上下游服务路径引用无法解析。",
                layer="CABLE", feature_refs=(ref,),
                discriminator=f"unresolved-cable-path:{ref}",
                expected={"endpoints_resolve_to_nodes": True},
                actual={"unknown_endpoint_codes": unknown},
            ))
    if findings:
        return _RuleResult(ReviewStatus.FAIL, len(cable), len(cable), tuple(findings))
    if missing_values:
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, len(cable), len(cable) - len(set(missing_values)),
            missing_evidence=tuple(sorted(set(missing_values))),
        )
    return _RuleResult(ReviewStatus.PASS, len(cable), len(cable))


def _parse_json_list(value: object) -> list[object] | None:
    if isinstance(value, list):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, list) else None


def _src_001(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    if dataset.target_type != "DESIGN_VERSION":
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    frames = [dataset.layers[name] for name in ("candidate_objects", "candidate_relations")
              if name in dataset.layers]
    applicable = sum(len(frame) for frame in frames)
    if not applicable:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    findings: list[ReviewFinding] = []
    required = ("candidate_id", "status", "source_objects", "generation_rule", "constraint_result")
    for frame in frames:
        for index, row in frame.iterrows():
            ref = _candidate_ref(index, row)
            reasons = []
            for field in required:
                if field not in frame.columns or _is_blank(row.get(field)):
                    reasons.append(f"missing:{field}")
            sources = _parse_json_list(row.get("source_objects"))
            constraints = _parse_json_list(row.get("constraint_result"))
            if sources is None or not sources:
                reasons.append("invalid_or_empty:source_objects")
            if constraints is None or not constraints:
                reasons.append("invalid_or_empty:constraint_result")
            if not reasons:
                continue
            findings.append(_finding(
                dataset, catalog, spec,
                status=ReviewStatus.FAIL,
                summary=f"自动候选 {ref} 的来源或约束证据不完整。",
                layer="candidate_objects", feature_refs=(ref,),
                discriminator=f"candidate-provenance:{ref}",
                expected={"source_objects": "non-empty", "constraint_results": "non-empty",
                          "status": "declared"},
                actual={"reasons": sorted(set(reasons))},
            ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        applicable, applicable, tuple(findings),
    )


def _pending_rule(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    return _RuleResult(
        ReviewStatus.UNVERIFIABLE,
        0,
        0,
        missing_evidence=spec.required_evidence,
    )


def _manifest_keys(dataset: ReviewDataset, name: str) -> set[tuple[str, str]] | None:
    raw = dataset.manifest.get(name)
    if not isinstance(raw, list):
        return None
    result: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            return None
        object_type = str(item.get("object_type") or "").strip()
        object_id = str(item.get("object_id") or "").strip()
        if not object_type or not object_id:
            return None
        result.add((object_type, object_id))
    return result


def _doc_001(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    required_types = {
        str(item).strip() for item in catalog.settings.get("photo_required_types", ())
        if str(item).strip()
    }
    if not required_types:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    inventory = _manifest_keys(dataset, "inventory_keys")
    attachments = _manifest_keys(dataset, "attachments")
    if inventory is None or attachments is None:
        return _RuleResult(ReviewStatus.UNVERIFIABLE, 0, 0, missing_evidence=("inventory_keys", "attachments"))
    applicable = sorted(item for item in inventory if item[0] in required_types)
    if not applicable:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    missing = [item for item in applicable if item not in attachments]
    findings = tuple(_finding(
        dataset, catalog, spec,
        status=ReviewStatus.FAIL,
        summary=f"{object_type}:{object_id} 缺少要求的附件记录。",
        layer=object_type,
        feature_refs=(f"{object_type}:{object_id}",),
        discriminator=f"missing-photo:{object_type}:{object_id}",
        expected={"attachment_record": True},
        actual={"attachment_record": False},
    ) for object_type, object_id in missing)
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        len(applicable), len(applicable), findings,
    )


def _doc_002(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    attachments = dataset.manifest.get("attachments")
    if not isinstance(attachments, list):
        return _RuleResult(ReviewStatus.UNVERIFIABLE, 0, 0, missing_evidence=("attachments",))
    if not attachments:
        return _RuleResult(ReviewStatus.NOT_APPLICABLE, 0, 0)
    findings = []
    for item in attachments:
        if not isinstance(item, dict):
            return _RuleResult(ReviewStatus.UNVERIFIABLE, len(attachments), 0, missing_evidence=("attachments",))
        if item.get("exists") is True and item.get("extension_supported") is True:
            continue
        object_type = str(item.get("object_type") or "ATTACHMENT")
        object_id = str(item.get("object_id") or item.get("path") or "UNKNOWN")
        findings.append(_finding(
            dataset, catalog, spec,
            status=ReviewStatus.FAIL,
            summary=f"{object_type}:{object_id} 的附件文件不可用或类型不受支持。",
            layer=object_type,
            feature_refs=(f"{object_type}:{object_id}",),
            discriminator=f"invalid-attachment:{object_type}:{object_id}",
            expected={"exists": True, "extension_supported": True},
            actual={
                "exists": item.get("exists"),
                "extension_supported": item.get("extension_supported"),
            },
        ))
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        len(attachments), len(attachments), tuple(findings),
    )


def _doc_003(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    mappings = catalog.settings.get("object_id_fields")
    if not isinstance(mappings, dict) or not mappings or dataset.manifest.get("mapping_gaps"):
        return _RuleResult(
            ReviewStatus.UNVERIFIABLE, 0, 0,
            missing_evidence=("object_id_fields", "spatial_keys"),
        )
    inventory = _manifest_keys(dataset, "inventory_keys")
    spatial = _manifest_keys(dataset, "spatial_keys")
    if inventory is None or spatial is None:
        return _RuleResult(ReviewStatus.UNVERIFIABLE, 0, 0, missing_evidence=("inventory_keys", "spatial_keys"))
    missing = sorted(inventory - spatial)
    findings = tuple(_finding(
        dataset, catalog, spec,
        status=ReviewStatus.FAIL,
        summary=f"清单对象 {object_type}:{object_id} 在已映射空间层中不存在。",
        layer=object_type,
        feature_refs=(f"{object_type}:{object_id}",),
        discriminator=f"inventory-spatial-mismatch:{object_type}:{object_id}",
        expected={"spatial_object": True},
        actual={"spatial_object": False},
    ) for object_type, object_id in missing)
    return _RuleResult(
        ReviewStatus.FAIL if findings else ReviewStatus.PASS,
        len(inventory), len(inventory), findings,
    )


_EVALUATORS: dict[str, RuleEvaluator] = {
    "CMP-001": _cmp_001,
    "CMP-002": _cmp_002,
    "CMP-003": _cmp_003,
    "CMP-004": _cmp_004,
    "CMP-005": _cmp_005,
    "GEO-001": _geo_001,
    "GEO-002": _geo_002,
    "GEO-003": _geo_003,
    "TOP-001": _top_001,
    "TOP-002": _top_002,
    "TOP-003": _top_003,
    "TOP-004": _top_004,
    "RES-001": _res_001,
    "RES-002": _res_002,
    "RES-003": _res_003,
    "RES-004": _res_004,
    "SRC-001": _src_001,
    "DOC-001": _doc_001,
    "DOC-002": _doc_002,
    "DOC-003": _doc_003,
}


class ReviewEngine:
    """Run every catalog rule independently and preserve execution failures."""

    def run(self, dataset: ReviewDataset, catalog: RuleCatalog) -> ReviewRun:
        evaluations: list[RuleEvaluation] = []
        findings: list[ReviewFinding] = []
        for spec in catalog.rules:
            evaluator = _EVALUATORS.get(spec.rule_id, _pending_rule)
            execution_error: str | None = None
            try:
                result = evaluator(dataset, catalog, spec)
            except Exception as exc:  # rule isolation is part of the review contract
                execution_error = f"{type(exc).__name__}: {exc}"
                result = _RuleResult(ReviewStatus.ERROR, 0, 0)
            findings.extend(result.findings)
            evaluations.append(RuleEvaluation(
                rule_id=spec.rule_id,
                title=spec.title,
                category=spec.category,
                status=result.status,
                severity=ReviewSeverity(spec.severity),
                applicable_object_count=result.applicable_count,
                evaluated_object_count=result.evaluated_count,
                finding_ids=tuple(item.finding_id for item in result.findings),
                required_evidence=spec.required_evidence,
                missing_evidence=result.missing_evidence,
                source_references=spec.source_references,
                execution_error=execution_error,
            ))
        return ReviewRun.create(
            dataset=dataset,
            rule_version=catalog.rule_version,
            profile=catalog.profile,
            evaluations=evaluations,
            findings=findings,
        )
