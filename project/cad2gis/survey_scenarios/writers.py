from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path, PurePath
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pyogrio

from cad2gis.output_writer import write_template_geodataframes
from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    EvidenceRecord,
    FactStatus,
    ObjectCorrespondence,
    ProjectedSurveyScenario,
    ScenarioError,
    SurveyScenarioPolicy,
    SurveySynthesisPolicy,
)
from .portable_qgis import validate_portable_qgz, write_portable_qgz
from .projection import _canonical_frame
from .validation import require_valid_scenario, require_valid_synthesized_scenario


@dataclass(frozen=True)
class SurveyScenarioPackage:
    root: Path
    manifest: Mapping[str, object]


@dataclass(frozen=True)
class PublicSurveyInput:
    scenario_id: str
    profile_id: str
    layers: Mapping[str, gpd.GeoDataFrame]
    evidence: tuple[EvidenceRecord, ...]
    semantic_digest: str
    manifest: Mapping[str, object]
    imb_register: pd.DataFrame | None = None
    demand_register: pd.DataFrame | None = None
    survey_context: Mapping[str, object] | None = None


@dataclass(frozen=True)
class EvaluationTruth:
    layers: Mapping[str, gpd.GeoDataFrame]
    correspondences: tuple[ObjectCorrespondence, ...]
    manifest: Mapping[str, object]


def _fail(code: str, message: str, **context: object) -> ScenarioError:
    return ScenarioError(code, message, context=context)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _file_record(root: Path, path: Path, role: str) -> dict[str, object]:
    return {
        "path": path.relative_to(root).as_posix(),
        "role": role,
        "sha256": _sha256(path),
        "size": path.stat().st_size,
    }


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _geometry_type(frame: gpd.GeoDataFrame) -> str:
    kinds = sorted(set(frame.geometry.geom_type.dropna())) if not frame.empty else []
    return kinds[0] if len(kinds) == 1 else "Unknown"


def _write_geopackage(path: Path, layers: Mapping[str, gpd.GeoDataFrame]) -> None:
    for index, layer in enumerate(BUSINESS_LAYERS):
        frame = layers[layer].copy(deep=True)
        pyogrio.write_dataframe(
            frame,
            path,
            layer=layer,
            driver="GPKG",
            append=index > 0,
            geometry_type=_geometry_type(frame),
            layer_options={"FID": "__gpkg_fid"},
        )


