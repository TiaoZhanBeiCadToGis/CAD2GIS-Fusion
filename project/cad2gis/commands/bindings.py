"""Deterministic identities scoped to an explicitly assigned project/dataset.

Native IDs must come from the source's stable identity or an explicit migration
map. Business CODE, geometry, file paths and content hashes are not native IDs.
The reverse index is local to this reader; resolving the same key reconstructs
the same UUID after reopening without writing anything to the source.
"""

import json
from dataclasses import dataclass
from uuid import UUID

from cad2gis.scene.models import SourceIdentity, stable_uuid


@dataclass(frozen=True)
class IdentityBinding:
    kind: str
    native_id: str
    scope: str


class IdentityBindings:
    def __init__(self, project_uuid: UUID, dataset_id: str):
        if not isinstance(project_uuid, UUID):
            raise TypeError("project_uuid must be an assigned UUID")
        self._text(dataset_id)
        self.project_uuid = project_uuid
        self.dataset_id = dataset_id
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
        result = stable_uuid(self.identity(kind, native_id, scope=scope))
        self._reverse[result] = IdentityBinding(kind, native_id, scope)
        return result

    def lookup(self, object_uuid: UUID) -> IdentityBinding:
        return self._reverse[object_uuid]
