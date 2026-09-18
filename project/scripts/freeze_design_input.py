"""Create a versioned, evidence-preserving CAD2GIS design-input manifest.

The command opens the production GeoPackage read-only, verifies the exact
eight-layer contract, hashes the referenced evidence, and writes only the
manifest requested by the caller.  It never copies or updates the source GIS
package.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

BUSINESS_LAYERS = (
    "SITE",
    "BOITE",
    "PTECH",
    "IMB",
    "CABLE",
    "INFRASTRUCTURE",
    "ZPM",
    "ZNRO",
)
MISSING_EVIDENCE = "NOT_RECORDED_BY_CONVERTER"
FREEZE_STATUSES = {"PROVISIONAL", "GIS_APPROVED"}
EMPTY_LAYER_REASONS = {
    "NOT_PRESENT_IN_SOURCE",
    "NOT_YET_DESIGNED",
    "EXTERNAL_DATA_REQUIRED",
    "UNRESOLVED",
    "CONVERSION_LOSS",
    "BUSINESS_DATA_REQUIRED",
}
MANIFEST_SCHEMA_VERSION = "1.0"
REQUIRED_MANIFEST_FIELDS = {
    "manifest_schema_version",
    "freeze_status",
    "conversion_run_id",
    "source_file_hash",
    "converter_version",
    "rule_version",
    "field_source_registry_version",
    "code_dependency_rule_version",
    "project_profile",
    "source_crs",
    "output_crs",
    "crs_status",
    "layer_counts",
    "absence_reasons",
    "files",
    "quality_gate_result",
    "evidence_package_ref",
    "direction_evidence_ref",
    "geometry_history_ref",
    "geometry_transform_count",
    "cable_wkb_digest",
    "unresolved_items",
    "unresolved_count",
    "created_at",
}


def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _display_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(resolved)


def _require_file(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Required design-input file does not exist: {path}")
    return resolved


def _role_for(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".qgz"):
        return "QGZ"
    if name.endswith(".dwg"):
        return "SOURCE_DWG"
    if "audit" in name and name.endswith(".gpkg"):
        return "AUDIT_GPKG"
    if "report" in name and name.endswith(".json"):
        return "REPORT"
    if name == "field_source_registry.json":
        return "FIELD_SOURCE_REGISTRY"
    if name == "regression_profiles.json":
        return "REGRESSION_PROFILE"
    if name == "code_dependency_rules.yaml":
        return "CODE_DEPENDENCY_RULES"
    if path.parent.name == "profiles" and name.endswith(".yaml"):
        return "PROJECT_PROFILE"
    if name.endswith(".xlsx"):
        return "FREEZE_TABLE"
    if name.endswith(".gpkg"):
        return "EVIDENCE_GPKG"
    return "EVIDENCE"


def _file_record(path: Path, role: str | None = None) -> dict[str, object]:
    resolved = _require_file(path)
    return {
        "role": role or _role_for(resolved),
        "path": _display_path(resolved),
        "size_bytes": resolved.stat().st_size,
        "sha256": _sha256_file(resolved),
    }


def _read_gpkg_contract(gpkg: Path) -> tuple[dict[str, int], str, str]:
    uri = f"{gpkg.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        contents = connection.execute(
            "SELECT table_name, srs_id FROM gpkg_contents "
            "WHERE data_type = 'features' ORDER BY table_name"
        ).fetchall()
        tables = {str(table): int(srs_id) for table, srs_id in contents}
        missing = sorted(set(BUSINESS_LAYERS) - set(tables))
        extra = sorted(set(tables) - set(BUSINESS_LAYERS))
        if missing or extra:
            raise ValueError(
                "GeoPackage must contain exactly the eight business layers; "
                f"missing={missing}, extra={extra}"
            )

        counts: dict[str, int] = {}
        for layer in BUSINESS_LAYERS:
            quoted = layer.replace('"', '""')
            counts[layer] = int(
                connection.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0]
            )

        srs_ids = {tables[layer] for layer in BUSINESS_LAYERS}
        if len(srs_ids) != 1:
            raise ValueError(f"Business layers have mixed output CRS identifiers: {srs_ids}")
        srs_id = next(iter(srs_ids))
        output_crs = f"EPSG:{srs_id}" if srs_id > 0 else f"SRS:{srs_id}"

        geom_row = connection.execute(
            "SELECT column_name FROM gpkg_geometry_columns WHERE table_name = 'CABLE'"
        ).fetchone()
        if not geom_row:
            raise ValueError("CABLE geometry column is not registered in gpkg_geometry_columns")
        geom_column = str(geom_row[0]).replace('"', '""')
        cable_digest = hashlib.sha256()
        for rowid, geometry in connection.execute(
            f'SELECT rowid, "{geom_column}" FROM "CABLE" ORDER BY rowid'
        ):
            payload = bytes(geometry or b"")
            cable_digest.update(int(rowid).to_bytes(8, "big", signed=False))
            cable_digest.update(len(payload).to_bytes(8, "big", signed=False))
            cable_digest.update(payload)

    return counts, output_crs, cable_digest.hexdigest().upper()


def _read_dbf_record_count(path: Path) -> int:
    dbf = _require_file(path)
    with dbf.open("rb") as handle:
        header = handle.read(8)
    if len(header) != 8:
        raise ValueError(f"DBF header is incomplete: {dbf}")
    return int.from_bytes(header[4:8], "little", signed=False)


def _read_qgz_contract(qgz: Path) -> tuple[dict[str, int], str, str, dict[str, str]]:
    qgz = _require_file(qgz)
    try:
        with zipfile.ZipFile(qgz) as archive:
            qgs_entries = sorted(name for name in archive.namelist() if name.lower().endswith(".qgs"))
            if len(qgs_entries) != 1:
                raise ValueError(f"QGZ must contain exactly one QGS project: {qgz}")
            root = ET.fromstring(archive.read(qgs_entries[0]))
    except (zipfile.BadZipFile, ET.ParseError) as exc:
        raise ValueError(f"Invalid QGZ project: {qgz}") from exc

    project_crs = str(root.findtext("./projectCrs/spatialrefsys/authid") or "UNKNOWN")
    layers: dict[str, tuple[str, str]] = {}
    for map_layer in root.findall(".//projectlayers/maplayer"):
        name = str(map_layer.findtext("layername") or "").upper()
        if name not in BUSINESS_LAYERS:
            continue
        if name in layers:
            raise ValueError(f"QGZ contains duplicate business layer {name}")
        datasource = str(map_layer.findtext("datasource") or "")
        layer_crs = str(map_layer.findtext("./srs/spatialrefsys/authid") or "UNKNOWN")
        layers[name] = (datasource, layer_crs)

    missing = sorted(set(BUSINESS_LAYERS) - set(layers))
    if missing:
        raise ValueError(f"QGZ is missing business layers: {missing}")
    crs_values = {layer_crs for _, layer_crs in layers.values()}
    if len(crs_values) != 1:
        raise ValueError(f"QGZ business layers have mixed CRS values: {sorted(crs_values)}")
    output_crs = next(iter(crs_values))

    counts: dict[str, int] = {}
    refs: dict[str, str] = {}
    for layer in BUSINESS_LAYERS:
        datasource = layers[layer][0].split("|", 1)[0]
        source_path = Path(datasource.replace("\\", "/"))
        if source_path.is_absolute():
            resolved = source_path.resolve()
        else:
            resolved = (qgz.parent / source_path).resolve()
        if resolved.suffix.lower() != ".shp":
            raise ValueError(
                f"QGZ business layer {layer} must reference a Shapefile for this profile: {datasource}"
            )
        _require_file(resolved)
        counts[layer] = _read_dbf_record_count(resolved.with_suffix(".dbf"))
        refs[layer] = _display_path(resolved)
    return counts, project_crs, output_crs, refs


def _find_first_key(value: object, key: str) -> object | None:
    if isinstance(value, dict):
        if key in value:
            return value[key]
        for child in value.values():
            found = _find_first_key(child, key)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_first_key(child, key)
            if found is not None:
                return found
    return None


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(_require_file(path).read_text(encoding="utf-8-sig"))


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(_require_file(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"Expected a YAML mapping: {path}")
    return data


def _resolve_profile_path(value: object) -> Path | None:
    if not value:
        return None
    return Path(str(value))


def _version_from_registry(profile: dict[str, Any]) -> str:
    explicit = profile.get("field_source_registry_version")
    if explicit:
        return str(explicit)
    registry_path = _resolve_profile_path(profile.get("field_source_registry"))
    if not registry_path:
        return MISSING_EVIDENCE
    registry = _load_json(registry_path)
    return str(registry.get("_meta", {}).get("version") or MISSING_EVIDENCE)


def _version_from_code_rules(profile: dict[str, Any]) -> str:
    explicit = profile.get("code_dependency_rule_version")
    if explicit:
        return str(explicit)
    rules_path = _resolve_profile_path(profile.get("code_dependency_rules"))
    if not rules_path:
        return MISSING_EVIDENCE
    rules = _load_yaml(rules_path)
    return str(rules.get("version") or MISSING_EVIDENCE)


def _merge_unresolved_items(
    configured: Iterable[dict[str, object]],
    *,
    direction_ref: str,
    geometry_ref: str,
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    seen: set[str] = set()
    for raw in configured:
        item = dict(raw)
        issue_id = str(item.get("issue_id") or item.get("type") or "")
        if not issue_id or issue_id in seen:
            continue
        item.setdefault("status", "OPEN")
        result.append(item)
        seen.add(issue_id)
    if direction_ref == MISSING_EVIDENCE and "DIRECTION_EVIDENCE_INCOMPLETE" not in seen:
        result.append({
            "issue_id": "DIRECTION_EVIDENCE_INCOMPLETE",
            "type": "DIRECTION_EVIDENCE_INCOMPLETE",
            "status": "OPEN",
            "blocking_scope": "AUTO_DIRECTION_REPAIR",
            "reason": "Converter did not record traceable CAD source direction evidence.",
        })
        seen.add("DIRECTION_EVIDENCE_INCOMPLETE")
    if geometry_ref == MISSING_EVIDENCE and "GEOMETRY_HISTORY_INCOMPLETE" not in seen:
        result.append({
            "issue_id": "GEOMETRY_HISTORY_INCOMPLETE",
            "type": "GEOMETRY_HISTORY_INCOMPLETE",
            "status": "OPEN",
            "blocking_scope": "AUTO_GEOMETRY_REPAIR",
            "reason": "Converter did not record complete merge/repair/snap history.",
        })
    return result


def validate_manifest_dict(manifest: dict[str, object]) -> None:
    missing_fields = sorted(REQUIRED_MANIFEST_FIELDS - set(manifest))
    if missing_fields:
        raise ValueError(f"Manifest missing required fields: {', '.join(missing_fields)}")
    if not str(manifest.get("conversion_run_id") or "").strip():
        raise ValueError("conversion_run_id must be non-empty")
    if manifest.get("freeze_status") not in FREEZE_STATUSES:
        raise ValueError(f"Unsupported freeze_status: {manifest.get('freeze_status')}")

    layer_counts = manifest.get("layer_counts")
    if not isinstance(layer_counts, dict) or set(layer_counts) != set(BUSINESS_LAYERS):
        raise ValueError("layer_counts must contain exactly the eight business layers")
    absence_reasons = manifest.get("absence_reasons")
    if not isinstance(absence_reasons, dict):
        raise TypeError("absence_reasons must be an object")
    for layer in BUSINESS_LAYERS:
        count = layer_counts[layer]
        if not isinstance(count, int) or count < 0:
            raise ValueError(f"{layer} count must be a non-negative integer")
        if count == 0 and not str(absence_reasons.get(layer) or "").strip():
            raise ValueError(f"{layer} has zero features but no absence_reason")
        if count == 0 and absence_reasons[layer] not in EMPTY_LAYER_REASONS:
            raise ValueError(
                f"{layer} has unsupported absence_reason {absence_reasons[layer]!r}"
            )

    direction_ref = manifest.get("direction_evidence_ref")
    if not str(direction_ref or "").strip():
        raise ValueError("Merged CABLE input requires direction_evidence_ref")
    unresolved = manifest.get("unresolved_items")
    if not isinstance(unresolved, list):
        raise TypeError("unresolved_items must be a list")
    if manifest.get("unresolved_count") != len(unresolved):
        raise ValueError("unresolved_count does not match unresolved_items")
    if direction_ref == MISSING_EVIDENCE and not any(
        item.get("issue_id") == "DIRECTION_EVIDENCE_INCOMPLETE"
        for item in unresolved
        if isinstance(item, dict)
    ):
        raise ValueError(
            "NOT_RECORDED_BY_CONVERTER requires DIRECTION_EVIDENCE_INCOMPLETE"
        )
    geometry_ref = manifest.get("geometry_history_ref")
    if not str(geometry_ref or "").strip():
        raise ValueError("geometry_history_ref must be non-empty")
    if geometry_ref == MISSING_EVIDENCE and not any(
        item.get("issue_id") == "GEOMETRY_HISTORY_INCOMPLETE"
        for item in unresolved
        if isinstance(item, dict)
    ):
        raise ValueError(
            "NOT_RECORDED_BY_CONVERTER requires GEOMETRY_HISTORY_INCOMPLETE"
        )
    if manifest.get("freeze_status") == "GIS_APPROVED":
        blockers = [
            item for item in unresolved
            if isinstance(item, dict)
            and item.get("status") == "OPEN"
            and item.get("blocking_scope") not in (None, "", "NONE")
        ]
        if blockers:
            raise ValueError("GIS_APPROVED manifest cannot contain open blocking issues")

    if manifest.get("primary_freeze_artifact") == "QGZ":
        qgis_contract = manifest.get("qgis_contract")
        if not isinstance(qgis_contract, dict):
            raise TypeError("QGZ primary freeze artifact requires qgis_contract")
        if qgis_contract.get("layer_counts") != layer_counts:
            raise ValueError("qgis_contract layer_counts must match manifest layer_counts")
        if qgis_contract.get("project_crs") != manifest.get("source_crs"):
            raise ValueError("qgis_contract project_crs must match source_crs")
        if qgis_contract.get("layer_crs") != manifest.get("output_crs"):
            raise ValueError("qgis_contract layer_crs must match output_crs")
        refs = qgis_contract.get("datasource_refs")
        if not isinstance(refs, dict) or set(refs) != set(BUSINESS_LAYERS):
            raise ValueError("qgis_contract datasource_refs must contain eight business layers")

    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("files must contain at least the source GeoPackage")
    for record in files:
        if not isinstance(record, dict):
            raise TypeError("Each file record must be an object")
        digest = str(record.get("sha256") or "")
        if len(digest) != 64 or any(char not in "0123456789ABCDEF" for char in digest):
            raise ValueError(f"Invalid SHA-256 for {record.get('path')}")


def freeze_design_input(
    gpkg: Path,
    evidence_paths: list[Path],
    direction_evidence_path: Path | None,
    geometry_history_path: Path | None,
    output: Path,
    *,
    conversion_run_id: str,
    rule_version: str,
    absence_reasons: dict[str, str],
    freeze_status: str,
    profile: dict[str, Any] | None = None,
) -> dict[str, object]:
    """Verify and freeze a design input without modifying any source file."""
    profile = dict(profile or {})
    gpkg = _require_file(Path(gpkg))
    evidence = [_require_file(Path(item)) for item in evidence_paths]
    direction_path = (
        _require_file(Path(direction_evidence_path)) if direction_evidence_path else None
    )
    geometry_path = (
        _require_file(Path(geometry_history_path)) if geometry_history_path else None
    )
    output = Path(output)

    profile_rule = str(profile.get("rule_version") or "")
    if profile_rule and profile_rule != rule_version:
        raise ValueError(
            f"rule_version {rule_version!r} does not match profile {profile_rule!r}"
        )

    before_hash = _sha256_file(gpkg)
    layer_counts, output_crs, cable_wkb_digest = _read_gpkg_contract(gpkg)
    qgis_contract: dict[str, object] | None = None
    if profile.get("qgis_contract_required"):
        qgz_files = [item for item in evidence if item.suffix.lower() == ".qgz"]
        if len(qgz_files) != 1:
            raise ValueError("qgis_contract_required expects exactly one QGZ evidence file")
        qgis_counts, qgis_project_crs, qgis_output_crs, qgis_refs = _read_qgz_contract(qgz_files[0])
        if qgis_counts != layer_counts:
            raise ValueError(
                f"QGZ layer counts do not match GeoPackage: qgz={qgis_counts}, gpkg={layer_counts}"
            )
        expected_source_crs = str(profile.get("source_crs") or qgis_project_crs)
        if qgis_project_crs != expected_source_crs:
            raise ValueError(
                f"QGZ project CRS {qgis_project_crs} does not match profile {expected_source_crs}"
            )
        if qgis_output_crs != output_crs:
            raise ValueError(
                f"QGZ layer CRS {qgis_output_crs} does not match GeoPackage {output_crs}"
            )
        qgis_contract = {
            "project_crs": qgis_project_crs,
            "layer_crs": qgis_output_crs,
            "layer_counts": qgis_counts,
            "datasource_refs": qgis_refs,
        }
    expected_counts = profile.get("layer_counts")
    if expected_counts:
        for layer in BUSINESS_LAYERS:
            actual = layer_counts[layer]
            expected = int(expected_counts[layer])
            if actual != expected:
                raise ValueError(
                    f"{layer} layer count mismatch: actual {actual}, expected {expected}"
                )
    expected_crs = str(profile.get("output_crs") or output_crs)
    if output_crs != expected_crs:
        raise ValueError(
            f"GeoPackage output CRS {output_crs} does not match profile {expected_crs}"
        )

    records = [_file_record(gpkg, "GPKG")]
    records.extend(_file_record(item) for item in evidence)
    if direction_path and direction_path not in evidence:
        records.append(_file_record(direction_path, "DIRECTION_EVIDENCE"))
    if geometry_path and geometry_path not in evidence and geometry_path != direction_path:
        records.append(_file_record(geometry_path, "GEOMETRY_HISTORY"))

    source_file = _resolve_profile_path(profile.get("source_file"))
    if source_file:
        source_file = _require_file(source_file)
        if all(Path(str(record["path"])).name != source_file.name for record in records):
            records.append(_file_record(source_file, "SOURCE_DWG"))
        source_hash = _sha256_file(source_file)
    else:
        source_hash = before_hash

    report_data: dict[str, Any] = {}
    for item in evidence:
        if "report" in item.name.lower() and item.suffix.lower() == ".json":
            report_data = _load_json(item)
            break
    converter_version = _find_first_key(report_data, "converter_version")
    geometry_transform_count = _find_first_key(report_data, "geometry_transform_count")
    if not isinstance(geometry_transform_count, int):
        geometry_transform_count = None

    direction_ref = _display_path(direction_path) if direction_path else MISSING_EVIDENCE
    geometry_ref = _display_path(geometry_path) if geometry_path else MISSING_EVIDENCE
    unresolved = _merge_unresolved_items(
        profile.get("unresolved_items") or [],
        direction_ref=direction_ref,
        geometry_ref=geometry_ref,
    )

    manifest: dict[str, object] = {
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "freeze_status": freeze_status,
        "conversion_run_id": conversion_run_id,
        "source_file_hash": source_hash,
        "converter_version": str(converter_version or MISSING_EVIDENCE),
        "rule_version": rule_version,
        "field_source_registry_version": _version_from_registry(profile),
        "code_dependency_rule_version": _version_from_code_rules(profile),
        "project_profile": str(profile.get("name") or "morocco_aga"),
        "design_profile_digest": str(profile.get("design_profile_digest") or ""),
        "source_crs": str(profile.get("source_crs") or "UNKNOWN"),
        "output_crs": output_crs,
        "crs_status": str(profile.get("crs_status") or "UNVERIFIED"),
        "layer_counts": layer_counts,
        "absence_reasons": dict(absence_reasons),
        "files": records,
        "quality_gate_result": (
            "PASS_PROVISIONAL" if freeze_status == "PROVISIONAL" else "PASS_GIS_APPROVED"
        ),
        "evidence_package_ref": [_display_path(item) for item in evidence],
        "direction_evidence_ref": direction_ref,
        "geometry_history_ref": geometry_ref,
        "geometry_transform_count": geometry_transform_count,
        "cable_wkb_digest": cable_wkb_digest,
        "unresolved_items": unresolved,
        "unresolved_count": len(unresolved),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if qgis_contract is not None:
        manifest["primary_freeze_artifact"] = "QGZ"
        manifest["qgis_contract"] = qgis_contract
    validate_manifest_dict(manifest)

    after_hash = _sha256_file(gpkg)
    if after_hash != before_hash:
        raise RuntimeError("Source GeoPackage changed during freeze operation")

    output.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            json.dump(manifest, temporary, ensure_ascii=False, indent=2, sort_keys=True)
            temporary.write("\n")
            temp_name = temporary.name
        os.replace(temp_name, output)
    finally:
        if temp_name and Path(temp_name).exists():
            Path(temp_name).unlink()
    return manifest


def _parse_absence_reasons(values: list[str], defaults: dict[str, str]) -> dict[str, str]:
    result = dict(defaults)
    for value in values:
        if "=" not in value:
            raise ValueError(f"Invalid --absence-reason {value!r}; expected LAYER=REASON")
        layer, reason = value.split("=", 1)
        result[layer.strip().upper()] = reason.strip()
    return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Freeze a read-only, versioned CAD2GIS design-input manifest."
    )
    parser.add_argument("--gpkg", type=Path, required=True)
    parser.add_argument("--qgz", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, action="append", default=[])
    parser.add_argument("--direction-evidence", type=Path)
    parser.add_argument("--geometry-history", type=Path)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--conversion-run-id", required=True)
    parser.add_argument("--rule-version", required=True)
    parser.add_argument("--freeze-status", choices=sorted(FREEZE_STATUSES))
    parser.add_argument("--absence-reason", action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    profile = _load_yaml(args.profile)
    freeze_status = args.freeze_status or str(profile.get("freeze_status") or "")
    if not freeze_status:
        raise ValueError("freeze_status is required in CLI or profile")
    absence_reasons = _parse_absence_reasons(
        args.absence_reason,
        profile.get("absence_reasons") or {},
    )
    evidence = [args.qgz, args.report, *args.evidence, args.profile]
    for key in (
        "audit_gpkg",
        "freeze_table",
        "field_source_registry",
        "code_dependency_rules",
    ):
        value = _resolve_profile_path(profile.get(key))
        if value:
            evidence.append(value)
    regression_profile = Path("project/config/regression_profiles.json")
    if regression_profile.is_file():
        evidence.append(regression_profile)

    manifest = freeze_design_input(
        args.gpkg,
        evidence,
        args.direction_evidence,
        args.geometry_history,
        args.output,
        conversion_run_id=args.conversion_run_id,
        rule_version=args.rule_version,
        absence_reasons=absence_reasons,
        freeze_status=freeze_status,
        profile=profile,
    )
    print(json.dumps({
        "output": _display_path(args.output),
        "freeze_status": manifest["freeze_status"],
        "layer_total": sum(manifest["layer_counts"].values()),
        "unresolved_count": manifest["unresolved_count"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
