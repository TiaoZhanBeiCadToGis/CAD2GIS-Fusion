"""Consumer-side 1.11 validation and historical contract isolation."""

import importlib.util

import pytest
from pydantic import ValidationError


def module():
    assert importlib.util.find_spec("cad2gis.commands.v1_11"), (
        "1.11 handoff contract missing"
    )
    from cad2gis.commands import v1_11

    return v1_11


def test_current_copy_writes_are_human_only_and_reads_share_exact_data():
    value = module()
    rows = {x.command_id: x for x in value.descriptors()}
    assert rows["design.install_generation"].risk == "WRITE"
    assert rows["design.install_generation"].agent_exposure == "NONE"
    assert rows["design.read_current"].agent_exposure == "READ"
    assert "design.install_generation" not in value.v1_10.PARAMETER_MODELS
    with pytest.raises(ValidationError):
        value.InstallGenerationParameters(
            generation_execution_id="bad", reason="Choose"
        )
    with pytest.raises(ValidationError):
        value.InstallGenerationParameters(
            generation_execution_id="00000000-0000-0000-0000-000000000001",
            reason="Choose",
            arbitrary_path="C:/other",
        )


def test_g2_preview_has_no_execution_or_fact_promotion_authority():
    value = module()
    rows = {x.command_id: x for x in value.descriptors()}
    assert "topology.propose_network" in rows, "G2 preview contract missing"
    descriptor = rows["topology.propose_network"]
    assert descriptor.risk == "PREVIEW" and descriptor.agent_exposure == "PREVIEW"
    assert "topology.propose_network" not in value.EXECUTION_PAYLOADS
    params = value.PARAMETER_MODELS["topology.propose_network"]
    with pytest.raises(ValidationError):
        params(policy_ref="reviewed", levels=["L9"])
    with pytest.raises(ValidationError):
        params(policy_ref="reviewed", levels=["L1"])
