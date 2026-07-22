"""Unit tests for DWG→DXF converter detection, config loading and reader regression.

These tests use mocks and do NOT require a real AutoCAD / ODA installation.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from cad2gis.contracts import ConversionRecord
from cad2gis.ingest import DWGConverter
from cad2gis.ingest.reader import CADReader
from cad2gis.settings import AppSettings, DWGSettings


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
def test_detect_autocad_via_accoreconsole() -> None:
    """When accoreconsole.exe is found, detect() returns 'autocad'."""
    settings = DWGSettings(converter_preference="auto")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_accoreconsole", return_value="/fake/accoreconsole.exe"), \
         patch.object(converter, "_find_autocad", return_value=None), \
         patch.object(converter, "_find_oda", return_value=None), \
         patch.object(converter, "_find_libredwg", return_value=None):
        assert converter.detect() == "autocad"


def test_detect_autocad_via_com_registration() -> None:
    """When only COM is registered (no accoreconsole), detect() still returns 'autocad'."""
    settings = DWGSettings(converter_preference="auto")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_accoreconsole", return_value=None), \
         patch.object(converter, "_find_autocad", return_value="AutoCAD.Application"), \
         patch.object(converter, "_find_oda", return_value=None), \
         patch.object(converter, "_find_libredwg", return_value=None):
        assert converter.detect() == "autocad"


def test_detect_fallback_to_oda() -> None:
    """When AutoCAD is absent but ODA exists, detect() returns 'oda'."""
    settings = DWGSettings(converter_preference="auto")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_accoreconsole", return_value=None), \
         patch.object(converter, "_find_autocad", return_value=None), \
         patch.object(converter, "_find_oda", return_value="/fake/oda.exe"), \
         patch.object(converter, "_find_libredwg", return_value=None):
        assert converter.detect() == "oda"


def test_detect_fallback_to_libredwg() -> None:
    """When neither AutoCAD nor ODA is available, detect() returns 'libredwg'."""
    settings = DWGSettings(converter_preference="auto")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_accoreconsole", return_value=None), \
         patch.object(converter, "_find_autocad", return_value=None), \
         patch.object(converter, "_find_oda", return_value=None), \
         patch.object(converter, "_find_libredwg", return_value="/fake/dwg2dxf"):
        assert converter.detect() == "libredwg"


def test_detect_none_available() -> None:
    """When no converter is available, detect() returns None."""
    settings = DWGSettings(converter_preference="auto")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_accoreconsole", return_value=None), \
         patch.object(converter, "_find_autocad", return_value=None), \
         patch.object(converter, "_find_oda", return_value=None), \
         patch.object(converter, "_find_libredwg", return_value=None):
        assert converter.detect() is None


def test_detect_preference_autocad_only() -> None:
    """When preference is 'autocad', only AutoCAD (accoreconsole or COM) is checked."""
    settings = DWGSettings(converter_preference="autocad")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_accoreconsole", return_value="/fake/accoreconsole.exe"), \
         patch.object(converter, "_find_autocad", return_value=None):
        assert converter.detect() == "autocad"
    with patch.object(converter, "_find_accoreconsole", return_value=None), \
         patch.object(converter, "_find_autocad", return_value=None):
        assert converter.detect() is None


def test_detect_preference_oda_only() -> None:
    """When preference is 'oda', only ODA is checked."""
    settings = DWGSettings(converter_preference="oda")
    converter = DWGConverter(settings)
    with patch.object(converter, "_find_oda", return_value="/fake/oda.exe"):
        assert converter.detect() == "oda"
    with patch.object(converter, "_find_oda", return_value=None):
        assert converter.detect() is None


# ---------------------------------------------------------------------------
# ConversionRecord
# ---------------------------------------------------------------------------
def test_conversion_record_fields() -> None:
    """ConversionRecord holds all provenance fields."""
    record = ConversionRecord(
        source_file="test.dwg",
        converted_file="test.dxf",
        converter_name="AutoCAD accoreconsole",
        converter_version="25.1",
        dxf_version="AC1032",
        source_sha256="abc123",
        converted_sha256="def456",
        converted_at="2026-07-22T00:00:00+00:00",
        duration_seconds=1.5,
        warnings=[],
    )
    assert record.converter_name == "AutoCAD accoreconsole"
    assert record.source_sha256 == "abc123"
    assert record.duration_seconds == 1.5
    assert record.as_dict()["converter_name"] == "AutoCAD accoreconsole"


def test_conversion_record_default_warnings() -> None:
    """ConversionRecord warnings defaults to empty list."""
    record = ConversionRecord(
        source_file="a", converted_file="b", converter_name="test",
        converter_version=None, dxf_version="ACAD2013", source_sha256="x",
        converted_sha256=None, converted_at="t", duration_seconds=0.0,
    )
    assert record.warnings == []


# ---------------------------------------------------------------------------
# Config loading
# ---------------------------------------------------------------------------
def test_dwg_settings_from_yaml() -> None:
    """DWGSettings is loaded from default_config.yaml."""
    project_dir = Path(__file__).resolve().parents[1]
    settings = AppSettings.load(project_dir / "config" / "default_config.yaml")
    assert settings.dwg.converter_preference == "auto"
    assert settings.dwg.dxf_version == "ACAD2013"
    assert settings.dwg.autocad_progid == "AutoCAD.Application"
    assert settings.dwg.oda_path is None
    assert settings.dwg.delete_temp_dxf is False


def test_dwg_settings_defaults() -> None:
    """DWGSettings has correct defaults."""
    settings = DWGSettings()
    assert settings.converter_preference == "auto"
    assert settings.dxf_version == "ACAD2013"


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------
def test_convert_file_not_found(tmp_path: Path) -> None:
    """convert() raises FileNotFoundError for missing DWG."""
    converter = DWGConverter(DWGSettings())
    with pytest.raises(FileNotFoundError, match="DWG file not found"):
        converter.convert(tmp_path / "nonexistent.dwg", tmp_path)


def test_convert_no_converter_available(tmp_path: Path) -> None:
    """convert() raises RuntimeError when no converter is available."""
    converter = DWGConverter(DWGSettings())
    fake_dwg = tmp_path / "test.dwg"
    fake_dwg.write_bytes(b"fake dwg content")
    with patch.object(converter, "detect", return_value=None):
        with pytest.raises(RuntimeError, match="No DWG converter available"):
            converter.convert(fake_dwg, tmp_path)


# ---------------------------------------------------------------------------
# Reader regression — DXF standard input unchanged
# ---------------------------------------------------------------------------
def test_reader_still_rejects_dwg(tmp_path: Path) -> None:
    """CADReader still raises ValueError for DWG input (DXF pipeline unchanged)."""
    project_dir = Path(__file__).resolve().parents[1]
    settings = AppSettings.load(project_dir / "config" / "default_config.yaml", crs="EPSG:3857")
    reader = CADReader(settings)
    fake_dwg = tmp_path / "test.dwg"
    fake_dwg.write_bytes(b"fake")
    with pytest.raises(ValueError, match="DWG 必须先通过"):
        reader.read(fake_dwg)
