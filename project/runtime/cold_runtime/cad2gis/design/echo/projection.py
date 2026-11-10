"""Public-only finite candidate graph; geometric corridors remain assumptions."""

import math
from decimal import Decimal, InvalidOperation
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, model_validator
from pyproj import CRS, Transformer

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, EngineeringPackage, Geometry, Text, fingerprint

from .controls import FlowControls
from .indoor_models import IndoorBuildingPlan, IndoorRules
from .models import Cost, EchoProblem, Specification
from .network import ReviewedPath
from .spatial_models import SpatialBuildingPlan


class EchoResearchPolicy(WireModel):
    policy_ref: Text
    version: Text
    provenance_ref: Text
    confirmed: StrictBool
    root_uuid: UUID
    metric_crs: Text
    demand_field: Text
    service_unit: Text
    device_specs: list[Specification] = Field(min_length=1, max_length=16)
    corridor_specs: list[Specification] = Field(min_length=1, max_length=16)
    fixed_charge_per_m: Cost
    access_cost_per_m: Cost
    max_sites: StrictInt = Field(default=8, ge=1, le=128)
    nearest_sites_per_demand: StrictInt = Field(default=3, ge=1, le=16)
    corridor_neighbors: StrictInt = Field(default=2, ge=1, le=16)
    cost_unit: Text = "RESEARCH_SCORE"
    authority: str = "RESEARCH_ASSUMPTION"

    @model_validator(mode="after")
    def research_only(self):
        if self.authority != "RESEARCH_ASSUMPTION":
            raise ValueError("ECHO_RESEARCH_AUTHORITY_REQUIRED")
        if self.demand_field not in {"NB_LOC_TOT", "households"}:
            raise ValueError("ECHO_DEMAND_FIELD_UNSUPPORTED")
        return self


class EchoProjection(WireModel):
    problem: EchoProblem
    source_crs: Text
    points: dict[str, Geometry]
    zero_demand_ids: list[Text] = Field(default_factory=list)
    network_digest: Digest | None = None
    network_node_keys: dict[str, str] = Field(default_factory=dict)
    routes: dict[str, ReviewedPath] = Field(default_factory=dict)
    access_paths: dict[str, ReviewedPath] = Field(default_factory=dict)
    flow_controls: FlowControls | None = None
    physical_access: bool = False
    indoor_rules: IndoorRules | None = None
    indoor_plans: dict[str, IndoorBuildingPlan] = Field(default_factory=dict)
    indoor_spatial: dict[str, SpatialBuildingPlan] = Field(default_factory=dict)


