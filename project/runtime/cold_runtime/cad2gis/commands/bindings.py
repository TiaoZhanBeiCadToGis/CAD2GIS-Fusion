"""Deterministic identities scoped to an explicitly assigned project/dataset.

Native IDs must come from the source's stable identity or an explicit migration
map. Business CODE, geometry, file paths and content hashes are not native IDs.
The reverse index is local to this reader; resolving the same key reconstructs
the same UUID after reopening without writing anything to the source.
"""

import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from cad2gis.scene.models import SourceIdentity, stable_uuid

from .models import WireModel


@dataclass(frozen=True)
class IdentityBinding:
    kind: str
    native_id: str
    scope: str


class IdentityBindings:
    def __init__(self, project_uuid: UUID, dataset_id: str, *, scene_uuid: UUID | None = None):
        if not isinstance(project_uuid, UUID):
            raise TypeError("project_uuid must be an assigned UUID")
        self._text(dataset_id)
        if scene_uuid is not None and (not isinstance(scene_uuid, UUID) or scene_uuid == project_uuid):
            raise ValueError("scene_uuid must be a distinct assigned UUID")
        self.project_uuid = project_uuid
        self.dataset_id = dataset_id
        self.scene_uuid = scene_uuid
        self._reverse: dict[UUID, IdentityBinding] = {}

    @staticmethod
    def _text(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("identity components must be non-empty text")

    def identity(self, kind: str, native_id: str, *, scope: str = "") -> SourceIdentity:
        self._text(kind)
        self._text(native_id)
        if not isinstance(scope, str):
            raise TypeError("scope must be text")
        return SourceIdentity(
            provider="fiberweave.g1",
            dataset_id=json.dumps(
                [str(self.project_uuid), self.dataset_id], separators=(",", ":")
            ),
            native_id=json.dumps(
                [kind, scope, native_id], ensure_ascii=False, separators=(",", ":")
            ),
        )

    def resolve(self, kind: str, native_id: str, *, scope: str = "") -> UUID:
        identity = self.identity(kind, native_id, scope=scope)
        # A trusted project may already have a scene before any native survey
        # exists. Its assigned scene identity survives later source/generation
        # IDs; engineering object identities retain the original dataset keys.
        if kind == "scene" and self.scene_uuid is not None:
            if scope:
                raise ValueError("assigned project scene cannot have a local scope")
            result = self.scene_uuid
        else:
            result = stable_uuid(identity)
        self._reverse[result] = IdentityBinding(kind, native_id, scope)
        return result

    def lookup(self, object_uuid: UUID) -> IdentityBinding:
        return self._reverse[object_uuid]


class TopologyIdentityEntry(WireModel):
    kind: str = Field(min_length=1, pattern=r"\S")
    locator: str = Field(min_length=1, pattern=r"\S")
    native_id: str = Field(min_length=1, pattern=r"\S")
    object_type: str = Field(min_length=1, pattern=r"\S")


class TopologyIdentityMap(WireModel):
    """Caller-persisted identities; source CODE is only a lookup locator.

    Import/rename workflows maintain this map explicitly. Reading never assigns
    IDs, edits a mapping file, or treats a CODE-derived fibre ID as permanent.
    """

    schema_version: Literal["1.0"] = "1.0"
    project_uuid: UUID
    dataset_id: str = Field(min_length=1, pattern=r"\S")
    input_role: Literal["PUBLIC_INPUT", "EXISTING_NETWORK_REVIEW"] = (
        "EXISTING_NETWORK_REVIEW"
    )
    entries: list[TopologyIdentityEntry]

    @model_validator(mode="after")
    def unique_identities(self):
        if self.schema_version != "1.0":
            raise ValueError("unsupported identity map version")
        locators = [(x.kind, x.locator) for x in self.entries]
        identities = [(x.object_type, x.native_id) for x in self.entries]
        if len(set(locators)) != len(locators) or len(set(identities)) != len(
            identities
        ):
            raise ValueError("duplicate topology locator or identity")
        return self
