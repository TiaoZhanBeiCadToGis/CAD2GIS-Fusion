"""Semantic delivery fingerprints used to prevent baseline regressions.

The fingerprint deliberately ignores row order and container metadata.  It
captures formal field values and normalized geometry so rebuilt GeoPackages
can be compared without requiring byte-identical SQLite or ZIP files.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from xml.etree import ElementTree

import geopandas as gpd
import pandas as pd
import shapely


@dataclass(frozen=True)
class FingerprintComparison:
    """Result of comparing a candidate delivery with a locked baseline."""

    ok: bool
    errors: tuple[str, ...] = ()
    allowed_differences: tuple[str, ...] = ()


_ALLOWED_TOP_LEVEL_DIFFERENCES = ("created_at", "source_root")

STRICT_FIELDS: Mapping[str, tuple[str, ...]] = {
    "CABLE": (
        "CODE", "NOM", "ORIGINE", "EXTREMITE", "TYPE_CABLE",
        "CAPACITE", "LONGUEUR", "REF_PM", "CODE_INFRA",
    ),
    "BOITE": ("CODE", "TYPE", "CAPACITE", "CABLE_AMONT", "REF_PM"),
    "PTECH": ("CODE", "TYPE", "CODE_PTC"),
    "IMB": ("CODE", "NOM", "BPE_CODE", "NB_LOC_TOT"),
    "SITE": ("CODE", "TYPE", "REF_NRO", "REF_PLAQUE"),
    "INFRASTRUCTURE": ("CODE", "TYPE", "ORIGINE", "EXTREMITE"),
    "ZPM": ("CODE", "REF_PM", "REF_SRO", "REF_NRO", "REF_PLAQUE"),
    "ZNRO": ("CODE", "REF_NRO", "REF_PLAQUE"),
}


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if math.isinf(value):
            return str(value)
        return round(value, 12)
    if isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, bytes):
        return value.hex().upper()
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {
            str(key): _json_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _digest(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _canonical_geometry(geometry: Any) -> str | None:
    if geometry is None:
        return None
    if getattr(geometry, "is_empty", False):
        return "EMPTY"
    normalized = shapely.normalize(geometry)
    return shapely.to_wkb(
        normalized,
        hex=True,
        byte_order=1,
        include_srid=False,
    ).upper()


def _row_sort_key(record: Mapping[str, Any], key_fields: Sequence[str]) -> str:
    selected = [_json_value(record.get(field_name)) for field_name in key_fields]
    return json.dumps(selected, ensure_ascii=False, separators=(",", ":"))


def fingerprint_frame(
    frame: Any,
    *,
    key_fields: Sequence[str],
    field_names: Sequence[str],
) -> dict[str, Any]:
    """Return stable field and geometry digests for one business layer."""

    missing = [name for name in field_names if name not in frame.columns]
    if missing:
        raise ValueError(f"Missing fingerprint fields: {', '.join(missing)}")

    records: list[dict[str, Any]] = []
    geometries: list[dict[str, Any]] = []
    for _, row in frame.iterrows():
        record = {name: _json_value(row[name]) for name in field_names}
        # Identity fields may intentionally be excluded from the strict-field
        # payload (for example ORIGINAL_ID).  They must still bind a geometry
        # to its source feature so two geometries cannot be swapped unnoticed.
        sort_key = _row_sort_key(row, key_fields)
        records.append({"key": sort_key, "fields": record})
        geometries.append(
            {"key": sort_key, "geometry": _canonical_geometry(row.geometry)}
        )
    records.sort(key=lambda item: (item["key"], json.dumps(item["fields"], sort_keys=True)))
    geometries.sort(key=lambda item: (item["key"], item["geometry"] or ""))
    return {
        "count": int(len(frame)),
        "strict_fields_sha256": _digest(records),
        "geometry_sha256": _digest(geometries),
    }


_UUID_PATTERN = re.compile(
    r"^\{?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}?$"
)


def _canonical_xml_attribute(name: str, value: str) -> Any:
    # QGIS regenerates renderer rule keys and symbol-layer IDs on every build.
    # They do not affect rendering, but all non-UUID values remain strict.
    if name in {"id", "key"} and _UUID_PATTERN.fullmatch(value):
        return "<generated-uuid>"
    stripped = value.strip()
    if stripped.startswith("<") and stripped.endswith(">"):
        try:
            return {"embedded_xml": _canonical_xml_element(ElementTree.fromstring(value))}
        except ElementTree.ParseError:
            pass
    return value


def _canonical_xml_element(element: ElementTree.Element) -> dict[str, Any]:
    return {
        "tag": element.tag,
        "attributes": {
            name: _canonical_xml_attribute(name, value)
            for name, value in sorted(element.attrib.items())
        },
        "text": (element.text or "").strip(),
        "children": [
            _canonical_xml_element(child)
            for child in list(element)
        ],
    }


def qgis_semantic_fingerprint(qgz: str | Path) -> str:
    """Hash layer-tree, renderer, label, scale and alias semantics in a QGZ."""

    path = Path(qgz)
    with zipfile.ZipFile(path) as archive:
        project_names = sorted(
            name for name in archive.namelist() if name.lower().endswith(".qgs")
        )
        if len(project_names) != 1:
            raise ValueError(
                f"Expected one project.qgs document in {path}, got {project_names}"
            )
        root = ElementTree.fromstring(archive.read(project_names[0]))

    tree_layers = []
    for item in root.findall(".//layer-tree-layer"):
        tree_layers.append({
            "name": item.get("name", ""),
            "checked": item.get("checked", ""),
            "expanded": item.get("expanded", ""),
        })

    map_layers = []
    for map_layer in root.findall(".//maplayer"):
        layer_name = (map_layer.findtext("layername") or "").strip()
        selected: dict[str, Any] = {
            "name": layer_name,
            "type": map_layer.get("type", ""),
            "geometry": map_layer.get("geometry", ""),
            "provider": (map_layer.findtext("provider") or "").strip(),
            "scaleBasedVisibilityFlag": (
                map_layer.findtext("scaleBasedVisibilityFlag") or ""
            ).strip(),
            "minScale": (map_layer.findtext("minScale") or "").strip(),
            "maxScale": (map_layer.findtext("maxScale") or "").strip(),
            "labelsEnabled": (map_layer.findtext("labelsEnabled") or "").strip(),
        }
        for tag in ("renderer-v2", "labeling", "aliases"):
            child = map_layer.find(tag)
            if child is not None:
                selected[tag] = _canonical_xml_element(child)
        map_layers.append(selected)
    map_layers.sort(key=lambda item: item["name"])
    return _digest({"layer_tree": tree_layers, "map_layers": map_layers})


def build_delivery_fingerprint(
    gpkg: str | Path,
    qgz: str | Path,
    contract: Mapping[str, Any],
) -> dict[str, Any]:
    """Build one country/drawing semantic fingerprint from formal artifacts."""

    gpkg_path = Path(gpkg)
    expected_counts = contract.get("layer_counts") or {}
    if not isinstance(expected_counts, Mapping) or not expected_counts:
        raise ValueError("Fingerprint contract requires non-empty layer_counts")

    layers: dict[str, Any] = {}
    for layer_name, expected_count in expected_counts.items():
        frame = gpd.read_file(gpkg_path, layer=str(layer_name))
        if len(frame) != int(expected_count):
            raise ValueError(
                f"{layer_name} count mismatch: expected {expected_count}, got {len(frame)}"
            )
        declared = STRICT_FIELDS.get(str(layer_name), ("CODE",))
        field_names = tuple(name for name in declared if name in frame.columns)
        if not field_names:
            raise ValueError(f"{layer_name} has none of the declared fingerprint fields")
        key_fields = tuple(
            name
            for name in ("CODE", "ORIGINAL_ID", "SOURCE_HANDLE", "HANDLE")
            if name in frame.columns
        )
        if not key_fields:
            key_fields = field_names[:1]
        layers[str(layer_name)] = fingerprint_frame(
            frame,
            key_fields=key_fields,
            field_names=field_names,
        )
    return {
        "country": str(contract.get("country") or contract.get("name") or ""),
        "layers": layers,
        "qgis_semantic_sha256": qgis_semantic_fingerprint(qgz),
    }


def build_delivery_set_fingerprint(
    source_root: str | Path,
    contract: Mapping[str, Any],
    artifacts: Mapping[str, Mapping[str, str]],
    *,
    baseline_revision: str,
    created_at: str,
) -> dict[str, Any]:
    """Build a comparable multi-country fingerprint document.

    Artifact paths are explicit and relative to ``source_root``.  This avoids
    guessing filenames while allowing a staging directory to mirror the final
    delivery layout exactly.
    """

    root = Path(source_root)
    country_contracts = contract.get("countries") or {}
    if not isinstance(country_contracts, Mapping) or not country_contracts:
        raise ValueError("Delivery contract requires non-empty countries")

    countries: dict[str, Any] = {}
    for country in sorted(country_contracts):
        if country not in artifacts:
            raise ValueError(f"Missing artifact paths for {country}")
        paths = artifacts[country]
        if "gpkg" not in paths or "qgz" not in paths:
            raise ValueError(f"Artifact paths for {country} require gpkg and qgz")
        relative_gpkg = Path(paths["gpkg"])
        relative_qgz = Path(paths["qgz"])
        if relative_gpkg.is_absolute() or relative_qgz.is_absolute():
            raise ValueError(f"Artifact paths for {country} must be relative")

        country_contract = dict(country_contracts[country])
        country_contract["country"] = country
        fingerprint = build_delivery_fingerprint(
            root / relative_gpkg,
            root / relative_qgz,
            country_contract,
        )
        fingerprint["artifacts"] = {
            "gpkg": relative_gpkg.as_posix(),
            "qgz": relative_qgz.as_posix(),
        }
        countries[country] = fingerprint

    return {
        "schema_version": 1,
        "baseline_revision": baseline_revision,
        "created_at": created_at,
        "source_root": root.as_posix(),
        "countries": countries,
    }


def fingerprint_candidate_from_baseline(
    candidate_root: str | Path,
    baseline: Mapping[str, Any],
) -> dict[str, Any]:
    """Fingerprint a mirrored candidate delivery using baseline declarations."""

    countries = baseline.get("countries") or {}
    if not isinstance(countries, Mapping) or not countries:
        raise ValueError("Baseline requires non-empty countries")

    contract_countries: dict[str, Any] = {}
    artifacts: dict[str, Mapping[str, str]] = {}
    for country, expected in countries.items():
        layers = expected.get("layers") or {}
        contract_countries[str(country)] = {
            "layer_counts": {
                str(layer): int(details["count"])
                for layer, details in layers.items()
            }
        }
        declared_artifacts = expected.get("artifacts") or {}
        artifacts[str(country)] = {
            "gpkg": str(declared_artifacts.get("gpkg") or ""),
            "qgz": str(declared_artifacts.get("qgz") or ""),
        }

    return build_delivery_set_fingerprint(
        candidate_root,
        {"countries": contract_countries},
        artifacts,
        baseline_revision=str(baseline.get("baseline_revision") or ""),
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def _compare_mapping(
    reference: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> Iterable[str]:
    reference_countries = reference.get("countries") or {}
    candidate_countries = candidate.get("countries") or {}
    for country in sorted(set(reference_countries) | set(candidate_countries)):
        if country not in reference_countries:
            yield f"{country} added outside the locked baseline"
            continue
        if country not in candidate_countries:
            yield f"{country} missing from candidate"
            continue
        expected_country = reference_countries[country]
        actual_country = candidate_countries[country]
        expected_layers = expected_country.get("layers") or {}
        actual_layers = actual_country.get("layers") or {}
        for layer in sorted(set(expected_layers) | set(actual_layers)):
            if layer not in expected_layers:
                yield f"{country}.{layer} added outside the locked baseline"
                continue
            if layer not in actual_layers:
                yield f"{country}.{layer} missing from candidate"
                continue
            expected_layer = expected_layers[layer]
            actual_layer = actual_layers[layer]
            for field_name in (
                "count",
                "strict_fields_sha256",
                "geometry_sha256",
            ):
                before = expected_layer.get(field_name)
                after = actual_layer.get(field_name)
                if before != after:
                    yield (
                        f"{country}.{layer}.{field_name} changed: "
                        f"{before} -> {after}"
                    )
        before_qgis = expected_country.get("qgis_semantic_sha256")
        after_qgis = actual_country.get("qgis_semantic_sha256")
        if before_qgis != after_qgis:
            yield (
                f"{country}.qgis_semantic_sha256 changed: "
                f"{before_qgis} -> {after_qgis}"
            )


def compare_delivery_fingerprints(
    reference: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> FingerprintComparison:
    """Compare semantic fingerprints while reporting allowed metadata drift."""

    errors = tuple(_compare_mapping(reference, candidate))
    allowed = tuple(
        key
        for key in _ALLOWED_TOP_LEVEL_DIFFERENCES
        if reference.get(key) != candidate.get(key)
    )
    return FingerprintComparison(
        ok=not errors,
        errors=errors,
        allowed_differences=allowed,
    )
