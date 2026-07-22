"""Stable, serialisable data contracts for the CAD2GIS pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNRESOLVED = "unresolved"


class DecisionSource(str, Enum):
    RULE = "rule"
    LLM = "llm"
    CONSENSUS = "consensus"
    REVIEW = "review"


@dataclass(frozen=True)
class SourceRef:
    source_file: str
    converted_file: str | None
    handle: str
    file_sha256: str | None = None


@dataclass(frozen=True)
class Evidence:
    kind: str
    value: Any
    rule_id: str | None = None
    source_handles: tuple[str, ...] = ()


@dataclass
class CADPrimitive:
    """A CAD entity represented with a GeoJSON-compatible geometry mapping."""

    source: SourceRef
    entity_type: str
    layer: str
    geometry: dict[str, Any] | None
    block_name: str | None = None
    text: str | None = None
    raw_properties: dict[str, Any] = field(default_factory=dict)
    text_refs: list[str] = field(default_factory=list)


@dataclass
class SemanticCandidate:
    source: SourceRef
    target_layer: str
    geometry: dict[str, Any] | None
    attributes: dict[str, Any]
    evidence: list[Evidence]
    confidence: ConfidenceLevel
    decision_source: DecisionSource
    review_required: bool = False


@dataclass
class GISFeature:
    feature_id: str
    target_layer: str
    geometry: dict[str, Any]
    attributes: dict[str, Any]
    source_refs: list[SourceRef]
    evidence: list[Evidence]
    confidence: ConfidenceLevel
    review_required: bool = False


@dataclass(frozen=True)
class ValidationFinding:
    rule_id: str
    severity: str
    message: str
    target_layer: str | None = None
    feature_id: str | None = None
    source_handles: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConversionRecord:
    """Provenance record for a DWG→DXF conversion step."""

    source_file: str
    converted_file: str
    converter_name: str  # "AutoCAD COM" | "ODA File Converter" | "LibreDWG"
    converter_version: str | None
    dxf_version: str
    source_sha256: str
    converted_sha256: str | None
    converted_at: str
    duration_seconds: float
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PipelineResult:
    input_file: str
    output_gpkg: str | None
    report_json: str
    report_html: str
    features: list[GISFeature]
    review_queue: list[SemanticCandidate]
    findings: list[ValidationFinding]
    counters: dict[str, int]
    conversion_record: ConversionRecord | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
