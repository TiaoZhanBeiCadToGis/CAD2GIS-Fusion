from __future__ import annotations

import geopandas as gpd
import html
import json
import subprocess
import sys
import zipfile
from shapely.geometry import LineString, Point

from cad2gis.delivery_fingerprint import (
    build_delivery_fingerprint,
    build_delivery_set_fingerprint,
    compare_delivery_fingerprints,
    fingerprint_candidate_from_baseline,
    fingerprint_frame,
    qgis_semantic_fingerprint,
)


def _frame(rows, geometries):
    return gpd.GeoDataFrame(rows, geometry=geometries, crs="EPSG:4326")


def test_row_order_does_not_change_semantic_hash():
    frame = _frame(
        [
            {"CODE": "B", "TYPE": "FAT"},
            {"CODE": "A", "TYPE": "PBO"},
        ],
        [Point(2, 2), Point(1, 1)],
    )

    first = fingerprint_frame(
        frame.iloc[[1, 0]],
        key_fields=("CODE",),
        field_names=("CODE", "TYPE"),
    )
    second = fingerprint_frame(
        frame.iloc[[0, 1]],
        key_fields=("CODE",),
        field_names=("CODE", "TYPE"),
    )

    assert first == second


def test_reversed_line_direction_does_not_change_geometry_hash():
    forward = _frame(
        [{"CODE": "CAB-1"}],
        [LineString([(0, 0), (1, 1), (2, 1)])],
    )
    reverse = _frame(
        [{"CODE": "CAB-1"}],
        [LineString([(2, 1), (1, 1), (0, 0)])],
    )

    assert fingerprint_frame(
        forward, key_fields=("CODE",), field_names=("CODE",)
    )["geometry_sha256"] == fingerprint_frame(
        reverse, key_fields=("CODE",), field_names=("CODE",)
    )["geometry_sha256"]


def test_geometry_hash_keeps_source_identity_when_code_is_missing():
    first = _frame(
        [
            {"CODE": None, "ORIGINAL_ID": "A"},
            {"CODE": None, "ORIGINAL_ID": "B"},
        ],
        [Point(1, 1), Point(2, 2)],
    )
    swapped = _frame(
        [
            {"CODE": None, "ORIGINAL_ID": "A"},
            {"CODE": None, "ORIGINAL_ID": "B"},
        ],
        [Point(2, 2), Point(1, 1)],
    )

    assert fingerprint_frame(
        first,
        key_fields=("CODE", "ORIGINAL_ID"),
        field_names=("CODE",),
    )["geometry_sha256"] != fingerprint_frame(
        swapped,
        key_fields=("CODE", "ORIGINAL_ID"),
        field_names=("CODE",),
    )["geometry_sha256"]


def test_changed_strict_field_is_a_hard_regression():
    reference = {
        "countries": {
            "Indonesia": {
                "layers": {
                    "CABLE": {
                        "count": 1,
                        "strict_fields_sha256": "A",
                        "geometry_sha256": "G",
                    }
                },
                "qgis_semantic_sha256": "Q",
            }
        }
    }
    candidate = {
        "countries": {
            "Indonesia": {
                "layers": {
                    "CABLE": {
                        "count": 1,
                        "strict_fields_sha256": "B",
                        "geometry_sha256": "G",
                    }
                },
                "qgis_semantic_sha256": "Q",
            }
        }
    }

    comparison = compare_delivery_fingerprints(reference, candidate)

    assert not comparison.ok
    assert comparison.errors == (
        "Indonesia.CABLE.strict_fields_sha256 changed: A -> B",
    )


def test_report_metadata_differences_are_allowed():
    reference = {
        "created_at": "2026-09-06T00:00:00+08:00",
        "source_root": "old-staging",
        "countries": {},
    }
    candidate = {
        "created_at": "2026-09-07T00:00:00+08:00",
        "source_root": "new-staging",
        "countries": {},
    }

    comparison = compare_delivery_fingerprints(reference, candidate)

    assert comparison.ok
    assert comparison.errors == ()
    assert comparison.allowed_differences == (
        "created_at",
        "source_root",
    )


