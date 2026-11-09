"""Adopt an existing registered context package without retaining its location."""

import shutil
from pathlib import Path
from uuid import UUID

from cad2gis.scene.conversion_artifacts import relative_file
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json, load_scene_package
from cad2gis.scene.service import ContextResource, SceneError

from .scene_runtime import check
from .scene_state import require_context_only
from .survey import _sha


def adopt(adapter, path, key, package):
    root = adapter.host.context_scene_path
    if root is None:
        raise SceneError(
            "CAPABILITY_UNAVAILABLE", reason="SCENE_SNAPSHOT_ADOPTION_REQUIRED"
        )
    from .scene_artifacts import safe_directory

    root = safe_directory(root)
    loaded = load_scene_package(root)
    source = require_context_only(loaded.package.to_record())
    if (
        source.manifest.project_uuid,
        source.manifest.scene_uuid,
        source.manifest.sample_kind,
    ) != (
        package.manifest.project_uuid,
        package.manifest.scene_uuid,
        package.manifest.sample_kind,
    ) or fingerprint([x.to_record() for x in source.context]) != fingerprint(
        [x.to_record() for x in package.context]
    ):
        raise SceneError("CONTEXT_MISMATCH", reason="SCENE_ADOPTION_SCOPE_MISMATCH")
    declaration = _read_json(relative_file(root, "scene_manifest.json"))
    target = path / "baseline"
    for name in [*declaration["files"], "scene_manifest.json"]:
        check()
        original = relative_file(root, name)
        copied = target / name
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, copied)
        if _sha(copied) != _sha(original):
            raise SceneError("VERSION_CONFLICT", reason="SCENE_ADOPTION_SOURCE_CHANGED")
    if load_scene_package(target).business_digest != loaded.business_digest:
        raise SceneError("VERSION_CONFLICT", reason="SCENE_ADOPTION_SOURCE_CHANGED")
    mapping = _read_json(relative_file(target, "mapping/context.json"))
    # Legacy containers did not attribute every missing code to one source.
    # Keep unattributed uncertainty instead of discarding it on a subset build.
    inherited_missing = sorted(
        set(source.manifest.missing_items)
        - {
            "ENGINEERING_WORKSPACE_NOT_CREATED",
            "ADMIN_AREA_UNAVAILABLE",
            "ADMIN_CONFIRMATION_REQUIRED",
            "SCENE_PACKAGE_NOT_BUILT",
            "CONTEXT_REIMPORT_REQUIRED",
            "SOURCE_LICENSE_NOT_RECORDED",
        }
    )
    snapshots = {}
    for item in source.manifest.sources:
        try:
            ref, name = item.source_ref, item.source_name
            if (
                item.identity.provider != "local-context"
                or not isinstance(name, str)
                or Path(name).name != name
            ):
                raise ValueError("unsupported source metadata")
            files = item.source_files
            resource = ContextResource(
                source_ref=ref,
                source_id=UUID(item.identity.native_id),
                path="sources/" + str(item.source_uuid) + "/" + name,
                role=item.role,
                identity_field=item.identity_field,
                layer=item.layer,
                input_role="PUBLIC_CONTEXT",
                sample_kind=source.manifest.sample_kind,
                license=item.license,
                captured_at=item.captured_at,
                attachments=[
                    x
                    for x in files
                    if x != name and Path(x).suffix.lower() in {".json", ".txt"}
                ],
                acquisition=getattr(item, "acquisition", {}),
                missing_items=inherited_missing,
            )
            if ref not in mapping or not isinstance(mapping[ref], dict):
                raise ValueError("missing mapping")
        except (AttributeError, ValueError, TypeError) as exc:
            raise SceneError(
                "CAPABILITY_UNAVAILABLE",
                reason="SCENE_SOURCE_METADATA_ADAPTER_REQUIRED",
            ) from exc
        snapshots[str(item.source_uuid)] = {
            "artifact_ref": str(key),
            "package_subdir": "baseline",
            "manifest_sha256": _sha(target / "scene_manifest.json"),
            "resource": resource.to_record(),
            "mapping": mapping[ref],
        }
    return snapshots
