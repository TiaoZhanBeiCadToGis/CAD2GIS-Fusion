"""Source-bound internal physical controls, outside the frozen wire contract."""

from pydantic import Field

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest

from .models import Site


class FlowControls(WireModel):
    source_digest: Digest
    branches: list[Site] = Field(default_factory=list, max_length=128)


def bound_controls(problem, controls=None):
    value = (FlowControls(source_digest=problem.source_digest) if controls is None
             else FlowControls.model_validate(controls.to_record()))
    if value.source_digest != problem.source_digest:
        raise ValueError('ECHO_CONTROL_SOURCE_CHANGED')
    occupied = {problem.root, *(s.node_id for s in problem.sites),
                *(s.site_id for s in problem.sites)}
    seen = set()
    for branch in value.branches:
        if (branch.site_id != branch.node_id or branch.node_id not in problem.nodes
                or branch.node_id in occupied or branch.node_id in seen):
            raise ValueError('ECHO_CONTROL_NODE_INVALID')
        if len({s.spec_id for s in branch.specifications}) != len(branch.specifications):
            raise ValueError('ECHO_CONTROL_SPECIFICATION_DUPLICATE')
        seen.add(branch.node_id)
    value.branches.sort(key=lambda b: b.site_id)
    return value
