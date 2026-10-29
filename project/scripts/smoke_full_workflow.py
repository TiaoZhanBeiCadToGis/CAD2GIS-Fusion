"""Run the complete local conversion, review and AI-assisted design workflow."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from typing import Any, Iterable, Mapping

import httpx


STAGE_NAMES = (
    "upload",
    "conversion",
    "review",
    "ai_design",
    "approval",
    "version",
    "rereview",
)


class SmokeFailure(RuntimeError):
    """A workflow stage failed or returned evidence that cannot prove success."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporary.replace(path)


def _response_json(response: httpx.Response, stage: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise SmokeFailure(f"{stage} returned non-JSON data") from exc
    if response.is_error:
        raise SmokeFailure(f"{stage} failed with HTTP {response.status_code}: {payload}")
    if not isinstance(payload, dict):
        raise SmokeFailure(f"{stage} returned a non-object payload")
    return payload


def _default_source(output: Path) -> Path:
    source = output / "synthetic_smoke_input.dxf"
    if not source.exists():
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(
            "0\nSECTION\n2\nENTITIES\n0\nPOINT\n8\nIMB\n10\n0\n20\n0\n"
            "0\nLINE\n8\nCABLE\n10\n10\n20\n0\n11\n100\n21\n0\n"
            "0\nENDSEC\n0\nEOF\n",
            encoding="ascii",
        )
    return source


def _scenario_records(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    records: list[Any] = []
    if isinstance(payload.get("generated_scenario"), dict):
        records.append(payload["generated_scenario"])
    if isinstance(payload.get("generated_scenarios"), list):
        records.extend(payload["generated_scenarios"])
    if isinstance(payload.get("scenarios"), list):
        records.extend(payload["scenarios"])
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in records:
        if not isinstance(item, dict):
            continue
        scenario = item.get("current_scenario", item)
        if not isinstance(scenario, dict):
            continue
        scenario_id = scenario.get("scenario_id")
        if isinstance(scenario_id, str) and scenario_id and scenario_id not in seen:
            seen.add(scenario_id)
            result.append(scenario)
    return result


def _ordered_candidates(candidates: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    remaining = {
        item["candidate_id"]: dict(item)
        for item in candidates
        if isinstance(item.get("candidate_id"), str) and item["candidate_id"]
    }
    ordered: list[dict[str, Any]] = []
    selected: set[str] = set()
    while remaining:
        ready = sorted(
            (
                item for item in remaining.values()
                if set(item.get("dependencies") or ()) <= selected
            ),
            key=lambda item: item["candidate_id"],
        )
        if not ready:
            raise SmokeFailure("candidate dependency closure is cyclic or incomplete")
        for item in ready:
            selected.add(item["candidate_id"])
            ordered.append(item)
            remaining.pop(item["candidate_id"])
    return ordered


def run_smoke(
    base_url: str,
    output: str | Path,
    require_model: str,
    *,
    source: str | Path | None = None,
    deadline_seconds: float = 300,
) -> dict[str, Any]:
    evidence_root = Path(output).resolve()
    source_path = Path(source).resolve() if source is not None else _default_source(evidence_root)
    if not source_path.is_file():
        raise SmokeFailure(f"source drawing does not exist: {source_path.name}")

    result: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "RUNNING",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url.rstrip("/"),
        "source_name": source_path.name,
        "source_hash_before": _sha256(source_path),
        "source_hash_after": None,
        "output_hash": None,
        "model": {"requested": require_model, "actual_inference": False},
        "component_versions": {},
        "stages": {name: "NOT_RUN" for name in STAGE_NAMES},
        "unverified_reasons": [],
    }
    result_path = evidence_root / "smoke_result.json"

    try:
        timeout = httpx.Timeout(30.0, connect=5.0)
        # The smoke target is a local server. Inheriting a desktop proxy setting
        # (or a bracketed IPv6 NO_PROXY entry) must not reroute or break it.
        with httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, trust_env=False) as client:
            runtime = _response_json(client.get("/runtime", params={"probe": "true"}), "runtime")
            components = runtime.get("components") or {}
            model_status = components.get("model") or {}
            result["component_versions"] = {
                name: {
                    "state": component.get("state"),
                    "version": component.get("version"),
                }
                for name, component in components.items()
                if isinstance(component, dict)
            }
            result["model"] = {
                "requested": require_model,
                "reported": model_status.get("version") or runtime.get("model", {}).get("requested"),
                "digest": model_status.get("digest"),
                "actual_inference": model_status.get("actual_inference") is True,
            }
            if model_status.get("actual_inference") is not True:
                raise SmokeFailure("runtime did not prove actual model inference")
            if result["model"]["reported"] != require_model:
                raise SmokeFailure("runtime model does not match the required model")

            with source_path.open("rb") as stream:
                uploaded = _response_json(
                    client.post(
                        "/jobs",
                        files={"file": (source_path.name, stream, "application/octet-stream")},
                        data={"output_format": "gpkg", "profile": "auto", "enable_llm": "false"},
                    ),
                    "upload",
                )
            job_id = uploaded.get("job_id")
            if not isinstance(job_id, str) or not job_id:
                raise SmokeFailure("upload did not return a job ID")
            result["job_id"] = job_id
            result["stages"]["upload"] = "PASS"

            deadline = time.monotonic() + deadline_seconds
            while True:
                job = _response_json(client.get(f"/jobs/{job_id}"), "conversion")
                if job.get("status") == "completed":
                    break
                if job.get("status") in {"failed", "cancelled"}:
                    raise SmokeFailure(f"conversion ended as {job.get('status')}")
                if time.monotonic() >= deadline:
                    raise SmokeFailure("conversion exceeded its monotonic deadline")
                time.sleep(0.25)
            result["stages"]["conversion"] = "PASS"

            _response_json(
                client.post(f"/jobs/{job_id}/review/analyze", json={"target_type": "CONVERSION"}),
                "review",
            )
            result["stages"]["review"] = "PASS"

            design = _response_json(client.post(f"/jobs/{job_id}/design/analyze"), "design analysis")
            gap_ids = [
                item.get("gap_id") for item in design.get("gaps", [])
                if isinstance(item, dict) and item.get("gap_id")
            ]
            if not gap_ids:
                raise SmokeFailure("design analysis returned no synthetic gap IDs")

            ai_run = _response_json(
                client.post(
                    f"/jobs/{job_id}/design/ai/scenarios",
                    json={"selected_gap_ids": [gap_ids[0]], "model": require_model},
                ),
                "AI design",
            )
            if ai_run.get("actual_model_inference") is not True:
                raise SmokeFailure("AI design did not prove actual model inference")
            if ai_run.get("model") != require_model:
                raise SmokeFailure("AI design used a different model")
            artifact_paths = (ai_run.get("artifacts") or {}).values()
            if any(Path(path).is_absolute() for path in artifact_paths if isinstance(path, str)):
                raise SmokeFailure("AI design exposed an absolute artifact path")
            result["ai_run_id"] = ai_run.get("run_id")
            result["stages"]["ai_design"] = "PASS"

            scenarios = _scenario_records(ai_run)
            if not scenarios:
                scenarios = _scenario_records(
                    _response_json(client.get(f"/jobs/{job_id}/design"), "design summary")
                )
            if not scenarios:
                raise SmokeFailure("AI design returned no scenario IDs")
            scenario = scenarios[0]
            candidates = _ordered_candidates(scenario.get("candidate_objects") or ())
            if not candidates:
                raise SmokeFailure("AI design returned no candidate IDs")

            revision = 0
            approved_ids: list[str] = []
            for candidate in candidates:
                review = {
                    "scenario_id": scenario["scenario_id"],
                    "candidate_id": candidate["candidate_id"],
                    "action": "ACCEPT",
                    "actor": "LOCAL_SMOKE",
                    "reason": "End-to-end local workflow verification.",
                    "expected_input_version": scenario["input_version"],
                    "expected_rule_version": scenario["rule_version"],
                }
                preview = _response_json(
                    client.post(f"/jobs/{job_id}/design/review", json={"operation": "PREVIEW", **review}),
                    "approval preview",
                )
                revision = int((preview.get("review_result") or {}).get("revision", revision))
                applied = _response_json(
                    client.post(
                        f"/jobs/{job_id}/design/review",
                        json={"operation": "APPLY", "expected_revision": revision, **review},
                    ),
                    "approval apply",
                )
                revision = int((applied.get("review_result") or {}).get("revision", revision + 1))
                approved_ids.append(candidate["candidate_id"])
            result["approved_candidate_ids"] = approved_ids
            result["stages"]["approval"] = "PASS"

            version = _response_json(
                client.post(
                    f"/jobs/{job_id}/design/versions",
                    json={"selected_candidate_ids": approved_ids, "actor": "LOCAL_SMOKE"},
                ),
                "version",
            )
            version_record = version.get("design_version") or {}
            version_id = version_record.get("version_id")
            if not isinstance(version_id, str) or not version_id:
                raise SmokeFailure("version creation returned no version ID")
            result["version_id"] = version_id
            result["stages"]["version"] = "PASS"

            rereview = _response_json(
                client.post(
                    f"/jobs/{job_id}/review/analyze",
                    json={"target_type": "DESIGN_VERSION", "version_id": version_id},
                ),
                "version rereview",
            )
            result["stages"]["rereview"] = "PASS"
            result["output_hash"] = _record_digest({"version": version_record, "review": rereview})

        result["source_hash_after"] = _sha256(source_path)
        if result["source_hash_after"] != result["source_hash_before"]:
            raise SmokeFailure("source drawing changed during the workflow")
        result["status"] = "PASS"
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        _atomic_json(result_path, result)
        return result
    except Exception as exc:
        result["source_hash_after"] = _sha256(source_path) if source_path.is_file() else None
        result["status"] = "FAIL"
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        result["unverified_reasons"].append(str(exc))
        _atomic_json(result_path, result)
        if isinstance(exc, SmokeFailure):
            raise
        raise SmokeFailure(str(exc)) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-model", default="qwen3:4b")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--deadline-seconds", type=float, default=300)
    args = parser.parse_args(argv)
    try:
        result = run_smoke(
            args.base_url,
            args.output,
            args.require_model,
            source=args.source,
            deadline_seconds=args.deadline_seconds,
        )
    except SmokeFailure as exc:
        print(json.dumps({"status": "FAIL", "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
