"""Negotiated change-set/impact contract; older published contracts stay frozen."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, model_validator

from cad2gis.scene.models import Digest, Revision, Text
from cad2gis.topology.change_models import ChangeSet
from cad2gis.topology.impact_models import CandidateInvalidation

from . import v1_4
from .models import CommandReceipt, ValidationSummary, WireModel
from .registry import NoParameters
from .schema import portable_schema


class CommandRequestV1_5(v1_4.CommandRequestV1_4):
    contract_version: Literal["1.5"] = "1.5"


class CommandPreviewV1_5(v1_4.CommandPreviewV1_4):
    contract_version: Literal["1.5"] = "1.5"


class CommandReceiptV1_5(CommandReceipt):
    contract_version: Literal["1.5"] = "1.5"


class CommandResultV1_5(v1_4.CommandResultV1_4):
    contract_version: Literal["1.5"] = "1.5"
    preview: CommandPreviewV1_5 | None = None
    receipt: CommandReceiptV1_5 | None = None


class CommandDescriptorV1_5(v1_4.CommandDescriptorV1_4):
    contract_version: Literal["1.5"] = "1.5"


class CommandExecutionV1_5(v1_4.CommandExecutionV1_4):
    contract_version: Literal["1.5"] = "1.5"
    request: CommandRequestV1_5
    artifact_binding_sha256: Digest


class ImpactParameters(WireModel):
    policy_ref: Text
    changeset: ChangeSet
    timeout_seconds: StrictInt = Field(default=120, ge=1, le=1800)


class CapacityChangeSummary(WireModel):
    resource_uuid: UUID
    rule_id: Text
    before_status: Literal["PASS", "FAIL", "UNVERIFIABLE"] | None
    after_status: Literal["PASS", "FAIL", "UNVERIFIABLE"] | None
    before_known_demand: Revision | None
    after_known_demand: Revision | None


class ImpactPreviewData(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    business_digest: Digest
    changeset_digest: Digest
    report_fingerprint: Digest
    before_fingerprint: Digest
    assessed_after_fingerprint: Digest
    changed_object_count: Revision
    changed_relation_count: Revision
    before_premise_count: Revision
    after_premise_count: Revision
    spatial_premise_count: Revision
    capacity_change_count: Revision
    candidate_invalidation_count: Revision
    validation_issue_count: Revision
    changed_object_uuids: list[UUID] = Field(max_length=100)
    changed_relation_uuids: list[UUID] = Field(max_length=100)
    before_premise_uuids: list[UUID] = Field(max_length=100)
    after_premise_uuids: list[UUID] = Field(max_length=100)
    spatial_premise_uuids: list[UUID] = Field(max_length=100)
    capacity_changes: list[CapacityChangeSummary] = Field(max_length=100)
    candidate_invalidations: list[CandidateInvalidation] = Field(max_length=100)
    validation: ValidationSummary
    missing_items: list[Text]
    report_truncated: StrictBool
    has_more: StrictBool
    after_scope: Literal["PROPOSED_SCENARIO"] = "PROPOSED_SCENARIO"
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"

    @model_validator(mode="after")
    def counts(self):
        pairs = [
            (self.changed_object_uuids, self.changed_object_count),
            (self.changed_relation_uuids, self.changed_relation_count),
            (self.before_premise_uuids, self.before_premise_count),
            (self.after_premise_uuids, self.after_premise_count),
            (self.spatial_premise_uuids, self.spatial_premise_count),
            (self.capacity_changes, self.capacity_change_count),
            (self.candidate_invalidations, self.candidate_invalidation_count),
            (self.validation.issue_uuids, self.validation_issue_count),
        ]
        if any(len(x) > n for x, n in pairs) or self.has_more != any(
            len(x) < n for x, n in pairs
        ):
            raise ValueError("impact summary count mismatch")
        if len(self.validation.issue_uuids) > 100:
            raise ValueError("impact validation summary is too large")
        return self


class ReviewPreviewData(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    actual_command_id: Literal[
        "project.migrate_review", "review.apply_decision", "draft.freeze"
    ]
    project_revision: Revision
    diff_count: Revision = Field(le=100)
    requires_revalidation: StrictBool
    scope: Literal["LOGICAL_DRAFT"] = "LOGICAL_DRAFT"
    missing_items: list[Text]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


class ReviewExecutionData(WireModel):
    decision_id: Text | None = None
    native_revision_before: Revision | None = None
    native_revision_after: Revision | None = None
    native_option_key: Text | None = None
    requires_revalidation: StrictBool = False
    draft_version_id: Text | None = None
    content_digest: Digest | None = None
    legacy_base_event_count: Revision | None = None
    legacy_option_revisions: dict[Text, Revision] | None = None
    scope: Literal["LOGICAL_DRAFT"] = "LOGICAL_DRAFT"
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


REVIEW_COMMANDS = frozenset(
    {
        "project.migrate_review",
        "review.preview_decision",
        "review.apply_decision",
        "draft.freeze",
    }
)
EXECUTION_PAYLOADS = {
    key: ReviewExecutionData
    for key in REVIEW_COMMANDS
    if key != "review.preview_decision"
}
PARAMETER_MODELS = {
    **v1_4.PARAMETER_MODELS,
    "design.preview_impact": ImpactParameters,
    "project.migrate_review": NoParameters,
}
READ_PAYLOADS = {**v1_4.READ_PAYLOADS}
PREVIEW_PAYLOADS = {
    **v1_4.PREVIEW_PAYLOADS,
    "design.preview_impact": ImpactPreviewData,
    **{key: ReviewPreviewData for key in REVIEW_COMMANDS},
}


def descriptors():
    result = []
    for row in v1_4.descriptors():
        record = row.to_record()
        record["contract_version"] = "1.5"
        if row.command_id in PREVIEW_PAYLOADS:
            record.update(
                parameters_schema=portable_schema(
                    PARAMETER_MODELS[row.command_id].model_json_schema()
                ),
                result_data_schema=portable_schema(
                    PREVIEW_PAYLOADS[row.command_id].model_json_schema()
                ),
            )
        if row.command_id in EXECUTION_PAYLOADS:
            record["execution_data_schema"] = portable_schema(
                ReviewExecutionData.model_json_schema()
            )
        result.append(CommandDescriptorV1_5.model_validate(record))
    result.append(
        CommandDescriptorV1_5(
            command_id="project.migrate_review",
            label_key="command.project.migrate_review",
            risk="WRITE",
            agent_exposure="NONE",
            capability="review.migrate",
            requires_crs=False,
            parameters_schema=portable_schema(NoParameters.model_json_schema()),
            result_data_schema=portable_schema(ReviewPreviewData.model_json_schema()),
            execution_data_schema=portable_schema(
                ReviewExecutionData.model_json_schema()
            ),
        )
    )
    return result
