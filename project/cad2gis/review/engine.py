"""Deterministic, failure-isolated review rule execution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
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
            applicable += len(frame)
            blank_rows = [
                (index, row)
                for index, row in frame.iterrows()
                if _is_blank(row[field])
            ]
            evaluated += len(frame) - len(blank_rows)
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


def _pending_rule(dataset: ReviewDataset, catalog: RuleCatalog, spec: RuleSpec) -> _RuleResult:
    return _RuleResult(
        ReviewStatus.UNVERIFIABLE,
        0,
        0,
        missing_evidence=spec.required_evidence,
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
