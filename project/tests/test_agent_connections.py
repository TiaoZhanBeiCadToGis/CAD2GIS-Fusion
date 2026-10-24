import json
import pytest
from fastapi.testclient import TestClient
from cad2gis import managed_agent
from services.conversion_api import app


@pytest.fixture(autouse=True)
def isolated_connections(monkeypatch):
    monkeypatch.setattr(managed_agent, '_connections', {})


def test_reconnect_revokes_only_previous_session_after_valid_configuration():
    client = TestClient(app)
    data = {'base_url': 'https://a.example/v1', 'api_key': 'secret', 'model': 'first'}
    first = client.post('/agent/connections', json=data).json()['connection_ref']
    other = client.post('/agent/connections', json=data).json()['connection_ref']
    headers = {'X-Agent-Connection': first}
    rejected = client.post('/agent/connections', headers=headers, json={**data, 'api_key': ''})
    assert rejected.status_code == 400
    assert client.get('/agent/status', headers=headers).json()['ready']
    replacement = client.post('/agent/connections', headers=headers, json={**data, 'model': 'second'}).json()['connection_ref']
    assert not client.get('/agent/status', headers=headers).json()['ready']
    assert len(managed_agent._connections) == 2
    assert client.get('/agent/status', headers={'X-Agent-Connection': other}).json()['ready']
    new_headers = {'X-Agent-Connection': replacement}
    assert client.get('/agent/status', headers=new_headers).json()['model'] == 'second'
    client.delete('/agent/connections/current', headers=new_headers)
    assert not client.get('/agent/status', headers=new_headers).json()['ready']
    assert len(managed_agent._connections) == 1


def test_reconnect_is_possible_when_connection_table_is_full():
    first = managed_agent.register_connection('https://a.example/v1', 'secret', 'first')
    for _ in range(127):
        managed_agent.register_connection('https://a.example/v1', 'secret', 'other')
    with pytest.raises(ValueError, match='Too many'):
        managed_agent.register_connection('https://a.example/v1', 'secret', 'extra')
    token = managed_agent.connection_scope.set(first['connection_ref'])
    try:
        new = managed_agent.register_connection('https://a.example/v1', 'secret', 'new')
        assert len(managed_agent._connections) == 128
        assert managed_agent._session_config(new['connection_ref'])[2] == 'new'
        with pytest.raises(ValueError, match='expired'):
            managed_agent._session_config(first['connection_ref'])
    finally:
        managed_agent.connection_scope.reset(token)


def test_connection_scopes_isolate_keys_and_do_not_return_them(monkeypatch):
    monkeypatch.setenv('FIBERWEAVE_AGENT_BASE_URL', 'https://deployment.example/v1')
    monkeypatch.setenv('FIBERWEAVE_AGENT_API_KEY', 'deployment-secret')
    monkeypatch.setenv('FIBERWEAVE_AGENT_MODEL', 'deployment-model')
    client = TestClient(app)
    a = client.post('/agent/connections', json={'base_url':'https://a.example/v1','api_key':'alpha-secret','model':'alpha'}).json()
    b = client.post('/agent/connections', json={'base_url':'https://b.example/v1','api_key':'beta-secret','model':'beta'}).json()
    assert 'secret' not in json.dumps([a,b])
    for connection, model in [(a,'alpha'),(b,'beta')]:
        headers = {'X-Agent-Connection': connection['connection_ref']}
        status = client.get('/agent/status', headers=headers).json()
        assert status['model'] == model
        assert 'secret' not in json.dumps(status)
    assert client.get('/agent/status').json()['model'] == 'deployment-model'
    headers={'X-Agent-Connection':a['connection_ref']}
    client.delete('/agent/connections/current',headers=headers)
    assert not client.get('/agent/status',headers=headers).json()['ready']


def test_expired_connection_cannot_fall_back_to_another_provider(monkeypatch):
    monkeypatch.setattr(managed_agent, 'CONNECTION_TTL', -1)
    result=managed_agent.register_connection('https://a.example/v1','secret','model')
    token=managed_agent.connection_scope.set(result['connection_ref'])
    try:
        with pytest.raises(ValueError,match='expired'):
            managed_agent.conversion_settings()
    finally:
        managed_agent.connection_scope.reset(token)


def test_active_connection_reaches_review_and_design_clients():
    from services.conversion_api import _ai_planner
    result=managed_agent.register_connection('https://a.example/v1','private-key','qwen-session')
    token=managed_agent.connection_scope.set(result['connection_ref'])
    try:
        assert managed_agent.conversion_settings()['llm_model']=='qwen-session'
        planner=_ai_planner('server')
        assert planner.config['model']=='qwen-session'
    finally:
        managed_agent.connection_scope.reset(token)
        managed_agent.disconnect(result['connection_ref'])


def test_health_exposes_loaded_backend_revision_without_reading_updated_disk(monkeypatch):
    from services import conversion_api
    client = TestClient(app)
    initial = client.get('/health').json()
    assert initial['agent_connection_contract'] == 1
    assert len(initial['backend_revision']) == 64
    monkeypatch.setattr(conversion_api, '_BACKEND_FILES', ())
    assert client.get('/health').json()['backend_revision'] == initial['backend_revision']
