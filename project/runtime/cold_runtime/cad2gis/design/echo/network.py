"""Trusted local corridor reviews, separate from the frozen command protocol."""

from dataclasses import dataclass
from itertools import pairwise
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictFloat, StrictInt
from pyproj import CRS, Transformer

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, EngineeringPackage, Geometry, Text, fingerprint

from .indoor_models import IndoorRules
from .models import Cost, Specification
from .network_sections import nonoverlapping_sections, source_section


class NetworkLine(WireModel):
    line_id: Text
    feature_uuid: UUID | None = None
    feature_sha256: Digest | None = None
    node_keys: list[Text] = Field(min_length=2, max_length=10000)
    topology_ref: Text
    mode: Literal["NEW_BUILD", "REUSE", "CONNECTOR"]
    allowed: StrictBool
    geometry: Geometry | None = None
    capacity_units: StrictInt | None = Field(default=None, ge=0, le=1000000)
    capacity_unit: Text | None = None
    capacity_evidence_ref: Text | None = None
    reuse_cost_per_m: Cost | None = None
    source_interval: tuple[StrictFloat, StrictFloat] | None = None
    usage: Literal['TRUNK', 'BUILDING_LEAD', 'ROOT_ACCESS'] = 'TRUNK'


class DedicatedAccess(WireModel):
    demand_uuid: UUID
    site_node: Text
    geometry: Geometry
    evidence_ref: Text
    dedicated: StrictBool


class PhysicalAccessRules(WireModel):
    max_lead_m: StrictFloat = Field(gt=0, le=1000, allow_inf_nan=False)
    service_unit: Text
    provenance_ref: Text
    authority: Literal['RESEARCH_ASSUMPTION'] = 'RESEARCH_ASSUMPTION'
    site_specifications: list[Specification] = Field(min_length=1, max_length=16)
    branch_specifications: list[Specification] = Field(min_length=1, max_length=16)
    extra_obstacles: list[Geometry] = Field(default_factory=list, max_length=1024)
    indoor: IndoorRules | None = None


class NetworkReview(WireModel):
    policy_ref: Text
    project_uuid: UUID
    scene_uuid: UUID
    project_crs: Text
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    approved: StrictBool
    approved_by: Text
    review_ref: Text
    scope_reason: Text
    permission_status: Literal["RESEARCH_ASSUMPTION", "SOURCE_CONFIRMED"] = "RESEARCH_ASSUMPTION"
    permission_evidence_ref: Text | None = None
    source_digests: dict[UUID, Digest] = Field(default_factory=dict)
    root_node: Text
    site_nodes: list[Text] = Field(min_length=1, max_length=128)
    lines: list[NetworkLine] = Field(min_length=1, max_length=4096)
    access: list[DedicatedAccess] = Field(min_length=1, max_length=16384)
    physical_access: PhysicalAccessRules | None = None


class ReviewedPath(WireModel):
    geometry: Geometry
    source_feature_uuids: list[UUID] = Field(default_factory=list)
    review_ref: Text
    evidence_refs: list[Text]
    mode: Literal["NEW_BUILD", "REUSE", "CONNECTOR", "DEDICATED_ACCESS"]
    capacity_units: StrictInt | None = None
    capacity_unit: Text | None = None
    capacity_evidence_ref: Text | None = None
    usage: Literal['TRUNK', 'BUILDING_LEAD', 'ROOT_ACCESS'] = 'TRUNK'


@dataclass(frozen=True)
class NetworkEdge:
    corridor_id: str
    line_id: str
    from_node: str
    to_node: str
    geometry: Geometry
    length_m: float
    mode: str
    source_uuid: UUID | None
    capacity_units: int | None
    capacity_unit: str | None
    capacity_evidence_ref: str | None
    reuse_cost_per_m: float | None
    topology_ref: str
    usage: str


@dataclass(frozen=True)
class CompiledNetwork:
    points: dict[str, Geometry]
    edges: list[NetworkEdge]
    review_digest: str


def metric_transform(source, metric):
    crs = CRS.from_user_input(metric)
    if (not crs.is_projected or len(crs.axis_info) < 2
            or any(a.unit_conversion_factor != 1 for a in crs.axis_info[:2])):
        raise ValueError("ECHO_METRIC_CRS_REQUIRED")
    return Transformer.from_crs(CRS.from_user_input(source), crs, always_xy=True)


