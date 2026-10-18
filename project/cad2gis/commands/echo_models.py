"""Portable finite ECHO contracts; importing these loads no design algorithms."""

from typing import Annotated, Literal

from pydantic import Field, StrictFloat, StrictInt, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, Text, fingerprint

Units = Annotated[StrictInt, Field(ge=1, le=1_000_000)]
Cost = Annotated[StrictFloat, Field(ge=0, le=1_000_000_000)]


class Specification(WireModel):
    spec_id: Text
    capacity: Units
    cost: Cost


class Demand(WireModel):
    demand_id: Text
    units: Units
    evidence_refs: list[Text] = Field(min_length=1)


class Site(WireModel):
    site_id: Text
    node_id: Text
    specifications: list[Specification] = Field(min_length=1, max_length=16)
    evidence_refs: list[Text] = Field(min_length=1)


class AccessLink(WireModel):
    demand_id: Text
    site_id: Text
    cost: Cost
    evidence_refs: list[Text] = Field(min_length=1)


class Corridor(WireModel):
    corridor_id: Text
    from_node: Text
    to_node: Text
    fixed_cost: Cost
    specifications: list[Specification] = Field(min_length=1, max_length=16)
    evidence_refs: list[Text] = Field(min_length=1)
    evidence_status: Literal["SOURCE_CONFIRMED", "RESEARCH_ASSUMPTION"]


class EchoProblem(WireModel):
    schema_version: Literal["1.0"] = "1.0"
    problem_id: Text
    source_digest: Digest
    policy_ref: Text
    policy_version: Text
    cost_unit: Text
    service_unit: Text
    root: Text
    nodes: list[Text] = Field(min_length=1, max_length=256)
    demands: list[Demand] = Field(min_length=1, max_length=256)
    sites: list[Site] = Field(min_length=1, max_length=128)
    links: list[AccessLink] = Field(max_length=16384)
    corridors: list[Corridor] = Field(max_length=2048)
    fixed_devices: dict[str, str | None] = Field(default_factory=dict)
    fixed_assignments: dict[str, str] = Field(default_factory=dict)
    fixed_corridors: dict[str, str | None] = Field(default_factory=dict)
    missing_items: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def finite_identity_graph(self):
        def unique(values):
            if len(values) != len(set(values)):
                raise ValueError("ECHO_DUPLICATE_IDENTITY")
            return set(values)

        nodes = unique(self.nodes)
        demands = unique([x.demand_id for x in self.demands])
        sites = unique([x.site_id for x in self.sites])
        corridors = unique([x.corridor_id for x in self.corridors])
        links = unique([(x.demand_id, x.site_id) for x in self.links])
        if self.root not in nodes or sum(x.units for x in self.demands) > 1_000_000:
            raise ValueError("ECHO_ROOT_OR_TOTAL_UNITS_INVALID")
        for site in self.sites:
            unique([x.spec_id for x in site.specifications])
            if site.node_id not in nodes:
                raise ValueError("ECHO_UNKNOWN_SITE_NODE")
        for edge in self.corridors:
            unique([x.spec_id for x in edge.specifications])
            if (
                edge.from_node == edge.to_node
                or not {edge.from_node, edge.to_node} <= nodes
            ):
                raise ValueError("ECHO_CORRIDOR_ENDPOINT_INVALID")
        if any(
            x.demand_id not in demands or x.site_id not in sites for x in self.links
        ):
            raise ValueError("ECHO_UNKNOWN_ACCESS_ENDPOINT")
        if (
            not set(self.fixed_devices) <= sites
            or not set(self.fixed_corridors) <= corridors
        ):
            raise ValueError("ECHO_FIXED_TARGET_UNKNOWN")
        for rows, fixed, key in (
            (self.sites, self.fixed_devices, "site_id"),
            (self.corridors, self.fixed_corridors, "corridor_id"),
        ):
            for row in rows:
                choice = fixed.get(getattr(row, key))
                if choice is not None and choice not in {
                    x.spec_id for x in row.specifications
                }:
                    raise ValueError("ECHO_FIXED_SPECIFICATION_UNKNOWN")
        if any((d, s) not in links for d, s in self.fixed_assignments.items()):
            raise ValueError("ECHO_FIXED_ASSIGNMENT_UNKNOWN")
        return self

    def canonical(self):
        value = self.to_record()
        value["nodes"] = sorted(value["nodes"])
        for name, key in (
            ("demands", "demand_id"),
            ("sites", "site_id"),
            ("corridors", "corridor_id"),
        ):
            value[name].sort(key=lambda x: x[key])
            for row in value[name]:
                row["evidence_refs"] = sorted(set(row["evidence_refs"]))
                if "specifications" in row:
                    row["specifications"].sort(key=lambda x: x["spec_id"])
        value["links"].sort(key=lambda x: (x["demand_id"], x["site_id"]))
        for row in value["links"]:
            row["evidence_refs"] = sorted(set(row["evidence_refs"]))
        value["missing_items"] = sorted(set(value["missing_items"]))
        return EchoProblem.model_validate(value)