def _hidden(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if (
                str(key).strip().upper() == "BPE_CODE"
                and child is not None
                and str(child).strip()
            ):
                raise ValueError("ECHO_HIDDEN_ASSIGNMENT")
            _hidden(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _hidden(child)


def _units(value):
    if value is None or isinstance(value, bool):
        raise ValueError("ECHO_DEMAND_UNVERIFIABLE")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("ECHO_DEMAND_UNVERIFIABLE") from exc
    if (
        not number.is_finite()
        or number != number.to_integral_value()
        or not 0 <= number <= 1_000_000
    ):
        raise ValueError("ECHO_DEMAND_UNVERIFIABLE")
    return int(number)


def project_echo(package, policy, *, network=None):
    """Build a bounded research graph from current observations, not old designs.

    Sites are sampled public premise positions. Candidate corridors are explicit
    straight geometric hypotheses, not inferred legal roads or existing plant.
    No source BOITE/CABLE or prior candidate assignment enters the model.
    """
    package = EngineeringPackage.model_validate(package.to_record())
    policy = EchoResearchPolicy.model_validate(policy.to_record())
    if not policy.confirmed:
        raise ValueError("ECHO_POLICY_UNCONFIRMED")
    if not package.manifest.crs_confirmed or not package.manifest.project_crs:
        raise ValueError("ECHO_CRS_REQUIRED")
    source_crs = CRS.from_user_input(package.manifest.project_crs)
    metric_crs = CRS.from_user_input(policy.metric_crs)
    axes = metric_crs.axis_info[:2]
    if (
        not metric_crs.is_projected
        or len(axes) != 2
        or any(x.unit_conversion_factor != 1 for x in axes)
    ):
        raise ValueError("ECHO_METRIC_CRS_REQUIRED")
    transformer = Transformer.from_crs(source_crs, metric_crs, always_xy=True)
    observed = [
        x
        for x in package.objects
        if not x.properties.get("legacy_candidate_id")
        and not x.properties.get("echo_artifact_ref")
    ]
    if any(
        x.object_type == "IMB" and x.state != "FACT"
        for x in observed
    ):
        raise ValueError("ECHO_DEMAND_EVIDENCE_REQUIRED")
    facts = sorted(
        (x for x in observed if x.state == "FACT"), key=lambda x: str(x.fw_uuid)
    )
    roots = [
        x for x in facts if x.fw_uuid == policy.root_uuid and x.object_type == "SITE"
    ]
    if len(roots) != 1:
        raise ValueError("ECHO_FACT_ROOT_REQUIRED")
    points, metric = {}, {}

    def point(row):
        if (
            row.geometry is None
            or row.geometry.type != "Point"
            or len(row.geometry.coordinates) != 2
        ):
            raise ValueError("ECHO_POINT_GEOMETRY_REQUIRED")
        x, y = row.geometry.coordinates
        xy = transformer.transform(x, y, errcheck=True)
        if not all(math.isfinite(v) for v in xy):
            raise ValueError("ECHO_POINT_GEOMETRY_INVALID")
        key = str(row.fw_uuid)
        points[key] = row.geometry
        metric[key] = xy
        return key

    root = point(roots[0])
    demands, zero = [], []
    for row in facts:
        if row.object_type != "IMB":
            continue
        _hidden(row.properties)
        key = point(row)
        normalized = row.properties.get("normalized_fields", {})
        if not isinstance(normalized, dict):
            raise TypeError("ECHO_DEMAND_UNVERIFIABLE")
        claims = []
        for name in ("households", "NB_LOC_TOT"):
            if name in row.properties:
                claims.append(row.properties[name])
            if name in normalized:
                claims.append(normalized[name])
        claims.extend(
            x.normalized_value
            for x in package.evidence
            if x.object_uuid == row.fw_uuid
            and x.confirmed
            and x.field_name in {"NB_LOC_TOT", "households"}
        )
        if not claims:
            raise ValueError("ECHO_DEMAND_UNVERIFIABLE")
        units = {_units(x) for x in claims}
        if len(units) != 1:
            raise ValueError("ECHO_DEMAND_CONFLICT")
        amount = units.pop()
        if amount:
            demands.append(
                {
                    "demand_id": key,
                    "units": amount,
                    "evidence_refs": ["PUBLIC_FACT:" + key],
                }
            )
        else:
            zero.append(key)
    if not demands or len(demands) > 256:
        raise ValueError("ECHO_DEMAND_INPUT_LIMIT")

    if network is not None:
        from .network_projection import project_network

        return project_network(package, policy, network, root, demands, zero, points, facts)

    def distance(a, b):
        return math.dist(metric[a], metric[b])

    remaining = {x["demand_id"] for x in demands}
    selected = []
    while remaining and len(selected) < policy.max_sites:
        # Farthest-point sampling is only a finite site-space reduction. Device
        # opening, specification, allocation and corridors are solved jointly.
        key = min(
            remaining,
            key=lambda x: (-min(distance(x, y) for y in [root, *selected]), x),
        )
        selected.append(key)
        remaining.remove(key)
    selected.sort()
    links = []
    for demand in demands:
        key = demand["demand_id"]
        for site in sorted(selected, key=lambda x: (distance(key, x), x))[
            : policy.nearest_sites_per_demand
        ]:
            links.append(
                {
                    "demand_id": key,
                    "site_id": site,
                    "cost": distance(key, site) * policy.access_cost_per_m,
                    "evidence_refs": [policy.provenance_ref, "PUBLIC_FACT:" + key],
                }
            )
    pairs = {tuple(sorted((root, x))) for x in selected}
    for site in selected:
        for neighbor in sorted(
            (x for x in selected if x != site), key=lambda x: (distance(site, x), x)
        )[: policy.corridor_neighbors]:
            pairs.add(tuple(sorted((site, neighbor))))
    corridors = []
    for a, b in sorted(pairs):
        length = distance(a, b)
        corridors.append(
            {
                "corridor_id": fingerprint([a, b]),
                "from_node": a,
                "to_node": b,
                "fixed_cost": length * policy.fixed_charge_per_m,
                "specifications": [
                    {**x.to_record(), "cost": x.cost * length}
                    for x in policy.corridor_specs
                ],
                "evidence_refs": [
                    policy.provenance_ref,
                    "PUBLIC_GEOMETRY:" + a,
                    "PUBLIC_GEOMETRY:" + b,
                ],
                "evidence_status": "RESEARCH_ASSUMPTION",
            }
        )
    # Bind selected facts and policy; unrelated candidate UUIDs/labels are never
    # features. The host separately binds its complete current snapshot.
    source_digest = fingerprint(
        {
            "facts": [
                x.to_record()
                for x in facts
                if x.object_type == "IMB" or x.fw_uuid == policy.root_uuid
            ],
            "crs": package.manifest.project_crs,
            "policy": policy.to_record(),
        }
    )
    problem = EchoProblem(
        problem_id="ECHO_PUBLIC:" + str(package.manifest.project_uuid),
        source_digest=source_digest,
        policy_ref=policy.policy_ref,
        policy_version=policy.version,
        cost_unit=policy.cost_unit,
        service_unit=policy.service_unit,
        root=root,
        nodes=sorted([root, *selected]),
        demands=demands,
        sites=[
            {
                "site_id": x,
                "node_id": x,
                "specifications": [s.to_record() for s in policy.device_specs],
                "evidence_refs": [policy.provenance_ref, "PUBLIC_GEOMETRY:" + x],
            }
            for x in selected
        ],
        links=links,
        corridors=corridors,
        missing_items=[
            "LEGAL_CORRIDORS_UNVERIFIED",
            "DEVICE_SITING_UNVERIFIED",
            "ENGINEERING_SPECIFICATIONS_UNCONFIRMED",
            "COST_IS_RESEARCH_SCORE",
            "PHYSICAL_FIBRE_AND_PORTS_NOT_ALLOCATED",
            "OPTIMUM_ONLY_WITHIN_REDUCED_MODEL",
        ],
    ).canonical()
    return EchoProjection(
        problem=problem,
        source_crs=package.manifest.project_crs,
        points=points,
        zero_demand_ids=zero,
    )
