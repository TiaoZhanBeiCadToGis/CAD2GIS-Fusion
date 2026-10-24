"""Small OpenAI-compatible JSON client. Contains no QGIS or UI dependencies."""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


PROVIDERS = {
    'deepseek': ('DeepSeek 官方', 'https://api.deepseek.com/v1', 'deepseek-flash'),
    'qwen': ('通义 Qwen', 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'qwen-plus'),
    'glm': ('智谱 GLM', 'https://open.bigmodel.cn/api/paas/v4', 'glm-4.6'),
    'ark': ('火山方舟', 'https://ark.cn-beijing.volces.com/api/v3', ''),
    'custom': ('自定义 OpenAI 兼容', 'https://api.openai.com/v1', ''),
}
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class ApiError(ValueError):
    """A safe, user-visible API/configuration error."""


def load_deepseek_session_key(path=None):
    """Load only refs.DEEPSEEK_API_KEY after an explicit user action.

    Do not deserialize the credential store: unrelated refs and records are not
    credentials authorized for this UI. Only the chosen scalar is YAML-decoded.
    """
    location = Path(path) if path is not None else Path.home() / '.dsh' / '.credentials.yaml'
    try:
        import yaml
        in_refs, child_indent, consumed = False, None, 0
        with location.open('r', encoding='utf-8-sig') as stream:
            for line in stream:
                consumed += len(line)
                if consumed > 2 * 1024 * 1024 or len(line) > 16384:
                    break
                if not in_refs:
                    if re.fullmatch(r'refs:\s*(?:#.*)?\s*', line):
                        in_refs = True
                    continue
                if not line.strip() or line.lstrip().startswith('#'):
                    continue
                indent = len(line) - len(line.lstrip(' '))
                if not indent:
                    break
                if child_indent is None:
                    child_indent = indent
                if indent != child_indent:
                    continue
                match = re.fullmatch(r'\s+DEEPSEEK_API_KEY:\s*(.*?)\s*', line)
                if not match:
                    continue
                scalar = match[1]
                if not scalar or scalar.startswith(('&', '*', '!', '|', '>')):
                    break
                key = yaml.safe_load('value: ' + scalar)['value']
                if (isinstance(key, str) and key.startswith('sk-') and 6 < len(key) <= 4096
                        and not any(c.isspace() or ord(c) < 32 for c in key)):
                    return key
                break
    except Exception:
        # Parser/file errors can echo secret file contents. Never expose them.
        pass
    raise ApiError('无法载入本机 DeepSeek 会话凭据：需要 .dsh/.credentials.yaml 中的 refs.DEEPSEEK_API_KEY 字符串。')


def redact(text, secrets=()):
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(str(secret), '[已隐藏]')
    result = re.sub(r'(?i)(bearer\s+)[^\s\"\'<>]+', r'\1[已隐藏]', result)
    result = re.sub(r'(?i)((?:api[_-]?key|authorization)\s*[=:]\s*)[^\s,;}]+', r'\1[已隐藏]', result)
    result = re.sub(r'\bsk-[A-Za-z0-9_-]{8,}\b', '[已隐藏]', result)
    return result


@dataclass
class ChatSettings:
    provider: str = 'deepseek'
    base_url: str = 'https://api.deepseek.com/v1'
    model: str = 'deepseek-flash'
    api_key: str = field(default='', repr=False)
    api_key_env: str = ''
    timeout: float = 60
    vision: bool = False
    tools_enabled: bool = True

    def safe_values(self):
        values = asdict(self)
        del values['api_key']
        return values

    def resolve_key(self):
        if self.api_key_env:
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.api_key_env):
                raise ApiError('环境变量名无效。')
            key = os.environ.get(self.api_key_env, '')
        else:
            key = self.api_key
        if not key.strip() or any(ord(c) < 32 or ord(c) == 127 for c in key):
            raise ApiError('未配置有效 API key；请在设置中填写会话密钥或选择环境变量。')
        return key.strip()


def endpoint_url(base_url):
    try:
        if not isinstance(base_url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in base_url):
            raise ValueError()
        parts = urlsplit(base_url)
        port = parts.port  # validate malformed ports
        if (not parts.hostname or parts.username is not None or parts.password is not None
                or parts.query or parts.fragment or '\\' in base_url):
            raise ValueError()
        if parts.scheme != 'https' and not (parts.scheme == 'http' and
                parts.hostname.lower() in ('localhost', '127.0.0.1', '::1')):
            raise ValueError()
    except (ValueError, TypeError):
        raise ApiError('API URL 无效：远程必须使用 HTTPS；HTTP 仅允许 localhost/127.0.0.1/::1，不能包含凭据、查询或片段。') from None
    url = base_url.rstrip('/')
    return url if url.endswith('/chat/completions') else url + '/chat/completions'


