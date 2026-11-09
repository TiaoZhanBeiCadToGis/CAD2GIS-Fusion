"""Private staged cable/joint records; physical carrier forks are not splices."""

import math
from typing import Literal

from pydantic import Field, StrictFloat, StrictInt, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, Text

from .models import Cost, Specification, Units

OPTICAL_PENDING = (
    'FIXED_CARRIER_SCOPE_NOT_JOINT_ROAD_OPTIMUM', 'OPTICAL_CANDIDATE_PATH_CATALOG_LIMITED',
    'OPTICAL_CAPACITY_IS_SERVICE_UNITS_NOT_FIBRES', 'OPTICAL_FANOUT_RULES_UNCONFIRMED',
    'OPTICAL_SPLICE_AND_PORT_ALLOCATION_UNMODELED', 'OPTICAL_INSTALLATION_POSITIONS_UNCONFIRMED',
    'OPTICAL_COST_IS_RESEARCH_SCORE', 'OPTICAL_EXISTING_JOINT_REUSE_UNMODELED',
    'OPTICAL_G3_TRANSFER_NOT_ADAPTED',
    'OPTICAL_SHARED_SERVICE_LOAD_NOT_DUCT_OCCUPANCY',
)


class OpticalRules(WireModel):
    provenance_ref: Text
    authority: Literal['RESEARCH_ASSUMPTION'] = 'RESEARCH_ASSUMPTION'
    service_unit: Text
    metric_crs: Text
    root_outlets: StrictInt = Field(ge=1, le=128)
    branch_outlets: StrictInt = Field(ge=2, le=128)
    neighbors: StrictInt = Field(ge=1, le=16)
    cable_install_cost: Cost
    cable_specs: list[Specification] = Field(min_length=1, max_length=16)
    branch_specs: list[Specification] = Field(min_length=1, max_length=16)

    @model_validator(mode='after')
    def catalogs(self):
        for rows in [self.cable_specs, self.branch_specs]:
            if len({x.spec_id for x in rows}) != len(rows):
                raise ValueError('OPTICAL_DUPLICATE_SPECIFICATION')
        return self


class OpticalCarrier(WireModel):
    carrier_id: Text
    from_node: Text
    to_node: Text
    capacity: Units
    length_m: StrictFloat = Field(gt=0)
    fixed_cost: Cost


class OpticalArc(WireModel):
    arc_id: Text
    from_node: Text
    to_node: Text
    carriers: list[Text] = Field(min_length=1, max_length=2048)
    length_m: StrictFloat = Field(gt=0)


class OpticalProblem(WireModel):
    source_digest: Digest
    root: Text
    nodes: list[Text] = Field(min_length=2, max_length=256)
    demands: dict[Text, Units] = Field(min_length=1, max_length=128)
    candidate_branches: list[Text] = Field(max_length=128)
    rules: OpticalRules
    carriers: list[OpticalCarrier] = Field(min_length=1, max_length=2048)
    arcs: list[OpticalArc] = Field(max_length=2048)
    fixed_branches: dict[Text, Text | None] = Field(default_factory=dict, max_length=128)
    fixed_cables: dict[Text, Text | None] = Field(default_factory=dict, max_length=2048)
    fixed_cable_loads: dict[Text, StrictInt] = Field(default_factory=dict, max_length=2048)

    @model_validator(mode='after')
    def graph(self):
        nodes=set(self.nodes); branches=set(self.candidate_branches)
        carriers={c.carrier_id:c for c in self.carriers}
        if (len(nodes)!=len(self.nodes) or len(branches)!=len(self.candidate_branches)
                or len(carriers)!=len(self.carriers) or len({a.arc_id for a in self.arcs})!=len(self.arcs)):
            raise ValueError('OPTICAL_DUPLICATE_IDENTITY')
        if (self.root not in nodes or not set(self.demands)<=nodes or not branches<=nodes
                or self.root in self.demands or self.root in branches or branches & set(self.demands)
                or sum(self.demands.values())>1000000):
            raise ValueError('OPTICAL_ENDPOINTS_INVALID')
        if (not set(self.fixed_branches)<=branches or any(s is not None and s not in
                {x.spec_id for x in self.rules.branch_specs} for s in self.fixed_branches.values())):
            raise ValueError('OPTICAL_FIXED_BRANCH_INVALID')
        if (not set(self.fixed_cables)<={a.arc_id for a in self.arcs}
                or any(s is not None and s not in {x.spec_id for x in self.rules.cable_specs}
                       for s in self.fixed_cables.values())
                or any(self.fixed_cables.get(k) is None or not 1<=v<=1000000
                       for k,v in self.fixed_cable_loads.items())):
            raise ValueError('OPTICAL_FIXED_CABLE_INVALID')
        for c in self.carriers:
            if c.from_node==c.to_node or not {c.from_node,c.to_node}<=nodes:
                raise ValueError('OPTICAL_CARRIER_ENDPOINT')
        for a in self.arcs:
            if (a.from_node not in {self.root,*branches} or a.to_node not in branches|set(self.demands)
                    or a.from_node==a.to_node):
                raise ValueError('OPTICAL_ARC_ENDPOINT')
            current=a.from_node;seen={current};length=0.0
            for key in a.carriers:
                c=carriers.get(key)
                if c is None or current not in {c.from_node,c.to_node}:
                    raise ValueError('OPTICAL_PATH_DISCONTINUOUS')
                current=c.to_node if current==c.from_node else c.from_node
                if current in seen or current in self.demands and current!=a.to_node:
                    raise ValueError('OPTICAL_PATH_REPEATED_OR_TERMINAL_TRANSIT')
                seen.add(current);length+=c.length_m
            if current!=a.to_node or not math.isclose(length,a.length_m,rel_tol=1e-9,abs_tol=1e-6):
                raise ValueError('OPTICAL_PATH_ENDPOINT_OR_LENGTH')
        return self


class OpticalSolution(WireModel):
    problem_digest: Digest
    devices: dict[Text, Text]
    cables: dict[Text, Text]
    cable_loads: dict[Text, StrictInt]
    total_cost: StrictFloat = Field(ge=0)
    optimality_scope: Literal['FINITE_FIXED_CARRIER_MODEL', 'TIME_LIMIT_INCUMBENT', 'VERIFIED_HEURISTIC_INCUMBENT']
    lower_bound: StrictFloat | None = None
    relative_gap: StrictFloat | None = None


class OpticalCheck(WireModel):
    status: Literal['PASS', 'FAIL']
    conflicts: list[Text]
    cable_loads: dict[Text, StrictInt] = Field(default_factory=dict)
    carrier_loads: dict[Text, StrictInt] = Field(default_factory=dict)
    total_cost: StrictFloat | None = None


class OpticalResult(WireModel):
    status: Literal['OPTIMAL', 'FEASIBLE_LIMIT', 'INFEASIBLE', 'LIMITED', 'ERROR', 'LIMIT_EXCEEDED']
    solution: OpticalSolution | None = None
    examined_states: StrictInt = 0
    missing_items: list[Text] = Field(default_factory=lambda:list(OPTICAL_PENDING))
    g3_transfer_ready: Literal[False] = False
    construction_grade: Literal[False] = False
