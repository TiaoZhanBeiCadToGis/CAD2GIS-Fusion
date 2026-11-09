"""Negotiated current-network previews; separate from product release versions."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, model_validator

from cad2gis.scene.models import Digest, Revision, Text
from cad2gis.topology.issue_models import CapacityCheck, ZpmCheck
from cad2gis.topology.trace_models import TraceOptions, TraceReport

from . import v1_3
from .models import WireModel
from .schema import portable_schema


class CommandRequestV1_4(v1_3.CommandRequestV1_3):
    contract_version: Literal["1.4"] = "1.4"


class CommandPreviewV1_4(v1_3.CommandPreviewV1_3):
    contract_version: Literal["1.4"] = "1.4"


class CommandResultV1_4(v1_3.CommandResultV1_3):
    contract_version: Literal["1.4"] = "1.4"
    preview: CommandPreviewV1_4 | None = None


class CommandDescriptorV1_4(v1_3.CommandDescriptorV1_3):
    contract_version: Literal["1.4"] = "1.4"


class CommandExecutionV1_4(v1_3.CommandExecutionV1_3):
    contract_version: Literal["1.4"] = "1.4"
    request: CommandRequestV1_4


class NetworkParameters(WireModel):
    policy_ref: Text
    automation_level: Literal["L0"] = "L0"
    timeout_seconds: StrictInt = Field(default=120, ge=1, le=1800)


class NetworkTraceParameters(TraceOptions):
    policy_ref: Text


class NetworkIssueSummary(WireModel):
    fw_uuid: UUID
    rule_id: Text
    severity: Literal["INFO", "WARNING", "ERROR", "BLOCKER"]
    object_uuids: list[UUID]
    evidence_uuids: list[UUID]
    blocks_publication: StrictBool
    message_key: Text


class L0CandidateSummary(WireModel):
    candidate_uuid: UUID
    from_uuid: UUID
    to_uuid: UUID
    relation_type: Text
    state: Literal["CANDIDATE"] = "CANDIDATE"
    automation_level: Literal["L0"] = "L0"
    endpoint_field: Text
    evidence_uuids: list[UUID]
    rule_version: Text
    source_fingerprint: Digest
    requires_human_review: StrictBool = True

    @model_validator(mode="after")
    def unapplied(self):
        if not self.requires_human_review:
            raise ValueError("L0 preview always requires later human review")
        return self


class NetworkPreviewData(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    business_digest: Digest
    network_fingerprint: Digest
    inventory_fingerprint: Digest
    policy_digest: Digest
    object_count: Revision
    confirmed_relation_count: Revision
    optical_component_count: Revision
    carrier_component_count: Revision
    issue_count: Revision
    l0_candidate_count: Revision
    capacity_check_count: Revision
    zpm_check_count: Revision
    issues: list[NetworkIssueSummary] = Field(max_length=100)
    l0_candidates: list[L0CandidateSummary] = Field(max_length=100)
    capacity_checks: list[CapacityCheck] = Field(max_length=100)
    zpm_checks: list[ZpmCheck] = Field(max_length=100)
    has_more: StrictBool
    missing_items: list[Text]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"

    @model_validator(mode="after")
    def counts(self):
        pairs = (
            (self.issues, self.issue_count),
            (self.l0_candidates, self.l0_candidate_count),
            (self.capacity_checks, self.capacity_check_count),
            (self.zpm_checks, self.zpm_check_count),
        )
        if any(len(rows) > total for rows, total in pairs) or self.has_more != any(
            len(rows) < total for rows, total in pairs
        ):
            raise ValueError("preview row counts/truncation differ")
        return self


NETWORK_COMMANDS = frozenset({"topology.assemble_preview", "gap.generate_candidates"})
PARAMETER_MODELS = {
    **v1_3.PARAMETER_MODELS,
    **{key: NetworkParameters for key in NETWORK_COMMANDS},
    "trace.run": NetworkTraceParameters,
}
READ_PAYLOADS = {**v1_3.READ_PAYLOADS, "trace.run": TraceReport}
PREVIEW_PAYLOADS = {
    **v1_3.PREVIEW_PAYLOADS,
    **{key: NetworkPreviewData for key in NETWORK_COMMANDS},
}


def descriptors():
    result = []
    for row in v1_3.descriptors():
        record = row.to_record()
        record["contract_version"] = "1.4"
        if row.command_id in NETWORK_COMMANDS:
            record.update(
                parameters_schema=portable_schema(
                    NetworkParameters.model_json_schema()
                ),
                result_data_schema=portable_schema(
                    NetworkPreviewData.model_json_schema()
                ),
            )
        if row.command_id == "trace.run":
            record.update(
                parameters_schema=portable_schema(
                    NetworkTraceParameters.model_json_schema()
                ),
                result_data_schema=portable_schema(TraceReport.model_json_schema()),
            )
        result.append(CommandDescriptorV1_4.model_validate(record))
    return result