def _write_public_survey_tables(
    input_dir: Path,
    scenario: ProjectedSurveyScenario,
    policy: SurveyScenarioPolicy | SurveySynthesisPolicy,
) -> tuple[Path, Path, Path]:
    imb = scenario.public_layers["IMB"]
    geometry_column = imb.geometry.name
    register = pd.DataFrame(imb.drop(columns=[geometry_column])).copy(deep=True)
    register_path = input_dir / "imb_survey_register.csv"
    register.to_csv(register_path, index=False, encoding="utf-8-sig", lineterminator="\n")

    preferred_demand_fields = (
        "CODE",
        "REF_PLAQUE",
        "REGION",
        "PROVINCE",
        "VILLE",
        "COMMUNE",
        "QUARTIER",
        "CODE_POSTAL",
        "NUMERO_VOIE",
        "NOM_BATIMENT",
        "TYPE_BATIMENT",
        "TYPE_CLIENT",
        "NB_LOC_RES",
        "NB_LOC_PRO",
        "NB_LOC_TOT",
        "RACCORDEMENT",
        "NB_ETAGE",
        "COL_MONTANTE",
        "SOUS_SOL",
        "SOUS_SOL_COMMUN",
        "X",
        "Y",
    )
    demand_fields = [field for field in preferred_demand_fields if field in register.columns]
    required_demand = {"CODE", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"}
    if not required_demand.issubset(demand_fields):
        raise _fail(
            "PUBLIC_DEMAND_REGISTER_INVALID",
            "public IMB layer cannot produce the required demand register",
            fields=sorted(required_demand - set(demand_fields)),
        )
    demand_path = input_dir / "demand_register.csv"
    register.loc[:, demand_fields].to_csv(
        demand_path,
        index=False,
        encoding="utf-8-sig",
        lineterminator="\n",
    )

    if isinstance(policy, SurveySynthesisPolicy) and policy.survey_register is not None:
        survey_rule = policy.survey_register
        register_context = {
            "strategy": survey_rule.strategy,
            "applicable_fields": list(survey_rule.applicable_fields),
            "unresolved_fields": list(survey_rule.unresolved_fields),
            "not_applicable_fields": list(survey_rule.not_applicable_fields),
        }
        premise_model = policy.premise_model.value
    else:
        register_context = {
            "strategy": "LEGACY_SURVEY_PAIR",
            "applicable_fields": [],
            "unresolved_fields": [],
            "not_applicable_fields": [],
        }
        premise_model = "UNSPECIFIED"
    context_path = input_dir / "survey_context.json"
    _write_json(
        context_path,
        {
            "schema_version": "1.0",
            "scenario_id": scenario.scenario_id,
            "profile_id": scenario.profile_id,
            "premise_model": premise_model,
            "survey_register": register_context,
            "masked_fields": list(scenario.masked_fields),
            "fact_statuses": {
                "SOURCE": "direct source fact",
                "DERIVED": "deterministic derivation from public source facts",
                "SYNTHETIC": "controlled test value",
                "UNRESOLVED": "insufficient or conflicting evidence",
            },
            "tables": {
                "imb_register": register_path.name,
                "demand_register": demand_path.name,
                "field_evidence": "evidence.jsonl",
            },
        },
    )
    return register_path, demand_path, context_path


def _scenario_state_digest(scenario: ProjectedSurveyScenario) -> str:
    payload = {
        "public": {layer: _canonical_frame(scenario.public_layers[layer]) for layer in BUSINESS_LAYERS},
        "hidden": {layer: _canonical_frame(scenario.hidden_layers[layer]) for layer in BUSINESS_LAYERS},
        "fingerprints": dict(sorted(scenario.source_fingerprints.items())),
        "evidence": [
            {**asdict(item), "status": item.status.value}
            for item in scenario.evidence
        ],
        "correspondences": [asdict(item) for item in scenario.correspondences],
        "transformations": [asdict(item) for item in scenario.transformations],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def write_survey_scenario_package(
    scenario: ProjectedSurveyScenario,
    policy: SurveyScenarioPolicy | SurveySynthesisPolicy,
    output_dir: Path,
    *,
    style_dir: Path | None = None,
    qgz_template: Path | None = None,
) -> dict[str, object]:
    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise _fail("PACKAGE_EXISTS", "scenario package destination already exists", path=str(output))
    if isinstance(policy, SurveySynthesisPolicy):
        require_valid_synthesized_scenario(scenario, policy)
    else:
        require_valid_scenario(scenario, policy)
    if (style_dir is None) != (qgz_template is None):
        raise _fail(
            "PORTABLE_OUTPUT_INCOMPLETE",
            "style directory and QGZ template must be supplied together",
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.parent / f".{output.name}.tmp-{uuid.uuid4().hex}"
    before = _scenario_state_digest(scenario)
    try:
        input_dir = temporary / "input"
        truth_dir = temporary / "hidden_truth"
        input_dir.mkdir(parents=True)
        truth_dir.mkdir(parents=True)

        public_gpkg = input_dir / "survey_input.gpkg"
        evidence_path = input_dir / "evidence.jsonl"
        truth_gpkg = truth_dir / "full_design.gpkg"
        correspondence_path = truth_dir / "object_correspondence.json"
        _write_geopackage(public_gpkg, scenario.public_layers)
        with evidence_path.open("w", encoding="utf-8", newline="\n") as handle:
            for item in scenario.evidence:
                payload = {**asdict(item), "status": item.status.value}
                handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        _write_geopackage(truth_gpkg, scenario.hidden_layers)
        _write_json(correspondence_path, [asdict(item) for item in scenario.correspondences])

        register_path, demand_path, context_path = _write_public_survey_tables(
            input_dir, scenario, policy
        )

        public_records = [
            _file_record(input_dir, public_gpkg, "PUBLIC_GIS"),
            _file_record(input_dir, evidence_path, "PUBLIC_EVIDENCE"),
            _file_record(input_dir, register_path, "PUBLIC_IMB_REGISTER"),
            _file_record(input_dir, demand_path, "PUBLIC_DEMAND_REGISTER"),
            _file_record(input_dir, context_path, "PUBLIC_SURVEY_CONTEXT"),
        ]
        if scenario.transformations:
            transformations_path = input_dir / "transformations.json"
            _write_json(transformations_path, [asdict(item) for item in scenario.transformations])
            public_records.append(
                _file_record(input_dir, transformations_path, "PUBLIC_TRANSFORMATIONS")
            )
        if style_dir is not None and qgz_template is not None:
            source_styles = Path(style_dir)
            shape_dir = input_dir / "Shape"
            for path in write_template_geodataframes(scenario.public_layers, shape_dir):
                relative = path.relative_to(input_dir).as_posix()
                public_records.append(
                    _file_record(input_dir, path, f"PUBLIC_SHAPEFILE:{relative}")
                )
            for layer in BUSINESS_LAYERS:
                for suffix in (".qml", ".qmd"):
                    source_style = source_styles / f"{layer}{suffix}"
                    if source_style.is_symlink() or not source_style.is_file():
                        raise _fail(
                            "PORTABLE_STYLE_MISSING",
                            "portable style sidecar is missing or unsafe",
                            path=str(source_style),
                        )
                    destination_style = shape_dir / source_style.name
                    shutil.copy2(source_style, destination_style)
                    relative = destination_style.relative_to(input_dir).as_posix()
                    public_records.append(
                        _file_record(input_dir, destination_style, f"PUBLIC_STYLE:{relative}")
                    )
            qgz_path = shape_dir / f"{scenario.scenario_id}.qgz"
            project_title = (
                policy.output.project_title
                if isinstance(policy, SurveySynthesisPolicy)
                else scenario.scenario_id
            )
            write_portable_qgz(Path(qgz_template), qgz_path, project_title)
            public_records.append(_file_record(input_dir, qgz_path, "PUBLIC_QGIS_PROJECT"))

        input_manifest = {
            "schema_version": "1.0",
            "scenario_id": scenario.scenario_id,
            "profile_id": scenario.profile_id,
            "semantic_digest": scenario.semantic_digest,
            "files": public_records,
        }
        _write_json(input_dir / "manifest.json", input_manifest)

        expected_checks = {
            "business_layers": list(BUSINESS_LAYERS),
            "public_counts": {layer: len(scenario.public_layers[layer]) for layer in BUSINESS_LAYERS},
            "full_counts": {layer: len(scenario.hidden_layers[layer]) for layer in BUSINESS_LAYERS},
            "masked_fields": list(scenario.masked_fields),
            "demand": asdict(policy.demand if isinstance(policy, SurveySynthesisPolicy) else policy.demand_rule),
            "capacity_rules": (
                []
                if isinstance(policy, SurveySynthesisPolicy)
                else [asdict(rule) for rule in policy.capacity_rules]
            ),
            "transformations": len(scenario.transformations),
        }
        _write_json(temporary / "expected_checks.json", expected_checks)
        (temporary / "README.md").write_text(
            "# Survey scenario package\n\n"
            "`input/` is the only design-time boundary. `hidden_truth/` is evaluator-only.\n",
            encoding="utf-8",
        )

        if before != _scenario_state_digest(scenario):
            raise _fail(
                "SOURCE_CHANGED_DURING_WRITE",
                "in-memory source scenario changed while package payloads were written",
            )

        payload_roles = {
            **{
                f"input/{record['path']}": str(record["role"])
                for record in public_records
            },
            "input/manifest.json": "PUBLIC_MANIFEST",
            "hidden_truth/full_design.gpkg": "HIDDEN_TRUTH_GIS",
            "hidden_truth/object_correspondence.json": "HIDDEN_TRUTH_CORRESPONDENCE",
            "expected_checks.json": "EXPECTED_CHECKS",
            "README.md": "DOCUMENTATION",
        }
        root_manifest: dict[str, object] = {
            "schema_version": "1.0",
            "scenario_id": scenario.scenario_id,
            "profile_id": scenario.profile_id,
            "policy_version": policy.policy_version,
            "random_seed": scenario.random_seed,
            "semantic_digest": scenario.semantic_digest,
            "source_fingerprints": dict(sorted(scenario.source_fingerprints.items())),
            "capacity_rules": (
                []
                if isinstance(policy, SurveySynthesisPolicy)
                else [asdict(rule) for rule in policy.capacity_rules]
            ),
            "files": [
                _file_record(temporary, temporary / relative, role)
                for relative, role in payload_roles.items()
            ],
        }
        _write_json(temporary / "manifest.json", root_manifest)
        temporary.rename(output)
        return root_manifest
    except Exception:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _fail("PACKAGE_HASH_MISMATCH", "package manifest or payload is unreadable", path=str(path)) from exc


def _safe_public_reference(parent: Path, reference: object) -> Path:
    if not isinstance(reference, str) or not reference:
        raise _fail("PUBLIC_REFERENCE_UNSAFE", "public file reference must be non-empty text")
    candidate = Path(reference)
    pure = PurePath(reference)
    if candidate.is_absolute() or candidate.anchor or ".." in pure.parts or "hidden_truth" in {part.lower() for part in pure.parts}:
        raise _fail("PUBLIC_REFERENCE_UNSAFE", "public file reference leaves input boundary", reference=reference)
    target = parent / candidate
    if parent.is_symlink() or target.is_symlink():
        raise _fail("PUBLIC_REFERENCE_UNSAFE", "public payload cannot be a symlink", reference=reference)
    try:
        resolved_parent = parent.resolve(strict=True)
        resolved_target = target.resolve(strict=True)
    except OSError as exc:
        raise _fail("PACKAGE_HASH_MISMATCH", "referenced public payload does not exist", reference=reference) from exc
    if not resolved_target.is_relative_to(resolved_parent):
        raise _fail("PUBLIC_REFERENCE_UNSAFE", "public file reference leaves input boundary", reference=reference)
    current = target
    while current != parent:
        if current.is_symlink():
            raise _fail("PUBLIC_REFERENCE_UNSAFE", "public payload path contains a symlink", reference=reference)
        current = current.parent
    return target


def _verify_record(root: Path, record: Mapping[str, object], *, public: bool = False) -> Path:
    reference = record.get("path")
    path = _safe_public_reference(root, reference) if public else root / str(reference)
    if not public:
        if not isinstance(reference, str) or Path(reference).is_absolute() or ".." in PurePath(reference).parts:
            raise _fail("PACKAGE_HASH_MISMATCH", "root manifest contains an unsafe payload reference")
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise _fail("PACKAGE_HASH_MISMATCH", "root payload path is unsafe", reference=reference)
    if not path.is_file():
        raise _fail("PACKAGE_HASH_MISMATCH", "package payload is missing", reference=reference)
    actual_hash = _sha256(path)
    actual_size = path.stat().st_size
    if actual_hash != record.get("sha256") or actual_size != record.get("size"):
        raise _fail(
            "PACKAGE_HASH_MISMATCH",
            "package payload hash or size does not match manifest",
            reference=reference,
        )
    return path


def _read_geopackage(path: Path) -> Mapping[str, gpd.GeoDataFrame]:
    available = {str(name) for name, _ in pyogrio.list_layers(path)}
    if available != set(BUSINESS_LAYERS):
        raise _fail(
            "PACKAGE_HASH_MISMATCH",
            "GeoPackage does not contain the exact business layer set",
            missing=sorted(set(BUSINESS_LAYERS) - available),
            extra=sorted(available - set(BUSINESS_LAYERS)),
        )
    return MappingProxyType(
        {layer: gpd.read_file(path, layer=layer).copy(deep=True) for layer in BUSINESS_LAYERS}
    )


def _load_public_sidecars(
    files: Mapping[str, Path],
    layers: Mapping[str, gpd.GeoDataFrame],
) -> tuple[pd.DataFrame | None, pd.DataFrame | None, Mapping[str, object] | None]:
    roles = {"PUBLIC_IMB_REGISTER", "PUBLIC_DEMAND_REGISTER", "PUBLIC_SURVEY_CONTEXT"}
    present = roles & set(files)
    if present and present != roles:
        raise _fail(
            "PACKAGE_HASH_MISMATCH",
            "public survey sidecars must be supplied as a complete set",
            missing=sorted(roles - present),
        )
    if not present:
        return None, None, None
    try:
        register = pd.read_csv(files["PUBLIC_IMB_REGISTER"], encoding="utf-8-sig")
        demand = pd.read_csv(files["PUBLIC_DEMAND_REGISTER"], encoding="utf-8-sig")
    except (OSError, UnicodeError, pd.errors.ParserError) as exc:
        raise _fail("PACKAGE_HASH_MISMATCH", "public survey table is unreadable") from exc
    context = _read_json(files["PUBLIC_SURVEY_CONTEXT"])
    if not isinstance(context, dict) or not {
        "scenario_id",
        "profile_id",
        "survey_register",
        "masked_fields",
        "tables",
    }.issubset(context):
        raise _fail("PACKAGE_HASH_MISMATCH", "public survey context has an invalid shape")
    expected_rows = len(layers["IMB"])
    if len(register) != expected_rows or len(demand) != expected_rows:
        raise _fail(
            "PACKAGE_HASH_MISMATCH",
            "public survey table row count differs from the IMB layer",
        )
    required = {"CODE", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"}
    if not required.issubset(demand.columns) or "CODE" not in register.columns:
        raise _fail("PACKAGE_HASH_MISMATCH", "public survey tables are missing required fields")
    layer_codes = layers["IMB"]["CODE"].fillna("").astype(str).tolist()
    register_codes = register["CODE"].fillna("").astype(str).tolist()
    demand_codes = demand["CODE"].fillna("").astype(str).tolist()
    if register_codes != layer_codes or demand_codes != layer_codes:
        raise _fail("PACKAGE_HASH_MISMATCH", "public survey table rows do not match the IMB layer")
    numeric = demand[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].apply(
        pd.to_numeric, errors="coerce"
    )
    if numeric.isna().any().any() or not (
        numeric["NB_LOC_RES"] + numeric["NB_LOC_PRO"] == numeric["NB_LOC_TOT"]
    ).all():
        raise _fail("PACKAGE_HASH_MISMATCH", "public demand register violates demand identity")
    return register, demand, MappingProxyType(context)


def load_public_survey_input(input_manifest: Path) -> PublicSurveyInput:
    manifest_path = Path(input_manifest)
    if manifest_path.is_symlink():
        raise _fail("PUBLIC_REFERENCE_UNSAFE", "public manifest cannot be a symlink")
    payload = _read_json(manifest_path)
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        raise _fail("PACKAGE_HASH_MISMATCH", "public manifest has an invalid shape")
    files: dict[str, Path] = {}
    for raw_record in payload["files"]:
        if not isinstance(raw_record, dict):
            raise _fail("PACKAGE_HASH_MISMATCH", "public manifest file entry is invalid")
        role = raw_record.get("role")
        if not isinstance(role, str) or "HIDDEN" in role.upper() or "TRUTH" in role.upper():
            raise _fail("PUBLIC_TRUTH_LEAKAGE", "public manifest contains a hidden-truth role", role=role)
        if not role.startswith("PUBLIC_"):
            raise _fail("PACKAGE_HASH_MISMATCH", "public manifest contains an unknown role", role=role)
        path = _verify_record(manifest_path.parent, raw_record, public=True)
        if role in files:
            raise _fail("PACKAGE_HASH_MISMATCH", "public manifest contains a duplicate file role", role=role)
        files[role] = path
    if not {"PUBLIC_GIS", "PUBLIC_EVIDENCE"}.issubset(files):
        raise _fail("PACKAGE_HASH_MISMATCH", "public manifest must name GIS and evidence payloads")
    for role, path in files.items():
        if role == "PUBLIC_QGIS_PROJECT":
            validate_portable_qgz(path)

    evidence: list[EvidenceRecord] = []
    for line in files["PUBLIC_EVIDENCE"].read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        item["status"] = FactStatus(item["status"])
        evidence.append(EvidenceRecord(**item))
    layers = _read_geopackage(files["PUBLIC_GIS"])
    imb_register, demand_register, survey_context = _load_public_sidecars(files, layers)
    return PublicSurveyInput(
        scenario_id=str(payload.get("scenario_id", "")),
        profile_id=str(payload.get("profile_id", "")),
        layers=layers,
        evidence=tuple(evidence),
        semantic_digest=str(payload.get("semantic_digest", "")),
        manifest=MappingProxyType(payload),
        imb_register=imb_register,
        demand_register=demand_register,
        survey_context=survey_context,
    )


def load_evaluation_truth(package_root: Path) -> EvaluationTruth:
    root = Path(package_root)
    if root.is_symlink() or not root.is_dir():
        raise _fail("PACKAGE_HASH_MISMATCH", "package root is missing or unsafe")
    payload = _read_json(root / "manifest.json")
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        raise _fail("PACKAGE_HASH_MISMATCH", "root manifest has an invalid shape")
    files: dict[str, Path] = {}
    for raw_record in payload["files"]:
        if not isinstance(raw_record, dict):
            raise _fail("PACKAGE_HASH_MISMATCH", "root manifest file entry is invalid")
        files[str(raw_record.get("role"))] = _verify_record(root, raw_record)
    required = {"HIDDEN_TRUTH_GIS", "HIDDEN_TRUTH_CORRESPONDENCE"}
    if not required.issubset(files):
        raise _fail("PACKAGE_HASH_MISMATCH", "root manifest is missing hidden truth payloads")
    raw_correspondences = _read_json(files["HIDDEN_TRUTH_CORRESPONDENCE"])
    if not isinstance(raw_correspondences, list):
        raise _fail("PACKAGE_HASH_MISMATCH", "correspondence payload must be a list")
    correspondences = tuple(ObjectCorrespondence(**item) for item in raw_correspondences)
    return EvaluationTruth(
        layers=_read_geopackage(files["HIDDEN_TRUTH_GIS"]),
        correspondences=correspondences,
        manifest=MappingProxyType(payload),
    )


__all__ = [
    "EvaluationTruth",
    "PublicSurveyInput",
    "SurveyScenarioPackage",
    "load_evaluation_truth",
    "load_public_survey_input",
    "write_survey_scenario_package",
]
