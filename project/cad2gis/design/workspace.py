"""Controlled post-conversion workspace for assisted network design.

The conversion delivery remains the immutable fact package.  This adapter
validates the conversion contract, freezes exactly one primary eight-layer
GeoPackage, and writes only derived gap inventories and append-only review
records below the job's ``design`` directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.freeze_design_input import (
    EMPTY_LAYER_REASONS,
    freeze_design_input,
)

from .gap_analysis import (
    analyze_engineering_gaps,
    design_profile_digest,
    load_design_profile,
)
from .drop_routing import generate_drop_scenario as build_drop_scenario
from .experimental import build_experimental_completion_scenario
from .experimental_store import (
    experimental_draft_preview,
    experimental_draft_map_payload,
    experimental_map_payload,
    list_experimental_drafts,
    load_experimental_scenario,
    persist_experimental_scenario,
    write_experimental_draft,
)
from .gaps import (
    GapDecision,
    GapDecisionStatus,
    GapInventory,
    gap_decision_context,
    load_gap_inventory,
    write_gap_inventory,
)
from .input_package import DesignInputError, DesignInputPackage, load_design_input
from .locking import InterprocessLockError, interprocess_lock
from .models import Scenario, SpatialStatus
from .optimization import generate_optimization_scenario as build_optimization_scenario
from .session import PersistentReviewSession
from .versioning import (
    DesignVersion,
    DesignVersionError,
    _capture_version_guards,
    create_design_version,
    load_design_version,
)
from .writers import load_candidate_package, write_candidate_package


WORKSPACE_SCHEMA_VERSION = "1.0"
CONVERSION_CONTRACT_VERSION = "1.0"
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DESIGN_PROFILE_ROOT = _PROJECT_ROOT / "config" / "design_profiles"
_BASE_DESIGN_PROFILE = _DESIGN_PROFILE_ROOT / "base.yaml"
_FIELD_SOURCE_REGISTRY = _PROJECT_ROOT / "config" / "field_source_registry.json"
_CODE_DEPENDENCY_RULES = (
    _PROJECT_ROOT / "config" / "design" / "code_dependency_rules.yaml"
)


class DesignWorkspaceError(RuntimeError):
    """Hard boundary failure for a post-conversion design workspace."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = str(code).strip()
        self.message = message or self.code
        self.context = dict(context)
        super().__init__(f"{self.code}: {self.message}")


