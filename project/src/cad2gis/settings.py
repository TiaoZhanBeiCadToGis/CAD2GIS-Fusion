"""Configuration loading. Secrets belong in an ignored local YAML file, never here."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class IngestSettings:
    curve_flattening_distance: float = 0.2


@dataclass(frozen=True)
class PreflightSettings:
    duplicate_tolerance: float = 0.001
    minimum_line_length: float = 0.01


@dataclass(frozen=True)
class TextAssociationSettings:
    max_distance: float = 8.0
    max_texts_per_entity: int = 4


@dataclass(frozen=True)
class TopologySettings:
    endpoint_tolerance: float = 1.0


@dataclass(frozen=True)
class LLMSettings:
    enabled: bool = False
    base_url: str | None = None
    model: str | None = None
    api_key_env: str = "CAD2GIS_LLM_API_KEY"
    timeout_seconds: float = 30.0


@dataclass(frozen=True)
class DWGSettings:
    """DWG→DXF 预处理转换配置。优先 AutoCAD COM，降级 ODA / LibreDWG。"""

    converter_preference: str = "auto"  # auto | autocad | oda | libredwg
    dxf_version: str = "ACAD2013"
    autocad_progid: str = "AutoCAD.Application"
    oda_path: str | None = None
    delete_temp_dxf: bool = False


@dataclass(frozen=True)
class AppSettings:
    project_dir: Path
    profile_dir: Path
    output_dir: Path
    crs: str | None = None
    ingest: IngestSettings = field(default_factory=IngestSettings)
    preflight: PreflightSettings = field(default_factory=PreflightSettings)
    text_association: TextAssociationSettings = field(default_factory=TextAssociationSettings)
    topology: TopologySettings = field(default_factory=TopologySettings)
    llm: LLMSettings = field(default_factory=LLMSettings)
    dwg: DWGSettings = field(default_factory=DWGSettings)

    @classmethod
    def load(cls, config_path: Path, *, crs: str | None = None, llm_enabled: bool | None = None) -> "AppSettings":
        config_path = config_path.resolve()
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        project_dir = config_path.parent.parent.resolve()
        paths = raw.get("paths", {})
        profile_dir = (project_dir / paths.get("profile_dir", "config/profiles/ftth")).resolve()
        output_dir = (project_dir / paths.get("output_dir", "data/output")).resolve()
        llm_raw = dict(raw.get("llm", {}))
        if llm_enabled is not None:
            llm_raw["enabled"] = llm_enabled
        return cls(
            project_dir=project_dir,
            profile_dir=profile_dir,
            output_dir=output_dir,
            crs=crs or raw.get("crs"),
            ingest=_section(IngestSettings, raw.get("ingest", {})),
            preflight=_section(PreflightSettings, raw.get("preflight", {})),
            text_association=_section(TextAssociationSettings, raw.get("text_association", {})),
            topology=_section(TopologySettings, raw.get("topology", {})),
            llm=_section(LLMSettings, llm_raw),
            dwg=_section(DWGSettings, raw.get("dwg", {})),
        )


def _section(cls_type: type[Any], values: dict[str, Any]) -> Any:
    allowed = {key: value for key, value in values.items() if key in cls_type.__dataclass_fields__}
    return cls_type(**allowed)