def _write_qgz(
    path,
    color: str,
    timestamp=(2026, 9, 6, 0, 0, 0),
    *,
    rule_key="{11111111-1111-1111-1111-111111111111}",
    symbol_layer_id="{22222222-2222-2222-2222-222222222222}",
):
    callout_symbol = (
        '<symbol name="symbol" type="line">'
        f'<layer id="{symbol_layer_id}" class="SimpleLine">'
        '<Option name="line_color" value="255,255,255,255"/>'
        '</layer></symbol>'
    )
    escaped_callout_symbol = html.escape(callout_symbol, quote=True)
    project = f"""<qgis>
      <layer-tree-group name="root">
        <layer-tree-layer name="CABLE" checked="Qt::Checked"/>
      </layer-tree-group>
      <projectlayers>
        <maplayer type="vector" geometry="Line">
          <layername>CABLE</layername>
          <provider>ogr</provider>
          <datasource>C:/volatile/output.gpkg|layername=CABLE</datasource>
          <renderer-v2 type="singleSymbol"><rules key="{rule_key}"/><symbol><layer id="{symbol_layer_id}"><Option name="color" value="{color}"/></layer></symbol></renderer-v2>
          <labeling type="simple"><settings><text-style fieldName="CODE"/><callout><Option name="symbol" value="{escaped_callout_symbol}"/></callout></settings></labeling>
          <aliases><alias field="CODE" name="CODE"/></aliases>
        </maplayer>
      </projectlayers>
    </qgis>"""
    info = zipfile.ZipInfo("project.qgs", date_time=timestamp)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(info, project)


def test_qgis_semantic_hash_ignores_zip_timestamp_but_detects_style_change(tmp_path):
    first = tmp_path / "first.qgz"
    second = tmp_path / "second.qgz"
    changed = tmp_path / "changed.qgz"
    _write_qgz(first, "0,255,0,255", timestamp=(2025, 1, 1, 0, 0, 0))
    _write_qgz(second, "0,255,0,255", timestamp=(2026, 9, 6, 1, 2, 4))
    _write_qgz(changed, "255,0,0,255", timestamp=(2026, 9, 6, 1, 2, 4))

    assert qgis_semantic_fingerprint(first) == qgis_semantic_fingerprint(second)
    assert qgis_semantic_fingerprint(first) != qgis_semantic_fingerprint(changed)


def test_qgis_semantic_hash_ignores_generated_uuids_in_style_xml(tmp_path):
    first = tmp_path / "first.qgz"
    second = tmp_path / "second.qgz"
    _write_qgz(
        first,
        "0,255,0,255",
        rule_key="{11111111-1111-1111-1111-111111111111}",
        symbol_layer_id="{22222222-2222-2222-2222-222222222222}",
    )
    _write_qgz(
        second,
        "0,255,0,255",
        rule_key="{AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA}",
        symbol_layer_id="{BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB}",
    )

    assert qgis_semantic_fingerprint(first) == qgis_semantic_fingerprint(second)


def test_build_delivery_fingerprint_reads_declared_layers(tmp_path):
    gpkg = tmp_path / "delivery.gpkg"
    qgz = tmp_path / "delivery.qgz"
    _frame(
        [{"CODE": "SITE-1", "TYPE": "FDT"}],
        [Point(1, 1)],
    ).to_file(gpkg, layer="SITE", driver="GPKG")
    _frame(
        [{
            "CODE": "CAB-1",
            "ORIGINE": "SITE-1",
            "EXTREMITE": "PBO-1",
            "TYPE_CABLE": "DISTRIBUTION",
            "CAPACITE": 24,
        }],
        [LineString([(1, 1), (2, 2)])],
    ).to_file(gpkg, layer="CABLE", driver="GPKG")
    _write_qgz(qgz, "0,255,0,255")

    fingerprint = build_delivery_fingerprint(
        gpkg,
        qgz,
        {
            "country": "Synthetic",
            "layer_counts": {"SITE": 1, "CABLE": 1},
        },
    )

    assert fingerprint["country"] == "Synthetic"
    assert fingerprint["layers"]["SITE"]["count"] == 1
    assert fingerprint["layers"]["CABLE"]["count"] == 1
    assert len(fingerprint["qgis_semantic_sha256"]) == 64


