"""Isolated, pinned impact previews with no engineering write authority."""

import json
import math
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError, check_cancelled
from cad2gis.scene.worker_process import run_worker

from .changeset import ChangePolicy, ChangeSet, apply_changeset
from .impact import preview_network_impact
from .impact_models import ImpactReport
from .preview import NetworkJob, NetworkPolicy, NetworkPreviewService


def evaluate(snapshot, policy, change_policy, changeset, *, cancelled=None):
    working = apply_changeset(snapshot, changeset, change_policy, cancelled=cancelled)
    report = preview_network_impact(snapshot, working, policy, cancelled=cancelled)
    return working, report


@dataclass(frozen=True)
class ImpactPreview:
    preview_id: UUID
    business_digest: str
    changeset_digest: str
    report: ImpactReport
    working_snapshot: ReadSnapshot
    expires_at: datetime


class ImpactPreviewService(NetworkPreviewService):
    def __init__(self, *, change_policies, **kwargs):
        super().__init__(**kwargs)
        rows = [
            ChangePolicy.model_validate(
                x.to_record() if isinstance(x, ChangePolicy) else x
            )
            for x in change_policies
        ]
        self.change_policies = {x.policy_ref: x for x in rows}
        if len(rows) != len(self.change_policies) or set(self.change_policies) != set(
            self.policies
        ):
            raise ValueError("one change policy is required for each network policy")

    def policy_binding(self, policy_ref):
        binding = super().policy_binding(policy_ref)
        policy = self.change_policies.get(policy_ref)
        if policy is None:
            raise SceneError("INVALID_REQUEST", reason="UNKNOWN_CHANGE_POLICY")
        # Revalidate mutable host registrations before hashing or using them.
        policy = ChangePolicy.model_validate(policy.to_record())
        binding["policy_digest"] = fingerprint(
            {"network": binding["policy_digest"], "changes": policy.canonical_record()}
        )
        return binding

    @staticmethod
    def _check(cancelled, timeout_seconds):
        if (
            type(timeout_seconds) not in {int, float}
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 1800
        ):
            raise SceneError("INVALID_REQUEST", reason="IMPACT_RUNTIME_LIMIT")
        deadline = time.monotonic() + timeout_seconds

        def check():
            check_cancelled(cancelled)
            if time.monotonic() >= deadline:
                raise SceneError("TIMEOUT", reason="IMPACT_PREVIEW_TIMEOUT")

        return check

    def prepare(
        self,
        snapshot,
        policy_ref,
        changeset,
        *,
        cancelled=None,
        timeout_seconds=120,
        ttl_seconds=900,
    ):
        check = self._check(cancelled, timeout_seconds)
        check()
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            raise SceneError("INVALID_REQUEST", reason="IMPACT_TTL_INVALID")
        try:
            snapshot = self._snapshot(snapshot)
            changeset = ChangeSet.model_validate(
                changeset.to_record() if isinstance(changeset, ChangeSet) else changeset
            )
            if changeset.base_fingerprint != fingerprint(snapshot):
                raise SceneError("VERSION_CONFLICT", reason="CHANGESET_BASE_CHANGED")
            job = self._job(snapshot, policy_ref)
            records = {
                "input_snapshot": snapshot.to_record(),
                "policy": self.policies[policy_ref].canonical_record(),
                "change_policy": self.change_policies[policy_ref].canonical_record(),
                "changeset": changeset.canonical_record(),
                "job": job.to_record(),
            }
            if (
                len(json.dumps(records, allow_nan=False).encode("utf-8"))
                > 64 * 1024 * 1024
            ):
                raise SceneError("INVALID_REQUEST", reason="IMPACT_INPUT_LIMIT")
            key = uuid4()
            staging = self.scratch_root / "staging" / str(key)
            staging.mkdir()
            try:
                for name, record in records.items():
                    (staging / (name + ".json")).write_text(
                        json.dumps(record, ensure_ascii=False), encoding="utf-8"
                    )
                result = run_worker(
                    self.python_executable,
                    "cad2gis.topology.impact_worker",
                    staging,
                    check,
                )
                status = _read_json(staging / "worker_status.json")
                if result != 0 or status.get("status") != "SUCCEEDED":
                    code = status.get("code", "IMPORT_FAILED")
                    if code not in {
                        "INVALID_REQUEST",
                        "VERSION_CONFLICT",
                        "NOT_FOUND",
                        "CONTEXT_MISMATCH",
                    }:
                        code = "IMPORT_FAILED"
                    raise SceneError(
                        code, reason=status.get("reason", "IMPACT_WORKER_FAILED")
                    )
                working = ReadSnapshot.model_validate(
                    _read_json(staging / "working_snapshot.json")
                )
                report = ImpactReport.model_validate(
                    _read_json(staging / "report.json")
                )
                digest = fingerprint(
                    {"working": working.to_record(), "report": report.to_record()}
                )
                check()
                freeze_artifacts(
                    staging,
                    {
                        "artifact_kind": "IMPACT_PREVIEW",
                        "preview_id": str(key),
                        "job": job.to_record(),
                        "changeset_digest": fingerprint(changeset.canonical_record()),
                        "business_digest": digest,
                        "expires_at": (
                            datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
                        ).isoformat(),
                    },
                )
                opened = self._open(staging, key, snapshot, check=check)
                check()
                staging.rename(self.scratch_root / "previews" / str(key))
                return opened
            finally:
                if staging.exists() and staging.resolve().is_relative_to(
                    self.scratch_root / "staging"
                ):
                    shutil.rmtree(staging)
        except SceneError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise SceneError("IMPORT_FAILED", reason="IMPACT_PREVIEW_FAILED") from exc

    def _open(self, root, preview_id, snapshot, *, check=lambda: None):
        check()
        pins = verify_artifacts(root)
        metadata = pins["metadata"]
        job = NetworkJob.model_validate(metadata["job"])
        self._owner(job)
        if metadata["artifact_kind"] != "IMPACT_PREVIEW" or metadata[
            "preview_id"
        ] != str(preview_id):
            raise SceneError("CONTEXT_MISMATCH")
        if job != self._job(snapshot, job.policy_ref):
            raise SceneError("VERSION_CONFLICT", reason="IMPACT_INPUT_CHANGED")
        expires = datetime.fromisoformat(metadata["expires_at"])
        if expires.tzinfo is None or expires <= datetime.now(timezone.utc):
            raise SceneError("PREVIEW_EXPIRED")
        original = ReadSnapshot.model_validate(
            _read_json(relative_file(root, "input_snapshot.json"))
        )
        policy = NetworkPolicy.model_validate(
            _read_json(relative_file(root, "policy.json"))
        )
        change_policy = ChangePolicy.model_validate(
            _read_json(relative_file(root, "change_policy.json"))
        )
        changeset = ChangeSet.model_validate(
            _read_json(relative_file(root, "changeset.json"))
        )
        if (
            _read_json(relative_file(root, "job.json")) != job.to_record()
            or fingerprint(original) != job.input_digest
            or fingerprint(
                {
                    "network": fingerprint(policy.canonical_record()),
                    "changes": change_policy.canonical_record(),
                }
            )
            != job.policy_digest
            or fingerprint(changeset.canonical_record()) != metadata["changeset_digest"]
        ):
            raise SceneError("IMPORT_FAILED", reason="IMPACT_BINDING_MISMATCH")
        working = ReadSnapshot.model_validate(
            _read_json(relative_file(root, "working_snapshot.json"))
        )
        report = ImpactReport.model_validate(
            _read_json(relative_file(root, "report.json"))
        )
        expected_working, expected_report = evaluate(
            original,
            policy,
            change_policy,
            changeset,
            cancelled=lambda: check() or False,
        )
        if working != expected_working or report != expected_report:
            raise SceneError("IMPORT_FAILED", reason="IMPACT_DERIVATION_MISMATCH")
        digest = fingerprint(
            {"working": working.to_record(), "report": report.to_record()}
        )
        if (
            digest != metadata["business_digest"]
            or verify_artifacts(root) != pins
            or job != self._job(snapshot, job.policy_ref)
        ):
            raise SceneError("IMPORT_FAILED", reason="IMPACT_DIGEST_MISMATCH")
        check()
        return ImpactPreview(
            UUID(str(preview_id)),
            digest,
            metadata["changeset_digest"],
            report,
            working,
            expires,
        )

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
            if metadata["artifact_kind"] != "IMPACT_PREVIEW":
                raise SceneError("INVALID_REQUEST")
            shutil.rmtree(root)
