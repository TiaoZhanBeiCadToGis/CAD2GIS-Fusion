from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

import pytest

from scripts.smoke_full_workflow import SmokeFailure, run_smoke


class _WorkflowHandler(BaseHTTPRequestHandler):
    requests: list[tuple[str, dict]] = []
    actual_inference = True

    def log_message(self, *_args) -> None:
        return

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _request_json(self) -> dict:
        content_type = self.headers.get("content-type", "")
        length = int(self.headers.get("content-length", "0"))
        raw = self.rfile.read(length)
        if "application/json" in content_type:
            return json.loads(raw or b"{}")
        return {"multipart_received": bool(raw)}

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/runtime":
            return self._json(200, {
                "schema_version": "1.0",
                "model": {"requested": "qwen3:4b"},
                "components": {
                    "model": {
                        "state": "READY" if self.actual_inference else "FAILED",
                        "version": "qwen3:4b",
                        "digest": "sha256:model-fixture",
                        "actual_inference": self.actual_inference,
                    },
                },
            })
        if path == "/jobs/smoke-job":
            return self._json(200, {"job_id": "smoke-job", "status": "completed"})
        return self._json(404, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        payload = self._request_json()
        self.requests.append((path, payload))
        if path == "/jobs":
            return self._json(202, {"job_id": "smoke-job", "status": "queued"})
        if path == "/jobs/smoke-job/review/analyze":
            return self._json(200, {
                "review_run_id": "fixture-review",
                "target_type": payload.get("target_type"),
            })
        if path == "/jobs/smoke-job/design/analyze":
            return self._json(200, {
                "gaps": [{"gap_id": "fixture-gap", "kind": "UNCONNECTED_PREMISE"}],
            })
        if path == "/jobs/smoke-job/design/ai/scenarios":
            return self._json(200, {
                "run_id": "fixture-ai-run",
                "actual_model_inference": self.actual_inference,
                "model": "qwen3:4b",
                "model_digest": "sha256:model-fixture",
                "artifacts": {"evidence": "design/ai/runs/fixture/evidence.json"},
                "generated_scenarios": [{
                    "scenario_id": "fixture-scenario",
                    "input_version": "input-v1",
                    "rule_version": "rule-v1",
                    "candidate_objects": [{"candidate_id": "fixture-candidate"}],
                }],
            })
        if path == "/jobs/smoke-job/design/review":
            revision = 0 if payload["operation"] == "PREVIEW" else 1
            return self._json(200, {
                "review_result": {"revision": revision},
                "review_session": {"approved": int(payload["operation"] == "APPLY")},
            })
        if path == "/jobs/smoke-job/design/versions":
            return self._json(200, {
                "design_version": {
                    "version_id": "DVER-fixture",
                    "path": "design/versions/DVER-fixture",
                    "selected_candidate_ids": payload["selected_candidate_ids"],
                },
            })
        return self._json(404, {"detail": "not found"})


@contextmanager
def _fake_server(*, actual_inference: bool = True):
    handler = type("WorkflowHandler", (_WorkflowHandler,), {
        "requests": [], "actual_inference": actual_inference,
    })
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", handler
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_smoke_requires_real_model_marker_and_all_stages(tmp_path: Path) -> None:
    source = tmp_path / "source.dxf"
    source.write_text("0\nSECTION\n2\nEOF\n", encoding="ascii")
    output = tmp_path / "evidence"

    with _fake_server() as (base_url, handler):
        result = run_smoke(
            base_url=base_url,
            output=output,
            require_model="qwen3:4b",
            source=source,
        )

    assert result["model"]["actual_inference"] is True
    assert result["stages"] == {
        "upload": "PASS",
        "conversion": "PASS",
        "review": "PASS",
        "ai_design": "PASS",
        "approval": "PASS",
        "version": "PASS",
        "rereview": "PASS",
    }
    assert result["source_hash_before"] == result["source_hash_after"]
    assert (output / "smoke_result.json").is_file()
    ai_request = next(body for path, body in handler.requests if path.endswith("/design/ai/scenarios"))
    assert ai_request["selected_gap_ids"] == ["fixture-gap"]
    version_request = next(body for path, body in handler.requests if path.endswith("/design/versions"))
    assert version_request["selected_candidate_ids"] == ["fixture-candidate"]


def test_smoke_rejects_model_fallback_and_records_failure(tmp_path: Path) -> None:
    source = tmp_path / "source.dxf"
    source.write_text("fixture", encoding="utf-8")
    output = tmp_path / "evidence"

    with _fake_server(actual_inference=False) as (base_url, _handler):
        with pytest.raises(SmokeFailure, match="actual model inference"):
            run_smoke(base_url, output, "qwen3:4b", source=source)

    failure = json.loads((output / "smoke_result.json").read_text(encoding="utf-8"))
    assert failure["status"] == "FAIL"
    assert failure["model"]["actual_inference"] is False
