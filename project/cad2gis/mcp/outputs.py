"""Discoverable tool result shapes; domain-specific evidence remains extensible."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, create_model


class Record(BaseModel):
    model_config = ConfigDict(extra='allow', strict=True)


class ErrorRecord(BaseModel):
    code: str
    message: str
    retryable: bool
    required_information: list[str]


class ArtifactRecord(Record):
    artifact_id: str
    relative_path: str
    mime_type: str
    size: int
    sha256: str


class ArtifactPage(ArtifactRecord):
    local_path: str
    text: str | None
    offset: int
    next_offset: int | None
    has_more: bool
    trust: Literal['source_content']


class JobRecord(Record):
    job_id: str
    kind: Literal['INSPECT', 'CONVERT', 'REVIEW']
    status: Literal['QUEUED', 'RUNNING', 'CANCEL_REQUESTED', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED']
    result: dict[str, Any] | None
    error: ErrorRecord | None
    artifacts: list[ArtifactRecord]
    output_dir: str
    events: list[dict[str, Any]]
    next_event: int


class Capabilities(Record):
    contract_version: Literal['1.0']
    transport: Literal['stdio']
    formats: list[str]
    output_formats: list[str]
    profiles: list[str]
    review_profiles: list[str]
    layers: list[str]
    qgis: dict[str, Any]
    dwg_converter: dict[str, Any]
    g0: dict[str, Any]
    requires_local_model: Literal[False]
    gaps: list[str]


class Finding(Record):
    finding_id: str
    rule_id: str
    status: Literal['PASS', 'FAIL', 'NOT_APPLICABLE', 'UNVERIFIABLE', 'ERROR']
    severity: Literal['INFO', 'WARNING', 'ERROR', 'CRITICAL']
    summary: str
    feature_refs: list[str]
    evidence: list[dict[str, Any]]


class FindingsPage(Record):
    items: list[Finding]
    total: int
    offset: int
    next_offset: int | None
    metrics: dict[str, Any]
    trust: Literal['source_content']


class FeatureEvidence(Record):
    conversion_job_id: str
    layer: str
    feature_id: int
    properties: dict[str, Any]
    geometry: dict[str, Any] | None
    crs: str | None
    artifact_sha256: str
    trust: Literal['source_content']
    related_review_resources: list[str]


class TermMatches(Record):
    registry_version: str
    status: Literal['REVIEW_REQUIRED']
    source_verified: Literal[False]
    formal_output_modified: Literal[False]
    items: list[dict[str, Any]]
    limitations: list[str]


class ReviewPlan(Record):
    schema_version: Literal['fiberweave-review-plan-1']
    status: Literal['BLOCKED', 'REVIEW_REQUIRED', 'NO_ACTIONABLE_FINDINGS']
    plan_sha256: str
    binding: dict[str, Any]
    trust: Literal['source_content']
    engineering_approval: Literal[False]
    formal_output_modified: Literal[False]
    metrics: dict[str, Any]
    total: int
    offset: int
    next_offset: int | None
    items: list[dict[str, Any]]
    workflow: list[str]
    limitations: list[str]


class SourceEvidence(Record):
    conversion_job_id: str
    source_sha256: str
    dxf_sha256: str
    kind: str
    items: list[dict[str, Any]]
    total: int
    offset: int
    next_offset: int | None
    trust: Literal['source_content']


DATA_MODELS = {'get_capabilities': Capabilities, 'inspect_drawing': JobRecord,
    'start_conversion': JobRecord, 'get_job': JobRecord, 'cancel_job': JobRecord,
    'read_artifact': ArtifactPage, 'run_review': JobRecord,
    'get_review_findings': FindingsPage, 'get_feature_evidence': FeatureEvidence,
    'match_terms': TermMatches, 'get_review_plan': ReviewPlan, 'get_source_evidence': SourceEvidence}
RESPONSES = {f'cad2gis_{name}': create_model(f'{name}_response',
    contract_version=(Literal['1.0'], ...), ok=(bool, ...), data=(model | None, ...),
    error=(ErrorRecord | None, ...), job_id=(str | None, None)) for name, model in DATA_MODELS.items()}
