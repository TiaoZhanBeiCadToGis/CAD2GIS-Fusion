"""Pinned, isolated current-network previews; no engineering mutations."""

import hashlib
import importlib.metadata
import json
import math
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from cad2gis.commands.models import WireModel
from cad2gis.commands.real import ReadSnapshot
from cad2gis.engine_identity import engine_identity
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import Digest, Text, fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError, check_cancelled
from cad2gis.scene.worker_process import run_worker

from .assembly import AssemblyRules, NetworkSnapshot, build_network_snapshot
from .issue_models import IssueInventory, NetworkIssueRules
from .issues import analyze_network_issues


class NetworkPolicy(WireModel):
    policy_ref: Text
    assembly_rules: AssemblyRules
    issue_rules: NetworkIssueRules

    def canonical_record(self):
        value = self.to_record()
        for name in (
            "connection_types",
            "carrier_connection_types",
            "root_uuids",
            "endpoint_fields",
        ):
            value["assembly_rules"][name].sort()
        value["issue_rules"] = self.issue_rules.canonical_record()
        return value


class NetworkJob(WireModel):
    project_uuid: UUID
    scene_uuid: UUID
    actor_id: Text
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    input_digest: Digest
    policy_ref: Text
    policy_digest: Digest
    engine_digest: Digest


@dataclass(frozen=True)
class NetworkPreview:
    preview_id: UUID
    business_digest: str
    network: NetworkSnapshot
    inventory: IssueInventory
    expires_at: datetime


