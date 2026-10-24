import json
import pytest
from cad2gis import managed_agent


@pytest.fixture(autouse=True)
def clean_config(monkeypatch):
    for name in ('FIBERWEAVE_AGENT_BASE_URL', 'FIBERWEAVE_AGENT_API_KEY', 'FIBERWEAVE_AGENT_MODEL',
                 'FIBERWEAVE_AGENT_USE_DEEPSEEK_SESSION', 'OPENAI_BASE_URL', 'OPENAI_API_KEY', 'OPENAI_MODEL'):
        monkeypatch.delenv(name, raising=False)


def test_missing_service_is_actionable_without_client_installation():
    status = managed_agent.status()
    assert status['state'] == 'UNCONFIGURED'
    assert not status['ready']
    assert '部署' in status['message']


def test_qwen_server_secret_not_returned(monkeypatch):
    monkeypatch.setenv('FIBERWEAVE_AGENT_BASE_URL', 'https://dashscope.aliyuncs.com/compatible-mode/v1')
    monkeypatch.setenv('FIBERWEAVE_AGENT_API_KEY', 'test-secret')
    monkeypatch.setenv('FIBERWEAVE_AGENT_MODEL', 'qwen3-235b-a22b-instruct-2507')
    status = managed_agent.status()
    assert status['ready'] and status['model'].startswith('qwen3')
    assert 'test-secret' not in json.dumps(status)


def test_no_cross_provider_secret_fallback(monkeypatch):
    monkeypatch.setenv('FIBERWEAVE_AGENT_BASE_URL', 'https://dashscope.aliyuncs.com/compatible-mode/v1')
    monkeypatch.setenv('FIBERWEAVE_AGENT_MODEL', 'qwen3')
    monkeypatch.setenv('OPENAI_API_KEY', 'unrelated-secret')
    assert not managed_agent.status()['ready']


def test_client_calls_configured_model_and_keeps_provenance(monkeypatch):
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://example.com/v1')
    monkeypatch.setenv('OPENAI_API_KEY', 'server-secret')
    monkeypatch.setenv('OPENAI_MODEL', 'actual-model')
    calls = []
    def chat(model, system, prompt, **kwargs):
        calls.append((model, kwargs))
        return '{"ok":true}'
    monkeypatch.setattr(managed_agent.api_models, 'chat_json', chat)
    client = managed_agent.client()
    assert client.model == 'actual-model'
    assert client.chat_json('server', 'system', 'prompt', options={'num_predict': 2000}) == '{"ok":true}'
    assert calls[0][0] == 'actual-model'
    assert calls[0][1]['api_key'] == 'server-secret'


def test_explicit_session_uses_its_own_host_and_key(monkeypatch):
    from cad2gis.agent import client as connection
    monkeypatch.setenv('FIBERWEAVE_AGENT_USE_DEEPSEEK_SESSION', '1')
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://unrelated.example/v1')
    monkeypatch.setenv('OPENAI_API_KEY', 'unrelated-secret')
    monkeypatch.setattr(connection, 'load_deepseek_session_key', lambda: 'session-secret')
    client = managed_agent.client()
    assert client.base == 'https://api.deepseek.com/v1'
    assert client._key == 'session-secret'
