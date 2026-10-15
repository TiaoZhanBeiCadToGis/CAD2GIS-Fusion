"""Bounded single-request Overpass transport, without redirects or retries."""

import http.client
import ipaddress
import time
from urllib.parse import urlencode, urlsplit

from ..service import SceneError, check_cancelled

DEFAULT_ENDPOINT = "https://overpass-api.de/api/interpreter"


class OverpassHTTPTransport:
    def __init__(
        self, *, endpoint=DEFAULT_ENDPOINT, user_agent="FiberWeave-context/1.0"
    ):
        url = urlsplit(endpoint)
        loopback = url.hostname == "localhost"
        try:
            loopback = loopback or ipaddress.ip_address(url.hostname or "").is_loopback
        except ValueError:
            pass
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.scheme not in {"https", "http"}
            or (url.scheme == "http" and not loopback)
        ):
            raise ValueError(
                "trusted HTTPS endpoint or local self-hosted endpoint required"
            )
        if not user_agent.strip() or any(x in user_agent for x in "\r\n"):
            raise ValueError("valid product user agent required")
        self.endpoint, self.url, self.user_agent = endpoint, url, user_agent

    def fetch(self, query, *, timeout_seconds, max_response_bytes, cancelled=None):
        check_cancelled(cancelled)
        deadline = time.monotonic() + timeout_seconds
        connection_type = (
            http.client.HTTPSConnection
            if self.url.scheme == "https"
            else http.client.HTTPConnection
        )
        connection = connection_type(
            self.url.hostname, self.url.port, timeout=timeout_seconds
        )

        def remaining():
            check_cancelled(cancelled)
            value = deadline - time.monotonic()
            if value <= 0:
                raise SceneError("IMPORT_FAILED", reason="OSM_TIMEOUT")
            if connection.sock is not None:
                connection.sock.settimeout(value)
            return value

        try:
            connection.connect()
            remaining()
            connection.request(
                "POST",
                self.url.path or "/",
                body=urlencode({"data": query}).encode(),
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "User-Agent": self.user_agent,
                },
            )
            remaining()
            response = connection.getresponse()
            if response.status != 200:
                raise SceneError(
                    "IMPORT_FAILED",
                    reason="OSM_HTTP_ERROR",
                    http_status=response.status,
                )
            if (
                response.getheader("Content-Encoding", "identity").casefold()
                != "identity"
            ):
                raise SceneError("IMPORT_FAILED", reason="OSM_ENCODING_UNSUPPORTED")
            if (
                "application/json"
                not in response.getheader("Content-Type", "").casefold()
            ):
                raise SceneError("IMPORT_FAILED", reason="OSM_CONTENT_TYPE_INVALID")
            length = response.getheader("Content-Length")
            if length is not None and int(length) > max_response_bytes:
                raise SceneError("IMPORT_FAILED", reason="OSM_RESPONSE_LIMIT")
            chunks = []
            size = 0
            while True:
                remaining()
                chunk = response.read1(min(65536, max_response_bytes - size + 1))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > max_response_bytes:
                    raise SceneError("IMPORT_FAILED", reason="OSM_RESPONSE_LIMIT")
            remaining()
            if length is not None and size != int(length):
                raise SceneError("IMPORT_FAILED", reason="OSM_PARTIAL_RESULT")
            return b"".join(chunks)
        except SceneError:
            raise
        except TimeoutError as exc:
            raise SceneError("IMPORT_FAILED", reason="OSM_TIMEOUT") from exc
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise SceneError("IMPORT_FAILED", reason="OSM_NETWORK_ERROR") from exc
        finally:
            connection.close()