def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    encoded = (
        json.dumps(
            dict(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        )
        + "\n"
    )
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(encoded)
            temporary_name = temporary.name
        os.replace(temporary_name, destination)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()
    return destination


def _atomic_bytes(path: Path, payload: bytes) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "wb",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary_name = temporary.name
        os.replace(temporary_name, destination)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()
    return destination


def _epsg_reference(value: Any) -> str | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.upper().startswith("EPSG:"):
        return text.upper()
    try:
        number = int(text)
    except (TypeError, ValueError):
        return None
    return f"EPSG:{number}" if number > 0 else None


def _profile_source_digest(path: Path) -> str:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return ""
    if not isinstance(payload, Mapping):
        return ""
    scope = payload.get("source_scope")
    if not isinstance(scope, Mapping):
        return ""
    value = str(scope.get("reviewed_drawing_sha256") or "").strip().upper()
    if len(value) != 64 or any(
        character not in "0123456789ABCDEF" for character in value
    ):
        return ""
    return value


@dataclass(frozen=True)
class DesignWorkspace:
    """One immutable conversion delivery plus task-local design derivatives."""

    root: Path
    conversion_manifest_path: Path
    profile_path: Path | None = None

    @classmethod
    def open(
        cls,
        job_dir: str | Path,
        *,
        profile_path: str | Path | None = None,
    ) -> "DesignWorkspace":
        root = Path(job_dir).resolve()
        if not root.is_dir():
            raise DesignWorkspaceError(
                "JOB_DIRECTORY_NOT_FOUND",
                "completed conversion directory does not exist",
                path=str(root),
            )
        conversion_manifest = root / "conversion_manifest.json"
        if not conversion_manifest.is_file():
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_NOT_FOUND",
                "completed conversion manifest does not exist",
                path=str(conversion_manifest),
            )
        selected_profile = (
            None if profile_path is None else Path(profile_path).resolve()
        )
        if selected_profile is not None and not selected_profile.is_file():
            raise DesignWorkspaceError(
                "DESIGN_PROFILE_NOT_FOUND",
                "design profile does not exist",
                path=str(selected_profile),
            )
        return cls(root, conversion_manifest, selected_profile)

    @property
    def design_dir(self) -> Path:
        return self.root / "design"

    @property
    def input_manifest_path(self) -> Path:
        return self.design_dir / "design_input_manifest.json"

    @property
    def inventory_path(self) -> Path:
        return self.design_dir / "gap_inventory.json"

    @property
    def gap_decisions_path(self) -> Path:
        return self.design_dir / "gap_decisions.json"

    @property
    def scenarios_dir(self) -> Path:
        return self.design_dir / "scenarios"

    @property
    def reviews_dir(self) -> Path:
        return self.design_dir / "reviews"

    @property
    def versions_dir(self) -> Path:
        return self.design_dir / "versions"

    @property
    def ai_runs_index_path(self) -> Path:
        return self.design_dir / "ai" / "current_runs.json"

    @property
    def fact_gpkg(self) -> Path:
        manifest = self._load_conversion_manifest()
        return self._primary_gpkg(manifest)

    def _load_conversion_manifest(self) -> dict[str, Any]:
        try:
            payload = json.loads(
                self.conversion_manifest_path.read_text(encoding="utf-8")
            )
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_READ_ERROR",
                "conversion manifest is not valid UTF-8 JSON",
                path=str(self.conversion_manifest_path),
            ) from exc
        if not isinstance(payload, dict):
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_INVALID",
                "conversion manifest root must be an object",
            )
        if str(payload.get("contract_version") or "") != CONVERSION_CONTRACT_VERSION:
            raise DesignWorkspaceError(
                "CONVERSION_CONTRACT_UNSUPPORTED",
                "conversion manifest contract version is unsupported",
                contract_version=payload.get("contract_version"),
            )
        run_id = payload.get("conversion_run_id")
        if not isinstance(run_id, str) or not run_id.strip():
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_INVALID",
                "conversion_run_id must be a non-empty string",
            )
        quality_gate = payload.get("quality_gate")
        if not isinstance(quality_gate, Mapping):
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_INVALID", "quality_gate must be an object"
            )
        if quality_gate.get("passed") is not True:
            raise DesignWorkspaceError(
                "CONVERSION_QUALITY_GATE_FAILED",
                "assisted design requires a conversion delivery that passed its quality gate",
                error_count=quality_gate.get("error_count"),
            )
        if not isinstance(payload.get("artifacts"), Mapping):
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_INVALID", "artifacts must be an object"
            )
        return payload

    def _resolve_artifact(self, raw_value: Any, *, artifact: str) -> Path:
        if not isinstance(raw_value, (str, Path)) or not str(raw_value).strip():
            raise DesignWorkspaceError(
                "ARTIFACT_PATH_INVALID",
                "artifact path must be a non-empty string",
                artifact=artifact,
            )
        relative = Path(str(raw_value))
        if relative.is_absolute():
            raise DesignWorkspaceError(
                "ARTIFACT_PATH_INVALID",
                "conversion artifact path must be relative",
                artifact=artifact,
                path=str(relative),
            )
        resolved = (self.root / relative).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise DesignWorkspaceError(
                "ARTIFACT_PATH_ESCAPE",
                "conversion artifact escapes the job directory",
                artifact=artifact,
                path=str(relative),
            ) from exc
        if not resolved.is_file():
            raise DesignWorkspaceError(
                "ARTIFACT_NOT_FOUND",
                "conversion artifact does not exist",
                artifact=artifact,
                path=str(relative),
            )
        return resolved

    def _primary_gpkg(self, manifest: Mapping[str, Any]) -> Path:
        artifacts = manifest["artifacts"]
        if "geopackage" in artifacts:
            selected = self._resolve_artifact(
                artifacts["geopackage"], artifact="geopackage"
            )
            if selected.suffix.lower() != ".gpkg":
                raise DesignWorkspaceError(
                    "PRIMARY_GPKG_INVALID",
                    "named geopackage artifact is not a .gpkg file",
                    path=str(selected),
                )
            return selected

        declared: dict[str, Path] = {}
        for name, value in artifacts.items():
            if not isinstance(value, (str, Path)):
                continue
            raw_path = Path(str(value))
            if raw_path.suffix.lower() != ".gpkg":
                continue
            marker = f"{name}/{raw_path.as_posix()}".lower()
            if any(token in marker for token in ("audit", "review")):
                continue
            resolved = self._resolve_artifact(value, artifact=str(name))
            declared[str(resolved).casefold()] = resolved

        candidates: dict[str, Path] = {}
        for path in self.root.rglob("*.gpkg"):
            relative = path.relative_to(self.root)
            marker = relative.as_posix().lower()
            if any(token in marker for token in ("audit", "review", "design/")):
                continue
            resolved = path.resolve()
            candidates[str(resolved).casefold()] = resolved
        if (
            len(declared) != 1
            or len(candidates) != 1
            or next(iter(declared)) != next(iter(candidates))
        ):
            raise DesignWorkspaceError(
                "PRIMARY_GPKG_AMBIGUOUS",
                "conversion manifest must identify exactly one primary GeoPackage",
                declared=[str(path) for path in declared.values()],
                discovered=[str(path) for path in candidates.values()],
            )
        return next(iter(candidates.values()))

    def _selected_profile_path(self, manifest: Mapping[str, Any]) -> Path | None:
        if self.profile_path is not None:
            return self.profile_path
        source = manifest.get("source")
        source_digest = (
            str(source.get("sha256") or "").strip().upper()
            if isinstance(source, Mapping)
            else ""
        )
        if len(source_digest) != 64:
            return None
        matches = [
            path.resolve()
            for path in sorted(_DESIGN_PROFILE_ROOT.glob("*.yaml"))
            if path.name != _BASE_DESIGN_PROFILE.name
            and _profile_source_digest(path) == source_digest
        ]
        if len(matches) > 1:
            raise DesignWorkspaceError(
                "DESIGN_PROFILE_AMBIGUOUS",
                "more than one design profile is pinned to the source drawing",
                source_sha256=source_digest,
                profiles=[str(path) for path in matches],
            )
        return matches[0] if matches else None

    def _load_profile(
        self, manifest: Mapping[str, Any]
    ) -> tuple[dict[str, Any], Path | None]:
        selected_path = self._selected_profile_path(manifest)
        try:
            profile = load_design_profile(selected_path)
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError(
                "DESIGN_PROFILE_INVALID",
                str(exc),
                path=None if selected_path is None else str(selected_path),
            ) from exc
        if (
            selected_path is not None
            and selected_path != _BASE_DESIGN_PROFILE.resolve()
        ):
            source = manifest.get("source")
            source_digest = (
                str(source.get("sha256") or "").strip().upper()
                if isinstance(source, Mapping)
                else ""
            )
            scope = profile.get("source_scope")
            scoped_digest = (
                str(scope.get("reviewed_drawing_sha256") or "").strip().upper()
                if isinstance(scope, Mapping)
                else ""
            )
            if scoped_digest != source_digest:
                raise DesignWorkspaceError(
                    "DESIGN_PROFILE_SCOPE_MISMATCH",
                    "drawing-scoped design profile does not match the conversion source",
                    source_sha256=source_digest,
                    reviewed_drawing_sha256=scoped_digest,
                    path=str(selected_path),
                )
        return profile, selected_path

    def _snapshot_config_evidence(
        self, selected_profile: Path | None
    ) -> dict[str, Path]:
        sources: dict[str, Path] = {
            "base_profile": _BASE_DESIGN_PROFILE,
            "field_source_registry": _FIELD_SOURCE_REGISTRY,
            "code_dependency_rules": _CODE_DEPENDENCY_RULES,
        }
        if selected_profile is not None:
            sources["selected_profile"] = selected_profile
        destinations: dict[str, Path] = {}
        for role, source in sources.items():
            if not source.is_file():
                continue
            if role in {"base_profile", "selected_profile"}:
                name = source.name
                if (
                    role == "selected_profile"
                    and source.name == _BASE_DESIGN_PROFILE.name
                ):
                    name = f"selected-{source.name}"
                destination = self.design_dir / "evidence" / "design_profiles" / name
            else:
                destination = self.design_dir / "evidence" / source.name
            payload = source.read_bytes()
            if not destination.is_file() or destination.read_bytes() != payload:
                _atomic_bytes(destination, payload)
            destinations[role] = destination.resolve()
        return destinations

    def _evidence_paths(
        self, manifest: Mapping[str, Any], snapshots: Mapping[str, Path]
    ) -> list[Path]:
        evidence = [self.conversion_manifest_path]
        for name, value in manifest["artifacts"].items():
            if not isinstance(value, (str, Path)):
                continue
            marker = f"{name}/{value}".lower()
            if "report" in marker and Path(str(value)).suffix.lower() == ".json":
                evidence.append(self._resolve_artifact(value, artifact=str(name)))
        evidence.extend(snapshots.values())
        unique: dict[str, Path] = {}
        for path in evidence:
            unique[str(path.resolve()).casefold()] = path.resolve()
        return list(unique.values())

    @staticmethod
    def _freeze_absence_reasons(manifest: Mapping[str, Any]) -> dict[str, str]:
        counts = manifest.get("layer_counts")
        if not isinstance(counts, Mapping):
            raise DesignWorkspaceError(
                "CONVERSION_MANIFEST_INVALID", "layer_counts must be an object"
            )
        provided = manifest.get("layer_absence_reasons")
        source = provided if isinstance(provided, Mapping) else {}
        reasons: dict[str, str] = {}
        for layer, raw_count in counts.items():
            try:
                count = int(raw_count)
            except (TypeError, ValueError) as exc:
                raise DesignWorkspaceError(
                    "CONVERSION_MANIFEST_INVALID",
                    "layer count must be an integer",
                    layer=str(layer),
                    value=raw_count,
                ) from exc
            if count == 0:
                candidate = str(source.get(layer) or "").strip().upper()
                reasons[str(layer)] = (
                    candidate if candidate in EMPTY_LAYER_REASONS else "UNRESOLVED"
                )
        return reasons

    @staticmethod
    def _freeze_crs_profile(
        manifest: Mapping[str, Any],
        profile: Mapping[str, Any],
        snapshots: Mapping[str, Path] | None = None,
    ) -> dict[str, Any]:
        converter = manifest.get("converter")
        conversion_rule_version = (
            str(converter.get("rule_version") or "unversioned").strip()
            if isinstance(converter, Mapping)
            else "unversioned"
        ) or "unversioned"
        crs = manifest.get("crs")
        crs = crs if isinstance(crs, Mapping) else {}
        source_crs = _epsg_reference(crs.get("source_epsg"))
        output_crs = _epsg_reference(crs.get("target_epsg"))
        if source_crs and output_crs:
            crs_status = "SOURCE_AND_OUTPUT_CRS_RECORDED"
        elif output_crs:
            crs_status = "OUTPUT_CRS_RECORDED"
        else:
            crs_status = "UNVERIFIED"
        freeze_profile: dict[str, Any] = {
            "name": str(profile["name"]),
            "rule_version": conversion_rule_version,
            "source_crs": source_crs or "UNKNOWN",
            "crs_status": crs_status,
            "layer_counts": dict(manifest["layer_counts"]),
            "design_profile_digest": design_profile_digest(profile),
        }
        if output_crs:
            freeze_profile["output_crs"] = output_crs
        snapshots = snapshots or {}
        if snapshots.get("field_source_registry"):
            freeze_profile["field_source_registry"] = str(
                snapshots["field_source_registry"]
            )
        if snapshots.get("code_dependency_rules"):
            freeze_profile["code_dependency_rules"] = str(
                snapshots["code_dependency_rules"]
            )
        return freeze_profile

    def _load_or_freeze_input(
        self,
    ) -> tuple[DesignInputPackage, dict[str, Any], dict[str, Any]]:
        conversion = self._load_conversion_manifest()
        primary_gpkg = self._primary_gpkg(conversion)
        profile, selected_profile = self._load_profile(conversion)
        if self.input_manifest_path.is_file():
            try:
                package = load_design_input(self.input_manifest_path)
            except DesignInputError as exc:
                raise DesignWorkspaceError(
                    "STALE_DESIGN_INPUT",
                    "existing design input no longer matches its frozen evidence",
                    cause=exc.code,
                ) from exc
            gpkg_files = [
                item for item in package.manifest.files if item.role == "GPKG"
            ]
            expected_rule = self._freeze_crs_profile(conversion, profile)[
                "rule_version"
            ]
            stale = (
                package.manifest.conversion_run_id != conversion["conversion_run_id"]
                or package.manifest.rule_version != expected_rule
                or package.manifest.project_profile != profile["name"]
                or package.manifest.extensions.get("design_profile_digest")
                != design_profile_digest(profile)
                or len(gpkg_files) != 1
                or gpkg_files[0].path.resolve() != primary_gpkg
            )
            if stale:
                raise DesignWorkspaceError(
                    "STALE_DESIGN_INPUT",
                    "existing design input belongs to a different conversion or profile",
                )
            return package, conversion, profile

        snapshots = self._snapshot_config_evidence(selected_profile)
        freeze_profile = self._freeze_crs_profile(conversion, profile, snapshots)
        try:
            freeze_design_input(
                primary_gpkg,
                self._evidence_paths(conversion, snapshots),
                None,
                None,
                self.input_manifest_path,
                conversion_run_id=conversion["conversion_run_id"],
                rule_version=freeze_profile["rule_version"],
                absence_reasons=self._freeze_absence_reasons(conversion),
                freeze_status="PROVISIONAL",
                profile=freeze_profile,
            )
            package = load_design_input(self.input_manifest_path)
        except DesignWorkspaceError:
            raise
        except (DesignInputError, OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError(
                "DESIGN_INPUT_FREEZE_FAILED", str(exc), path=str(primary_gpkg)
            ) from exc
        return package, conversion, profile

    def analyze(self) -> GapInventory:
        """Freeze and scan a conversion product without changing source facts."""

        conversion = self._load_conversion_manifest()
        source = self._primary_gpkg(conversion)
        before = _sha256_file(source)
        package, _conversion, profile = self._load_or_freeze_input()
        inventory = analyze_engineering_gaps(package, profile)
        after = _sha256_file(source)
        if after != before or inventory.source_gpkg_sha256 != after:
            raise DesignWorkspaceError(
                "SOURCE_FACTS_CHANGED",
                "primary GeoPackage changed during engineering-gap analysis",
                before=before,
                after=after,
            )
        write_gap_inventory(inventory, self.inventory_path)
        return inventory

    def _validated_inventory(
        self,
        package: DesignInputPackage | None = None,
        profile: Mapping[str, Any] | None = None,
    ) -> GapInventory:
        if package is None or profile is None:
            package, _conversion, loaded_profile = self._load_or_freeze_input()
            profile = loaded_profile
        if not self.inventory_path.is_file():
            raise DesignWorkspaceError(
                "GAP_INVENTORY_NOT_FOUND", "run engineering-gap analysis first"
            )
        try:
            inventory = load_gap_inventory(self.inventory_path)
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError(
                "GAP_INVENTORY_INVALID", str(exc), path=str(self.inventory_path)
            ) from exc
        gpkg_files = [item for item in package.manifest.files if item.role == "GPKG"]
        actual_digest = gpkg_files[0].sha256 if len(gpkg_files) == 1 else ""
        if (
            inventory.input_version != package.manifest.conversion_run_id
            or inventory.source_gpkg_sha256 != actual_digest
            or inventory.rule_version != str(profile.get("rule_version") or "")
            or inventory.profile_digest != design_profile_digest(profile)
        ):
            raise DesignWorkspaceError(
                "STALE_GAP_INVENTORY",
                "gap inventory does not belong to the frozen design input",
            )
        return inventory

    def _latest_gap_decisions(self, inventory: GapInventory) -> dict[str, GapDecision]:
        latest: dict[str, GapDecision] = {}
        for decision in self._load_gap_decisions(inventory):
            latest[decision.gap_id] = decision
        return latest

    def _load_gap_decisions(self, inventory: GapInventory) -> list[GapDecision]:
        if not self.gap_decisions_path.is_file():
            return []
        try:
            payload = json.loads(self.gap_decisions_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID", "decision journal is not valid JSON"
            ) from exc
        if (
            not isinstance(payload, Mapping)
            or payload.get("schema_version") != WORKSPACE_SCHEMA_VERSION
        ):
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID", "decision journal schema is unsupported"
            )
        if (
            payload.get("input_version") != inventory.input_version
            or payload.get("rule_version") != inventory.rule_version
        ):
            raise DesignWorkspaceError(
                "STALE_GAP_DECISION_JOURNAL",
                "decision journal belongs to another gap inventory",
            )
        raw_decisions = payload.get("decisions")
        if not isinstance(raw_decisions, list):
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID", "decisions must be a list"
            )
        try:
            decisions = [GapDecision.from_record(item) for item in raw_decisions]
        except (KeyError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID", str(exc)
            ) from exc
        gap_ids = {gap.gap_id for gap in inventory.gaps}
        if [item.sequence for item in decisions] != list(range(1, len(decisions) + 1)):
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID", "decision sequences must be contiguous"
            )
        if any(
            item.input_version != inventory.input_version
            or item.rule_version != inventory.rule_version
            or item.gap_id not in gap_ids
            for item in decisions
        ):
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID",
                "decision is not pinned to this inventory",
            )
        decision_ids = [item.decision_id for item in decisions]
        if len(decision_ids) != len(set(decision_ids)):
            raise DesignWorkspaceError(
                "GAP_DECISION_JOURNAL_INVALID", "decision IDs must be unique"
            )
        return decisions

    def record_gap_decision(
        self,
        gap_id: str,
        status: GapDecisionStatus | str,
        actor: str,
        reason: str,
        missing_information: Sequence[str] = (),
    ) -> GapDecision:
        """Append a version-pinned qualification decision for one diagnosed gap."""

        inventory = self._validated_inventory()
        gap = next((item for item in inventory.gaps if item.gap_id == gap_id), None)
        if gap is None:
            raise DesignWorkspaceError(
                "GAP_NOT_FOUND", "gap ID is not in the inventory"
            )
        try:
            normalized = (
                status
                if isinstance(status, GapDecisionStatus)
                else GapDecisionStatus(status)
            )
        except (TypeError, ValueError) as exc:
            raise DesignWorkspaceError(
                "GAP_DECISION_STATUS_INVALID", "unsupported gap decision status"
            ) from exc
        required_action = {
            GapDecisionStatus.CONFIRMED_VALID: "CONFIRMED_VALID",
            GapDecisionStatus.EXCLUDED: "EXCLUDED",
            GapDecisionStatus.NEEDS_INFORMATION: "NEEDS_INFORMATION",
        }.get(normalized)
        if required_action is None or required_action not in gap.allowed_actions:
            raise DesignWorkspaceError(
                "GAP_ACTION_NOT_ALLOWED",
                "decision action is not valid for this gap kind",
                gap_id=gap.gap_id,
                status=normalized.value,
                allowed_actions=list(gap.allowed_actions),
            )
        try:
            with interprocess_lock(self.gap_decisions_path):
                decisions = self._load_gap_decisions(inventory)
                try:
                    decision = GapDecision.create(
                        inventory,
                        gap,
                        normalized,
                        actor,
                        reason,
                        missing_information,
                        sequence=len(decisions) + 1,
                    )
                except (TypeError, ValueError) as exc:
                    raise DesignWorkspaceError("GAP_DECISION_INVALID", str(exc)) from exc
                records = [item.to_record() for item in (*decisions, decision)]
                _atomic_json(
                    self.gap_decisions_path,
                    {
                        "schema_version": WORKSPACE_SCHEMA_VERSION,
                        "input_version": inventory.input_version,
                        "rule_version": inventory.rule_version,
                        "decisions": records,
                    },
                )
        except InterprocessLockError as exc:
            raise DesignWorkspaceError(
                "DESIGN_LOCK_TIMEOUT", "another gap decision is still being committed"
            ) from exc
        return decision

    def generate_drop_scenario(self, selected_gap_ids: Sequence[str]) -> Scenario:
        """Build and persist one idempotent, review-only premise-drop scenario."""

        package, conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        latest_decisions = self._latest_gap_decisions(inventory)
        source = self._primary_gpkg(conversion)
        before = _sha256_file(source)
        if before != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError(
                "SOURCE_FACTS_CHANGED",
                "primary GeoPackage no longer matches the frozen gap inventory",
                expected=inventory.source_gpkg_sha256,
                actual=before,
            )
        try:
            scenario = build_drop_scenario(
                package,
                inventory,
                selected_gap_ids,
                profile,
                gap_decisions=latest_decisions,
            )
        except (TypeError, ValueError) as exc:
            raise DesignWorkspaceError("DROP_SCENARIO_INVALID", str(exc)) from exc

        self._persist_scenario(scenario, inventory, package)
        after = _sha256_file(source)
        if after != before or after != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError(
                "SOURCE_FACTS_CHANGED",
                "primary GeoPackage changed during scenario generation",
                before=before,
                after=after,
            )
        return scenario

    def generate_experimental_scenario(self) -> Scenario:
        """Build one isolated, deterministic low-evidence design scenario."""

        package, conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        source = self._primary_gpkg(conversion)
        before = _sha256_file(source)
        if before != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError("SOURCE_FACTS_CHANGED", "source GPKG changed")
        try:
            scenario = build_experimental_completion_scenario(package, inventory, profile)
            persist_experimental_scenario(
                self.root, scenario,
                package.manifest.output_crs if scenario.spatial_status is SpatialStatus.GEOREFERENCED else None,
            )
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError("EXPERIMENTAL_SCENARIO_INVALID", str(exc)) from exc
        if _sha256_file(source) != before:
            raise DesignWorkspaceError("SOURCE_FACTS_CHANGED", "source GPKG changed during generation")
        return scenario

    def experimental_map(self, scenario_id: str) -> dict[str, Any]:
        """Read an isolated scenario only against its exact frozen input."""

        if not isinstance(scenario_id, str) or not scenario_id.startswith("SCN-EXP-") or Path(scenario_id).name != scenario_id:
            raise DesignWorkspaceError("SCENARIO_ID_INVALID", "unsafe experimental scenario ID")
        package, conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        if _sha256_file(self._primary_gpkg(conversion)) != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError("SOURCE_FACTS_CHANGED", "source GPKG changed")
        try:
            scenario = load_experimental_scenario(self.root, scenario_id, inventory)
            return experimental_map_payload(package, scenario)
        except (OSError, TypeError, ValueError) as exc:
            code = str(exc) if str(exc) in {"SCENARIO_ID_INVALID", "SCENARIO_NOT_FOUND", "STALE_SCENARIO"} else "SCENARIO_PACKAGE_INVALID"
            raise DesignWorkspaceError(code, str(exc)) from exc

    def _experimental_context(self, scenario_id: str):
        package, conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        source = self._primary_gpkg(conversion)
        if _sha256_file(source) != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError("SOURCE_FACTS_CHANGED", "source GPKG changed")
        try:
            scenario = load_experimental_scenario(self.root, scenario_id, inventory)
        except (OSError, TypeError, ValueError) as exc:
            code = str(exc) if str(exc) in {"SCENARIO_ID_INVALID", "SCENARIO_NOT_FOUND", "STALE_SCENARIO"} else "SCENARIO_PACKAGE_INVALID"
            raise DesignWorkspaceError(code, str(exc)) from exc
        return package, source, scenario

    def preview_experimental_draft(
        self, scenario_id: str, selected_candidate_ids: Sequence[str],
    ) -> dict[str, Any]:
        """Read-only validation of the complete proposed experimental batch."""

        _package, _source, scenario = self._experimental_context(scenario_id)
        try:
            return experimental_draft_preview(self.root, scenario, selected_candidate_ids)
        except (OSError, TypeError, ValueError) as exc:
            code = str(exc) if str(exc).startswith("EXPERIMENTAL_") else "EXPERIMENTAL_SELECTION_INVALID"
            raise DesignWorkspaceError(code, str(exc)) from exc

    def create_experimental_draft(
        self, scenario_id: str, selected_candidate_ids: Sequence[str], *,
        actor: str, reason: str, expected_source_sha256: str, expected_revision: int,
    ) -> dict[str, Any]:
        """Serialize concurrent batches and never touch formal design versions."""

        try:
            with interprocess_lock(self.design_dir / "experimental-draft-commit", timeout_seconds=30.0):
                package, source, scenario = self._experimental_context(scenario_id)
                preview = experimental_draft_preview(self.root, scenario, selected_candidate_ids)
                if expected_source_sha256 != preview["source_gpkg_sha256"]:
                    raise DesignWorkspaceError("SOURCE_FACTS_CHANGED", "preview source is stale")
                if isinstance(expected_revision, bool) or expected_revision != preview["revision"]:
                    raise DesignWorkspaceError("EXPERIMENTAL_REVISION_CONFLICT", "preview revision is stale")
                result = write_experimental_draft(
                    self.root, source, package, scenario, selected_candidate_ids,
                    actor=actor, reason=reason,
                )
                return result
        except InterprocessLockError as exc:
            raise DesignWorkspaceError("DESIGN_LOCK_TIMEOUT", "another batch is being committed") from exc
        except (OSError, TypeError, ValueError) as exc:
            code = str(exc) if str(exc).startswith("EXPERIMENTAL_") else "EXPERIMENTAL_DRAFT_FAILED"
            raise DesignWorkspaceError(code, str(exc)) from exc

    def list_experimental_drafts(self) -> list[dict[str, Any]]:
        try:
            return list_experimental_drafts(self.root)
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError("EXPERIMENTAL_DRAFT_INVALID", str(exc)) from exc

    def experimental_draft_map(self, draft_id: str) -> dict[str, Any]:
        try:
            return experimental_draft_map_payload(self.root, draft_id)
        except (OSError, TypeError, ValueError) as exc:
            code = str(exc) if str(exc) in {"DRAFT_ID_INVALID", "DRAFT_NOT_FOUND"} else "EXPERIMENTAL_DRAFT_INVALID"
            raise DesignWorkspaceError(code, str(exc)) from exc

    def generate_optimization_scenario(
        self, selected_gap_ids: Sequence[str]
    ) -> Scenario:
        """Build and persist one conservative suspect-cable review scenario."""

        package, conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        latest_decisions = self._latest_gap_decisions(inventory)
        source = self._primary_gpkg(conversion)
        before = _sha256_file(source)
        if before != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError(
                "SOURCE_FACTS_CHANGED",
                "primary GeoPackage no longer matches the frozen gap inventory",
                expected=inventory.source_gpkg_sha256,
                actual=before,
            )
        try:
            scenario = build_optimization_scenario(
                package,
                inventory,
                selected_gap_ids,
                profile,
                gap_decisions=latest_decisions,
            )
        except (TypeError, ValueError) as exc:
            raise DesignWorkspaceError(
                "OPTIMIZATION_SCENARIO_INVALID", str(exc)
            ) from exc
        self._persist_scenario(scenario, inventory, package)
        after = _sha256_file(source)
        if after != before or after != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError(
                "SOURCE_FACTS_CHANGED",
                "primary GeoPackage changed during scenario generation",
                before=before,
                after=after,
            )
        return scenario

    def _record_ai_run(self, run, *, approvable: bool) -> None:
        payload: dict[str, Any] = {"schema_version": "1.0", "runs": []}
        if self.ai_runs_index_path.is_file():
            try:
                loaded = json.loads(self.ai_runs_index_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise DesignWorkspaceError("AI_RUN_INDEX_INVALID", str(exc)) from exc
            if not isinstance(loaded, Mapping) or not isinstance(loaded.get("runs"), list):
                raise DesignWorkspaceError("AI_RUN_INDEX_INVALID", "runs must be a list")
            payload = dict(loaded)
        summary = {**run.to_record(), "approvable": bool(approvable)}
        existing = [item for item in payload["runs"] if item.get("run_id") != run.run_id]
        # The workbench restores the last completed run. Content-hash IDs do
        # not sort chronologically and could replace a new result with an old one.
        payload["runs"] = [*existing, summary]
        _atomic_json(self.ai_runs_index_path, payload)

    @staticmethod
    def _final_ai_run(run, *, status: str, scenario_ids=(), constraint_rounds=None):
        from cad2gis.ai_design.models import AiPlanningRun

        return AiPlanningRun.create(
            status=status,
            actual_model_inference=run.actual_model_inference,
            model=run.model,
            model_digest=run.model_digest,
            knowledge_index_digest=run.knowledge_index_digest,
            intents=run.intents,
            constraint_rounds=(
                run.constraint_rounds if constraint_rounds is None else tuple(constraint_rounds)
            ),
            scenario_ids=tuple(scenario_ids),
            revision_count=run.revision_count,
            packet_id=run.packet_id,
            prompt_version=run.prompt_version,
            response_digests=run.response_digests,
            guardrail_errors=run.guardrail_errors,
            telemetry=run.telemetry,
            rejected_alternatives=run.rejected_alternatives,
        )

    def generate_ai_scenarios(self, selected_gap_ids: Sequence[str], planner):
        """Plan with the local model, then execute only deterministic geometry."""

        from cad2gis.ai_design.evidence import build_evidence_packet
        from cad2gis.ai_design.executor import execute_intent

        package, conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        source = self._primary_gpkg(conversion)
        before = _sha256_file(source)
        if before != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError("SOURCE_FACTS_CHANGED", "AI planning input is stale")
        try:
            if hasattr(planner, "standard_chunks_for"):
                standard_chunks = planner.standard_chunks_for(self, selected_gap_ids)
            else:
                standard_chunks = tuple(planner.standard_chunks)
            packet = build_evidence_packet(self, selected_gap_ids, standard_chunks)
            run = planner.plan(packet)
        except (AttributeError, TypeError, ValueError, RuntimeError) as exc:
            raise DesignWorkspaceError("AI_PLANNING_INVALID", str(exc)) from exc

        def ensure_source_unchanged() -> None:
            after = _sha256_file(source)
            if after != before or after != inventory.source_gpkg_sha256:
                raise DesignWorkspaceError(
                    "SOURCE_FACTS_CHANGED", "primary GeoPackage changed during AI design"
                )

        if run.status != "PLANNED" or not run.actual_model_inference:
            failed = self._final_ai_run(run, status="FAILED")
            ensure_source_unchanged()
            self._record_ai_run(failed, approvable=False)
            return failed

        executions = []
        while True:
            try:
                executions = [
                    execute_intent(
                        intent, packet, self, run_id=run.run_id,
                        actual_model_inference=run.actual_model_inference,
                        model_digest=run.model_digest,
                        knowledge_index_digest=run.knowledge_index_digest,
                    )
                    for intent in run.intents
                ]
            except (TypeError, ValueError) as exc:
                feedback = {
                    "hard_failures": [{"code": str(exc).split(":", 1)[0], "refs": []}],
                    "unverifiable": [],
                }
            else:
                failures = [
                    item
                    for execution in executions
                    for item in execution.constraint_feedback["hard_failures"]
                ]
                if not failures and (not executions or not all(e.approvable for e in executions)):
                    failures.append({"code": "NO_EXECUTABLE_CANDIDATE", "refs": [],
                                     "status": "UNVERIFIABLE"})
                feedback = {
                    "hard_failures": failures,
                    "unverifiable": [
                        item for item in failures if item.get("status") == "UNVERIFIABLE"
                    ],
                }
            if not feedback["hard_failures"] and executions:
                for execution in executions:
                    self._persist_scenario(execution.scenario, inventory, package)
                completed = self._final_ai_run(
                    run,
                    status="COMPLETED",
                    scenario_ids=[item.scenario.scenario_id for item in executions],
                )
                ensure_source_unchanged()
                self._record_ai_run(completed, approvable=True)
                return completed
            evidence_blockers = {"CONFLICTING_CARRIER_EVIDENCE", "SUPPORTED_CARRIER_PATH",
                                 "BOITE_SUPPORT_RELATION", "CONFIRMED_OUTPUT_CRS",
                                 "NO_EXECUTABLE_CANDIDATE"}
            missing_evidence = any(item.get("code") in evidence_blockers or
                                   item.get("status") in {"UNVERIFIABLE", "BLOCKED"}
                                   for item in feedback["hard_failures"])
            if run.revision_count >= 2 or missing_evidence:
                blocked = self._final_ai_run(
                    run,
                    status="BLOCKED",
                    constraint_rounds=(*run.constraint_rounds, feedback),
                )
                ensure_source_unchanged()
                self._record_ai_run(blocked, approvable=False)
                return blocked
            try:
                run = planner.revise(run, feedback)
            except (TypeError, ValueError, RuntimeError):
                failed = self._final_ai_run(
                    run,
                    status="FAILED",
                    constraint_rounds=(*run.constraint_rounds, feedback),
                )
                ensure_source_unchanged()
                self._record_ai_run(failed, approvable=False)
                return failed

    def load_scenario(self, scenario_id: str) -> Scenario:
        """Load one immutable scenario package by a safe workspace-local ID."""

        if (
            not isinstance(scenario_id, str)
            or not scenario_id.strip()
            or Path(scenario_id).name != scenario_id
        ):
            raise DesignWorkspaceError("SCENARIO_ID_INVALID", "unsafe scenario ID")
        directory = self.scenarios_dir / scenario_id
        if not directory.is_dir() or directory.is_symlink():
            raise DesignWorkspaceError("SCENARIO_NOT_FOUND", "scenario package does not exist")
        try:
            package = load_candidate_package(directory)
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError("SCENARIO_PACKAGE_INVALID", str(exc)) from exc
        if len(package.scenarios) != 1 or package.scenarios[0].scenario_id != scenario_id:
            raise DesignWorkspaceError("SCENARIO_PACKAGE_INVALID", "scenario identity mismatch")
        return package.scenarios[0]

    def _persist_scenario(
        self,
        scenario: Scenario,
        inventory: GapInventory,
        package: DesignInputPackage,
    ) -> None:
        """Create an immutable candidate package or verify its exact replay."""

        destination = self.scenarios_dir / scenario.scenario_id
        if destination.exists():
            try:
                existing = load_candidate_package(destination)
            except (OSError, TypeError, ValueError) as exc:
                raise DesignWorkspaceError(
                    "SCENARIO_PACKAGE_INVALID", str(exc), path=str(destination)
                ) from exc
            if (
                len(existing.scenarios) != 1
                or existing.scenarios[0].to_record() != scenario.to_record()
            ):
                raise DesignWorkspaceError(
                    "SCENARIO_ID_CONFLICT",
                    "existing scenario ID has different candidate content",
                    scenario_id=scenario.scenario_id,
                )
        else:
            evidence: dict[str, dict[str, list[dict[str, Any]]]] = {}
            if scenario.candidate_objects:
                gap_index = {gap.gap_id: gap for gap in inventory.gaps}
                evidence[scenario.scenario_id] = {}
                for candidate in scenario.candidate_objects:
                    gap_id = str(candidate.extensions.get("source_gap_id") or "")
                    gap = gap_index.get(gap_id)
                    evidence[scenario.scenario_id][candidate.candidate_id] = (
                        [] if gap is None else [dict(item) for item in gap.evidence]
                    )
            output_crs = (
                None
                if scenario.spatial_status is SpatialStatus.RELATIVE_SPACE
                else package.manifest.output_crs
            )
            try:
                write_candidate_package(
                    [scenario],
                    destination,
                    sample_kind="REAL_CASE",
                    output_crs=output_crs,
                    evidence=evidence,
                    scores={},
                    alternatives={},
                )
            except (OSError, TypeError, ValueError) as exc:
                raise DesignWorkspaceError(
                    "SCENARIO_PACKAGE_WRITE_FAILED", str(exc), path=str(destination)
                ) from exc

    def _scenario_summaries(self) -> list[dict[str, Any]]:
        if not self.scenarios_dir.is_dir():
            return []
        summaries: list[dict[str, Any]] = []
        for directory in sorted(
            self.scenarios_dir.iterdir(), key=lambda path: path.name
        ):
            if not directory.is_dir():
                continue
            try:
                package = load_candidate_package(directory)
                session = PersistentReviewSession.open(
                    directory, self.reviews_dir / f"{directory.name}.json"
                )
            except (OSError, TypeError, ValueError) as exc:
                raise DesignWorkspaceError(
                    "SCENARIO_PACKAGE_INVALID", str(exc), path=str(directory)
                ) from exc
            current_scenarios = {
                scenario.scenario_id: scenario for scenario in session.scenarios()
            }
            review_summary = session.summary()
            for scenario in package.scenarios:
                if scenario.scenario_id != directory.name:
                    raise DesignWorkspaceError(
                        "SCENARIO_PACKAGE_INVALID",
                        "scenario directory name does not match scenario identity",
                        path=str(directory),
                    )
                summaries.append(
                    {
                        "scenario_id": scenario.scenario_id,
                        "path": f"design/scenarios/{scenario.scenario_id}",
                        "mode": scenario.mode.value,
                        "input_version": scenario.input_version,
                        "rule_version": scenario.rule_version,
                        "candidate_count": len(scenario.candidate_objects)
                        + len(scenario.candidate_relations),
                        "blocked_gap_count": len(
                            scenario.metadata.get("blocked_gaps") or []
                        ),
                        "current_scenario": current_scenarios[
                            scenario.scenario_id
                        ].to_record(),
                        "review_session": review_summary,
                    }
                )
        return summaries

    def open_review_session(self, scenario_id: str) -> PersistentReviewSession:
        """Open a scenario only while all source and qualification pins are current."""

        if (
            not isinstance(scenario_id, str)
            or not scenario_id.strip()
            or Path(scenario_id).name != scenario_id
        ):
            raise DesignWorkspaceError("SCENARIO_ID_INVALID", "unsafe scenario ID")
        package, _conversion, profile = self._load_or_freeze_input()
        inventory = self._validated_inventory(package, profile)
        current_source = _sha256_file(self.fact_gpkg)
        if current_source != inventory.source_gpkg_sha256:
            raise DesignWorkspaceError(
                "SOURCE_FACTS_CHANGED",
                "primary GeoPackage no longer matches the scenario source",
            )
        directory = self.scenarios_dir / scenario_id
        if not directory.is_dir() or directory.is_symlink():
            raise DesignWorkspaceError(
                "SCENARIO_NOT_FOUND", "candidate scenario package does not exist"
            )
        try:
            candidate_package = load_candidate_package(directory)
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError("SCENARIO_PACKAGE_INVALID", str(exc)) from exc
        if len(candidate_package.scenarios) != 1:
            raise DesignWorkspaceError(
                "SCENARIO_PACKAGE_INVALID",
                "workspace scenarios must contain one scenario",
            )
        scenario = candidate_package.scenarios[0]
        decisions = self._latest_gap_decisions(inventory)
        decision_records, decision_digest, decision_revision = gap_decision_context(
            decisions
        )
        expected = {
            "source_gpkg_sha256": inventory.source_gpkg_sha256,
            "inventory_business_digest": inventory.business_digest,
            "profile_digest": inventory.profile_digest,
            "gap_decision_snapshot": decision_records,
            "gap_decision_digest": decision_digest,
            "gap_decision_revision": decision_revision,
        }
        if scenario.scenario_id != scenario_id or any(
            scenario.metadata.get(key) != value for key, value in expected.items()
        ):
            raise DesignWorkspaceError(
                "STALE_SCENARIO",
                "candidate scenario no longer matches current facts, rules, or decisions",
                scenario_id=scenario_id,
            )
        try:
            return PersistentReviewSession.open(
                directory, self.reviews_dir / f"{scenario_id}.json"
            )
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError("REVIEW_SESSION_INVALID", str(exc)) from exc

    def create_version(
        self,
        selected_candidate_ids: Sequence[str],
        *,
        actor: str,
    ) -> DesignVersion:
        """Create a new draft from one current scenario's approved selection."""

        requested = (
            set(selected_candidate_ids)
            if isinstance(selected_candidate_ids, Sequence)
            and not isinstance(selected_candidate_ids, (str, bytes))
            and all(isinstance(item, str) for item in selected_candidate_ids)
            else set()
        )
        matches: list[str] = []
        if requested and self.scenarios_dir.is_dir():
            for directory in sorted(
                self.scenarios_dir.iterdir(), key=lambda item: item.name
            ):
                if not directory.is_dir() or directory.is_symlink():
                    continue
                try:
                    package = load_candidate_package(directory)
                except (OSError, TypeError, ValueError) as exc:
                    raise DesignWorkspaceError(
                        "SCENARIO_PACKAGE_INVALID", str(exc), path=str(directory)
                    ) from exc
                available = {
                    candidate.candidate_id
                    for scenario in package.scenarios
                    for candidate in [
                        *scenario.candidate_objects,
                        *scenario.candidate_relations,
                    ]
                }
                if requested <= available:
                    matches.append(directory.name)
        if len(matches) != 1:
            raise DesignWorkspaceError(
                "SCENARIO_SELECTION_NOT_FOUND",
                "selected candidates must belong to exactly one current scenario",
            )
        scenario_id = matches[0]
        guard_paths: list[Path] = [
            self.conversion_manifest_path,
            self.input_manifest_path,
            self.inventory_path,
            self.gap_decisions_path,
            _DESIGN_PROFILE_ROOT,
            _FIELD_SOURCE_REGISTRY,
            _CODE_DEPENDENCY_RULES,
        ]
        if self.profile_path is not None:
            guard_paths.append(self.profile_path)
        try:
            input_package = load_design_input(self.input_manifest_path)
        except DesignInputError as exc:
            raise DesignWorkspaceError(
                "STALE_DESIGN_INPUT",
                "design input changed before version creation",
                cause=exc.code,
            ) from exc
        guard_paths.extend(
            item.path for item in input_package.manifest.files if item.role != "GPKG"
        )
        context_guards = _capture_version_guards(guard_paths)
        self.open_review_session(scenario_id)
        try:
            return create_design_version(
                source_gpkg=self.fact_gpkg,
                candidate_package=self.scenarios_dir / scenario_id,
                journal_path=self.reviews_dir / f"{scenario_id}.json",
                selected_candidate_ids=selected_candidate_ids,
                output_root=self.versions_dir,
                actor=actor,
                allowed_root=self.root,
                context_guard_fingerprints=context_guards,
            )
        except DesignVersionError:
            raise
        except (OSError, TypeError, ValueError) as exc:
            raise DesignWorkspaceError("DESIGN_VERSION_FAILED", str(exc)) from exc

    def _version_summaries(self) -> list[dict[str, Any]]:
        versions_dir = self.versions_dir
        if not versions_dir.exists() and not versions_dir.is_symlink():
            return []
        try:
            resolved_versions = versions_dir.resolve(strict=True)
            resolved_versions.relative_to(self.root)
        except (OSError, ValueError) as exc:
            raise DesignWorkspaceError(
                "DESIGN_VERSION_DIRECTORY_INVALID",
                "design version directory is outside the completed job",
                path=str(versions_dir),
            ) from exc
        if (
            versions_dir.is_symlink()
            or not versions_dir.is_dir()
            or resolved_versions != versions_dir.absolute()
        ):
            raise DesignWorkspaceError(
                "DESIGN_VERSION_DIRECTORY_INVALID",
                "design version directory must not be a symlink or junction",
                path=str(versions_dir),
            )
        result: list[dict[str, Any]] = []
        for directory in sorted(versions_dir.iterdir(), key=lambda item: item.name):
            if not directory.name.startswith("DVER-") or not directory.is_dir():
                continue
            try:
                version = load_design_version(directory)
            except (OSError, TypeError, ValueError) as exc:
                raise DesignWorkspaceError(
                    "DESIGN_VERSION_INVALID", str(exc), path=str(directory)
                ) from exc
            result.append(
                {
                    "version_id": version.version_id,
                    "path": f"design/versions/{version.version_id}",
                    "status": version.manifest["status"],
                    "included_candidate_count": len(
                        version.manifest["included_candidate_ids"]
                    ),
                }
            )
        return result

    def summary(self) -> dict[str, Any]:
        """Return the current user-facing post-conversion workflow state."""

        inventory = self._validated_inventory()
        decisions = self._load_gap_decisions(inventory)
        latest: dict[str, dict[str, Any]] = {}
        for decision in decisions:
            latest[decision.gap_id] = decision.to_record()
        artifacts = {"gap_inventory": "design/gap_inventory.json"}
        if self.gap_decisions_path.is_file():
            artifacts["gap_decisions"] = "design/gap_decisions.json"
        scenario_summaries = self._scenario_summaries()
        if scenario_summaries:
            artifacts["scenarios"] = "design/scenarios"
        version_summaries = self._version_summaries()
        if version_summaries:
            artifacts["versions"] = "design/versions"
        stage = (
            "DESIGN_VERSION_CREATED"
            if version_summaries
            else "SCENARIOS_GENERATED"
            if scenario_summaries
            else "GAPS_ANALYZED"
        )
        ai_runs: list[dict[str, Any]] = []
        if self.ai_runs_index_path.is_file():
            try:
                ai_payload = json.loads(self.ai_runs_index_path.read_text(encoding="utf-8"))
                if isinstance(ai_payload, Mapping) and isinstance(ai_payload.get("runs"), list):
                    ai_runs = list(ai_payload["runs"])
                else:
                    raise ValueError("runs must be a list")
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                raise DesignWorkspaceError("AI_RUN_INDEX_INVALID", str(exc)) from exc
            artifacts["ai_runs"] = "design/ai/current_runs.json"
        return {
            "schema_version": WORKSPACE_SCHEMA_VERSION,
            "stage": stage,
            "input_version": inventory.input_version,
            "rule_version": inventory.rule_version,
            "profile": inventory.profile,
            "spatial_status": inventory.spatial_status.value,
            "counts": dict(inventory.counts),
            "total_gaps": len(inventory.gaps),
            "gaps": [gap.to_record() for gap in inventory.gaps],
            "gap_decision_count": len(decisions),
            "gap_decisions": latest,
            "scenario_count": len(scenario_summaries),
            "scenarios": scenario_summaries,
            "version_count": len(version_summaries),
            "versions": version_summaries,
            "ai_run_count": len(ai_runs),
            "ai_runs": ai_runs,
            "available_actions": [
                "REVIEW_GAPS",
                "GENERATE_SCENARIO",
                *(["REVIEW_SCENARIO"] if scenario_summaries else []),
                *(["DOWNLOAD_DESIGN_VERSION"] if version_summaries else []),
            ],
            "artifacts": artifacts,
        }


__all__ = [
    "CONVERSION_CONTRACT_VERSION",
    "WORKSPACE_SCHEMA_VERSION",
    "DesignWorkspace",
    "DesignWorkspaceError",
]