class Conflict(WireModel):
    code: Text
    object_ids: list[Text]
    required: int | float | None = None
    available: int | float | None = None


class Verification(WireModel):
    status: Literal["PASS", "FAIL"]
    scope: Literal["DEVICE_ASSIGNMENT_CORRIDOR_SERVICE_FLOW"] = (
        "DEVICE_ASSIGNMENT_CORRIDOR_SERVICE_FLOW"
    )
    conflicts: list[Conflict] = Field(default_factory=list)
    total_cost: float | None = None
    corridor_flows: dict[str, int] = Field(default_factory=dict)


class EchoSolution(WireModel):
    devices: dict[str, str]
    assignments: dict[str, str]
    corridors: dict[str, str]
    corridor_flows: dict[str, StrictInt]
    total_cost: Annotated[StrictFloat, Field(ge=0, le=1_000_000_000_000_000)]
    structure_digest: Digest
    verification: Verification
    optimality_scope: Literal["FINITE_MODEL", "TIME_LIMIT_INCUMBENT"]
    lower_bound: float | None = None
    relative_gap: float | None = None


class OracleFeedback(WireModel):
    rejected_solution_digest: Digest
    conflicts: list[Conflict]
    cut_kind: Literal["EXACT_DECISION_NO_GOOD", "NONE"]


class EchoPortfolio(WireModel):
    problem_digest: Digest
    status: Literal["COMPLETE", "EXHAUSTED", "INFEASIBLE", "LIMITED", "ERROR"]
    requested_count: StrictInt
    solutions: list[EchoSolution]
    feedback: list[OracleFeedback] = Field(default_factory=list)
    missing_items: list[Text]
    solver: Literal["SCIPY_HIGHS_MILP"] = "SCIPY_HIGHS_MILP"
    solver_version: Text
    search_scope: Literal["FINITE_CANDIDATE_MODEL"] = "FINITE_CANDIDATE_MODEL"
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


class ExactReference(WireModel):
    status: Literal["OPTIMAL", "INFEASIBLE", "LIMIT_EXCEEDED"]
    best_cost: float | None
    devices: dict[str, str] = Field(default_factory=dict)
    assignments: dict[str, str] = Field(default_factory=dict)
    corridors: dict[str, str] = Field(default_factory=dict)
    states_examined: StrictInt
    state_bound: StrictInt
    optimality_scope: Literal["TINY_EXHAUSTIVE_MODEL"] = "TINY_EXHAUSTIVE_MODEL"


def structure_digest(devices, assignments, corridors):
    # A capacity label change alone is not a different layout.
    return fingerprint(
        {
            "sites": sorted(devices),
            "assignments": assignments,
            "corridors": sorted(corridors),
        }
    )
