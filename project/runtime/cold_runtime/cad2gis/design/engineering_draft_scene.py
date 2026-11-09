"""Declared, verified context dependencies embedded in immutable native drafts."""

import shutil
from pathlib import Path

from cad2gis.commands.adapters.survey import _sha
from cad2gis.scene.conversion_artifacts import relative_file
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json, load_scene_package
from cad2gis.scene.service import SceneError

from .review import ReviewError


def scene_basis(path, output_crs):
    from pyproj import CRS

    from cad2gis.commands.adapters.scene_state import require_context_only

    try:
        path = Path(path)
        if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
            raise ValueError("DRAFT_SCENE_PATH_UNSAFE")
        loaded = load_scene_package(path)
        package = require_context_only(loaded.package.to_record())
        if not CRS.from_user_input(package.manifest.project_crs).equals(
            CRS.from_user_input(output_crs)
        ):
            raise ValueError("DRAFT_SCENE_CRS_MISMATCH")
        declaration = _read_json(relative_file(path, "scene_manifest.json"))
        names = {"scene_manifest.json", *declaration["files"]}
        files = {}
        for name in sorted(names):
            source = relative_file(path, name)
            files[name] = {"sha256": _sha(source), "size_bytes": source.stat().st_size}
        return {"business_digest": loaded.business_digest, "files": files,
                "project_uuid": str(package.manifest.project_uuid),
                "scene_uuid": str(package.manifest.scene_uuid),
                "package_digest": fingerprint(package)}
    except (SceneError, ValueError, OSError, KeyError, TypeError) as exc:
        raise ReviewError("Draft scene is invalid", code="DRAFT_SCENE_INVALID") from exc


def copy_scene(path, destination, expected, output_crs):
    if scene_basis(path, output_crs) != expected:
        raise ReviewError("Draft scene changed", code="DRAFT_SCENE_CHANGED")
    for name, record in expected["files"].items():
        source = relative_file(path, name)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if _sha(target) != record["sha256"] or target.stat().st_size != record["size_bytes"]:
            raise ReviewError("Draft scene copy changed", code="DRAFT_SCENE_CHANGED")
    if scene_basis(destination, output_crs) != expected:
        raise ReviewError("Draft scene changed", code="DRAFT_SCENE_CHANGED")


def verify_scene(root, basis, output_crs):
    if scene_basis(root / "context", output_crs) != basis:
        raise ReviewError("Draft scene changed", code="DRAFT_SCENE_CHANGED")
