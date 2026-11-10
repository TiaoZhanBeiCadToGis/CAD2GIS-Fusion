"""Restore public observation evidence when opening a bootstrapped native copy."""

from ..real import ReadSnapshot, SnapshotError
from .survey import read_public_survey_snapshot


def attach_public_survey_snapshot(snapshot, input_manifest, bindings):
    public = read_public_survey_snapshot(
        input_manifest,
        bindings,
        sample_kind=snapshot.package.manifest.sample_kind,
        ruleset_version=snapshot.package.manifest.versions.ruleset,
        crs_confirmed=snapshot.package.manifest.crs_confirmed,
    )
    observed = public.package
    manifest = snapshot.package.manifest
    if (manifest.project_uuid, manifest.scene_uuid) != (
        observed.manifest.project_uuid,
        observed.manifest.scene_uuid,
    ):
        raise SnapshotError("CONTEXT_MISMATCH", reason="PUBLIC_SURVEY_SCOPE_MISMATCH")
    source = next(x for x in observed.manifest.sources if x.query == "PUBLIC_GIS")
    if not manifest.sources or manifest.sources[0].sha256 != source.sha256:
        # Original evidence cannot silently classify a different installed source.
        raise SnapshotError(
            "CAPABILITY_UNAVAILABLE", reason="PUBLIC_SURVEY_SOURCE_ADAPTER_REQUIRED"
        )
    record = snapshot.to_record()
    package = record["package"]
    by_uuid = {x["fw_uuid"]: x for x in package["objects"]}
    unconfirmed_selection = {
        str(e.object_uuid)
        for e in observed.evidence
        if e.field_name == "__SELECTION__"
        and getattr(e, "legacy_status", None) in {"SYNTHETIC", "UNRESOLVED"}
    }
    for obj in observed.objects:
        row = by_uuid.get(str(obj.fw_uuid))
        if row is None or row["object_type"] != obj.object_type:
            raise SnapshotError(
                "CONTEXT_MISMATCH", reason="PUBLIC_SURVEY_IDENTITY_MISMATCH"
            )
        assumed = (
            str(obj.fw_uuid) in unconfirmed_selection
            or obj.state == "UNKNOWN"
            or row["state"] == "UNKNOWN"
        )
        row["state"] = "UNKNOWN" if assumed else obj.state
        row["properties"]["input_role"] = (
            "TEST_ASSUMPTION" if assumed else obj.properties["input_role"]
        )
        row["evidence_uuids"].extend(str(x) for x in obj.evidence_uuids)
    package["manifest"]["sources"].extend(
        x.to_record() for x in observed.manifest.sources
    )
    package["evidence"].extend(x.to_record() for x in observed.evidence)
    package["issues"].extend(x.to_record() for x in observed.issues)
    for field in ["project_missing_items", "design_missing_items"]:
        record[field] = sorted(set(record[field]) | set(getattr(public, field)))
    selection_missing = (
        {"RESOURCE_ASSUMPTIONS_UNCONFIRMED"} if unconfirmed_selection else set()
    )
    record["design_missing_items"] = sorted(
        set(record["design_missing_items"]) | selection_missing
    )
    package["manifest"]["missing_items"] = sorted(
        set(package["manifest"]["missing_items"])
        | set(observed.manifest.missing_items)
        | selection_missing
    )
    record["source_binding"]["public_survey_evidence"] = public.source_binding
    try:
        return ReadSnapshot.model_validate(record)
    except ValueError as exc:
        raise SnapshotError(
            "INVALID_REQUEST", reason="PUBLIC_SURVEY_REFERENCE_CONFLICT"
        ) from exc
