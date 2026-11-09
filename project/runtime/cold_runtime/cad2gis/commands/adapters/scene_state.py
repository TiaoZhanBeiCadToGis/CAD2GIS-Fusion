"""Context-only working projection; engineering facts never enter this overlay."""

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import EngineeringPackage, SceneManifest
from cad2gis.scene.service import SceneError


def require_context_only(package):
    package = EngineeringPackage.model_validate(package)
    if any(
        getattr(package, name)
        for name in (
            "objects",
            "planning",
            "topology",
            "carriers",
            "ports",
            "fibres",
            "splices",
            "reviews",
            "receipt_uuids",
        )
    ):
        raise SceneError("INVALID_REQUEST", reason="CONTEXT_ONLY_SCENE_REQUIRED")
    if not package.manifest.crs_confirmed:
        raise SceneError("CRS_REQUIRED")
    return package


def context_package(snapshot):
    package = snapshot.package
    ids = {x.fw_uuid for x in package.context} | {
        x.fw_uuid for x in package.manifest.admin_areas
    }
    sources = {x.source_uuid for x in package.context} | {
        x.source_uuid for x in package.manifest.admin_areas
    }
    evidence = [x for x in package.evidence if x.object_uuid in ids]
    issues = []
    for issue in package.issues:
        touched = set(issue.object_uuids) & ids
        if touched:
            if not set(issue.object_uuids) <= ids:
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE", reason="CONTEXT_CROSS_DOMAIN_REFERENCES"
                )
            issues.append(issue)
    old = package.manifest
    manifest = SceneManifest(
        project_uuid=old.project_uuid,
        scene_uuid=old.scene_uuid,
        versions=old.versions,
        sample_kind=old.sample_kind,
        project_crs=old.project_crs,
        crs_confirmed=old.crs_confirmed,
        aoi=old.aoi,
        sources=[x for x in old.sources if x.source_uuid in sources],
        admin_areas=old.admin_areas,
        admin_confirmation=getattr(old, "admin_confirmation", None),
        missing_items=list(snapshot.source_binding.get("scene_missing_items", [])),
        input_role="PUBLIC_CONTEXT",
        scope="CONTEXT_ONLY",
        capabilities={"context.read": "READ", "engineering.write": "UNSUPPORTED"},
    )
    return EngineeringPackage(
        manifest=manifest,
        context=package.context,
        evidence=evidence,
        issues=issues,
    )


def overlay_scene(snapshot, value):
    from pyproj import CRS

    scene = require_context_only(value["package"])
    old = context_package(snapshot)
    manifest = snapshot.package.manifest
    if (
        scene.manifest.project_uuid,
        scene.manifest.scene_uuid,
        scene.manifest.sample_kind,
    ) != (
        manifest.project_uuid,
        manifest.scene_uuid,
        manifest.sample_kind,
    ):
        raise SceneError("CONTEXT_MISMATCH", reason="MANAGED_SCENE_SCOPE_MISMATCH")
    if not manifest.crs_confirmed or not CRS.from_user_input(
        scene.manifest.project_crs
    ).equals(CRS.from_user_input(manifest.project_crs)):
        raise SceneError("CRS_REQUIRED", reason="MANAGED_SCENE_CRS_MISMATCH")
    removed_evidence = {x.fw_uuid for x in old.evidence}
    removed_sources = {x.source_uuid for x in old.manifest.sources}
    removed_issues = {x.fw_uuid for x in old.issues}
    result = snapshot.model_copy(deep=True)
    package = result.package
    if any(
        x.source_uuid in removed_sources and x.fw_uuid not in removed_evidence
        for x in package.evidence
    ):
        raise SceneError(
            "CAPABILITY_UNAVAILABLE", reason="CONTEXT_SOURCE_USED_BY_ENGINEERING"
        )
    for name in ("objects", "planning", "topology", "carriers", "splices", "reviews"):
        if any(
            set(getattr(x, "evidence_uuids", [])) & removed_evidence
            for x in getattr(package, name)
        ):
            raise SceneError(
                "CAPABILITY_UNAVAILABLE", reason="CONTEXT_EVIDENCE_USED_BY_ENGINEERING"
            )
    remaining_sources = [
        x for x in manifest.sources if x.source_uuid not in removed_sources
    ]
    if {x.source_uuid for x in remaining_sources} & {
        x.source_uuid for x in scene.manifest.sources
    }:
        raise SceneError("VERSION_CONFLICT", reason="CONTEXT_SOURCE_UUID_COLLISION")
    package.context = scene.context
    package.evidence = [
        x for x in package.evidence if x.fw_uuid not in removed_evidence
    ] + scene.evidence
    package.issues = [
        x for x in package.issues if x.fw_uuid not in removed_issues
    ] + scene.issues
    package.manifest.sources = remaining_sources + scene.manifest.sources
    package.manifest.admin_areas = scene.manifest.admin_areas
    package.manifest.aoi = scene.manifest.aoi
    package.manifest.admin_confirmation = getattr(
        scene.manifest, "admin_confirmation", None
    )
    previous_missing = set(result.source_binding.get("scene_missing_items", []))
    missing = set(scene.manifest.missing_items) - {"ENGINEERING_WORKSPACE_NOT_CREATED"}
    package.manifest.missing_items = sorted(
        (set(package.manifest.missing_items) - previous_missing) | missing
    )
    for name in ("project_missing_items", "design_missing_items"):
        setattr(
            result,
            name,
            sorted((set(getattr(result, name)) - previous_missing) | missing),
        )
    result.source_binding["scene_missing_items"] = sorted(missing)
    result.source_binding.pop("context_scene", None)
    result.source_binding["scene_working_snapshot"] = value
    # Removed context diagnostics must not leave dangling validation references.
    for name in ("project_validation", "design_validation"):
        validation = getattr(result, name)
        validation.issue_uuids = [
            x for x in validation.issue_uuids if x not in removed_issues
        ]
    try:
        return ReadSnapshot.model_validate(result.to_record())
    except ValueError as exc:
        raise SceneError(
            "INVALID_REQUEST", reason="MANAGED_SCENE_REFERENCE_CONFLICT"
        ) from exc
