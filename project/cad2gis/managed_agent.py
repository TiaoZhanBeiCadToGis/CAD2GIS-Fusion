"""Deployment-owned online Agent transport; clients never need model installs."""
import hashlib
import os
import secrets
import time
import threading
from contextvars import ContextVar
from pathlib import Path
from . import api_models

# Keys live only in this process. A browser keeps an opaque, expiring reference.
connection_scope = ContextVar('agent_connection', default='')
_connections = {}
_connection_lock = threading.Lock()
CONNECTION_TTL = 8 * 60 * 60


def register_connection(base_url, api_key, model):
    if not api_key.strip() or not model.strip():
        raise ValueError('API key and model are required.')
    base, key = api_models.settings(base_url, api_key)
    ref = secrets.token_urlsafe(32)
    previous_ref = connection_scope.get()
    with _connection_lock:
        now = time.monotonic()
        for old in list(_connections):
            if _connections[old][0] <= now:
                del _connections[old]
        if len(_connections) - int(previous_ref in _connections) >= 128:
            raise ValueError('Too many active connections. Disconnect an unused session first.')
        # Validation has completed; replace this browser's connection atomically.
        _connections.pop(previous_ref, None)
        _connections[ref] = (now + CONNECTION_TTL, base, key, model.strip())
    return {'connection_ref': ref, 'model': model.strip(), 'service': base, 'expires_in': CONNECTION_TTL}


def disconnect(ref):
    with _connection_lock:
        _connections.pop(ref, None)


def _session_config(ref):
    with _connection_lock:
        value = _connections.get(ref)
        if not value or value[0] <= time.monotonic():
            _connections.pop(ref, None)
            raise ValueError('This API connection expired. Open Agent settings and reconnect.')
        return value[1:]


def _config():
    ref = connection_scope.get()
    if ref:
        return _session_config(ref)
    dedicated = bool(os.environ.get('FIBERWEAVE_AGENT_BASE_URL'))
    base = os.environ.get('FIBERWEAVE_AGENT_BASE_URL') or os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1')
    key = os.environ.get('FIBERWEAVE_AGENT_API_KEY', '') if dedicated else os.environ.get('OPENAI_API_KEY', '')
    model = os.environ.get('FIBERWEAVE_AGENT_MODEL') or os.environ.get('OPENAI_MODEL', '')
    if os.environ.get('FIBERWEAVE_AGENT_USE_DEEPSEEK_SESSION') == '1' and not dedicated:
        from .agent.client import load_deepseek_session_key
        key = load_deepseek_session_key()
        base, model = 'https://api.deepseek.com/v1', model or 'deepseek-chat'
    if not key or not model:
        raise ValueError('请部署方配置在线 Agent 的服务地址、密钥和模型；使用者无需安装模型。')
    base, key = api_models.settings(base, key)
    return base, key, model


def status():
    try:
        base, _, model = _config()
        return {'state': 'CONFIGURED', 'ready': True, 'model': model, 'provider': 'online',
                'service': base, 'message': '在线服务已配置，实际调用结果在每次任务中记录。'}
    except ValueError as exc:
        return {'state': 'UNCONFIGURED', 'ready': False, 'model': None, 'provider': 'online', 'message': str(exc)}


class ManagedAgent:
    def __init__(self):
        self.base, self._key, self.model = _config()
        # This is a service configuration identity, not a hosted model weights digest.
        self.model_digest = 'service:' + hashlib.sha256((self.base + '/' + self.model).encode()).hexdigest()
        self.cache_path = str(Path(os.environ.get('LOCALAPPDATA', '.')) / 'FiberWeave' / 'online_insights.sqlite3')

    def chat_json(self, model, system, prompt, *, schema=None, options=None, timeout=120, telemetry=None):
        return api_models.chat_json(self.model, system, prompt, schema=schema,
            base_url=self.base, api_key=self._key, timeout=timeout, telemetry=telemetry,
            max_tokens=min(8192, max(1024, int((options or {}).get('num_predict', 4096)))))


def client():
    return ManagedAgent()


def conversion_settings():
    base, key, model = _config()
    return {'llm_provider': 'api', 'llm_base_url': base, 'llm_api_key': key, 'llm_model': model}
