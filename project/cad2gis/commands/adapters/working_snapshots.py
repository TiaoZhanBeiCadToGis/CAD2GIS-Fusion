"""Complete detached snapshot encoding and bounded, non-overwriting exports."""

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from uuid import uuid5

from pydantic import ValidationError

from cad2gis.commands.archive_models import (
    ExportedWorkingSnapshot,
    FrozenWorkingSnapshot,
    canonical_bytes,
    validate_output_name,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

MAX_SNAPSHOT_BYTES = 24 * 1024 * 1024
MAX_EXPORT_BYTES = 32 * 1024 * 1024


def make_snapshot(request, snapshot, *, execution_history=(), native_journal=None):
    body = {
        "artifact_version": "1.0",
        "artifact_kind": "WORKING_SNAPSHOT",
        "snapshot_ref": str(uuid5(request.request_id, "working-snapshot")),
        "freeze_request_id": str(request.request_id),
        "frozen_by": request.actor_id,
        "freeze_reason": request.parameters["reason"],
        "input_revision": snapshot.package.revision,
        "frozen_context": request.context.to_record(),
        "payload": snapshot.to_record(),
        "execution_history": list(execution_history),
        "native_journal": native_journal,
        "approval_state": "NOT_ENGINEERING_APPROVED",
        "publication_status": "NOT_PUBLISHED",
        "construction_grade": False,
    }
    body["content_digest"] = fingerprint(body)
    result = FrozenWorkingSnapshot.model_validate(body).to_record()
    if len(canonical_bytes(result)) > MAX_SNAPSHOT_BYTES:
        raise SceneError("INVALID_REQUEST", reason="WORKING_SNAPSHOT_SIZE_LIMIT")
    return result


def verify_snapshot(record):
    try:
        raw = record.to_record() if hasattr(record, "to_record") else record
        return FrozenWorkingSnapshot.model_validate(raw).payload.model_copy(deep=True)
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        raise SceneError("IMPORT_FAILED", reason="WORKING_SNAPSHOT_INVALID") from exc


def export_bytes(record, export_request_id, *, freeze_proof=None):
    verify_snapshot(record)
    value = ExportedWorkingSnapshot(
        export_request_id=export_request_id,
        snapshot=FrozenWorkingSnapshot.model_validate(record),
        snapshot_manifest_sha256=hashlib.sha256(canonical_bytes(record)).hexdigest(),
        freeze_proof=freeze_proof,
    )
    payload = canonical_bytes(value.to_record())
    if len(payload) > MAX_EXPORT_BYTES:
        raise SceneError("INVALID_REQUEST", reason="WORKING_EXPORT_SIZE_LIMIT")
    return payload


def safe_root(root):
    root = Path(root).absolute()
    try:
        for part in (root, *root.parents):
            if part.is_symlink() or getattr(
                part.lstat(), "st_file_attributes", 0
            ) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                raise SceneError("INVALID_REQUEST", reason="EXPORT_ROOT_UNSAFE")
        if not root.is_dir():
            raise SceneError(
                "CAPABILITY_UNAVAILABLE", reason="EXPORT_ROOT_NOT_REGISTERED"
            )
        return root.resolve(strict=True)
    except OSError as exc:
        raise SceneError(
            "CAPABILITY_UNAVAILABLE", reason="EXPORT_ROOT_UNAVAILABLE"
        ) from exc


def export_path(root, name):
    try:
        validate_output_name(name)
    except (ValueError, TypeError) as exc:
        raise SceneError("INVALID_REQUEST", reason="EXPORT_FILENAME_UNSAFE") from exc
    root = safe_root(root)
    target = root / name
    if target.is_symlink() or (
        target.exists()
        and getattr(target.lstat(), "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    ):
        raise SceneError("INVALID_REQUEST", reason="EXPORT_PATH_UNSAFE")
    return target


def publish_export(root, name, payload):
    target = export_path(root, name)
    if target.exists():
        raise SceneError("INVALID_REQUEST", reason="EXPORT_DESTINATION_EXISTS")
    if len(payload) > MAX_EXPORT_BYTES:
        raise SceneError("INVALID_REQUEST", reason="WORKING_EXPORT_SIZE_LIMIT")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".fw-working-export-", suffix=".tmp", dir=target.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            os.rename(
                temporary, target
            )  # Windows rename never replaces an existing destination.
        else:
            os.link(temporary, target)  # POSIX rename would replace; link is exclusive.
        return hashlib.sha256(payload).hexdigest()
    except FileExistsError as exc:
        raise SceneError("INVALID_REQUEST", reason="EXPORT_DESTINATION_EXISTS") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_export(path, *, expected_sha256):
    path = Path(path)

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("nonfinite JSON number")

    try:
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size > MAX_EXPORT_BYTES
        ):
            raise ValueError("unsafe or oversized export")
        with path.open("rb") as stream:
            payload = stream.read(MAX_EXPORT_BYTES + 1)
        if len(payload) > MAX_EXPORT_BYTES:
            raise ValueError("oversized export")
        if hashlib.sha256(payload).hexdigest() != expected_sha256:
            raise ValueError("export receipt checksum mismatch")
        record = ExportedWorkingSnapshot.model_validate(
            json.loads(
                payload.decode("utf-8"),
                object_pairs_hook=pairs,
                parse_constant=invalid,
            )
        )
        return verify_snapshot(record.snapshot.to_record())
    except (OSError, ValidationError, ValueError, TypeError, KeyError) as exc:
        raise SceneError("IMPORT_FAILED", reason="WORKING_EXPORT_INVALID") from exc
