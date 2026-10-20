"""Offline scene READ boundary shared by QGIS, script and Agent consumers."""

from pathlib import Path
from uuid import UUID

from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.real import ReadSnapshot, RealCommandProvider, SnapshotError


def read_scene_snapshot(directory, *, expected_project_uuid, expected_scene_uuid):
    from cad2gis.scene.package import _read_json, load_scene_package
    from cad2gis.scene.service import SceneError

    from .survey import _sha

    if not isinstance(expected_project_uuid, UUID) or not isinstance(
        expected_scene_uuid, UUID
    ):
        raise TypeError("trusted assigned project and scene UUIDs required")
    root = Path(directory)
    try:
        manifest_path = root / "scene_manifest.json"
        before = _sha(manifest_path)
        loaded = load_scene_package(root)
        package = loaded.package
        if (package.manifest.project_uuid, package.manifest.scene_uuid) != (
            expected_project_uuid,
            expected_scene_uuid,
        ):
            raise SnapshotError("CONTEXT_MISMATCH")
        manifest = _read_json(manifest_path)
        if before != _sha(manifest_path) or any(
            _sha(root / relative) != item["sha256"]
            for relative, item in manifest["files"].items()
        ):
            raise SnapshotError("VERSION_CONFLICT", reason="SCENE_CHANGED_DURING_READ")
        missing = package.manifest.missing_items
        return ReadSnapshot(
            package=package,
            project_validation=ValidationSummary(
                status="UNVERIFIABLE" if missing else "PASS"
            ),
            design_validation=ValidationSummary(status="UNVERIFIABLE"),
            project_missing_items=list(missing),
            design_missing_items=sorted(
                set(missing) | {"ENGINEERING_RULES_NOT_EVALUATED"}
            ),
            source_binding={
                "kind": "OFFLINE_CONTEXT_SCENE",
                "container_manifest_sha256": before,
                "business_digest": loaded.business_digest,
            },
        )
    except SceneError as exc:
        raise SnapshotError(exc.code, **exc.details) from exc
    except OSError as exc:
        raise SnapshotError(
            "CAPABILITY_UNAVAILABLE", reason="SCENE_UNAVAILABLE"
        ) from exc


def open_scene_provider(
    directory,
    *,
    expected_project_uuid,
    expected_scene_uuid,
    actor_id,
    allowed_channel,
    contract_version="1.2",
):
    # The host supplies the registered path and trusted caller. Request JSON never
    # chooses a filesystem path, namespace, actor or access channel.
    return RealCommandProvider(
        lambda: read_scene_snapshot(
            directory,
            expected_project_uuid=expected_project_uuid,
            expected_scene_uuid=expected_scene_uuid,
        ),
        actor_id=actor_id,
        allowed_channel=allowed_channel,
        contract_version=contract_version,
    )
