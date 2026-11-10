"""Profile-scoped deployment-status inference for the eight business layers."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .field_evidence import FieldEvidence, attach_field_evidence, evidence_for, invalidate_field_evidence
from .models import GISFeature


BUSINESS_LAYER_BY_CODE = {
    "4101011": "IMB", "4102011": "SITE", "4103011": "BOITE",
    "4104011": "PTECH", "4203011": "CABLE",
    "4204011": "INFRASTRUCTURE", "4304011": "ZPM", "4305011": "ZNRO",
}
VALID_STATUSES = {"DEPLOYE", "EN PROJET", "EN COURS DE DEPLOIEMENT"}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _layer(feature: GISFeature) -> str:
    return BUSINESS_LAYER_BY_CODE.get(
        str(feature.standard_code), _text(feature.feature_type or feature.layer).upper(),
    )


def _normalized_words(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", _text(value).upper()).strip()


def _contains_term(value: Any, term: Any) -> bool:
    source = _normalized_words(value)
    token = _normalized_words(term)
    return bool(
        source and token
        and re.search(rf"(?<![A-Z0-9]){re.escape(token)}(?![A-Z0-9])", source)
    )


@dataclass
class StatusInferenceReport:
    assigned: int = 0
    by_status: dict[str, int] = field(default_factory=dict)
    by_level: dict[str, int] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    skipped: int = 0


def _source_matches(
    feature: GISFeature, config: Mapping[str, Any],
) -> tuple[dict[str, list[str]], list[str]]:
    props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
    fields = config.get("source_fields") or [
        "SOURCE_STATUS", "STATUS_LABEL", "SOURCE_LAYER", "LAYER",
    ]
    terms = config.get("source_terms") or {}
    matches: dict[str, list[str]] = {}
    all_refs: list[str] = []
    for field_name in fields:
        value = props.get(field_name)
        if not _text(value) and field_name == "LAYER":
            value = feature.layer
        if not _text(value):
            continue
        source_ref = f"{field_name}:{_text(value)}"
        matched_here = False
        for raw_status, candidates in terms.items():
            status = _text(raw_status).upper().replace("_", " ")
            if status not in VALID_STATUSES:
                continue
            if any(_contains_term(value, term) for term in (candidates or [])):
                matches.setdefault(status, []).append(source_ref)
                matched_here = True
        if matched_here:
            all_refs.append(source_ref)
    return matches, all_refs


def _set_status(
    feature: GISFeature,
    value: str,
    evidence: FieldEvidence,
) -> bool:
    props = feature.fixed_props
    current_value = _text(props.get("STATUT")).upper()
    current_evidence = evidence_for(feature, "STATUT")
    if current_value == value and current_evidence == evidence.normalized():
        return False
    props["STATUT"] = value
    attach_field_evidence(feature, evidence)
    return True


def apply_deployment_status(
    features: Iterable[GISFeature], config: Mapping[str, Any],
) -> StatusInferenceReport:
    """Apply explicit status evidence, then an authorized planning default."""
    report = StatusInferenceReport()
    if not bool(config.get("enabled", False)):
        report.skipped = sum(1 for _ in features)
        return report

    default_status = _text(config.get("design_default")).upper()
    default_layers = {_text(item).upper() for item in config.get("default_layers", [])}
    drawing_context = _text(config.get("drawing_context")).upper()
    status_counts: Counter[str] = Counter()
    level_counts: Counter[str] = Counter()

    for feature in features:
        if not isinstance(feature.fixed_props, dict):
            feature.fixed_props = {}
        layer = _layer(feature)
        matches, source_refs = _source_matches(feature, config)
        statuses = sorted(matches)
        if len(statuses) > 1:
            prior = evidence_for(feature, "STATUT")
            if (prior and prior.rule_id == "PLANNING_DRAWING_DEFAULT"
                    and prior.evidence_level == "PROFILE_DEFAULT"
                    and feature.fixed_props.get("STATUT") == prior.value):
                invalidate_field_evidence(feature, "STATUT")
                feature.fixed_props.pop("STATUT", None)
            report.conflicts.append({
                "layer": layer,
                "handle": feature.handle,
                "statuses": statuses,
                "source_refs": source_refs,
            })
            continue

        if statuses:
            status = statuses[0]
            refs = tuple(sorted(set(matches[status])))
            evidence = FieldEvidence(
                field="STATUT", value=status, evidence_level="SOURCE_STRICT",
                source_type="SOURCE", rule_id="EXPLICIT_DEPLOYMENT_STATUS",
                source_refs=refs, confidence=1.0, scope="OBJECT",
            )
        elif layer in default_layers and default_status in VALID_STATUSES:
            status = default_status
            evidence = FieldEvidence(
                field="STATUT", value=status, evidence_level="PROFILE_DEFAULT",
                source_type="PROJECT", rule_id="PLANNING_DRAWING_DEFAULT",
                source_refs=(f"DRAWING_CONTEXT:{drawing_context or 'UNSPECIFIED'}",),
                confidence=1.0, scope="DRAWING_PROFILE",
            )
        else:
            report.skipped += 1
            continue

        current = evidence_for(feature, "STATUT")
        current_value = _text(feature.fixed_props.get("STATUT")).upper()
        if current_value == status and ((current is None and evidence.evidence_level != "SOURCE_STRICT") or (current and current.evidence_level in {
            "SOURCE_STRICT", "TOPOLOGY_STRICT", "HUMAN_CONFIRMED",
        })):
            report.skipped += 1
            continue
        if (
            current_value and current_value != status and (current is None
            or current.evidence_level in {
                "SOURCE_STRICT", "TOPOLOGY_STRICT", "HUMAN_CONFIRMED",
            })
        ):
            report.conflicts.append({
                "layer": layer,
                "handle": feature.handle,
                "statuses": sorted({current_value, status}),
                "source_refs": list(evidence.source_refs),
            })
            continue
        if _set_status(feature, status, evidence):
            report.assigned += 1
        status_counts[status] += 1
        level_counts[evidence.evidence_level] += 1

    report.by_status = dict(sorted(status_counts.items()))
    report.by_level = dict(sorted(level_counts.items()))
    return report
