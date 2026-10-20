"""Host-managed preview attestations, separate from portable bundle hashes.

This registry is registered host storage, like the existing execution store. A
bundle consumer can repack its files but cannot grant itself host attestation.
It does not defend against an owner who rewrites the host's own trusted store.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from cad2gis.scene.service import SceneError


def _path(scratch_root):
    root = Path(scratch_root).resolve(strict=True)
    path = root / "echo_preview_attestations.sqlite"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise SceneError("INVALID_REQUEST", reason="ECHO_REGISTRY_PATH_UNSAFE")
    return path


def _values(artifact_ref, project_uuid, actor_id, job_digest, manifest_digest):
    return str(artifact_ref), str(project_uuid), actor_id, job_digest, manifest_digest


def record_attestation(
    scratch_root, *, artifact_ref, project_uuid, actor_id, job_digest, manifest_digest
):
    path = _path(scratch_root)
    values = _values(artifact_ref, project_uuid, actor_id, job_digest, manifest_digest)
    try:
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS echo_previews (artifact_ref TEXT PRIMARY KEY, project_uuid TEXT NOT NULL, actor_id TEXT NOT NULL, job_digest TEXT NOT NULL, manifest_digest TEXT NOT NULL)"
            )
            old = connection.execute(
                "SELECT * FROM echo_previews WHERE artifact_ref=?", (values[0],)
            ).fetchone()
            if old is not None and old != values:
                raise SceneError("PREVIEW_MISMATCH", reason="ECHO_ATTESTATION_CHANGED")
            if old is None:
                connection.execute(
                    "INSERT INTO echo_previews VALUES (?,?,?,?,?)", values
                )
    except sqlite3.Error as exc:
        raise SceneError(
            "TRANSACTION_FAILED", reason="ECHO_PREVIEW_REGISTRY_UNAVAILABLE"
        ) from exc


def verify_attestation(
    scratch_root, *, artifact_ref, project_uuid, actor_id, job_digest, manifest_digest
):
    path = _path(scratch_root)
    values = _values(artifact_ref, project_uuid, actor_id, job_digest, manifest_digest)
    if not path.is_file():
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_ATTESTATION_REQUIRED")
    try:
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        ) as connection:
            row = connection.execute(
                "SELECT * FROM echo_previews WHERE artifact_ref=?", (values[0],)
            ).fetchone()
    except sqlite3.Error as exc:
        raise SceneError(
            "PREVIEW_MISMATCH", reason="ECHO_ATTESTATION_UNREADABLE"
        ) from exc
    if row != values:
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_ATTESTATION_CHANGED")
