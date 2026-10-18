"""The owner lifecycle registers clients without a Qt dependency or UI takeover."""

import pytest

from cad2gis.commands.client import ClientError
from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin
from tests.commands.test_command_client import make_client


class Registration:
    def __init__(self):
        self.calls = []

    def open(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["contract_version"] != "1.12":
            raise ClientError("VERSION_CONFLICT")
        return make_client()


def test_plugin_registration_is_explicit_atomic_and_unloaded():
    plugin = DesignReviewPlugin(object())
    assert hasattr(plugin, "register_command_host"), "plugin command registration missing"
    assert plugin.command_client is None
    registration = Registration()
    client = plugin.register_command_host(registration, actor_id="designer")
    assert plugin.command_client is client
    assert registration.calls == [{"actor_id": "designer", "channel": "QGIS", "contract_version": "1.12"}]
    with pytest.raises(ClientError, match="VERSION_CONFLICT"):
        plugin.register_command_host(registration, actor_id="designer", contract_version="1.11")
    assert plugin.command_client is client
    plugin.unload()
    assert plugin.command_client is None
