import json
import pytest
from cad2gis import api_models


def test_environment_secret_cannot_be_forwarded_to_other_provider(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://first.example/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "private-fixture")
    assert api_models.settings()[1] == "private-fixture"
    with pytest.raises(ValueError, match="密钥"):
        api_models.settings("https://second.example/v1")
    assert api_models.settings("https://second.example/v1", "other-key")[1] == "other-key"


@pytest.mark.parametrize("url", ["http://remote.example/v1", "https://key@remote.example/v1", "https://remote.example/v1?key=secret"])
def test_rejects_unsafe_api_addresses(url):
    with pytest.raises(ValueError):
        api_models.settings(url, "fixture")


def test_chat_requires_complete_json_and_records_usage(monkeypatch):
    response = {"model": "fixture", "choices": [{"finish_reason": "stop", "message": {"content": '{"role":"UNKNOWN"}'}}], "usage": {"total_tokens": 12}}
    monkeypatch.setattr(api_models, "request", lambda *args, **kwargs: response)
    telemetry = []
    assert json.loads(api_models.chat_json("fixture", "policy", "evidence", telemetry=telemetry)) == {"role": "UNKNOWN"}
    assert telemetry[0]["usage"]["total_tokens"] == 12
    response["choices"][0]["finish_reason"] = "length"
    with pytest.raises(ValueError, match="完整"):
        api_models.chat_json("fixture", "policy", "evidence")


def test_plugin_does_not_put_api_key_in_command_or_repr(tmp_path):
    from qgis_plugin.tracenet_cad2gis.adapter import PluginConversionRequest
    request = PluginConversionRequest("x", "y", llm_provider="api", llm_api_key="private-fixture")
    assert "private-fixture" not in repr(request)
