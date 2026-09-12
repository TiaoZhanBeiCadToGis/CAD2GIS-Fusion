"""Strict, serializable domain records for deterministic design review."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from typing import Any, Mapping, Sequence

import geopandas as gpd


class ReviewStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNVERIFIABLE = "UNVERIFIABLE"
    ERROR = "ERROR"


class ReviewSeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class ReviewDataset:
    job_root: str
    target_type: str
    profile: str
    input_version: str
    input_sha256: str
    source_path: str
    manifest: Mapping[str, Any]
    layers: Mapping[str, gpd.GeoDataFrame]
    layer_counts: Mapping[str, int]
    crs_by_layer: Mapping[str, str | None]
    design_version_id: str | None = None
    design_manifest: Mapping[str, Any] | None = None


def _required_text(value: object, name: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        raise ValueError(f"{name} must be non-empty")
    return text


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def stable_finding_id(
    input_version: str,
    rule_version: str,
    rule_id: str,
    feature_refs: Sequence[str],
    discriminator: str,
) -> str:
    payload = {
        "input_version": _required_text(input_version, "input_version"),
        "rule_version": _required_text(rule_version, "rule_version"),
        "rule_id": _required_text(rule_id, "rule_id"),
        "feature_refs": sorted({_required_text(item, "feature_ref") for item in feature_refs}),
        "discriminator": _required_text(discriminator, "discriminator"),
    }
    return f"RF-{hashlib.sha256(_canonical(payload)).hexdigest()[:20].upper()}"


def stable_review_run_id(
    input_version: str,
    input_sha256: str,
    rule_version: str,
    profile: str,
    target_type: str,
) -> str:
    payload = {
        "input_version": _required_text(input_version, "input_version"),
        "input_sha256": _required_text(input_sha256, "input_sha256"),
        "rule_version": _required_text(rule_version, "rule_version"),
        "profile": _required_text(profile, "profile"),
        "target_type": _required_text(target_type, "target_type"),
    }
    return f"RR-{hashlib.sha256(_canonical(payload)).hexdigest()[:20].upper()}"


@dataclass(frozen=True)
class ReviewFinding:
    finding_id: str
    finding_type: str
    decision_authority: str
    rule_id: str
    status: ReviewStatus
    severity: ReviewSeverity
    category: str
    summary: str
    layer: str | None
    feature_refs: tuple[str, ...]
    evidence: tuple[Mapping[str, Any], ...]
    expected: Mapping[str, Any]
    actual: Mapping[str, Any]
    source_references: tuple[str, ...]
    remediation: str
    input_version: str
    rule_version: str

    @classmethod
    def create(
        cls,
        *,
        input_version: str,
        rule_version: str,
        rule_id: str,
        status: ReviewStatus | str,
        severity: ReviewSeverity | str,
        category: str,
        summary: str,
        layer: str | None,
        feature_refs: Sequence[str],
        discriminator: str,
        expected: Mapping[str, Any],
        actual: Mapping[str, Any],
        evidence: Sequence[Mapping[str, Any]],
        source_references: Sequence[str],
        remediation: str,
    ) -> "ReviewFinding":
        parsed_status = ReviewStatus(status)
        if parsed_status is ReviewStatus.PASS:
            raise ValueError("PASS evaluations do not create ReviewFinding records")
        parsed_severity = ReviewSeverity(severity)
        refs = tuple(sorted({_required_text(item, "feature_ref") for item in feature_refs}))
        sources = tuple(
            sorted({_required_text(item, "source_reference") for item in source_references})
        )
        if not sources:
            raise ValueError("source_references must be non-empty")
        return cls(
            finding_id=stable_finding_id(
                input_version, rule_version, rule_id, refs, discriminator
            ),
            finding_type="HARD_RULE",
            decision_authority="RULE_ENGINE",
            rule_id=_required_text(rule_id, "rule_id"),
            status=parsed_status,
            severity=parsed_severity,
            category=_required_text(category, "category"),
            summary=_required_text(summary, "summary"),
            layer=_required_text(layer, "layer") if layer is not None else None,
            feature_refs=refs,
            evidence=tuple(dict(item) for item in evidence),
            expected=dict(expected),
            actual=dict(actual),
            source_references=sources,
            remediation=_required_text(remediation, "remediation"),
            input_version=_required_text(input_version, "input_version"),
            rule_version=_required_text(rule_version, "rule_version"),
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "finding_type": self.finding_type,
            "decision_authority": self.decision_authority,
            "rule_id": self.rule_id,
            "status": self.status.value,
            "severity": self.severity.value,
            "category": self.category,
            "summary": self.summary,
            "layer": self.layer,
            "feature_refs": list(self.feature_refs),
            "evidence": [dict(item) for item in self.evidence],
            "expected": dict(self.expected),
            "actual": dict(self.actual),
            "source_references": list(self.source_references),
            "remediation": self.remediation,
            "input_version": self.input_version,
            "rule_version": self.rule_version,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "ReviewFinding":
        finding = cls.create(
            input_version=record["input_version"],
            rule_version=record["rule_version"],
            rule_id=record["rule_id"],
            status=record["status"],
            severity=record["severity"],
            category=record["category"],
            summary=record["summary"],
            layer=record.get("layer"),
            feature_refs=record.get("feature_refs", ()),
            discriminator=record["finding_id"],
            expected=record.get("expected", {}),
            actual=record.get("actual", {}),
            evidence=record.get("evidence", ()),
            source_references=record.get("source_references", ()),
            remediation=record["remediation"],
        )
        return cls(finding_id=_required_text(record["finding_id"], "finding_id"), **{
            key: value for key, value in finding.__dict__.items() if key != "finding_id"
        })


@dataclass(frozen=True)
class RuleEvaluation:
    rule_id: str
    title: str
    category: str
    status: ReviewStatus
    severity: ReviewSeverity
    applicable_object_count: int
    evaluated_object_count: int
    finding_ids: tuple[str, ...]
    required_evidence: tuple[str, ...]
    missing_evidence: tuple[str, ...]
    source_references: tuple[str, ...]
    execution_error: str | None = None

    def to_record(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "title": self.title,
            "category": self.category,
            "status": self.status.value,
            "severity": self.severity.value,
            "applicable_object_count": self.applicable_object_count,
            "evaluated_object_count": self.evaluated_object_count,
            "finding_ids": list(self.finding_ids),
            "required_evidence": list(self.required_evidence),
            "missing_evidence": list(self.missing_evidence),
            "source_references": list(self.source_references),
            "execution_error": self.execution_error,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "RuleEvaluation":
        return cls(
            rule_id=_required_text(record["rule_id"], "rule_id"),
            title=_required_text(record["title"], "title"),
            category=_required_text(record["category"], "category"),
            status=ReviewStatus(record["status"]),
            severity=ReviewSeverity(record["severity"]),
            applicable_object_count=int(record["applicable_object_count"]),
            evaluated_object_count=int(record["evaluated_object_count"]),
            finding_ids=tuple(record.get("finding_ids", ())),
            required_evidence=tuple(record.get("required_evidence", ())),
            missing_evidence=tuple(record.get("missing_evidence", ())),
            source_references=tuple(record.get("source_references", ())),
            execution_error=record.get("execution_error"),
        )


@dataclass(frozen=True)
class ReviewRun:
    schema_version: str
    review_run_id: str
    decision_authority: str
    input_version: str
    input_sha256: str
    rule_version: str
    profile: str
    target_type: str
    evaluations: tuple[RuleEvaluation, ...]
    findings: tuple[ReviewFinding, ...]

    @property
    def target_version(self) -> str | None:
        """Return the version suffix pinned by the design-version adapter."""

        if self.target_type != "DESIGN_VERSION" or ":" not in self.input_version:
            return None
        value = self.input_version.rsplit(":", 1)[-1]
        return value if value.startswith("DVER-") else None

    @classmethod
    def create(
        cls,
        *,
        dataset: ReviewDataset,
        rule_version: str,
        profile: str,
        evaluations: Sequence[RuleEvaluation],
        findings: Sequence[ReviewFinding],
    ) -> "ReviewRun":
        return cls(
            schema_version="1.0",
            review_run_id=stable_review_run_id(
                dataset.input_version,
                dataset.input_sha256,
                rule_version,
                profile,
                dataset.target_type,
            ),
            decision_authority="RULE_ENGINE",
            input_version=dataset.input_version,
            input_sha256=dataset.input_sha256,
            rule_version=rule_version,
            profile=profile,
            target_type=dataset.target_type,
            evaluations=tuple(evaluations),
            findings=tuple(findings),
        )

    def findings_by_rule(self, rule_id: str) -> tuple[ReviewFinding, ...]:
        return tuple(item for item in self.findings if item.rule_id == rule_id)

    def to_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "review_run_id": self.review_run_id,
            "decision_authority": self.decision_authority,
            "input_version": self.input_version,
            "input_sha256": self.input_sha256,
            "rule_version": self.rule_version,
            "profile": self.profile,
            "target_type": self.target_type,
            "evaluations": [item.to_record() for item in self.evaluations],
            "findings": [item.to_record() for item in self.findings],
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "ReviewRun":
        return cls(
            schema_version=_required_text(record["schema_version"], "schema_version"),
            review_run_id=_required_text(record["review_run_id"], "review_run_id"),
            decision_authority=_required_text(
                record["decision_authority"], "decision_authority"
            ),
            input_version=_required_text(record["input_version"], "input_version"),
            input_sha256=_required_text(record["input_sha256"], "input_sha256"),
            rule_version=_required_text(record["rule_version"], "rule_version"),
            profile=_required_text(record["profile"], "profile"),
            target_type=_required_text(record["target_type"], "target_type"),
            evaluations=tuple(
                RuleEvaluation.from_record(item)
                for item in record.get("evaluations", ())
            ),
            findings=tuple(
                ReviewFinding.from_record(item) for item in record.get("findings", ())
            ),
        )
