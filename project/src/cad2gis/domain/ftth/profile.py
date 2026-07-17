"""Profile-driven FTTH schema and aliases loaded from YAML, not hard-coded in UI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class LayerSpec:
    name: str
    geometry: str
    required_fields: tuple[str, ...]


@dataclass(frozen=True)
class FTTHProfile:
    name: str
    default_crs: str | None
    primary_output: str
    layers: dict[str, LayerSpec]
    layer_aliases: dict[str, str]
    block_aliases: dict[str, str]
    ignored_name_patterns: tuple[str, ...]
    text_patterns: dict[str, str]
    rules: list[dict[str, Any]]

    @classmethod
    def load(cls, profile_dir: Path) -> "FTTHProfile":
        schema = _yaml(profile_dir / "schema.yaml")
        aliases = _yaml(profile_dir / "aliases.yaml")
        rules = _yaml(profile_dir / "rules.yaml")
        layers = {
            name: LayerSpec(name, spec["geometry"], tuple(spec.get("required_fields", [])))
            for name, spec in schema["layers"].items()
        }
        return cls(
            name=schema["profile"],
            default_crs=schema.get("default_crs"),
            primary_output=schema.get("primary_output", "GPKG"),
            layers=layers,
            layer_aliases=_normalise_aliases(aliases.get("layer_aliases", {}), layers),
            block_aliases=_normalise_aliases(aliases.get("block_aliases", {}), layers),
            ignored_name_patterns=tuple(aliases.get("ignored_name_patterns", [])),
            text_patterns=aliases.get("text_patterns", {}),
            rules=rules.get("rules", []),
        )


def _yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _normalise_aliases(raw: dict[str, Any], layers: dict[str, LayerSpec]) -> dict[str, str]:
    """Accept either {source: TARGET} or {TARGET: [source, ...]} for team editing."""
    result: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(value, list):
            target = key.upper()
            if target not in layers:
                continue
            for source in value:
                result[str(source).upper()] = target
        else:
            target = str(value).upper()
            if target in layers:
                result[str(key).upper()] = target
    return result
