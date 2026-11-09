"""Project generation-scoped proposals onto stable canonical facts and audit."""

from uuid import UUID

from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .incremental_artifacts import ensure_source_reviews_supported, source_pointer
from .workspace import read_workspace_snapshot


def proposal_key(row):
    props = row.properties if hasattr(row, "properties") else row.model_extra
    candidate = props.get("legacy_candidate_id")
    option = props.get("option_key")
    if candidate:
        return option, candidate
    if getattr(row, "object_type", None) == "DESIGN_OPTION":
        return option, "$option"
    return None


def proposal_value(row, records):
    value = row.to_record()
    for key in ("fw_uuid", "source_identity", "evidence_uuids"):
        value.pop(key, None)
    for endpoint in ("from_uuid", "to_uuid"):
        if endpoint in value and value[endpoint] in records:
            target = records[value[endpoint]]
            key = proposal_key(target)
            if key:
                value[endpoint] = {"candidate_identity": list(key)}
    return fingerprint(value)


def project_source(host, source, selected, generation=None):
    generation = generation or host._generation_source(
        selected["generation_execution_id"]
    )
    ensure_source_reviews_supported(generation)
    actual = source_pointer(generation)
    if any(
        actual[key] != selected["source"][key]
        for key in actual
        if key != "native_journal_digest"
    ):
        raise SceneError("VERSION_CONFLICT", reason="INSTALLED_GENERATION_CHANGED")
    bindings = IdentityBindings(
        host.bindings.project_uuid, generation.binding["dataset_id"]
    )
    generated = read_workspace_snapshot(
        generation.workspace.path,
        bindings,
        sample_kind=host.sample_kind,
        crs_confirmed=source.package.manifest.crs_confirmed,
    )
    result = source.model_copy(deep=True)
    removed = {
        row.fw_uuid
        for row in [*result.package.objects, *result.package.topology]
        if proposal_key(row)
    }
    result.package.objects = [
        row for row in result.package.objects if row.fw_uuid not in removed
    ]
    result.package.topology = [
        row for row in result.package.topology if row.fw_uuid not in removed
    ]
    result.package.evidence = [
        row for row in result.package.evidence if row.object_uuid not in removed
    ]
    result.package.issues = [
        row
        for row in result.package.issues
        if not removed.intersection(row.object_uuids)
    ]
    for name in ("objects", "topology"):
        getattr(result.package, name).extend(
            row for row in getattr(generated.package, name) if proposal_key(row)
        )
    incoming = {
        row.fw_uuid
        for row in [*generated.package.objects, *generated.package.topology]
        if proposal_key(row)
    }
    declared = {
        UUID(row["candidate_uuid"])
        for entries in generation.binding["candidate_identity_map"].values()
        for row in entries.values()
    }
    if not declared <= incoming:
        raise SceneError("VERSION_CONFLICT", reason="INSTALLED_IDENTITY_MAP_INCOMPLETE")
    result.package.evidence.extend(
        row for row in generated.package.evidence if row.object_uuid in incoming
    )
    result.package.issues.extend(
        row
        for row in generated.package.issues
        if incoming.intersection(row.object_uuids)
    )
    known_sources = {row.source_uuid for row in result.package.manifest.sources}
    result.package.manifest.sources.extend(
        row
        for row in generated.package.manifest.sources
        if row.transformation == "LEGACY_CANDIDATE_PROJECTION"
        and row.source_uuid not in known_sources
    )
    result.rich_candidates = generated.rich_candidates
    result.candidates = None
    for name in ("project_validation", "design_validation"):
        setattr(
            result,
            name,
            ValidationSummary(
                status="UNVERIFIABLE",
                blocking_count=sum(x.blocks_publication for x in result.package.issues),
                issue_uuids=[
                    x.fw_uuid for x in result.package.issues if x.blocks_publication
                ],
            ),
        )
    result.design_missing_items = sorted(
        set(result.design_missing_items)
        | set(generated.design_missing_items)
        | {"CURRENT_DESIGN_REVALIDATION_REQUIRED"}
    )
    result.source_binding["current_design"] = {
        "generation_execution_id": selected["generation_execution_id"],
        "source": actual,
        "installation_request_id": selected["installation_request_id"],
        "identity_links": selected["identity_links"],
        "requires_revalidation": True,
    }
    return ReadSnapshot.model_validate(result.to_record())


def rebind_locks(before, after, state, *, effective_locks=None):
    old = {
        str(row.fw_uuid): row
        for row in [*before.package.objects, *before.package.topology]
    }
    new_rows = [
        row
        for row in [*after.package.objects, *after.package.topology]
        if proposal_key(row)
    ]
    if len({proposal_key(row) for row in new_rows}) != len(new_rows):
        raise SceneError(
            "VERSION_CONFLICT", reason="INSTALL_CANDIDATE_IDENTITY_AMBIGUOUS"
        )
    new = {proposal_key(row): row for row in new_rows}
    new_records = {
        str(row.fw_uuid): row
        for row in [*after.package.objects, *after.package.topology]
    }
    locks = dict(state.locks)
    protected = locks if effective_locks is None else effective_locks
    links = []
    for key, row in old.items():
        match = proposal_key(row)
        if not match:
            continue
        target = new.get(match)
        links.append(
            {
                "previous_uuid": key,
                "current_uuid": str(target.fw_uuid) if target else None,
                "native_candidate_id": match[1],
                "option_key": match[0],
                "status": "REBOUND" if target else "REMOVED",
            }
        )
        if key in protected:
            lock = protected[key]
            if (
                lock.get("value_digest") != fingerprint(row)
                or target is None
                or proposal_value(row, old) != proposal_value(target, new_records)
            ):
                raise SceneError(
                    "VERSION_CONFLICT", reason="INSTALL_MANUAL_LOCK_VALUE_CONFLICT"
                )
            if key in locks:
                locks.pop(key)
                locks[str(target.fw_uuid)] = {
                    **lock,
                    "object_uuid": str(target.fw_uuid),
                    "value_digest": fingerprint(target),
                    "rebound_from_uuid": key,
                }
    state.locks = locks
    return sorted(links, key=lambda x: x["previous_uuid"])