def test_build_delivery_set_fingerprint_uses_baseline_artifact_paths(tmp_path):
    country_root = tmp_path / "Indonesia"
    gpkg = country_root / "gpkg" / "delivery.gpkg"
    qgz = country_root / "Shape" / "delivery.qgz"
    gpkg.parent.mkdir(parents=True)
    qgz.parent.mkdir(parents=True)
    _frame(
        [{"CODE": "SITE-1", "TYPE": "FDT"}],
        [Point(1, 1)],
    ).to_file(gpkg, layer="SITE", driver="GPKG")
    _write_qgz(qgz, "0,255,0,255")

    result = build_delivery_set_fingerprint(
        tmp_path,
        {
            "schema_version": 1,
            "countries": {
                "Indonesia": {"layer_counts": {"SITE": 1}},
            },
        },
        {
            "Indonesia": {
                "gpkg": "Indonesia/gpkg/delivery.gpkg",
                "qgz": "Indonesia/Shape/delivery.qgz",
            }
        },
        baseline_revision="44e7626",
        created_at="2026-09-06T00:00:00+08:00",
    )

    assert result["baseline_revision"] == "44e7626"
    assert result["countries"]["Indonesia"]["artifacts"] == {
        "gpkg": "Indonesia/gpkg/delivery.gpkg",
        "qgz": "Indonesia/Shape/delivery.qgz",
    }
    assert result["countries"]["Indonesia"]["layers"]["SITE"]["count"] == 1
    json.dumps(result)

    candidate = fingerprint_candidate_from_baseline(tmp_path, result)
    comparison = compare_delivery_fingerprints(result, candidate)
    assert comparison.ok
    assert comparison.allowed_differences == ("created_at",)


def test_compare_delivery_baseline_cli_emits_machine_readable_result(tmp_path):
    country_root = tmp_path / "Indonesia"
    gpkg = country_root / "gpkg" / "delivery.gpkg"
    qgz = country_root / "Shape" / "delivery.qgz"
    gpkg.parent.mkdir(parents=True)
    qgz.parent.mkdir(parents=True)
    _frame(
        [{"CODE": "SITE-1", "TYPE": "FDT"}],
        [Point(1, 1)],
    ).to_file(gpkg, layer="SITE", driver="GPKG")
    _write_qgz(qgz, "0,255,0,255")
    baseline = build_delivery_set_fingerprint(
        tmp_path,
        {"countries": {"Indonesia": {"layer_counts": {"SITE": 1}}}},
        {
            "Indonesia": {
                "gpkg": "Indonesia/gpkg/delivery.gpkg",
                "qgz": "Indonesia/Shape/delivery.qgz",
            }
        },
        baseline_revision="44e7626",
        created_at="2026-09-06T00:00:00+08:00",
    )
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")

    script = (
        __file__.replace("tests\\test_delivery_fingerprint.py", "")
        .replace("tests/test_delivery_fingerprint.py", "")
        + "scripts/compare_delivery_baseline.py"
    )
    completed = subprocess.run(
        [
            sys.executable,
            script,
            "--baseline",
            str(baseline_path),
            "--candidate-root",
            str(tmp_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["ok"] is True


def test_compare_delivery_baseline_cli_error_is_ascii_safe_json(tmp_path):
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(
        json.dumps({
            "baseline_revision": "44e7626",
            "countries": {
                "Indonesia": {
                    "artifacts": {
                        "gpkg": "不存在/缺失.gpkg",
                        "qgz": "不存在/缺失.qgz",
                    },
                    "layers": {"SITE": {"count": 1}},
                }
            },
        }),
        encoding="utf-8",
    )
    script = (
        __file__.replace("tests\\test_delivery_fingerprint.py", "")
        .replace("tests/test_delivery_fingerprint.py", "")
        + "scripts/compare_delivery_baseline.py"
    )

    completed = subprocess.run(
        [
            sys.executable,
            script,
            "--baseline",
            str(baseline_path),
            "--candidate-root",
            str(tmp_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 2
    assert completed.stdout.isascii()
    assert json.loads(completed.stdout)["ok"] is False