def _image_mime(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    raise ApiError('附图仅支持 PNG、JPEG、GIF、WebP。')


def image_content(path, max_bytes=MAX_IMAGE_BYTES):
    """Read only an explicitly selected file, identify content, and return image_url."""
    try:
        with Path(path).open('rb') as stream:
            data = stream.read(max_bytes + 1)
    except OSError:
        raise ApiError('无法读取所选附图。') from None
    if len(data) > max_bytes:
        raise ApiError('附图超过大小限制（默认 8 MiB）。')
    mime = _image_mime(data)
    return {'type': 'image_url', 'image_url': {
        'url': 'data:%s;base64,%s' % (mime, base64.b64encode(data).decode('ascii'))}}


def _validate_images(messages, vision):
    for message in messages:
        content = message.get('content')
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get('type') != 'image_url':
                continue
            if not vision:
                raise ApiError('当前设置未启用视觉能力；请启用视觉或移除附图。')
            url = part.get('image_url', {}).get('url', '')
            match = re.fullmatch(r'data:(image/(?:png|jpeg|gif|webp));base64,([A-Za-z0-9+/=]+)', url)
            if not match or len(match[2]) > (MAX_IMAGE_BYTES * 4 // 3 + 4):
                raise ApiError('附图数据无效或超过 8 MiB；只接受明确选择的本地图像。')
            try:
                data = base64.b64decode(match[2], validate=True)
            except ValueError:
                raise ApiError('附图 base64 无效。') from None
            if len(data) > MAX_IMAGE_BYTES or _image_mime(data) != match[1]:
                raise ApiError('附图内容与 MIME 不符或超过 8 MiB。')


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward Authorization through any redirect, including another origin.
        return None


class ChatClient:
    def __init__(self, settings):
        self.settings = ChatSettings(**settings) if isinstance(settings, dict) else settings
        self.url = endpoint_url(self.settings.base_url)
        if not self.settings.model.strip():
            raise ApiError('请填写模型 ID（方舟使用实际接入点或模型 ID）。')
        if not 1 <= float(self.settings.timeout) <= 300:
            raise ApiError('请求超时应在 1 至 300 秒之间。')
        self._opener = build_opener(_NoRedirect())

    def complete(self, messages, tools=None):
        key = self.settings.resolve_key()
        _validate_images(messages, self.settings.vision)
        payload = {'model': self.settings.model, 'messages': messages, 'stream': False}
        if tools and self.settings.tools_enabled:
            payload.update(tools=tools, tool_choice='auto')
        if self.settings.provider == 'deepseek':
            payload['thinking'] = {'type': 'disabled'}
        try:
            raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
            request = Request(self.url, data=raw, headers={'Authorization': 'Bearer ' + key,
                'Content-Type': 'application/json', 'Accept': 'application/json'}, method='POST')
            with self._opener.open(request, timeout=float(self.settings.timeout)) as response:
                data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise ApiError('模型响应超过 4 MiB 限制。')
        except HTTPError as error:
            # Vendor error bodies can contain echoed secrets or entire prompts. Do not expose them.
            raise ApiError('API HTTP %s；请检查端点、凭据、模型与供应商配额。' % error.code) from None
        except (TimeoutError, socket.timeout):
            raise ApiError('API 请求超时；可以停止后重试。') from None
        except (URLError, OSError, ValueError) as error:
            if isinstance(error, ApiError):
                raise
            raise ApiError('API 请求失败：' + redact(str(error), (key,))[:240]) from None
        try:
            decoded = json.loads(data)
            self.last_response_info = {'model': decoded.get('model', self.settings.model),
                                       'usage': decoded.get('usage', {})}
            message = decoded['choices'][0]['message']
            if not isinstance(message, dict) or message.get('role', 'assistant') != 'assistant':
                raise ValueError()
            content = message.get('content')
            calls = message.get('tool_calls', [])
            if content is not None and not isinstance(content, str):
                raise ValueError()
            if not isinstance(calls, list) or len(calls) > 48 or (not calls and not isinstance(content, str)):
                raise ValueError()
            for call in calls:
                if (not isinstance(call, dict) or not isinstance(call.get('id'), str)
                        or call.get('type', 'function') != 'function'
                        or not isinstance(call.get('function'), dict)
                        or not isinstance(call['function'].get('name'), str)
                        or not isinstance(call['function'].get('arguments'), str)):
                    raise ValueError()
            result = {'role': 'assistant', 'content': content}
            if calls:
                result['tool_calls'] = calls
            return result
        except (ValueError, TypeError, KeyError, IndexError):
            raise ApiError('API 返回无效 JSON 或非 Chat Completions 消息。') from None