def line_length(geometry, transform):
    import math

    if geometry.type != "LineString" or any(len(p) != 2 for p in geometry.coordinates):
        raise ValueError("ECHO_NETWORK_2D_LINE_REQUIRED")
    points = [transform.transform(*p, errcheck=True) for p in geometry.coordinates]
    if not all(math.isfinite(n) for p in points for n in p):
        raise ValueError("ECHO_NETWORK_GEOMETRY_INVALID")
    return sum(math.dist(a, b) for a, b in pairwise(points))


def _hidden(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).strip().upper() == "BPE_CODE" and child is not None and str(child).strip():
                raise ValueError("ECHO_HIDDEN_ASSIGNMENT")
            _hidden(child)
    elif isinstance(value, list):
        for child in value:
            _hidden(child)


def _line_geometry(line, contexts, objects, sources, pins, source_crs):
    if line.mode != "REUSE" and any(x is not None for x in (
        line.capacity_units, line.capacity_unit, line.capacity_evidence_ref, line.reuse_cost_per_m
    )):
        raise ValueError("ECHO_NETWORK_REUSE_CAPACITY_ON_NEW_BUILD")
    if line.mode == "CONNECTOR":
        if (line.feature_uuid is not None or line.feature_sha256 is not None
                or line.geometry is None or line.source_interval is not None):
            raise ValueError("ECHO_NETWORK_CONNECTOR_REVIEW_REQUIRED")
        return line.geometry
    feature = (objects if line.mode == "REUSE" else contexts).get(line.feature_uuid)
    if feature is None or fingerprint(feature) != line.feature_sha256:
        raise ValueError("ECHO_NETWORK_SOURCE_CHANGED")
    _hidden(feature.properties)
    if line.geometry is not None:
        raise ValueError("ECHO_NETWORK_SOURCE_GEOMETRY_OVERRIDE")
    if line.mode == "REUSE":
        if feature.state != "FACT" or feature.object_type not in {"INFRASTRUCTURE", "CABLE"}:
            raise ValueError("ECHO_NETWORK_FACT_RESOURCE_REQUIRED")
        if line.allowed and (line.capacity_units is None or line.capacity_unit is None
                             or line.capacity_evidence_ref is None or line.reuse_cost_per_m is None):
            raise ValueError("ECHO_NETWORK_CAPACITY_REQUIRED")
    else:
        if feature.role != "roads" or feature.stage != "NORMALIZED":
            raise ValueError("ECHO_NETWORK_NORMALIZED_ROAD_REQUIRED")
        if feature.source_uuid not in pins or feature.source_uuid not in sources:
            raise ValueError("ECHO_NETWORK_SOURCE_CHANGED")
        if not feature.crs or CRS.from_user_input(feature.crs) != CRS.from_user_input(source_crs):
            raise ValueError("ECHO_NETWORK_CRS_MISMATCH")
    if feature.geometry is None:
        raise ValueError("ECHO_NETWORK_GEOMETRY_REQUIRED")
    return source_section(feature.geometry, line.source_interval)


