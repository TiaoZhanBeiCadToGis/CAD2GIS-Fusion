"""HTTP-boundary tests; no vendor credentials or live service required."""
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


def api():
    try:
        found = importlib.util.find_spec('cad2gis.agent.client')
    except ModuleNotFoundError:
        found = None
    assert found, 'Agent client not implemented'
    from cad2gis.agent.client import ChatClient, ChatSettings, ApiError, image_content
    return ChatClient, ChatSettings, ApiError, image_content


@pytest.fixture
def server():
    state = {'requests': [], 'status': 200, 'body': {'choices': [{'message': {
        'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'call_1', 'type': 'function',
        'function': {'name': 'get_context', 'arguments': '{}'}}]}}]}}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state['requests'].append((self.path, self.headers.get('Authorization'),
                json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(state['status'])
            if state['status'] == 302:
                self.send_header('Location', 'https://example.com/steal')
            self.end_headers()
            self.wfile.write((state['body'] if isinstance(state['body'], str)
                             else json.dumps(state['body'])).encode())
        def log_message(self, *args):
            pass
    service = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=service.serve_forever, daemon=True)
    thread.start()
    yield 'http://127.0.0.1:%d/v1' % service.server_port, state
    service.shutdown()
    service.server_close()


def test_tool_message_and_complete_history_round_trip(server):
    Client, Settings, _, _ = api()
    url, state = server
    settings = Settings(base_url=url, api_key='secret-abc', model='test', provider='deepseek')
    client = Client(settings)
    message = client.complete([{'role': 'user', 'content': '查看当前工程'}], [{'type': 'function'}])
    assert message['tool_calls'][0]['id'] == 'call_1'
    assert state['requests'][0][0] == '/v1/chat/completions'
    assert state['requests'][0][1] == 'Bearer secret-abc'
    assert state['requests'][0][2]['thinking'] == {'type': 'disabled'}
    history = [{'role': 'user', 'content': '查看当前工程'}, message,
               {'role': 'tool', 'tool_call_id': 'call_1', 'content': '{"ok":false,"error":"unknown"}'}]
    state['body'] = {'choices': [{'message': {'role': 'assistant', 'content': '请重新选择'}}]}
    assert client.complete(history, [])['content'] == '请重新选择'
    assert state['requests'][1][2]['messages'] == history


@pytest.mark.parametrize('url', ['http://example.com/v1', 'https://u:p@example.com',
    'file:///tmp/key', 'https://example.com/v1?key=secret', 'https://example.com/#token'])
def test_remote_plaintext_and_credential_urls_rejected(url):
    Client, Settings, Error, _ = api()
    with pytest.raises(Error):
        Client(Settings(base_url=url, api_key='secret'))


def test_settings_and_errors_never_expose_api_key(server, monkeypatch):
    Client, Settings, Error, _ = api()
    url, state = server
    monkeypatch.setenv('FIBERWEAVE_TEST_KEY', 'secret-value-xyz')
    settings = Settings(base_url=url, api_key_env='FIBERWEAVE_TEST_KEY', provider='custom')
    assert 'api_key' not in settings.safe_values()
    assert 'secret-value-xyz' not in repr(settings)
    state.update(status=401, body='invalid key secret-value-xyz Authorization: Bearer secret-value-xyz')
    with pytest.raises(Error) as caught:
        Client(settings).complete([{'role': 'user', 'content': 'hi'}], [])
    assert 'secret-value-xyz' not in str(caught.value)
    assert '401' in str(caught.value)


@pytest.mark.parametrize('body', ['not json', {'choices': []},
    {'choices': [{'message': {'role': 'assistant', 'tool_calls': [{'id': '1', 'function': {'name': 'x', 'arguments': {}}}]}}]}])
def test_invalid_response_is_explicit_error(server, body):
    Client, Settings, Error, _ = api()
    url, state = server
    state['body'] = body
    with pytest.raises(Error):
        Client(Settings(base_url=url, api_key='key')).complete([], [])


def test_redirect_is_not_followed(server):
    Client, Settings, Error, _ = api()
    url, state = server
    state['status'] = 302
    with pytest.raises(Error, match='302'):
        Client(Settings(base_url=url, api_key='key')).complete([], [])
    assert len(state['requests']) == 1


def test_custom_provider_does_not_receive_deepseek_fields(server):
    Client, Settings, _, _ = api()
    url, state = server
    Client(Settings(base_url=url, api_key='key', provider='custom')).complete([], [])
    assert 'thinking' not in state['requests'][0][2]


def test_image_mime_size_and_vision_are_enforced(tmp_path, server):
    Client, Settings, Error, image_content = api()
    picture = tmp_path / 'chosen.png'
    picture.write_bytes(b'\x89PNG\r\n\x1a\n' + b'x' * 20)
    part = image_content(picture)
    assert part['image_url']['url'].startswith('data:image/png;base64,')
    with pytest.raises(Error, match='8'):
        image_content(picture, max_bytes=8)
    picture.write_bytes(b'<script>secret</script>')
    with pytest.raises(Error):
        image_content(picture)
    url, _ = server
    with pytest.raises(Error, match='视觉'):
        Client(Settings(base_url=url, api_key='key', vision=False)).complete([
            {'role': 'user', 'content': [part]}], [])


def test_network_timeout_is_redacted(server, monkeypatch):
    Client, Settings, Error, _ = api()
    url, _ = server
    client = Client(Settings(base_url=url, api_key='private-key'))
    def timeout(*args, **kwargs):
        raise TimeoutError('private-key timeout')
    monkeypatch.setattr(client._opener, 'open', timeout)
    with pytest.raises(Error) as caught:
        client.complete([], [])
    assert 'private-key' not in str(caught.value)


def test_whitespace_only_key_is_unconfigured():
    _, Settings, Error, _ = api()
    with pytest.raises(Error):
        Settings(api_key='   ').resolve_key()


def test_load_only_authorized_deepseek_ref(tmp_path):
    from cad2gis.agent import client
    assert hasattr(client, 'load_deepseek_session_key'), 'explicit Harness credential loader not implemented'
    path = tmp_path / '.credentials.yaml'
    path.write_text('records:\n  unrelated: do-not-use\nrefs:\n  OTHER: another-key\n  DEEPSEEK_API_KEY: "sk-local-session-value"\n', encoding='utf-8')
    assert client.load_deepseek_session_key(path) == 'sk-local-session-value'
    path.write_text('records:\n  DEEPSEEK_API_KEY: sk-records-not-authorized\nrefs:\n  OTHER: value\n', encoding='utf-8')
    with pytest.raises(client.ApiError) as caught:
        client.load_deepseek_session_key(path)
    assert 'sk-records' not in str(caught.value)
    path.write_text('refs:\n  DEEPSEEK_API_KEY: {nested: sk-invalid}\n', encoding='utf-8')
    with pytest.raises(client.ApiError):
        client.load_deepseek_session_key(path)
