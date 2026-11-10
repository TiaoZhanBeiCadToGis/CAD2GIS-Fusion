"""Lightweight change intent and host policy, independent of runtime algorithms."""

from typing import Literal

from pydantic import Field, model_validator

from cad2gis.commands.models import Change, WireModel
from cad2gis.scene.models import Digest, Text

PROTECTED_PROPERTIES = {
    "raw_fields",
    "native_properties",
    "formal_properties",
    "normalized_fields",
    "native_record",
    "source_handle",
    "source_row_key",
    "source_cells",
    "source_geometry",
    "source_identity",
    "evidence_uuids",
    "state",
    "derived_from_uuid",
    "fw_uuid",
    "object_type",
    "review",
    "receipt",
}


class ChangePolicy(WireModel):
    policy_ref: Text
    editable_properties: list[Text] = Field(default_factory=list, max_length=128)
    relation_types: list[Text] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def allowed(self):
        names = [x.casefold() for x in self.editable_properties]
        if len(set(names)) != len(names) or len(set(self.relation_types)) != len(
            self.relation_types
        ):
            raise ValueError("duplicate change-policy entry")
        if any(
            not x.isidentifier() or len(x) > 64 or x.casefold() in PROTECTED_PROPERTIES
            for x in self.editable_properties
        ):
            raise ValueError("protected or invalid property name")
        return self

    def canonical_record(self):
        result = self.to_record()
        result["editable_properties"].sort()
        result["relation_types"].sort()
        return result


class ChangeSet(WireModel):
    version: Literal["1.0"] = "1.0"
    base_fingerprint: Digest
    changes: list[Change] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unambiguous(self):
        keys = [(x.target.fw_uuid, x.field.casefold()) for x in self.changes]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate target field")
        record_ids = {x.target.fw_uuid for x in self.changes if x.field == "$record"}
        if any(
            sum(x.target.fw_uuid == key for x in self.changes) != 1
            for key in record_ids
        ):
            raise ValueError("record lifecycle cannot be combined with field edits")
        return self

    def canonical_record(self):
        result = self.to_record()
        result["changes"].sort(
            key=lambda x: (x["target"]["fw_uuid"], x["field"], x["operation"])
        )
        return result
