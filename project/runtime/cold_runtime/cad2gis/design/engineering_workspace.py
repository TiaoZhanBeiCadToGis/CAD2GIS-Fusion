"""Portable, digest-bound engineering workspace packages."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from types import MappingProxyType
from threading import RLock

from .engineering_workspace_adapter import EngineeringOptionArtifacts
from .engineering_workspace_gpkg import (
    verify_engineering_preview_gpkg,
    write_engineering_preview_gpkg,
)
from .models import Scenario, SpatialStatus
from .unified_pipeline import UnifiedAssistedDesignResult

WORKSPACE_SCHEMA_VERSION = "1.0"
_PROGRAM_VERSION = "FiberWeave-QGIS-1.1.0-preview"
_VALIDATED_WORKSPACES = OrderedDict()
_WORKSPACE_CACHE_LIMIT = 4
_WORKSPACE_CACHE_LOCK = RLock()


class WorkspaceState(str, Enum):
    GENERATED = "GENERATED"
    IN_REVIEW = "IN_REVIEW"
    REVIEWED = "REVIEWED"
    DRAFT_VERSIONED = "DRAFT_VERSIONED"
    BLOCKED = "BLOCKED"


class EngineeringWorkspaceError(ValueError):
    def __init__(self, code: str, **context: object) -> None:
        self.code = code
        self.state = WorkspaceState.BLOCKED
        self.context = MappingProxyType(dict(context))
        super().__init__(code)


@dataclass(frozen=True)
class EngineeringWorkspaceOption:
    option_key: str
    candidate_package: Mapping[str, object]
    engineering_snapshot: Mapping[str, object]
    scorecard: Mapping[str, object]
    scenario: Scenario


@dataclass(frozen=True)
class EngineeringWorkspacePackage:
    path: Path
    workspace_id: str
    project_id: str
    scenario_id: str
    state: WorkspaceState
    business_digest: str
    manifest: Mapping[str, object]
    options: tuple[EngineeringWorkspaceOption, ...]
    source_gpkg: Path
    candidate_gpkg: Path
    output_crs: str | None
    map_allowed: bool
    writable: bool
    warnings: tuple[str, ...]


def _json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest().upper()


def _fingerprint(path: Path) -> dict[str, object]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return {"sha256": digest.hexdigest().upper(), "size": size}


def _validate_public_source_binding(
    result: UnifiedAssistedDesignResult, source: Path
) -> None:
    scenario = result.request.scenario
    expected = scenario.source_fingerprints.get("PUBLIC_SURVEY_GPKG")
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", expected):
        raise EngineeringWorkspaceError("WORKSPACE_PUBLIC_SOURCE_BINDING_MISSING")
    actual = str(_fingerprint(source)["sha256"])
    if actual != expected.upper():
        raise EngineeringWorkspaceError("WORKSPACE_PUBLIC_SOURCE_BINDING_MISMATCH")
    if "IMB.BPE_CODE" not in scenario.masked_fields:
        raise EngineeringWorkspaceError("WORKSPACE_PUBLIC_MASK_REQUIRED")

    try:
        with closing(
            sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
        ) as connection:
            row = connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND lower(name)=lower('IMB')"
            ).fetchone()
            if row is None:
                raise EngineeringWorkspaceError("WORKSPACE_PUBLIC_IMB_MISSING")
            table = str(row[0])
            quoted_table = '"' + table.replace('"', '""') + '"'
            columns = {
                str(item[1]).upper(): str(item[1])
                for item in connection.execute(
                    f"PRAGMA table_info({quoted_table})"
                ).fetchall()
            }
            bpe_column = columns.get("BPE_CODE")
            if bpe_column is not None:
                quoted_column = '"' + bpe_column.replace('"', '""') + '"'
                leaked = connection.execute(
                    f"SELECT 1 FROM {quoted_table} "
                    f"WHERE {quoted_column} IS NOT NULL "
                    f"AND TRIM(CAST({quoted_column} AS TEXT)) <> '' LIMIT 1"
                ).fetchone()
                if leaked is not None:
                    raise EngineeringWorkspaceError(
                        "WORKSPACE_PUBLIC_TRUTH_LEAKAGE",
                        field="IMB.BPE_CODE",
                    )
    except EngineeringWorkspaceError:
        raise
    except sqlite3.Error as exc:
        raise EngineeringWorkspaceError("WORKSPACE_SOURCE_INVALID") from exc


def _write_json(path: Path, value: object) -> None:
    path.write_text(_json(value), encoding="utf-8")


def _read_json(path: Path) -> dict[str, object]:
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=lambda value: (_ for _ in ()).throw(
                ValueError(f"nonfinite value: {value}")
            ),
            object_pairs_hook=unique_keys,
        )
    except (OSError, UnicodeError, ValueError) as exc:
        raise EngineeringWorkspaceError(
            "WORKSPACE_JSON_INVALID", path=path.name
        ) from exc
    if not isinstance(value, dict):
        raise EngineeringWorkspaceError("WORKSPACE_JSON_INVALID", path=path.name)
    return value


def _safe_relative(value: object) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise EngineeringWorkspaceError("WORKSPACE_PATH_UNSAFE", path=value)
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise EngineeringWorkspaceError("WORKSPACE_PATH_UNSAFE", path=value)
    return path


def _safe_file(root: Path, relative: object) -> Path:
    rel = _safe_relative(relative)
    path = root.joinpath(*rel.parts)
    try:
        if path.is_symlink() or not path.is_file():
            raise EngineeringWorkspaceError("WORKSPACE_FILE_MISSING", path=str(rel))
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
    except EngineeringWorkspaceError:
        raise
    except (OSError, ValueError) as exc:
        raise EngineeringWorkspaceError(
            "WORKSPACE_PATH_UNSAFE", path=str(rel)
        ) from exc
    current = path.parent
    while current != root:
        if current.is_symlink():
            raise EngineeringWorkspaceError(
                "WORKSPACE_PATH_UNSAFE", path=str(rel)
            )
        current = current.parent
    return resolved


def _business_basis(
    *,
    project_id: str,
    scenario_id: str,
    public_digest: str,
    output_crs: str | None,
    source_fingerprint: Mapping[str, object],
    options: list[Mapping[str, object]],
) -> dict[str, object]:
    return {
        "project_id": project_id,
        "scenario_id": scenario_id,
        "public_digest": public_digest,
        "output_crs": output_crs,
        "source_fingerprint": dict(source_fingerprint),
        "options": [
            {
                "option_key": item["option_key"],
                "candidate_package_digest": item["candidate_package_digest"],
                "engineering_snapshot_digest": item[
                    "engineering_snapshot_digest"
                ],
                "scorecard_digest": item["scorecard_digest"],
            }
            for item in options
        ],
    }


def _premise_geometries(result: UnifiedAssistedDesignResult) -> dict[str, object]:
    frame = result.request.scenario.public_layers.get("IMB")
    if frame is None or "CODE" not in frame.columns:
        return {}
    geometries: dict[str, object] = {}
    for _, row in frame.iterrows():
        code = str(row.get("CODE", "")).strip()
        geometry = row.get("geometry")
        if code and geometry is not None and not geometry.is_empty:
            geometries[code] = geometry
    return geometries


def _validate_write_inputs(
    result: object,
    options: object,
    source_gpkg: Path,
    output_dir: Path,
    generated_at: datetime,
) -> tuple[
    UnifiedAssistedDesignResult,
    tuple[EngineeringOptionArtifacts, ...],
    Path,
    Path,
]:
    if not isinstance(result, UnifiedAssistedDesignResult):
        raise EngineeringWorkspaceError("WORKSPACE_UNIFIED_RESULT_REQUIRED")
    if (
        not isinstance(options, tuple)
        or not options
        or not all(isinstance(item, EngineeringOptionArtifacts) for item in options)
    ):
        raise EngineeringWorkspaceError("WORKSPACE_OPTIONS_INVALID")
    if generated_at.tzinfo is None or generated_at.utcoffset() is None:
        raise EngineeringWorkspaceError("WORKSPACE_TIMEZONE_REQUIRED")
    source = Path(source_gpkg).absolute()
    destination = Path(output_dir).absolute()
    if source.is_symlink() or not source.is_file():
        raise EngineeringWorkspaceError("WORKSPACE_SOURCE_INVALID")
    try:
        source_resolved = source.resolve(strict=True)
        source_resolved.relative_to(destination)
    except ValueError:
        pass
    except OSError as exc:
        raise EngineeringWorkspaceError("WORKSPACE_SOURCE_INVALID") from exc
    else:
        raise EngineeringWorkspaceError("WORKSPACE_SOURCE_INSIDE_OUTPUT")
    if destination.exists() or destination.is_symlink():
        raise EngineeringWorkspaceError("WORKSPACE_OUTPUT_EXISTS")
    _validate_public_source_binding(result, source_resolved)
    option_keys = [item.candidate_package.option_key for item in options]
    if len(option_keys) != len(set(option_keys)):
        raise EngineeringWorkspaceError("WORKSPACE_OPTIONS_INVALID")
    for item in options:
        if (
            item.candidate_package.project_id != result.request.project_id
            or item.candidate_package.scenario_id
            != result.request.scenario.scenario_id
            or item.candidate_package.public_digest != result.public_digest
        ):
            raise EngineeringWorkspaceError("WORKSPACE_OPTION_SCOPE_MISMATCH")
    return result, options, source_resolved, destination


def write_engineering_workspace(
    result: UnifiedAssistedDesignResult,
    options: tuple[EngineeringOptionArtifacts, ...],
    source_gpkg: Path,
    output_dir: Path,
    *,
    output_crs: str | None,
    generated_at: datetime,
) -> EngineeringWorkspacePackage:
    """Atomically write a new workspace without mutating its source GeoPackage."""

    result, options, source, destination = _validate_write_inputs(
        result, options, source_gpkg, output_dir, generated_at
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".engineering-workspace-", dir=destination.parent) as temporary:
        workspace = Path(temporary) / "workspace"
        (workspace / "facts").mkdir(parents=True)
        (workspace / "candidates" / "options").mkdir(parents=True)
        (workspace / "review").mkdir(parents=True)
        (workspace / "versions").mkdir(parents=True)
        source_copy = workspace / "facts" / "source_facts.gpkg"
        shutil.copy2(source, source_copy)
        _validate_public_source_binding(result, source_copy)

        option_manifest: list[dict[str, object]] = []
        for artifacts in options:
            option_key = artifacts.candidate_package.option_key
            safe_key = re.sub(r"[^A-Za-z0-9_.-]+", "_", option_key).strip("._")
            if not safe_key:
                raise EngineeringWorkspaceError("WORKSPACE_OPTION_KEY_UNSAFE")
            option_dir = workspace / "candidates" / "options" / safe_key
            option_dir.mkdir()
            records = {
                "candidate_package.json": artifacts.candidate_package.to_record(),
                "engineering_snapshot.json": artifacts.engineering_snapshot.to_record(),
                "scorecard.json": artifacts.scorecard.to_record(),
                "scenario.json": artifacts.scenario.to_record(),
            }
            paths: dict[str, str] = {}
            for filename, record in records.items():
                path = option_dir / filename
                _write_json(path, record)
                paths[filename.removesuffix(".json")] = path.relative_to(
                    workspace
                ).as_posix()
            option_manifest.append(
                {
                    "option_key": option_key,
                    "candidate_package_digest": artifacts.candidate_package.package_digest,
                    "engineering_snapshot_digest": artifacts.engineering_snapshot.snapshot_digest,
                    "scorecard_digest": artifacts.scorecard.scorecard_digest,
                    "rank": artifacts.scorecard.rank,
                    "engineering_eligible": artifacts.scorecard.engineering_eligible,
                    "approval_ready": artifacts.scorecard.approval_ready,
                    "paths": paths,
                }
            )
        option_manifest.sort(key=lambda item: str(item["option_key"]))

        generated_text = generated_at.isoformat()
        preview = workspace / "candidates" / "candidate_preview.gpkg"
        write_engineering_preview_gpkg(
            preview,
            (item.scenario for item in options),
            _premise_geometries(result),
            output_crs,
            generated_at=generated_text,
        )
        _write_json(
            workspace / "review" / "review_state.json",
            {
                "workspace_state": WorkspaceState.GENERATED.value,
                "selected_option_key": None,
                "revision": 0,
            },
        )
        (workspace / "review" / "review_journal.jsonl").write_text(
            "", encoding="utf-8"
        )

        immutable_paths = [
            "facts/source_facts.gpkg",
            "candidates/candidate_preview.gpkg",
            *[
                relative
                for item in option_manifest
                for relative in item["paths"].values()  # type: ignore[union-attr]
            ],
        ]
        files = {
            relative: _fingerprint(workspace / relative)
            for relative in sorted(immutable_paths)
        }
        source_fingerprint = files["facts/source_facts.gpkg"]
        basis = _business_basis(
            project_id=result.request.project_id,
            scenario_id=result.request.scenario.scenario_id,
            public_digest=result.public_digest,
            output_crs=output_crs,
            source_fingerprint=source_fingerprint,
            options=option_manifest,
        )
        business_digest = _digest(basis)
        workspace_id = f"FW-{business_digest[:20]}"
        map_allowed = output_crs is not None and all(
            item.scenario.spatial_status is not SpatialStatus.RELATIVE_SPACE
            for item in options
        )
        manifest = {
            "schema_version": WORKSPACE_SCHEMA_VERSION,
            "workspace_id": workspace_id,
            "project_id": result.request.project_id,
            "scenario_id": result.request.scenario.scenario_id,
            "public_digest": result.public_digest,
            "workspace_state": WorkspaceState.GENERATED.value,
            "publication_status": "NOT_PUBLISHED",
            "construction_grade": False,
            "output_crs": output_crs,
            "map_allowed": map_allowed,
            "business_digest": business_digest,
            "generated_at": generated_text,
            "generator_version": _PROGRAM_VERSION,
            "options": option_manifest,
            "files": files,
        }
        _write_json(workspace / "workspace_manifest.json", manifest)
        load_engineering_workspace(workspace)
        if destination.exists() or destination.is_symlink():
            raise EngineeringWorkspaceError("WORKSPACE_OUTPUT_EXISTS")
        workspace.rename(destination)
    return load_engineering_workspace(destination, writable=True)


def _schema_compatibility(value: object) -> tuple[bool, tuple[str, ...]]:
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+", value):
        raise EngineeringWorkspaceError("WORKSPACE_SCHEMA_INVALID")
    major, minor = (int(part) for part in value.split("."))
    if major != 1:
        raise EngineeringWorkspaceError("WORKSPACE_SCHEMA_MAJOR_UNSUPPORTED")
    if minor > 0:
        return False, ("WORKSPACE_NEWER_MINOR_READ_ONLY",)
    return True, ()


def workspace_content_signature(path: Path, *, include_review: bool = False):
    """Content guard for previously validated data, never an mtime shortcut.

    Live SQLite sidecars disable reuse: their transactions are not represented
    by the sealed main-file checksum. Safe-path checks still run on every read.
    """
    root_input = Path(path).absolute()
    if root_input.is_symlink():
        raise EngineeringWorkspaceError("WORKSPACE_PATH_UNSAFE")
    try:
        root = root_input.resolve(strict=True)
    except OSError as exc:
        raise EngineeringWorkspaceError("WORKSPACE_NOT_FOUND") from exc
    if not root.is_dir():
        raise EngineeringWorkspaceError("WORKSPACE_NOT_FOUND")
    manifest_path = _safe_file(root, "workspace_manifest.json")
    manifest = _read_json(manifest_path)
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
    # The full loader also reads option paths and the two fixed GeoPackages.
    # Bind those bytes even if an older manifest omitted them from `files`.
    dependencies = {"facts/source_facts.gpkg", "candidates/candidate_preview.gpkg"}
    for relative in files:
        _safe_relative(relative)
        dependencies.add(relative)
    options = manifest.get("options")
    if not isinstance(options, list):
        raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
    for option in options:
        if not isinstance(option, dict) or not isinstance(option.get("paths"), dict):
            raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
        for relative in option["paths"].values():
            _safe_relative(relative)
            dependencies.add(relative)
    digest = hashlib.sha256(manifest_path.read_bytes())
    live_sqlite = False
    for relative in sorted(dependencies):
        payload = _safe_file(root, relative)
        actual = _fingerprint(payload)
        if relative in files and actual != files[relative]:
            raise EngineeringWorkspaceError("WORKSPACE_FILE_FINGERPRINT_MISMATCH", path=relative)
        digest.update(relative.encode("utf8"))
        digest.update(str(actual).encode("ascii"))
        if payload.suffix.lower() in {".gpkg", ".sqlite", ".db"}:
            live_sqlite |= any(Path(str(payload)+suffix).exists() or Path(str(payload)+suffix).is_symlink()
                               for suffix in ("-wal", "-shm", "-journal"))
    for relative in ("review/review_journal.jsonl", "review/review_state.json"):
        payload = _safe_file(root, relative)
        if include_review:
            digest.update(relative.encode("ascii"))
            digest.update(payload.read_bytes())
    return None if live_sqlite else (str(root), digest.hexdigest())


def _clone_workspace(package):
    return replace(package,
        manifest=MappingProxyType(deepcopy(dict(package.manifest))),
        options=tuple(replace(option,
            candidate_package=MappingProxyType(deepcopy(dict(option.candidate_package))),
            engineering_snapshot=MappingProxyType(deepcopy(dict(option.engineering_snapshot))),
            scorecard=MappingProxyType(deepcopy(dict(option.scorecard))),
            scenario=deepcopy(option.scenario)) for option in package.options))


def load_engineering_workspace(path: Path, *, writable: bool = False) -> EngineeringWorkspacePackage:
    """Reuse validated domain/GIS projections only while all sealed bytes match."""
    before = workspace_content_signature(path)
    key = (before, bool(writable), verify_engineering_preview_gpkg)
    with _WORKSPACE_CACHE_LOCK:
        cached = _VALIDATED_WORKSPACES.get(key) if before is not None else None
        if cached is not None:
            _VALIDATED_WORKSPACES.move_to_end(key)
    if cached is not None:
        result = _clone_workspace(cached)
    else:
        result = _load_engineering_workspace(path, writable=writable)
    after = workspace_content_signature(path)
    if after != before:
        raise EngineeringWorkspaceError("WORKSPACE_CHANGED_DURING_READ")
    if before is not None:
        entry = cached if cached is not None else _clone_workspace(result)
        with _WORKSPACE_CACHE_LOCK:
            _VALIDATED_WORKSPACES[key] = entry
            _VALIDATED_WORKSPACES.move_to_end(key)
            while len(_VALIDATED_WORKSPACES) > _WORKSPACE_CACHE_LIMIT:
                _VALIDATED_WORKSPACES.popitem(last=False)
    return result


def _load_engineering_workspace(
    path: Path, *, writable: bool = False
) -> EngineeringWorkspacePackage:
    """Validate manifest, fingerprints, domain records, and GIS projection."""

    root_input = Path(path).absolute()
    if root_input.is_symlink():
        raise EngineeringWorkspaceError("WORKSPACE_PATH_UNSAFE")
    try:
        root = root_input.resolve(strict=True)
    except OSError as exc:
        raise EngineeringWorkspaceError("WORKSPACE_NOT_FOUND") from exc
    if not root.is_dir():
        raise EngineeringWorkspaceError("WORKSPACE_NOT_FOUND")
    manifest = _read_json(_safe_file(root, "workspace_manifest.json"))
    current_schema, warnings = _schema_compatibility(manifest.get("schema_version"))
    if (
        manifest.get("publication_status") != "NOT_PUBLISHED"
        or manifest.get("construction_grade") is not False
    ):
        raise EngineeringWorkspaceError("WORKSPACE_PUBLICATION_BOUNDARY_INVALID")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
    for relative, expected in files.items():
        payload = _safe_file(root, relative)
        if not isinstance(expected, dict) or _fingerprint(payload) != expected:
            raise EngineeringWorkspaceError(
                "WORKSPACE_FILE_FINGERPRINT_MISMATCH", path=relative
            )
    _safe_file(root, "review/review_journal.jsonl")
    _safe_file(root, "review/review_state.json")

    option_entries = manifest.get("options")
    if not isinstance(option_entries, list) or not option_entries:
        raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
    loaded_options: list[EngineeringWorkspaceOption] = []
    seen: set[str] = set()
    for entry in option_entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("paths"), dict):
            raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
        option_key = str(entry.get("option_key", "")).strip()
        if not option_key or option_key in seen:
            raise EngineeringWorkspaceError("WORKSPACE_OPTION_SET_INVALID")
        seen.add(option_key)
        paths = entry["paths"]
        expected_names = {
            "candidate_package",
            "engineering_snapshot",
            "scorecard",
            "scenario",
        }
        if set(paths) != expected_names:
            raise EngineeringWorkspaceError("WORKSPACE_MANIFEST_INVALID")
        candidate_package = _read_json(_safe_file(root, paths["candidate_package"]))
        snapshot = _read_json(_safe_file(root, paths["engineering_snapshot"]))
        scorecard = _read_json(_safe_file(root, paths["scorecard"]))
        scenario_record = _read_json(_safe_file(root, paths["scenario"]))
        try:
            scenario = Scenario.from_record(scenario_record)
        except (TypeError, ValueError, KeyError) as exc:
            raise EngineeringWorkspaceError(
                "WORKSPACE_DOMAIN_RECORD_INVALID", option_key=option_key
            ) from exc
        if (
            candidate_package.get("option_key") != option_key
            or snapshot.get("option_key") != option_key
            or scorecard.get("option_key") != option_key
            or scenario.metadata.get("option_key") != option_key
            or candidate_package.get("package_digest")
            != entry.get("candidate_package_digest")
            or snapshot.get("snapshot_digest")
            != entry.get("engineering_snapshot_digest")
            or scorecard.get("scorecard_digest") != entry.get("scorecard_digest")
        ):
            raise EngineeringWorkspaceError(
                "WORKSPACE_DOMAIN_CROSSCHECK_FAILED", option_key=option_key
            )
        loaded_options.append(
            EngineeringWorkspaceOption(
                option_key=option_key,
                candidate_package=MappingProxyType(candidate_package),
                engineering_snapshot=MappingProxyType(snapshot),
                scorecard=MappingProxyType(scorecard),
                scenario=scenario,
            )
        )
    loaded_options.sort(key=lambda item: item.option_key)

    basis = _business_basis(
        project_id=str(manifest.get("project_id", "")),
        scenario_id=str(manifest.get("scenario_id", "")),
        public_digest=str(manifest.get("public_digest", "")),
        output_crs=manifest.get("output_crs"),  # type: ignore[arg-type]
        source_fingerprint=files.get("facts/source_facts.gpkg", {}),
        options=option_entries,
    )
    business_digest = _digest(basis)
    if (
        manifest.get("business_digest") != business_digest
        or manifest.get("workspace_id") != f"FW-{business_digest[:20]}"
    ):
        raise EngineeringWorkspaceError("WORKSPACE_BUSINESS_DIGEST_MISMATCH")
    candidate_gpkg = _safe_file(root, "candidates/candidate_preview.gpkg")
    try:
        verify_engineering_preview_gpkg(
            candidate_gpkg,
            (item.scenario for item in loaded_options),
            manifest.get("output_crs"),  # type: ignore[arg-type]
        )
    except (TypeError, ValueError) as exc:
        raise EngineeringWorkspaceError("WORKSPACE_GPKG_CROSSCHECK_FAILED") from exc
    try:
        state = WorkspaceState(str(manifest.get("workspace_state")))
    except ValueError as exc:
        raise EngineeringWorkspaceError("WORKSPACE_STATE_INVALID") from exc
    return EngineeringWorkspacePackage(
        path=root,
        workspace_id=str(manifest["workspace_id"]),
        project_id=str(manifest["project_id"]),
        scenario_id=str(manifest["scenario_id"]),
        state=state,
        business_digest=business_digest,
        manifest=MappingProxyType(manifest),
        options=tuple(loaded_options),
        source_gpkg=_safe_file(root, "facts/source_facts.gpkg"),
        candidate_gpkg=candidate_gpkg,
        output_crs=manifest.get("output_crs"),  # type: ignore[arg-type]
        map_allowed=bool(manifest.get("map_allowed")),
        writable=bool(writable and current_schema),
        warnings=warnings,
    )

