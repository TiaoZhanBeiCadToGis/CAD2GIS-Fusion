"""Owner registration creates real, explicitly negotiated channel-bound clients."""

import importlib
import importlib.util

import pytest

from tests.commands.test_echo_project import service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def registration_module():
    assert importlib.util.find_spec("cad2gis.commands.host"), "trusted project host missing"
    return importlib.import_module("cad2gis.commands.host")


def registration(host):
    return registration_module().ProjectHostRegistration(
        workspace_path=host.workspace_path, bindings=host.bindings,
        sample_kind=host.sample_kind, scratch_root=host.scratch_root,
        export_root=host.export_root, generation_root=host.generation_root,
        generation_template=host.generation_template,
        project_crs_confirmation=host.project_crs_confirmation,
        echo_policies=tuple(host.echo_policies.values()),
    )


def test_registered_host_negotiates_before_opening_any_storage(tmp_path):
    from cad2gis.commands.client import ClientError

    registered = registration_module().ProjectHostRegistration(
        workspace_path=tmp_path / "absent", bindings=None, sample_kind="REAL",
        scratch_root=tmp_path / "scratch", export_root=tmp_path / "exports",
        generation_root=tmp_path / "generated", generation_template=None,
    )
    with pytest.raises(ClientError, match="VERSION_CONFLICT"):
        registered.open(actor_id="designer", channel="QGIS", contract_version="1.11")
    assert not (tmp_path / "scratch").exists()
    with pytest.raises(ClientError, match="INVALID_REQUEST"):
        registered.open(actor_id="", channel="QGIS")
    assert not (tmp_path / "scratch").exists()


def test_qgis_and_agent_register_same_current_project_with_separate_authority(tmp_path, eja02_design):
    registration_module()
    host = service(tmp_path, eja02_design)
    registered = registration(host)
    qgis = registered.open(actor_id="designer", channel="QGIS")
    agent = registered.open(actor_id="assistant", channel="AGENT")
    assert qgis.refresh() == agent.refresh()
    before = qgis.refresh()
    human_read = qgis.prepare("selection.inspect", {"limit": 100})
    agent_read = agent.prepare("selection.inspect", {"limit": 100})
    assert human_read.result.status == agent_read.result.status == "SUCCEEDED"
    assert human_read.result.data == agent_read.result.data
    assert {x.command_id for x in agent.commands()} < {x.command_id for x in qgis.commands()}
    assert qgis.refresh() == before
    assert qgis._provider.service.request_type.model_fields["contract_version"].default == "1.12"
    assert qgis._provider.service.native_generator_contract == "1.11"
