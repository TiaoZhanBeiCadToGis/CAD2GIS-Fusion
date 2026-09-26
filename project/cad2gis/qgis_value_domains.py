"""Evidence-scoped value domains for portable QGIS editor widgets."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Iterable, Mapping
import xml.etree.ElementTree as ET
import zipfile


FieldKey = tuple[str, str]


@dataclass(frozen=True)
class ValueOption:
    label: str
    value: str


@dataclass(frozen=True)
class ValueDomainResult:
    value_maps: dict[FieldKey, tuple[ValueOption, ...]]
    unresolved: dict[FieldKey, str]


def read_value_domain_csv(path: Path) -> tuple[ValueOption, ...]:
    """Read display/value pairs while preserving the stored value exactly."""

    options: list[ValueOption] = []
    seen: set[tuple[str, str]] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        for row in csv.reader(stream, delimiter=";"):
            if not row or not row[0].strip():
                continue
            label = row[0].strip()
            value = row[1] if len(row) > 1 else row[0]
            key = (label, value)
            if key in seen:
                continue
            seen.add(key)
            options.append(ValueOption(label, value))
    return tuple(options)


def _inline_options(values: Iterable[str]) -> tuple[ValueOption, ...]:
    return tuple(ValueOption(str(value), str(value)) for value in values)


def _catalog_options(
    config_dir: Path,
    domain_name: str,
    catalog_files: Mapping[str, str],
    inline_domains: Mapping[str, list[str]],
) -> tuple[ValueOption, ...] | None:
    if "/" in domain_name:
        return _inline_options(part for part in domain_name.split("/") if part)
    if domain_name in inline_domains:
        return _inline_options(inline_domains[domain_name])
    filename = catalog_files.get(domain_name, f"{domain_name}.csv")
    path = config_dir / "value_domains" / filename
    if not path.is_file():
        return None
    return read_value_domain_csv(path)


def load_profile_value_maps(project_root: Path, profile: str) -> ValueDomainResult:
    """Load only domains authorized for the requested delivery profile."""

    config_dir = project_root / "config"
    profile_config = json.loads(
        (config_dir / "qgis_value_domain_profiles.json").read_text(encoding="utf-8")
    )
    selected = profile_config.get("profiles", {}).get(profile)
    if not selected:
        return ValueDomainResult({}, {})

    catalog_files = profile_config.get("catalog_files", {})
    inline_domains = profile_config.get("inline_domains", {})
    declarations: dict[FieldKey, str] = {}

    if selected.get("schema_value_lists"):
        schema = json.loads(
            (config_dir / "layer_fields.json").read_text(encoding="utf-8")
        )
        for layer_name, layer_spec in schema.items():
            if layer_name == "_meta":
                continue
            for field in layer_spec.get("fields", []):
                if field.get("value_list"):
                    declarations[(layer_name, field["name"])] = str(
                        field["value_list"]
                    )

    for qualified_name, domain_name in selected.get("field_domains", {}).items():
        layer_name, field_name = qualified_name.split(".", 1)
        declarations[(layer_name, field_name)] = str(domain_name)

    value_maps: dict[FieldKey, tuple[ValueOption, ...]] = {}
    unresolved: dict[FieldKey, str] = {}
    for key, domain_name in declarations.items():
        options = _catalog_options(
            config_dir, domain_name, catalog_files, inline_domains
        )
        if options:
            value_maps[key] = options
        else:
            unresolved[key] = domain_name
    return ValueDomainResult(value_maps, unresolved)


def qgis_value_map_config(options: Iterable[ValueOption]) -> dict[str, list[dict[str, str]]]:
    """Return the ordered structure expected by QgsEditorWidgetSetup."""

    return {"map": [{option.label: option.value} for option in options]}


def write_value_domain_snapshot(result: ValueDomainResult, path: Path) -> None:
    """Write the exact delivered editor choices as a portable audit table."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";", lineterminator="\n")
        writer.writerow(("LAYER", "FIELD", "LABEL", "VALUE"))
        for (layer_name, field_name), options in result.value_maps.items():
            for option in options:
                writer.writerow((layer_name, field_name, option.label, option.value))


