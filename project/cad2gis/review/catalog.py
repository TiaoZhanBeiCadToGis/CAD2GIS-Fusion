"""Load the versioned deterministic rule catalog and country overlays."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml


class ReviewCatalogError(ValueError):
    pass


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    title: str
    category: str
    severity: str
    required_evidence: tuple[str, ...]
    source_references: tuple[str, ...]
    remediation: str


@dataclass(frozen=True)
class RuleCatalog:
    profile: str
    rule_version: str
    rules: tuple[RuleSpec, ...]
    settings: Mapping[str, Any]


_CONFIG_ROOT = Path(__file__).resolve().parents[2] / "config" / "review"
_ALLOWED_ROOT_KEYS = {"schema_version", "rule_version", "rules", "settings", "profile"}
_ALLOWED_RULE_KEYS = {
    "rule_id", "title", "category", "severity", "required_evidence",
    "source_references", "remediation", "profiles",
}


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ReviewCatalogError(f"PROFILE_NOT_FOUND: {path.stem}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ReviewCatalogError(f"INVALID_REVIEW_CONFIG: {path}")
    unknown = set(payload) - _ALLOWED_ROOT_KEYS
    if unknown:
        raise ReviewCatalogError(f"UNKNOWN_CONFIG_KEYS: {sorted(unknown)}")
    return payload


def load_rule_catalog(profile_name: str = "eight_layer") -> RuleCatalog:
    profile = str(profile_name).strip().lower()
    base = _read_yaml(_CONFIG_ROOT / "rules.yaml")
    overlay = _read_yaml(_CONFIG_ROOT / "profiles" / f"{profile}.yaml")
    rule_version = str(base.get("rule_version", "")).strip()
    if not rule_version:
        raise ReviewCatalogError("INVALID_REVIEW_CONFIG: missing rule_version")
    raw_rules = base.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ReviewCatalogError("INVALID_REVIEW_CONFIG: rules must be non-empty")
    rules: list[RuleSpec] = []
    seen: set[str] = set()
    overlay_settings = dict(overlay.get("settings") or {})
    enabled_rule_ids = {
        str(item).strip() for item in overlay_settings.get("enabled_rule_ids", ())
        if str(item).strip()
    }
    for raw in raw_rules:
        if not isinstance(raw, dict) or set(raw) - _ALLOWED_RULE_KEYS:
            raise ReviewCatalogError("INVALID_REVIEW_CONFIG: invalid rule entry")
        rule_id = str(raw.get("rule_id", "")).strip()
        if not rule_id or rule_id in seen:
            raise ReviewCatalogError(f"DUPLICATE_OR_EMPTY_RULE_ID: {rule_id}")
        seen.add(rule_id)
        profiles = tuple(str(item).strip().lower() for item in raw.get("profiles", ()) if str(item).strip())
        if (profiles and profile not in profiles) or (enabled_rule_ids and rule_id not in enabled_rule_ids):
            continue
        sources = tuple(str(item).strip() for item in raw.get("source_references", ()) if str(item).strip())
        remediation = str(raw.get("remediation", "")).strip()
        if not sources or not remediation:
            raise ReviewCatalogError(f"INCOMPLETE_RULE_METADATA: {rule_id}")
        rules.append(RuleSpec(
            rule_id=rule_id,
            title=str(raw.get("title", "")).strip(),
            category=str(raw.get("category", "")).strip(),
            severity=str(raw.get("severity", "")).strip(),
            required_evidence=tuple(str(item).strip() for item in raw.get("required_evidence", ()) if str(item).strip()),
            source_references=sources,
            remediation=remediation,
        ))
    settings = dict(base.get("settings") or {})
    settings.update(overlay_settings)
    if profile == "eight_layer":
        numeric = {key: value for key, value in settings.items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
        if numeric:
            raise ReviewCatalogError(f"COUNTRY_NEUTRAL_THRESHOLD_FORBIDDEN: {sorted(numeric)}")
    return RuleCatalog(
        profile=profile,
        rule_version=rule_version,
        rules=tuple(rules),
        settings=settings,
    )