def prepare_network(package, review, *, metric_crs=None):
    """Validate pinned sources before a finite scope is compiled or proposed."""
    from shapely.geometry import shape

    from .local_geometry import lead_blocked, obstacle_parts
    package = EngineeringPackage.model_validate(package.to_record())
    review = NetworkReview.model_validate(review.to_record())
    manifest = package.manifest
    if not review.approved:
        raise ValueError("ECHO_NETWORK_REVIEW_REQUIRED")
    if review.permission_status == "SOURCE_CONFIRMED" and review.permission_evidence_ref is None:
        raise ValueError("ECHO_NETWORK_PERMISSION_EVIDENCE_REQUIRED")
    if (review.project_uuid != manifest.project_uuid or review.scene_uuid != manifest.scene_uuid
            or review.sample_kind != manifest.sample_kind):
        raise ValueError("ECHO_NETWORK_CONTEXT_MISMATCH")
    if not manifest.crs_confirmed or manifest.project_crs is None:
        raise ValueError("ECHO_CRS_REQUIRED")
    if CRS.from_user_input(review.project_crs) != CRS.from_user_input(manifest.project_crs):
        raise ValueError("ECHO_NETWORK_CRS_MISMATCH")
    transform = metric_transform(manifest.project_crs, metric_crs or manifest.project_crs)
    sources = {s.source_uuid: s.sha256 for s in manifest.sources}
    if any(sources.get(key) != value for key, value in review.source_digests.items()):
        raise ValueError("ECHO_NETWORK_SOURCE_CHANGED")
    if len({x.line_id for x in review.lines}) != len(review.lines):
        raise ValueError("ECHO_NETWORK_DUPLICATE_LINE")
    if len(set(review.site_nodes)) != len(review.site_nodes) or review.root_node in review.site_nodes:
        raise ValueError("ECHO_NETWORK_SITE_IDENTITIES_INVALID")
    contexts = {x.fw_uuid: x for x in package.context}
    objects = {x.fw_uuid: x for x in package.objects}
    nonoverlapping_sections(review.lines, {
        x.fw_uuid: len(x.geometry.coordinates)
        for x in [*package.context, *package.objects] if x.geometry is not None
    })
    prepared = []
    barriers = (obstacle_parts(package, [shape(x.to_record()) for x in review.physical_access.extra_obstacles])
                if review.physical_access else [])
    active = [x for x in review.lines if x.allowed and not (x.mode == 'REUSE' and x.capacity_units == 0)]
    source_nodes = {n for x in active if x.mode != 'CONNECTOR' for n in x.node_keys}
    # A wholly synthetic research star may use the explicitly bounded root entry
    # as its common attachment. Real source-backed modes must attach to sources.
    attachments = source_nodes or {n for x in active if x.mode == 'CONNECTOR'
        and review.root_node in (x.node_keys[0], x.node_keys[-1])
        for n in (x.node_keys[0], x.node_keys[-1]) if n != review.root_node}
    for line in review.lines:
        geometry = _line_geometry(line, contexts, objects, sources, review.source_digests, manifest.project_crs)
        if len(line.node_keys) != len(geometry.coordinates) or geometry.type != "LineString":
            raise ValueError("ECHO_NETWORK_NODE_GEOMETRY_MISMATCH")
        length = line_length(geometry, transform)
        if length <= 0:
            raise ValueError("ECHO_NETWORK_ZERO_LENGTH")
        terminal_ends = {line.node_keys[0], line.node_keys[-1]} & set(review.site_nodes)
        root_ends = {line.node_keys[0], line.node_keys[-1]} & {review.root_node}
        if review.physical_access and line.mode == 'CONNECTOR':
            endpoints = {line.node_keys[0], line.node_keys[-1]}
            targets = terminal_ends | root_ends
            if (len(targets) != 1 or not (endpoints - targets) <= attachments
                    or any(n in other.node_keys for n in line.node_keys[1:-1]
                           for other in active if other.line_id != line.line_id)):
                raise ValueError('ECHO_LOCAL_CONNECTOR_ATTACHMENT_REQUIRED')
        if review.physical_access and (line.usage in {'BUILDING_LEAD','ROOT_ACCESS'}
                or line.mode == 'CONNECTOR'):
            if length > review.physical_access.max_lead_m:
                raise ValueError('ECHO_LOCAL_LEAD_LIMIT')
            target_ends = root_ends if line.usage == 'ROOT_ACCESS' or (root_ends and not terminal_ends) else terminal_ends
            if not target_ends:
                raise ValueError('ECHO_LOCAL_LEAD_TARGET_REQUIRED')
            targets = [geometry.coordinates[i] for i in (0, -1) if line.node_keys[i] in target_ends]
            if lead_blocked(geometry.coordinates, targets, barriers):
                raise ValueError('ECHO_LOCAL_OBSTACLE_BLOCKS_LEAD')
            line = line.model_copy(update={'usage': 'ROOT_ACCESS' if root_ends else 'BUILDING_LEAD'})
        prepared.append((line, geometry))
    if sum(len(g.coordinates) for _, g in prepared) > 131072:
        raise ValueError("ECHO_NETWORK_INPUT_LIMIT")
    return review, prepared, transform


def compile_network(package, review, *, metric_crs=None):
    """Use reviewed node identities; never infer connectivity from intersections."""
    from .network_graph import compress_lines

    review, prepared, transform = prepare_network(package, review, metric_crs=metric_crs)
    return compress_lines(prepared, review, transform)
