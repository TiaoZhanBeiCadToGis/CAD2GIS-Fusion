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


def attach_scene_snapshot(snapshot, directory):
    """Attach validated background lineage without creating engineering facts."""
    from pyproj import CRS

    manifest = snapshot.package.manifest
    scene = read_scene_snapshot(
        directory,
        expected_project_uuid=manifest.project_uuid,
        expected_scene_uuid=manifest.scene_uuid,
    )
    context = scene.package
    if context.manifest.sample_kind != manifest.sample_kind:
        raise SnapshotError("CONTEXT_MISMATCH", reason="CONTEXT_SCENE_SAMPLE_MISMATCH")
    if (
        not context.manifest.crs_confirmed
        or not context.manifest.project_crs
        or not manifest.project_crs
        or not CRS.from_user_input(context.manifest.project_crs).equals(
            CRS.from_user_input(manifest.project_crs)
        )
    ):
        raise SnapshotError("CRS_REQUIRED", reason="CONTEXT_SCENE_CRS_MISMATCH")
    if (
        context.objects
        or context.topology
        or context.planning
        or context.carriers
        or context.fibres
        or context.ports
        or context.splices
        or context.reviews
    ):
        raise SnapshotError("INVALID_REQUEST", reason="CONTEXT_ONLY_SCENE_REQUIRED")
    record = snapshot.to_record()
    package = record["package"]
    extra = context.to_record()
    for name in ["context", "evidence", "issues"]:
        package[name].extend(extra[name])
    package["manifest"]["sources"].extend(extra["manifest"]["sources"])
    package["manifest"]["admin_areas"].extend(extra["manifest"]["admin_areas"])
    package["manifest"]["aoi"] = extra["manifest"].get("aoi")
    package["manifest"]["admin_confirmation"] = extra["manifest"].get(
        "admin_confirmation"
    )
    missing = set(context.manifest.missing_items) - {
        "ENGINEERING_WORKSPACE_NOT_CREATED"
    }
    for key in ["project_missing_items", "design_missing_items"]:
        record[key] = sorted(set(record[key]) | missing)
    package["manifest"]["missing_items"] = sorted(
        set(package["manifest"]["missing_items"]) | missing
    )
    record["source_binding"]["context_scene"] = scene.source_binding
    record["source_binding"]["scene_missing_items"] = sorted(missing)
    try:
        return ReadSnapshot.model_validate(record)
    except ValueError as exc:
        raise SnapshotError(
            "INVALID_REQUEST", reason="CONTEXT_SCENE_REFERENCE_CONFLICT"
        ) from exc