class NetworkPreviewService:
    def __init__(
        self,
        *,
        project_uuid,
        scene_uuid,
        actor_id,
        sample_kind,
        scratch_root,
        policies,
        python_executable=None,
    ):
        self.project_uuid, self.scene_uuid = (
            UUID(str(project_uuid)),
            UUID(str(scene_uuid)),
        )
        if (
            not isinstance(actor_id, str)
            or not actor_id.strip()
            or sample_kind not in {"REAL", "SYNTHETIC_TEST"}
        ):
            raise ValueError("trusted network actor and sample classification required")
        self.actor_id, self.sample_kind = actor_id, sample_kind
        parsed = [
            NetworkPolicy.model_validate(
                x.to_record() if isinstance(x, NetworkPolicy) else x
            )
            for x in policies
        ]
        self.policies = {x.policy_ref: x for x in parsed}
        if len(self.policies) != len(parsed) or not parsed:
            raise ValueError("unique registered network policies required")
        self.python_executable = Path(python_executable or sys.executable).resolve(
            strict=True
        )
        if (
            python_executable is None
            and not self.python_executable.name.lower().startswith(("python", "pypy"))
        ):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="PYTHON_RUNTIME_REQUIRED")
        if not self.python_executable.is_file():
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="PYTHON_RUNTIME_REQUIRED")
        self.scratch_root = Path(scratch_root).resolve()
        self.scratch_root.mkdir(parents=True, exist_ok=True)
        for name in ("staging", "previews"):
            path = self.scratch_root / name
            path.mkdir(exist_ok=True)
            if path.is_symlink() or path.resolve().parent != self.scratch_root:
                raise SceneError("INVALID_REQUEST", reason="NETWORK_SCRATCH_INVALID")

    def _engine_digest(self):
        dependencies = {}
        for name in ("pydantic", "shapely", "pyproj"):
            try:
                dependencies[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                dependencies[name] = "NOT_INSTALLED"
        return fingerprint(
            {
                "engine": engine_identity(),
                "python_sha256": hashlib.sha256(
                    self.python_executable.read_bytes()
                ).hexdigest(),
                "dependencies": dependencies,
            }
        )

    def policy_binding(self, policy_ref):
        policy = self.policies.get(policy_ref)
        if policy is None:
            raise SceneError("INVALID_REQUEST", reason="UNKNOWN_NETWORK_POLICY")
        return {
            "policy_digest": fingerprint(policy.canonical_record()),
            "engine_digest": self._engine_digest(),
        }

    def _snapshot(self, snapshot):
        value = ReadSnapshot.model_validate(
            snapshot.to_record() if isinstance(snapshot, ReadSnapshot) else snapshot
        )
        manifest = value.package.manifest
        if (manifest.project_uuid, manifest.scene_uuid, manifest.sample_kind) != (
            self.project_uuid,
            self.scene_uuid,
            self.sample_kind,
        ):
            raise SceneError("CONTEXT_MISMATCH")
        return value

    def _job(self, snapshot, policy_ref):
        return NetworkJob(
            project_uuid=self.project_uuid,
            scene_uuid=self.scene_uuid,
            actor_id=self.actor_id,
            sample_kind=self.sample_kind,
            input_digest=fingerprint(snapshot),
            policy_ref=policy_ref,
            **self.policy_binding(policy_ref),
        )

    def prepare(
        self,
        snapshot,
        policy_ref,
        *,
        cancelled=None,
        timeout_seconds=120,
        ttl_seconds=900,
    ):
        if (
            type(timeout_seconds) not in {int, float}
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 1800
            or type(ttl_seconds) is not int
            or not 1 <= ttl_seconds <= 3600
        ):
            raise SceneError("INVALID_REQUEST", reason="NETWORK_RUNTIME_LIMIT")
        deadline = time.monotonic() + timeout_seconds

        def check():
            check_cancelled(cancelled)
            if time.monotonic() >= deadline:
                raise SceneError("TIMEOUT", reason="NETWORK_PREVIEW_TIMEOUT")

        check()
        snapshot = self._snapshot(snapshot)
        job = self._job(snapshot, policy_ref)
        policy = self.policies[policy_ref].canonical_record()
        encoded = json.dumps(snapshot.to_record(), ensure_ascii=False).encode("utf-8")
        if len(encoded) > 64 * 1024 * 1024:
            raise SceneError("INVALID_REQUEST", reason="NETWORK_INPUT_LIMIT")
        check()
        preview_id = uuid4()
        staging = self.scratch_root / "staging" / str(preview_id)
        staging.mkdir()
        try:
            (staging / "input_snapshot.json").write_bytes(encoded)
            (staging / "policy.json").write_text(json.dumps(policy), encoding="utf-8")
            (staging / "job.json").write_text(
                json.dumps(job.to_record()), encoding="utf-8"
            )
            code = run_worker(
                self.python_executable,
                "cad2gis.topology.network_worker",
                staging,
                check,
            )
            status = _read_json(staging / "worker_status.json")
            if code != 0 or status.get("status") != "SUCCEEDED":
                raise SceneError(
                    status.get("code", "IMPORT_FAILED"),
                    reason=status.get("reason", "NETWORK_WORKER_FAILED"),
                )
            network = NetworkSnapshot.model_validate(
                _read_json(staging / "network.json")
            )
            inventory = IssueInventory.model_validate(
                _read_json(staging / "inventory.json")
            )
            digest = fingerprint(
                {"network": network.to_record(), "inventory": inventory.to_record()}
            )
            check()
            expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            freeze_artifacts(
                staging,
                {
                    "artifact_kind": "NETWORK_PREVIEW",
                    "preview_id": str(preview_id),
                    "job": job.to_record(),
                    "business_digest": digest,
                    "expires_at": expires.isoformat(),
                },
            )
            result = self._open(staging, preview_id, snapshot, check=check)
            check()
            staging.rename(self.scratch_root / "previews" / str(preview_id))
            return result
        except SceneError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise SceneError("IMPORT_FAILED", reason="NETWORK_PREVIEW_FAILED") from exc
        finally:
            if staging.exists() and staging.resolve().is_relative_to(
                self.scratch_root / "staging"
            ):
                shutil.rmtree(staging)

    def _owner(self, job):
        if (job.project_uuid, job.scene_uuid, job.actor_id, job.sample_kind) != (
            self.project_uuid,
            self.scene_uuid,
            self.actor_id,
            self.sample_kind,
        ):
            raise SceneError("CONTEXT_MISMATCH")

    def _open(self, root, preview_id, snapshot, *, check=lambda: None):
        pins = verify_artifacts(root)
        metadata = pins["metadata"]
        job = NetworkJob.model_validate(metadata["job"])
        self._owner(job)
        if metadata["artifact_kind"] != "NETWORK_PREVIEW" or metadata[
            "preview_id"
        ] != str(preview_id):
            raise SceneError("CONTEXT_MISMATCH")
        if job != self._job(snapshot, job.policy_ref):
            raise SceneError("VERSION_CONFLICT", reason="NETWORK_INPUT_CHANGED")
        expires = datetime.fromisoformat(metadata["expires_at"])
        if expires.tzinfo is None or expires <= datetime.now(timezone.utc):
            raise SceneError("PREVIEW_EXPIRED")
        if _read_json(relative_file(root, "job.json")) != job.to_record():
            raise SceneError("IMPORT_FAILED", reason="NETWORK_JOB_MISMATCH")
        original = ReadSnapshot.model_validate(
            _read_json(relative_file(root, "input_snapshot.json"))
        )
        policy = NetworkPolicy.model_validate(
            _read_json(relative_file(root, "policy.json"))
        )
        if (
            fingerprint(original) != job.input_digest
            or fingerprint(policy.canonical_record()) != job.policy_digest
        ):
            raise SceneError("IMPORT_FAILED", reason="NETWORK_INPUT_MISMATCH")
        check()
        network = NetworkSnapshot.model_validate(
            _read_json(relative_file(root, "network.json"))
        )
        inventory = IssueInventory.model_validate(
            _read_json(relative_file(root, "inventory.json"))
        )
        expected_network = build_network_snapshot(
            original.package, policy.assembly_rules, cancelled=lambda: check() or False
        )
        expected_inventory = analyze_network_issues(
            expected_network, policy.issue_rules, cancelled=lambda: check() or False
        )
        if network != expected_network or inventory != expected_inventory:
            raise SceneError("IMPORT_FAILED", reason="NETWORK_DERIVATION_MISMATCH")
        digest = fingerprint(
            {"network": network.to_record(), "inventory": inventory.to_record()}
        )
        if digest != metadata["business_digest"]:
            raise SceneError("IMPORT_FAILED", reason="NETWORK_DIGEST_MISMATCH")
        if verify_artifacts(root) != pins or self._job(snapshot, job.policy_ref) != job:
            raise SceneError("VERSION_CONFLICT", reason="NETWORK_INPUT_CHANGED")
        check()
        return NetworkPreview(
            UUID(str(preview_id)), digest, network, inventory, expires
        )

    def open(self, preview_id, snapshot, *, cancelled=None, timeout_seconds=120):
        if (
            type(timeout_seconds) not in {int, float}
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 1800
        ):
            raise SceneError("INVALID_REQUEST", reason="NETWORK_RUNTIME_LIMIT")
        deadline = time.monotonic() + timeout_seconds

        def check():
            check_cancelled(cancelled)
            if time.monotonic() >= deadline:
                raise SceneError("TIMEOUT", reason="NETWORK_PREVIEW_TIMEOUT")

        check()
        try:
            key = UUID(str(preview_id))
            root = self.scratch_root / "previews" / str(key)
            if root.is_symlink() or not root.resolve().is_relative_to(
                self.scratch_root / "previews"
            ):
                raise SceneError("INVALID_REQUEST")
            if not root.is_dir():
                raise SceneError("PREVIEW_NOT_FOUND")
            return self._open(root, key, self._snapshot(snapshot), check=check)
        except SceneError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise SceneError("IMPORT_FAILED", reason="NETWORK_PREVIEW_INVALID") from exc

    def discard(self, preview_id):
        root = self.scratch_root / "previews" / str(UUID(str(preview_id)))
        if root.is_symlink() or not root.resolve().is_relative_to(
            self.scratch_root / "previews"
        ):
            raise SceneError("INVALID_REQUEST")
        if root.exists():
            metadata = _read_json(relative_file(root, "conversion_bundle.json"))[
                "metadata"
            ]
            self._owner(NetworkJob.model_validate(metadata["job"]))
            if metadata["artifact_kind"] != "NETWORK_PREVIEW":
                raise SceneError("INVALID_REQUEST")
            shutil.rmtree(root)
