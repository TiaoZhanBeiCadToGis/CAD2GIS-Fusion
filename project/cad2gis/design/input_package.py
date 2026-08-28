"""Read and validate evidence-preserving assisted-design input packages.

The adapter deliberately stops at the input boundary.  It verifies the frozen
identity, loads detached in-memory GeoDataFrames, and exposes explicit source
references without repairing geometry, filling business values, or writing to
the upstream CAD2GIS delivery.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Sequence

import geopandas as gpd
import pandas as pd
import pyogrio
import yaml
from pyproj import CRS

from scripts.freeze_design_input import (
    BUSINESS_LAYERS,
    MISSING_EVIDENCE,
    REQUIRED_MANIFEST_FIELDS,
    validate_manifest_dict,
)


class DesignInputError(RuntimeError):
    """A hard failure that prevents the frozen input identity being trusted."""

    def __init__(self, code: str, message: str, **context: Any) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.context = MappingProxyType(dict(context))


@dataclass(frozen=True)
class InputValidationIssue:
    """A non-mutating diagnostic that downstream readiness checks can consume."""

    code: str
    message: str
    severity: str = "WARNING"
    layer: str | None = None
    object_reference: str | None = None
    evidence_reference: str | None = None
    context: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FrozenInputFile:
    """One hash-verified file recorded by the design-input manifest."""

    role: str
    reference: str
    path: Path
    sha256: str
    size_bytes: int | None = None
    extensions: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DesignInputManifest:
    """Stable manifest view with lossless access to future Task 1 fields."""

    path: Path
    manifest_schema_version: str
    freeze_status: str
    conversion_run_id: str
    rule_version: str
    project_profile: str
    output_crs: str | None
    crs_status: str
    layer_counts: Mapping[str, int]
    absence_reasons: Mapping[str, str]
    evidence_package_ref: tuple[str, ...]
    unresolved_items: tuple[Mapping[str, Any], ...]
    files: tuple[FrozenInputFile, ...]
    raw: Mapping[str, Any]
    extensions: Mapping[str, Any]


@dataclass(frozen=True)
class EvidenceIndex:
    """File-level evidence index; object-level evidence may be added later."""

    by_role: Mapping[str, tuple[FrozenInputFile, ...]]
    by_reference: Mapping[str, FrozenInputFile]
    unresolved_references: tuple[str, ...] = ()
    by_object: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class InputRelation:
    """An exact source-code reference, not a spatially inferred relationship."""

    rule_id: str
    rule_version: str
    relation_type: str
    confirmation_status: str
    target_layer: str
    target_object_code: str | None
    target_field: str
    reference_code: str
    source_layer: str | None
    source_code: str | None
    resolution_status: str


@dataclass(frozen=True)
class DesignInputPackage:
    """Detached, read-only-by-contract input for downstream design modules."""

    manifest: DesignInputManifest
    layers: Mapping[str, gpd.GeoDataFrame]
    relations: tuple[InputRelation, ...]
    evidence_index: EvidenceIndex
    issues: tuple[InputValidationIssue, ...]


def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _text(value: Any) -> str:
    if value is None or (not isinstance(value, (list, tuple, dict, set)) and pd.isna(value)):
        return ""
    return str(value).strip()


def _split_field_reference(value: Any, *, rule_id: str, name: str) -> tuple[str, str]:
    text = _text(value)
    if text.count(".") != 1:
        raise DesignInputError(
            "INVALID_RELATION_RULE",
            f"{name} must use LAYER.FIELD syntax",
            rule_id=rule_id,
            value=text,
        )
    layer, field_name = text.split(".", 1)
    if layer not in BUSINESS_LAYERS or not field_name:
        raise DesignInputError(
            "INVALID_RELATION_RULE",
            f"{name} references an unsupported layer or field",
            rule_id=rule_id,
            value=text,
        )
    return layer, field_name


def _resolve_reference(reference: str, manifest_path: Path) -> Path:
    raw = Path(reference)
    if raw.is_absolute():
        resolved = raw.resolve()
        if resolved.is_file():
            return resolved
        raise DesignInputError(
            "FILE_NOT_FOUND", "manifest file does not exist", reference=reference
        )

    bases = [manifest_path.parent, *manifest_path.parents]
    matches: list[Path] = []
    seen: set[str] = set()
    for base in bases:
        candidate = (base / raw).resolve()
        key = str(candidate).casefold()
        if key not in seen and candidate.is_file():
            matches.append(candidate)
            seen.add(key)
    if not matches:
        raise DesignInputError(
            "FILE_NOT_FOUND", "manifest file does not exist", reference=reference
        )
    if len(matches) > 1:
        raise DesignInputError(
            "AMBIGUOUS_FILE_REFERENCE",
            "relative manifest reference resolves to more than one file",
            reference=reference,
            matches=[str(item) for item in matches],
        )
    return matches[0]


def _read_manifest_dict(manifest_path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DesignInputError(
            "MANIFEST_NOT_FOUND", "design input manifest does not exist", path=str(manifest_path)
        ) from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DesignInputError(
            "MANIFEST_READ_ERROR", "design input manifest is not valid UTF-8 JSON", path=str(manifest_path)
        ) from exc
    if not isinstance(raw, dict):
        raise DesignInputError("INVALID_MANIFEST", "manifest root must be a JSON object")
    try:
        validate_manifest_dict(raw)
    except (TypeError, ValueError) as exc:
        raise DesignInputError("INVALID_MANIFEST", str(exc)) from exc
    return raw


def _verify_files(
    raw_manifest: Mapping[str, Any], manifest_path: Path
) -> tuple[tuple[FrozenInputFile, ...], EvidenceIndex]:
    raw_files = raw_manifest.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise DesignInputError("INVALID_FILE_INDEX", "manifest files must be a non-empty list")

    frozen_files: list[FrozenInputFile] = []
    by_role: defaultdict[str, list[FrozenInputFile]] = defaultdict(list)
    by_reference: dict[str, FrozenInputFile] = {}
    resolved_lookup: dict[str, FrozenInputFile] = {}
    for index, raw_file in enumerate(raw_files):
        if not isinstance(raw_file, Mapping):
            raise DesignInputError("INVALID_FILE_INDEX", "file entry must be an object", index=index)
        role = _text(raw_file.get("role"))
        reference = _text(raw_file.get("path"))
        expected_hash = _text(raw_file.get("sha256")).upper()
        if not role or not reference or len(expected_hash) != 64:
            raise DesignInputError(
                "INVALID_FILE_INDEX",
                "file entry requires role, path, and a SHA-256 digest",
                index=index,
            )
        path = _resolve_reference(reference, manifest_path)
        actual_hash = _sha256_file(path)
        if actual_hash != expected_hash:
            raise DesignInputError(
                "FILE_HASH_MISMATCH",
                "frozen file SHA-256 does not match the manifest",
                role=role,
                reference=reference,
                expected=expected_hash,
                actual=actual_hash,
            )
        raw_size = raw_file.get("size_bytes")
        size_bytes = None if raw_size is None else int(raw_size)
        if size_bytes is not None and path.stat().st_size != size_bytes:
            raise DesignInputError(
                "FILE_SIZE_MISMATCH",
                "frozen file size does not match the manifest",
                role=role,
                reference=reference,
                expected=size_bytes,
                actual=path.stat().st_size,
            )
        extensions = {
            str(key): deepcopy(value)
            for key, value in raw_file.items()
            if key not in {"role", "path", "sha256", "size_bytes"}
        }
        item = FrozenInputFile(
            role=role,
            reference=reference,
            path=path,
            sha256=actual_hash,
            size_bytes=size_bytes,
            extensions=MappingProxyType(extensions),
        )
        frozen_files.append(item)
        by_role[role].append(item)
        by_reference[reference] = item
        by_reference[Path(reference).as_posix()] = item
        by_reference[path.as_posix()] = item
        resolved_lookup[str(path).casefold()] = item

    unresolved: list[str] = []
    for raw_reference in raw_manifest.get("evidence_package_ref", []):
        reference = _text(raw_reference)
        if not reference or reference == MISSING_EVIDENCE:
            unresolved.append(reference or "<empty>")
            continue
        try:
            resolved = _resolve_reference(reference, manifest_path)
        except DesignInputError as exc:
            if exc.code == "FILE_NOT_FOUND":
                raise DesignInputError(
                    "EVIDENCE_FILE_MISSING",
                    "evidence reference does not exist",
                    reference=reference,
                ) from exc
            raise
        indexed = resolved_lookup.get(str(resolved).casefold())
        if indexed is None:
            raise DesignInputError(
                "UNFROZEN_EVIDENCE_REFERENCE",
                "evidence reference is not protected by the manifest file index",
                reference=reference,
            )
        by_reference[reference] = indexed
        by_reference[Path(reference).as_posix()] = indexed

    role_index = MappingProxyType(
        {role: tuple(items) for role, items in sorted(by_role.items())}
    )
    evidence_index = EvidenceIndex(
        by_role=role_index,
        by_reference=MappingProxyType(dict(by_reference)),
        unresolved_references=tuple(unresolved),
        by_object=MappingProxyType({}),
    )
    return tuple(frozen_files), evidence_index


def _build_manifest(
    path: Path, raw: Mapping[str, Any], files: tuple[FrozenInputFile, ...]
) -> DesignInputManifest:
    copied = deepcopy(dict(raw))
    extensions = {
        str(key): deepcopy(value)
        for key, value in raw.items()
        if key not in REQUIRED_MANIFEST_FIELDS
    }
    unresolved = tuple(
        MappingProxyType(deepcopy(dict(item)))
        for item in raw.get("unresolved_items", [])
        if isinstance(item, Mapping)
    )
    return DesignInputManifest(
        path=path,
        manifest_schema_version=_text(raw.get("manifest_schema_version")),
        freeze_status=_text(raw.get("freeze_status")),
        conversion_run_id=_text(raw.get("conversion_run_id")),
        rule_version=_text(raw.get("rule_version")),
        project_profile=_text(raw.get("project_profile")),
        output_crs=_text(raw.get("output_crs")) or None,
        crs_status=_text(raw.get("crs_status")),
        layer_counts=MappingProxyType(dict(raw["layer_counts"])),
        absence_reasons=MappingProxyType(dict(raw["absence_reasons"])),
        evidence_package_ref=tuple(_text(item) for item in raw["evidence_package_ref"]),
        unresolved_items=unresolved,
        files=files,
        raw=MappingProxyType(copied),
        extensions=MappingProxyType(extensions),
    )


def _crs_or_none(value: Any) -> CRS | None:
    if value in (None, ""):
        return None
    try:
        return CRS.from_user_input(value)
    except Exception:
        return None


def _load_layers(
    gpkg: Path,
    manifest: DesignInputManifest,
    issues: list[InputValidationIssue],
) -> Mapping[str, gpd.GeoDataFrame]:
    try:
        available = {str(item[0]) for item in pyogrio.list_layers(gpkg)}
    except Exception as exc:
        raise DesignInputError(
            "GPKG_READ_ERROR", "cannot inspect the frozen GeoPackage", path=str(gpkg)
        ) from exc
    missing = [layer for layer in BUSINESS_LAYERS if layer not in available]
    if missing:
        raise DesignInputError(
            "MISSING_BUSINESS_LAYER",
            "GeoPackage does not contain all eight business layers",
            missing_layers=missing,
        )
    extras = sorted(available - set(BUSINESS_LAYERS))
    if extras:
        issues.append(
            InputValidationIssue(
                code="EXTRA_GPKG_LAYER",
                message="non-business GeoPackage layers were ignored",
                context=MappingProxyType({"layers": extras}),
            )
        )

    expected_crs = _crs_or_none(manifest.output_crs)
    if expected_crs is None:
        issues.append(
            InputValidationIssue(
                code="UNKNOWN_CRS",
                message="manifest output CRS is unknown or invalid",
                context=MappingProxyType({"output_crs": manifest.output_crs}),
            )
        )

    layers: dict[str, gpd.GeoDataFrame] = {}
    for layer in BUSINESS_LAYERS:
        try:
            frame = gpd.read_file(gpkg, layer=layer)
        except Exception as exc:
            raise DesignInputError(
                "LAYER_READ_ERROR", "cannot read business layer", layer=layer
            ) from exc
        expected_count = manifest.layer_counts[layer]
        if len(frame) != expected_count:
            raise DesignInputError(
                "LAYER_COUNT_MISMATCH",
                "business layer count differs from the frozen manifest",
                layer=layer,
                expected=expected_count,
                actual=len(frame),
            )

        actual_crs = _crs_or_none(frame.crs)
        if actual_crs is None:
            issues.append(
                InputValidationIssue(
                    code="UNKNOWN_CRS",
                    message="business layer CRS is unknown",
                    layer=layer,
                )
            )
        elif expected_crs is not None and not actual_crs.equals(expected_crs):
            raise DesignInputError(
                "CRS_MISMATCH",
                "business layer CRS differs from the frozen manifest",
                layer=layer,
                expected=expected_crs.to_string(),
                actual=actual_crs.to_string(),
            )

        if "CODE" not in frame.columns:
            issues.append(
                InputValidationIssue(
                    code="MISSING_CODE_COLUMN",
                    message="business layer has no CODE column",
                    layer=layer,
                )
            )
        else:
            code_values = frame["CODE"].map(_text)
            nonempty = code_values[code_values != ""]
            duplicates = sorted(nonempty[nonempty.duplicated(keep=False)].unique())
            if duplicates:
                raise DesignInputError(
                    "DUPLICATE_CODE",
                    "business layer contains duplicate non-empty CODE values",
                    layer=layer,
                    codes=duplicates,
                )
            missing_count = int((code_values == "").sum())
            if missing_count:
                issues.append(
                    InputValidationIssue(
                        code="MISSING_CODE",
                        message="business features without CODE remain unresolved",
                        layer=layer,
                        context=MappingProxyType({"count": missing_count}),
                    )
                )

        geometry = frame.geometry
        null_count = int(geometry.isna().sum())
        empty_mask = geometry.is_empty
        invalid_mask = geometry.notna() & ~empty_mask & ~geometry.is_valid
        empty_count = int(empty_mask.sum())
        invalid_count = int(invalid_mask.sum())
        for code, count, message in (
            ("NULL_GEOMETRY", null_count, "business features have null geometry"),
            ("EMPTY_GEOMETRY", empty_count, "business features have empty geometry"),
            ("INVALID_GEOMETRY", invalid_count, "business features have invalid geometry"),
        ):
            if count:
                issues.append(
                    InputValidationIssue(
                        code=code,
                        message=message,
                        layer=layer,
                        context=MappingProxyType({"count": count}),
                    )
                )
        layers[layer] = frame
    return MappingProxyType(layers)


def _allowed_source_layers(
    rule: Mapping[str, Any], declared_source_layer: str, target_layer: str, target_field: str
) -> tuple[str, ...]:
    configured = rule.get("source_layers")
    if isinstance(configured, Sequence) and not isinstance(configured, (str, bytes)):
        selected = tuple(_text(item) for item in configured)
        if selected and all(item in BUSINESS_LAYERS for item in selected):
            return selected
    if target_layer == "CABLE" and target_field in {"ORIGINE", "EXTREMITE"}:
        return ("SITE", "BOITE")
    return (declared_source_layer,)


def _extract_relations(
    layers: Mapping[str, gpd.GeoDataFrame],
    evidence_index: EvidenceIndex,
    issues: list[InputValidationIssue],
) -> tuple[InputRelation, ...]:
    rule_files = evidence_index.by_role.get("CODE_DEPENDENCY_RULES", ())
    if not rule_files:
        issues.append(
            InputValidationIssue(
                code="RELATION_RULES_MISSING",
                message="no versioned CODE dependency rules were supplied",
            )
        )
        return ()
    if len(rule_files) != 1:
        issues.append(
            InputValidationIssue(
                code="RELATION_RULES_AMBIGUOUS",
                message="multiple CODE dependency rule files prevent deterministic extraction",
                context=MappingProxyType({"count": len(rule_files)}),
            )
        )
        return ()

    try:
        payload = yaml.safe_load(rule_files[0].path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise DesignInputError(
            "RELATION_RULES_READ_ERROR",
            "CODE dependency rules are not valid UTF-8 YAML",
            path=str(rule_files[0].path),
        ) from exc
    if not isinstance(payload, Mapping) or not isinstance(payload.get("rules"), list):
        raise DesignInputError(
            "INVALID_RELATION_RULES", "CODE dependency rules require a rules list"
        )

    code_indexes: dict[str, dict[str, list[int]]] = {}
    for layer, frame in layers.items():
        index: defaultdict[str, list[int]] = defaultdict(list)
        if "CODE" in frame.columns:
            for row_index, value in frame["CODE"].items():
                code = _text(value)
                if code:
                    index[code].append(row_index)
        code_indexes[layer] = dict(index)

    relation_records: list[InputRelation] = []
    pending_rule_ids: set[str] = set()
    for raw_rule in payload["rules"]:
        if not isinstance(raw_rule, Mapping):
            raise DesignInputError(
                "INVALID_RELATION_RULE", "relation rule must be an object"
            )
        rule_id = _text(raw_rule.get("id"))
        if not rule_id:
            raise DesignInputError("INVALID_RELATION_RULE", "relation rule id is required")
        source_layer, source_field = _split_field_reference(
            raw_rule.get("source"), rule_id=rule_id, name="source"
        )
        target_layer, target_field = _split_field_reference(
            raw_rule.get("target"), rule_id=rule_id, name="target"
        )
        if source_field != "CODE":
            raise DesignInputError(
                "INVALID_RELATION_RULE",
                "Task 3 direct references require a source CODE field",
                rule_id=rule_id,
                source_field=source_field,
            )
        target_frame = layers[target_layer]
        if target_field not in target_frame.columns:
            issues.append(
                InputValidationIssue(
                    code="RELATION_FIELD_MISSING",
                    message="relation target field is absent from the frozen layer",
                    layer=target_layer,
                    evidence_reference=rule_id,
                    context=MappingProxyType({"field": target_field}),
                )
            )
            continue
        confirmation = _text(raw_rule.get("confirmation_status")) or "UNSPECIFIED"
        if confirmation not in {"GIS_CONFIRMED", "APPROVED", "CONFIRMED"}:
            pending_rule_ids.add(rule_id)
        allowed_layers = _allowed_source_layers(
            raw_rule, source_layer, target_layer, target_field
        )
        for row_index, raw_reference in target_frame[target_field].items():
            reference = _text(raw_reference)
            if not reference:
                continue
            matches = [
                (candidate_layer, reference)
                for candidate_layer in allowed_layers
                if reference in code_indexes[candidate_layer]
            ]
            target_code = (
                _text(target_frame.at[row_index, "CODE"])
                if "CODE" in target_frame.columns
                else ""
            ) or None
            if len(matches) == 1:
                resolved_layer, resolved_code = matches[0]
                status = "RESOLVED"
            elif matches:
                resolved_layer = None
                resolved_code = None
                status = "AMBIGUOUS"
                issues.append(
                    InputValidationIssue(
                        code="AMBIGUOUS_RELATION",
                        message="reference CODE matches more than one allowed source layer",
                        layer=target_layer,
                        object_reference=target_code,
                        evidence_reference=rule_id,
                        context=MappingProxyType(
                            {"field": target_field, "reference": reference, "matches": matches}
                        ),
                    )
                )
            else:
                resolved_layer = None
                resolved_code = None
                status = "DANGLING"
                issues.append(
                    InputValidationIssue(
                        code="DANGLING_RELATION",
                        message="reference CODE does not match an allowed source object",
                        layer=target_layer,
                        object_reference=target_code,
                        evidence_reference=rule_id,
                        context=MappingProxyType(
                            {"field": target_field, "reference": reference}
                        ),
                    )
                )
            relation_records.append(
                InputRelation(
                    rule_id=rule_id,
                    rule_version=_text(payload.get("version")) or "UNVERSIONED",
                    relation_type=_text(raw_rule.get("relation")) or "DIRECT_REFERENCE",
                    confirmation_status=confirmation,
                    target_layer=target_layer,
                    target_object_code=target_code,
                    target_field=target_field,
                    reference_code=reference,
                    source_layer=resolved_layer,
                    source_code=resolved_code,
                    resolution_status=status,
                )
            )
    for rule_id in sorted(pending_rule_ids):
        issues.append(
            InputValidationIssue(
                code="RELATION_PENDING_CONFIRMATION",
                message="relation rule remains provisional and is not human-verified truth",
                evidence_reference=rule_id,
            )
        )
    return tuple(relation_records)


def _manifest_issues(manifest: DesignInputManifest) -> list[InputValidationIssue]:
    issues: list[InputValidationIssue] = []
    if manifest.freeze_status == "PROVISIONAL":
        issues.append(
            InputValidationIssue(
                code="PROVISIONAL_INPUT",
                message="input package is technically frozen but not GIS-approved",
                context=MappingProxyType({"conversion_run_id": manifest.conversion_run_id}),
            )
        )
    for item in manifest.unresolved_items:
        issues.append(
            InputValidationIssue(
                code="MANIFEST_UNRESOLVED_ITEM",
                message=_text(item.get("reason")) or "manifest contains an unresolved item",
                severity="BLOCKING" if _text(item.get("blocking_scope")) not in {"", "NONE"} else "WARNING",
                layer=_text(item.get("layer")) or None,
                object_reference=_text(item.get("issue_id")) or None,
                context=item,
            )
        )
    for field_name in ("direction_evidence_ref", "geometry_history_ref"):
        if manifest.raw.get(field_name) == MISSING_EVIDENCE:
            issues.append(
                InputValidationIssue(
                    code="MISSING_EVIDENCE",
                    message=f"{field_name} was not recorded by the converter",
                    evidence_reference=field_name,
                )
            )
    return issues


def load_design_input(manifest_path: Path) -> DesignInputPackage:
    """Verify and read an eight-layer design input without modifying sources."""

    path = Path(manifest_path).resolve()
    raw_manifest = _read_manifest_dict(path)
    files, evidence_index = _verify_files(raw_manifest, path)
    gpkg_files = [item for item in files if item.role == "GPKG"]
    if len(gpkg_files) != 1:
        raise DesignInputError(
            "GPKG_IDENTITY_AMBIGUOUS",
            "manifest must contain exactly one GPKG fact package",
            count=len(gpkg_files),
        )

    manifest = _build_manifest(path, raw_manifest, files)
    issues = _manifest_issues(manifest)
    layers = _load_layers(gpkg_files[0].path, manifest, issues)
    relations = _extract_relations(layers, evidence_index, issues)
    if not evidence_index.by_object:
        issues.append(
            InputValidationIssue(
                code="OBJECT_EVIDENCE_NOT_INDEXABLE",
                message="current package exposes file-level evidence only; object-level links remain reserved",
            )
        )
    return DesignInputPackage(
        manifest=manifest,
        layers=layers,
        relations=relations,
        evidence_index=evidence_index,
        issues=tuple(issues),
    )


__all__ = [
    "DesignInputError",
    "DesignInputManifest",
    "DesignInputPackage",
    "EvidenceIndex",
    "FrozenInputFile",
    "InputRelation",
    "InputValidationIssue",
    "load_design_input",
]