def read_qgis_value_maps(path: Path) -> dict[FieldKey, list[str]]:
    """Read delivered ValueMap values from a portable QGZ project."""

    with zipfile.ZipFile(path) as archive:
        qgs_names = [name for name in archive.namelist() if name.endswith(".qgs")]
        if len(qgs_names) != 1:
            raise ValueError(f"Expected one QGS project in {path}, found {len(qgs_names)}")
        root = ET.fromstring(archive.read(qgs_names[0]))
    result: dict[FieldKey, list[str]] = {}
    for map_layer in root.findall("./projectlayers/maplayer"):
        layer_name = map_layer.findtext("layername") or ""
        for field in map_layer.findall("./fieldConfiguration/field"):
            widget = field.find("editWidget")
            if widget is None or widget.get("type") != "ValueMap":
                continue
            result[(layer_name, field.get("name", ""))] = [
                node.get("value", "")
                for node in widget.findall('.//Option[@type="QString"]')
            ]
    return result


def _canonicalize_value_maps(
    value_maps: Mapping[FieldKey, list[str]], aliases: Mapping[str, str]
) -> dict[FieldKey, list[str]]:
    canonical: dict[FieldKey, list[str]] = {}
    for (layer_name, field_name), values in value_maps.items():
        key = (layer_name, aliases.get(field_name, field_name))
        if key in canonical:
            raise AssertionError(f"Duplicate canonical QGIS value map: {key}")
        canonical[key] = values
    return canonical


def _read_qml_value_maps(shape_dir: Path) -> dict[FieldKey, list[str]]:
    result: dict[FieldKey, list[str]] = {}
    for qml_path in sorted(shape_dir.glob("*.qml")):
        root = ET.parse(qml_path).getroot()
        for field in root.findall("./fieldConfiguration/field"):
            widget = field.find("editWidget")
            if widget is None or widget.get("type") != "ValueMap":
                continue
            result[(qml_path.stem, field.get("name", ""))] = [
                node.get("value", "")
                for node in widget.findall('.//Option[@type="QString"]')
            ]
    return result


def validate_qgis_value_maps(
    project_root: Path,
    profile: str,
    shape_dir: Path,
    qgz_name: str,
) -> dict[str, object]:
    """Verify that QGZ, QML and the CSV snapshot carry one exact domain contract."""

    expected_result = load_profile_value_maps(project_root, profile)
    expected = {
        key: [option.value for option in options]
        for key, options in expected_result.value_maps.items()
    }
    aliases = json.loads(
        (project_root / "config" / "field_truncation_aliases.json").read_text(
            encoding="utf-8"
        )
    )
    aliases.pop("_meta", None)
    qgz_maps = _canonicalize_value_maps(
        read_qgis_value_maps(shape_dir / qgz_name), aliases
    )
    qml_maps = _canonicalize_value_maps(_read_qml_value_maps(shape_dir), aliases)
    if qgz_maps != expected:
        raise AssertionError(
            f"{profile} QGZ value domains differ from configuration: "
            f"expected={sorted(expected)}, actual={sorted(qgz_maps)}"
        )
    if qml_maps != expected:
        raise AssertionError(
            f"{profile} QML value domains differ from configuration: "
            f"expected={sorted(expected)}, actual={sorted(qml_maps)}"
        )

    snapshot = shape_dir / "qgis_value_domains.csv"
    if not snapshot.is_file():
        raise AssertionError(f"Missing QGIS value-domain snapshot: {snapshot}")
    with snapshot.open("r", encoding="utf-8-sig", newline="") as stream:
        delivered_rows = [
            (row["LAYER"], row["FIELD"], row["LABEL"], row["VALUE"])
            for row in csv.DictReader(stream, delimiter=";")
        ]
    expected_rows = [
        (layer_name, field_name, option.label, option.value)
        for (layer_name, field_name), options in expected_result.value_maps.items()
        for option in options
    ]
    if delivered_rows != expected_rows:
        raise AssertionError(f"{profile} value-domain CSV snapshot is stale")
    return {
        "value_map_count": len(expected),
        "value_map_fields": [f"{layer}.{field}" for layer, field in expected],
        "unresolved": {
            f"{layer}.{field}": domain
            for (layer, field), domain in expected_result.unresolved.items()
        },
    }


def resolve_physical_field_name(
    available_fields: Iterable[str],
    canonical_name: str,
    aliases: Mapping[str, str],
) -> str | None:
    """Resolve a canonical field without guessing a ten-character truncation."""

    available = list(available_fields)
    by_upper = {name.upper(): name for name in available}
    direct = by_upper.get(canonical_name.upper())
    if direct is not None:
        return direct
    for physical_name, canonical in aliases.items():
        if canonical.upper() != canonical_name.upper():
            continue
        match = by_upper.get(physical_name.upper())
        if match is not None:
            return match
    return None
