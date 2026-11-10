"""Atomic persistence and replay checks for AI-assisted design runs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from typing import Any

from .evidence import build_evidence_packet
from .models import AiPlanningRun, thaw_json


_RUN_ID = re.compile(r"^AIR-[A-F0-9]{20}$")
_BUNDLE_FILES = {
    "evidence_packet.json",
    "retrieved_standards.json",
    "model_responses.json",
    "design_intents.json",
    "constraint_feedback.json",
    "ai_run_manifest.json",
}


def _encoded(value: Any) -> bytes:
    return (
        json.dumps(
            thaw_json(value), ensure_ascii=False, indent=2,
            sort_keys=True, allow_nan=False,
        ) + "\n"
    ).encode("utf-8")


def _write(path: Path, value: Any) -> None:
    with path.open("xb") as stream:
        stream.write(_encoded(value))
        stream.flush()
        os.fsync(stream.fileno())


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest().upper()


class AiDesignService:
    def __init__(self, workspace) -> None:
        self.workspace = workspace

    @classmethod
    def open(cls, workspace) -> "AiDesignService":
        if not hasattr(workspace, "design_dir"):
            raise TypeError("AI_DESIGN_WORKSPACE_INVALID")
        return cls(workspace)

    @property
    def runs_dir(self) -> Path:
        return self.workspace.design_dir / "ai" / "runs"

    def _run_dir(self, run_id: str) -> Path:
        if not _RUN_ID.fullmatch(str(run_id)):
            raise ValueError("AI_RUN_ID_INVALID")
        return self.runs_dir / run_id

    @staticmethod
    def _standard_chunks(planner, workspace, selected_gap_ids):
        if hasattr(planner, "standard_chunks_for"):
            return planner.standard_chunks_for(workspace, selected_gap_ids)
        return tuple(planner.standard_chunks)

    def plan(self, selected_gap_ids: Sequence[str], planner) -> AiPlanningRun:
        standard_chunks = self._standard_chunks(planner, self.workspace, selected_gap_ids)
        packet = build_evidence_packet(self.workspace, selected_gap_ids, standard_chunks)
        run = self.workspace.generate_ai_scenarios(selected_gap_ids, planner)
        if run.packet_id != packet.packet_id:
            raise ValueError("AI_PACKET_ID_MISMATCH")
        self._publish(run, packet)
        return run

    def _publish(self, run: AiPlanningRun, packet) -> None:
        destination = self._run_dir(run.run_id)
        if destination.exists():
            summary = self.summary(run.run_id)
            existing_intents = json.loads((destination / "design_intents.json").read_text(encoding="utf-8"))
            existing_feedback = json.loads((destination / "constraint_feedback.json").read_text(encoding="utf-8"))
            if (summary.get("packet_id") != packet.packet_id
                    or summary.get("status") != run.status
                    or summary.get("revision_count") != run.revision_count
                    or existing_intents.get("intents") != [i.to_record() for i in run.intents]
                    or existing_feedback.get("rounds") != thaw_json(run.constraint_rounds)):
                raise ValueError("AI_RUN_ID_CONFLICT")
            return
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        staging = self.runs_dir / f"{run.run_id}.tmp"
        if staging.exists() or staging.is_symlink():
            raise ValueError("AI_RUN_STAGING_EXISTS")
        staging.mkdir()
        try:
            payloads = {
                "evidence_packet.json": packet.to_record(),
                "retrieved_standards.json": {
                    "packet_id": packet.packet_id,
                    "chunks": thaw_json(packet.standard_chunks),
                },
                "model_responses.json": {
                    "run_id": run.run_id,
                    "actual_model_inference": run.actual_model_inference,
                    "model": run.model,
                    "model_digest": run.model_digest,
                    "response_digests": list(run.response_digests),
                    "telemetry": thaw_json(run.telemetry),
                    "rejected_alternatives": thaw_json(run.rejected_alternatives),
                    "guardrail_errors": list(run.guardrail_errors),
                    "raw_response_persisted": False,
                },
                "design_intents.json": {
                    "run_id": run.run_id,
                    "intents": [item.to_record() for item in run.intents],
                },
                "constraint_feedback.json": {
                    "run_id": run.run_id,
                    "rounds": thaw_json(run.constraint_rounds),
                },
            }
            for name, payload in payloads.items():
                _write(staging / name, payload)
            manifest = {
                "schema_version": "1.0",
                "run_id": run.run_id,
                "packet_id": packet.packet_id,
                "status": run.status,
                "approvable": run.status == "COMPLETED" and bool(run.scenario_ids),
                "actual_model_inference": run.actual_model_inference,
                "model": run.model,
                "model_digest": run.model_digest,
                "knowledge_index_digest": run.knowledge_index_digest,
                "scenario_ids": list(run.scenario_ids),
                "revision_count": run.revision_count,
                "files": {
                    name: {"sha256": _digest(staging / name), "size_bytes": (staging / name).stat().st_size}
                    for name in sorted(payloads)
                },
            }
            _write(staging / "ai_run_manifest.json", manifest)
            staging.rename(destination)
        except Exception:
            # Leave the isolated *.tmp directory for diagnosis; readers ignore it.
            raise
        self.summary(run.run_id)

    def summary(self, run_id: str) -> dict[str, Any]:
        root = self._run_dir(run_id)
        if root.is_symlink() or not root.is_dir() or {item.name for item in root.iterdir()} != _BUNDLE_FILES:
            raise ValueError("AI_RUN_BUNDLE_INVALID")
        manifest = json.loads((root / "ai_run_manifest.json").read_text(encoding="utf-8"))
        if manifest.get("run_id") != run_id or not isinstance(manifest.get("files"), Mapping):
            raise ValueError("AI_RUN_MANIFEST_INVALID")
        if set(manifest["files"]) != _BUNDLE_FILES - {"ai_run_manifest.json"}:
            raise ValueError("AI_RUN_MANIFEST_INVALID")
        for name, expected in manifest["files"].items():
            path = root / name
            if name not in _BUNDLE_FILES - {"ai_run_manifest.json"} or not path.is_file():
                raise ValueError("AI_RUN_MANIFEST_INVALID")
            if expected != {"sha256": _digest(path), "size_bytes": path.stat().st_size}:
                raise ValueError("AI_RUN_FILE_HASH_MISMATCH")
        return manifest

    def record_user_adjustment(
        self,
        run_id: str,
        adjustment: Mapping[str, Any],
        *,
        actor: str,
        expected_revision: int,
    ) -> dict[str, Any]:
        self.summary(run_id)
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("AI_ADJUSTMENT_ACTOR_INVALID")
        path = self.workspace.design_dir / "ai" / "adjustments" / f"{run_id}.json"
        payload = {"schema_version": "1.0", "run_id": run_id, "revision": 0, "entries": []}
        if path.is_file():
            payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("revision") != expected_revision:
            raise ValueError("AI_ADJUSTMENT_REVISION_CONFLICT")
        entry = {
            "revision": expected_revision + 1,
            "actor": actor.strip(),
            "adjustment": thaw_json(adjustment),
        }
        payload["revision"] = entry["revision"]
        payload["entries"].append(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.tmp")
        if temporary.exists():
            raise ValueError("AI_ADJUSTMENT_STAGING_EXISTS")
        _write(temporary, payload)
        os.replace(temporary, path)
        return entry


__all__ = ["AiDesignService"]
