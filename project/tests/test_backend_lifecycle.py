import asyncio
import os

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from services.backend_lifecycle import BackendLifecycle, LifecycleMiddleware


def test_restart_waits_for_requests_and_jobs_then_blocks_new_work():
    state = BackendLifecycle()
    assert state.enter()
    assert not state.drain_if_idle(lambda: False)
    state.leave()
    assert not state.drain_if_idle(lambda: True)
    assert state.enter()
    state.leave()
    assert state.drain_if_idle(lambda: False)
    assert not state.enter()


def test_full_response_lifetime_and_failure_are_tracked():
    state = BackendLifecycle()
    async def app(scope, receive, send):
        assert state.active_requests == 1
        assert not state.drain_if_idle(lambda: False)
        raise RuntimeError('response failed')
    middleware = LifecycleMiddleware(app, state)
    with pytest.raises(RuntimeError):
        asyncio.run(middleware({'type': 'http', 'path': '/convert'}, None, None))
    assert state.active_requests == 0
    assert state.drain_if_idle(lambda: False)


def test_draining_rejects_new_api_calls_but_keeps_health_available():
    state = BackendLifecycle()
    state.drain_if_idle(lambda: False)
    seen = []
    async def app(scope, receive, send):
        seen.append(scope['path'])
    async def send(message):
        seen.append(message)
    middleware = LifecycleMiddleware(app, state)
    asyncio.run(middleware({'type': 'http', 'path': '/health'}, None, send))
    asyncio.run(middleware({'type': 'http', 'path': '/convert'}, None, send))
    assert seen[0] == '/health'
    assert any(isinstance(row, dict) and row.get('status') == 503 for row in seen)
    assert '/convert' not in seen


def restart_request(host='127.0.0.1', origin=None):
    headers = [(b'x-fiberweave-launcher', b'restart')]
    if origin:
        headers.append((b'origin', origin.encode()))
    return Request({'type': 'http', 'client': (host, 10000), 'headers': headers})


@pytest.fixture
def api(monkeypatch):
    from services import conversion_api
    monkeypatch.setattr(conversion_api, '_BACKEND_LIFECYCLE', BackendLifecycle())
    monkeypatch.setattr(conversion_api, '_JOBS', {})
    return conversion_api


def identity(api):
    return {'pid': os.getpid(), 'backend_revision': api._BACKEND_REVISION,
            'workspace': str(api._PROJECT_ROOT.parent.resolve())}


@pytest.mark.parametrize('host,origin', [('192.0.2.2', None), ('127.0.0.1', 'https://example.com')])
def test_restart_rejects_remote_hosts_and_browser_origins(api, host, origin):
    with pytest.raises(HTTPException) as error:
        api.prepare_backend_restart(restart_request(host, origin), identity(api))
    assert error.value.status_code == 403
    assert not api._BACKEND_LIFECYCLE.draining


def test_restart_rejects_changed_identity(api):
    expected = identity(api)
    expected['pid'] += 1
    with pytest.raises(HTTPException) as error:
        api.prepare_backend_restart(restart_request(), expected)
    assert error.value.status_code == 409
    assert not api._BACKEND_LIFECYCLE.draining


@pytest.mark.parametrize('status', ['queued', 'running'])
def test_restart_preserves_background_conversion_until_finished(api, status):
    api._JOBS['job'] = {'status': status}
    with pytest.raises(HTTPException) as error:
        api.prepare_backend_restart(restart_request(), identity(api))
    assert error.value.status_code == 409
    assert not api._BACKEND_LIFECYCLE.draining
    api._JOBS['job']['status'] = 'completed'
    assert api.prepare_backend_restart(restart_request(), identity(api))['ready_to_stop']
