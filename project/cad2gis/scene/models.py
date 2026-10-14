"""G0 exchange records. Unknown domain content is preserved, never inferred.

These are interchange models, not a second design/review state machine.
"""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import (
    BaseModel, ConfigDict, Field, JsonValue, StrictBool, StrictInt, StrictStr,
    field_validator, model_validator,
)

CONTRACT_VERSION = "1.0"
EIGHT_LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")
OBJECT_STATES = ("FACT", "DERIVED", "CANDIDATE", "APPROVED_DRAFT", "UNKNOWN")
EVIDENCE_GRADES = ("SOURCE_STRUCTURED", "OWN_TEXT", "UNIQUE_NEARBY_TEXT", "SOURCE_LAYER",
                   "DRAWING_LEGEND", "SCHEMATIC", "GEOMETRY", "UNKNOWN")
Text = Annotated[StrictStr, Field(min_length=1, pattern=r"\S")]
Revision = Annotated[StrictInt, Field(ge=0)]
Digest = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
VersionText = Annotated[StrictStr, Field(pattern=r"^1\.[0-9]+(?:\.[0-9]+)*$")]


class ExchangeModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, allow_inf_nan=False)

    def to_record(self):
        return self.model_dump(mode="json", by_alias=True)

    @model_validator(mode="before")
    @classmethod
    def json_only(cls, value):
        # Reject non-finite numbers even in unknown fields and opaque metadata.
        def check(item):
            if isinstance(item, float) and (item != item or item in (float("inf"), -float("inf"))):
                raise ValueError("non-finite JSON number")
            if isinstance(item, dict):
                for child in item.values():
                    check(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    check(child)
        check(value)
        return value


class VersionSet(ExchangeModel):
    format: VersionText = "1.0"
    schema_version: VersionText = Field(default="1.0", alias="schema")
    ruleset: Text
    evidence_model: VersionText = "1.0"
    producer: Text
    source_profile: Text

    @field_validator("format", "schema_version", "evidence_model", mode="before")
    @classmethod
    def supported_major(cls, value):
        parts = value.split(".") if isinstance(value, str) else []
        if len(parts) < 2 or not all(p.isdigit() for p in parts) or parts[0] != "1":
            raise ValueError("unsupported or invalid major version")
        return value


class SourceIdentity(ExchangeModel):
    provider: Text
    dataset_id: Text
    native_id: Text


def stable_uuid(source: SourceIdentity) -> UUID:
    """An immutable dataset identity must be assigned before importing its rows."""
    key = json.dumps([source.provider, source.dataset_id, source.native_id],
                     ensure_ascii=False, separators=(",", ":"))
    return uuid5(UUID("7dd491a1-a5be-5f4d-9cab-dd7e9aca12a0"), key)


def fingerprint(value: BaseModel | dict | list) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json", by_alias=True)
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _geometry_schema(schema):
    point = {"type": "array", "minItems": 2, "maxItems": 3, "items": {"type": "number"}}
    def array(items, minimum):
        return {"type": "array", "minItems": minimum, "items": items}
    line = array(point, 2)
    polygon = array(array(point, 4), 1)
    shapes = {"Point": point, "MultiPoint": array(point, 1), "LineString": line,
              "MultiLineString": array(line, 1), "Polygon": polygon, "MultiPolygon": array(polygon, 1)}
    schema["allOf"] = [{"if": {"properties": {"type": {"const": kind}}},
                        "then": {"properties": {"coordinates": shape}}} for kind, shape in shapes.items()]


class Geometry(ExchangeModel):
    model_config = ConfigDict(json_schema_extra=_geometry_schema)
    type: Literal["Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"]
    coordinates: list[JsonValue]

    @model_validator(mode="after")
    def coordinate_shape(self):
        def point(value):
            return (isinstance(value, list) and len(value) in (2, 3)
                    and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in value))
        def line(value, minimum=2):
            return isinstance(value, list) and len(value) >= minimum and all(point(p) for p in value)
        def polygon(value):
            return (isinstance(value, list) and bool(value)
                    and all(line(r, 4) and r[0] == r[-1] for r in value))
        value = self.coordinates
        valid = {
            "Point": lambda: point(value),
            "MultiPoint": lambda: line(value, 1),
            "LineString": lambda: line(value),
            "MultiLineString": lambda: bool(value) and all(line(v) for v in value),
            "Polygon": lambda: polygon(value),
            "MultiPolygon": lambda: bool(value) and all(polygon(v) for v in value),
        }[self.type]()
        if not valid:
            raise ValueError("invalid GeoJSON coordinate shape")
        return self


