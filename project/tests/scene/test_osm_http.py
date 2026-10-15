import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest
from tests.scene.test_osm_provider import api


@contextmanager
def server(*, status=200, body=b"{}", delay=0):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(
                (
                    parse_qs(
                        self.rfile.read(int(self.headers["Content-Length"])).decode()
                    ),
                    self.headers.get("User-Agent"),
                )
            )
            time.sleep(delay)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if status == 302:
                self.send_header("Location", "http://127.0.0.1/redirected")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    host = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=host.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{host.server_port}/api/interpreter", requests
    finally:
        host.shutdown()
        host.server_close()
        thread.join(timeout=2)


def test_http_transport_posts_encoded_query_and_preserves_response():
    body = b'{"elements":[]}'
    with server(body=body) as (url, requests):
        result = api()[2](endpoint=url).fetch(
            '[out:json];way["highway"];out;', timeout_seconds=2, max_response_bytes=1024
        )
    assert result == body
    assert requests[0][0]["data"] == ['[out:json];way["highway"];out;']
    assert requests[0][1].startswith("FiberWeave")


@pytest.mark.parametrize("status", [302, 429, 504])
def test_http_errors_and_redirects_are_not_retried_or_followed(status):
    from cad2gis.scene.service import SceneError

    with server(status=status) as (url, requests), pytest.raises(SceneError) as exc:
        api()[2](endpoint=url).fetch(
            "query", timeout_seconds=2, max_response_bytes=1024
        )
    assert exc.value.details["http_status"] == status
    assert len(requests) == 1


def test_http_transport_enforces_size_and_timeout():
    from cad2gis.scene.service import SceneError

    with server(body=b" " * 2048) as (url, _):
        with pytest.raises(SceneError) as exc:
            api()[2](endpoint=url).fetch(
                "query", timeout_seconds=2, max_response_bytes=1024
            )
        assert exc.value.details["reason"] == "OSM_RESPONSE_LIMIT"
    with server(delay=2) as (url, _):
        with pytest.raises(SceneError) as exc:
            api()[2](endpoint=url).fetch(
                "query", timeout_seconds=1, max_response_bytes=1024
            )
        assert exc.value.details["reason"] == "OSM_TIMEOUT"