class SourceRecord(ExchangeModel):
    source_uuid: UUID
    identity: SourceIdentity
    sha256: Digest
    license: Text
    captured_at: Text
    source_crs: Text | None = None
    project_crs: Text | None = None
    query: StrictStr | None = None
    server: StrictStr | None = None
    object_count: Revision = 0
    transformation: StrictStr | None = None
    confirmed: StrictBool = False


class AdminAreaRecord(ExchangeModel):
    fw_uuid: UUID
    source_uuid: UUID
    official_code: StrictStr | None = None
    level: Revision | None = None
    original_name: Text
    localized_names: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    confidence: Annotated[float | None, Field(ge=0, le=1)] = None
    confirmed: StrictBool = False
    geometry: Geometry | None = None


class SceneManifest(ExchangeModel):
    scene_uuid: UUID
    project_uuid: UUID
    versions: VersionSet
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    project_crs: Text | None
    crs_confirmed: StrictBool = False
    aoi: Geometry | None = None
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    frozen: StrictBool = False
    sources: list[SourceRecord] = Field(default_factory=list)
    admin_areas: list[AdminAreaRecord] = Field(default_factory=list)
    capabilities: dict[StrictStr, Literal["READ", "WRITE", "VALIDATE", "PASSTHROUGH_ONLY", "UNSUPPORTED"]] = Field(default_factory=dict)
    missing_items: list[Text] = Field(default_factory=list)
    artifacts: dict[StrictStr, StrictStr] = Field(default_factory=dict)

    @model_validator(mode="after")
    def confirmed_crs(self):
        if self.crs_confirmed and self.project_crs is None:
            raise ValueError("confirmed CRS requires project_crs")
        ids = [s.source_uuid for s in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate source UUID")
        area_ids = [area.fw_uuid for area in self.admin_areas]
        if len(area_ids) != len(set(area_ids)):
            raise ValueError("duplicate administrative area UUID")
        if any(area.source_uuid not in ids for area in self.admin_areas):
            raise ValueError("dangling administrative area source UUID")
        return self


class EngineeringObject(ExchangeModel):
    fw_uuid: UUID
    object_type: Text
    state: Text
    code: StrictStr | None = None
    display_name: StrictStr | None = None
    source_identity: SourceIdentity | None = None
    derived_from_uuid: UUID | None = None
    geometry: Geometry | None = None
    properties: dict[StrictStr, JsonValue] = Field(default_factory=dict)
    evidence_uuids: list[UUID] = Field(default_factory=list)


class ContextFeature(ExchangeModel):
    fw_uuid: UUID
    source_uuid: UUID
    native_id: Text
    role: Literal["roads", "buildings", "admin"]
    stage: Literal["RAW", "NORMALIZED"]
    geometry: Geometry | None = None
    crs: Text | None = None
    properties: dict[StrictStr, JsonValue] = Field(default_factory=dict)
    normalization_rule: StrictStr | None = None


class PlanningCandidate(ExchangeModel):
    fw_uuid: UUID
    kind: Literal["ROUTE", "PREMISE"]
    source_context_uuids: list[UUID]
    state: Literal["CANDIDATE"] = "CANDIDATE"
    geometry: Geometry | None = None
    properties: dict[StrictStr, JsonValue] = Field(default_factory=dict)


class TopologyRelation(ExchangeModel):
    fw_uuid: UUID
    from_uuid: UUID
    to_uuid: UUID
    relation_type: Text
    state: Text
    evidence_uuids: list[UUID] = Field(default_factory=list)


class CarrierRelation(ExchangeModel):
    fw_uuid: UUID
    cable_uuid: UUID
    route_segment_uuid: UUID
    corridor_uuid: UUID
    evidence_uuids: list[UUID] = Field(default_factory=list)


class PortRecord(ExchangeModel):
    fw_uuid: UUID
    owner_uuid: UUID
    port_index: Annotated[StrictInt, Field(ge=1)]
    state: Text = "UNKNOWN"


class FibreRecord(ExchangeModel):
    fw_uuid: UUID
    cable_uuid: UUID
    tube_index: Annotated[StrictInt, Field(ge=1)]
    fibre_index: Annotated[StrictInt, Field(ge=1)]
    state: Text = "UNKNOWN"


class SpliceRecord(ExchangeModel):
    fw_uuid: UUID
    at_object_uuid: UUID
    from_fibre_uuid: UUID
    to_fibre_uuid: UUID | None = None
    state: Text = "UNKNOWN"
    evidence_uuids: list[UUID] = Field(default_factory=list)


class EvidenceRecord(ExchangeModel):
    fw_uuid: UUID
    object_uuid: UUID
    source_uuid: UUID
    source_entity_id: Text
    field_name: Text
    raw_value: JsonValue = None
    normalized_value: JsonValue = None
    grade: Text
    confidence: Annotated[float | None, Field(ge=0, le=1)] = None
    rule_id: Text
    rule_version: Text
    confirmed: StrictBool = False


class IssueRecord(ExchangeModel):
    fw_uuid: UUID
    rule_id: Text
    severity: Literal["INFO", "WARNING", "ERROR", "BLOCKER"]
    object_uuids: list[UUID] = Field(default_factory=list)
    evidence_uuids: list[UUID] = Field(default_factory=list)
    blocks_publication: StrictBool
    message_key: Text
    map_geometry: Geometry | None = None
    suggested_command: StrictStr | None = None


class ReviewRecord(ExchangeModel):
    fw_uuid: UUID
    candidate_uuid: UUID
    action: Text
    actor_id: Text
    reason: Text
    revision_before: Revision
    revision_after: Revision
    receipt_uuid: UUID


class EngineeringPackage(ExchangeModel):
    manifest: SceneManifest
    revision: Revision = 0
    objects: list[EngineeringObject] = Field(default_factory=list)
    context: list[ContextFeature] = Field(default_factory=list)
    planning: list[PlanningCandidate] = Field(default_factory=list)
    topology: list[TopologyRelation] = Field(default_factory=list)
    carriers: list[CarrierRelation] = Field(default_factory=list)
    ports: list[PortRecord] = Field(default_factory=list)
    fibres: list[FibreRecord] = Field(default_factory=list)
    splices: list[SpliceRecord] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    issues: list[IssueRecord] = Field(default_factory=list)
    reviews: list[ReviewRecord] = Field(default_factory=list)
    # Receipt envelopes live in commands.models to avoid a circular dependency.
    receipt_uuids: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def references(self):
        tables = [self.objects, self.context, self.planning, self.topology, self.carriers,
                  self.ports, self.fibres, self.splices, self.evidence, self.issues, self.reviews]
        all_ids = [row.fw_uuid for rows in tables for row in rows]
        all_ids.extend(area.fw_uuid for area in self.manifest.admin_areas)
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("duplicate fw_uuid in package")
        objects = {x.fw_uuid for x in self.objects}
        object_types = {x.fw_uuid: x.object_type for x in self.objects}
        targets = {x.fw_uuid for rows in tables[:8] for x in rows} | {a.fw_uuid for a in self.manifest.admin_areas}
        sources = {x.source_uuid for x in self.manifest.sources}
        contexts = {x.fw_uuid for x in self.context}
        evidence = {x.fw_uuid for x in self.evidence}
        fibres = {x.fw_uuid for x in self.fibres}
        def require(ref, pool):
            if ref is not None and ref not in pool:
                raise ValueError(f"dangling UUID reference: {ref}")
        def require_type(ref, expected):
            require(ref, objects)
            actual = object_types[ref]
            # Future object types are preserved; known contradictory types are errors.
            if actual in EIGHT_LAYERS and actual != expected:
                raise ValueError(f"typed reference requires {expected}, got {actual}")
        for row in self.context:
            require(row.source_uuid, sources)
        for row in self.planning:
            for ref in row.source_context_uuids:
                require(ref, contexts)
        for row in self.objects:
            require(row.derived_from_uuid, objects)
        for row in self.topology:
            require(row.from_uuid, objects)
            require(row.to_uuid, objects)
        for row in self.carriers:
            require_type(row.cable_uuid, "CABLE")
            require_type(row.route_segment_uuid, "INFRASTRUCTURE")
            require_type(row.corridor_uuid, "INFRASTRUCTURE")
        for row in self.ports:
            require(row.owner_uuid, objects)
        for row in self.fibres:
            require_type(row.cable_uuid, "CABLE")
        for row in self.splices:
            require(row.at_object_uuid, objects)
            require(row.from_fibre_uuid, fibres)
            require(row.to_fibre_uuid, fibres)
        for row in self.evidence:
            require(row.object_uuid, targets)
            require(row.source_uuid, sources)
        for row in self.issues:
            for ref in row.object_uuids:
                require(ref, targets)
        for row in self.reviews:
            require(row.candidate_uuid, objects)
            require(row.receipt_uuid, set(self.receipt_uuids))
        for rows in tables:
            for row in rows:
                for ref in getattr(row, "evidence_uuids", []):
                    require(ref, evidence)
        return self
