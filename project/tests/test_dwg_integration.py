"""Integration tests for DWG→DXF conversion using real AutoCAD COM.

These tests require a real AutoCAD installation and the committee-provided DWG.
Run with: ``pytest -m slow``
"""

from __future__ import annotations

from pathlib import Path

import ezdxf
import pytest

from cad2gis.ingest import DWGConverter
from cad2gis.settings import AppSettings, DWGSettings

pytestmark = pytest.mark.slow


def test_real_dwg_to_dxf_autocad(sample_dwg: Path, tmp_path: Path) -> None:
    """Convert the committee DWG via AutoCAD COM and verify DXF is produced."""
    if not sample_dwg.is_file():
        pytest.skip(f"组委会 DWG 不存在: {sample_dwg}")

    settings = DWGSettings(converter_preference="auto")
    converter = DWGConverter(settings)
    detected = converter.detect()
    if detected is None:
        pytest.skip("本机无可用 DWG 转换器（AutoCAD / ODA / LibreDWG）")

    record = converter.convert(sample_dwg, tmp_path)

    assert Path(record.converted_file).is_file(), "转换后 DXF 文件不存在"
    assert record.converter_name in {
        "AutoCAD accoreconsole", "AutoCAD COM", "ODA File Converter", "LibreDWG",
    }
    assert record.source_sha256  # non-empty
    assert record.duration_seconds >= 0


def test_converted_dxf_readable_by_ezdxf(sample_dwg: Path, tmp_path: Path) -> None:
    """The converted DXF must be parseable by ezdxf (the downstream reader)."""
    if not sample_dwg.is_file():
        pytest.skip(f"组委会 DWG 不存在: {sample_dwg}")

    converter = DWGConverter(DWGSettings())
    if converter.detect() is None:
        pytest.skip("本机无可用 DWG 转换器")

    record = converter.convert(sample_dwg, tmp_path)
    document = ezdxf.readfile(record.converted_file)
    assert document is not None
    # modelspace should have at least one entity in a real drawing
    msp = document.modelspace()
    entity_list = list(msp)
    assert len(entity_list) > 0, "转换后 DXF 模型空间为空"


def test_conversion_record_complete(sample_dwg: Path, tmp_path: Path) -> None:
    """ConversionRecord contains all required provenance fields."""
    if not sample_dwg.is_file():
        pytest.skip(f"组委会 DWG 不存在: {sample_dwg}")

    converter = DWGConverter(DWGSettings())
    if converter.detect() is None:
        pytest.skip("本机无可用 DWG 转换器")

    record = converter.convert(sample_dwg, tmp_path)

    assert record.source_file == str(sample_dwg.resolve()) or record.source_file == str(sample_dwg)
    assert record.converted_file.endswith(".dxf")
    assert record.converter_name
    assert record.dxf_version  # non-empty — actual version read from the DXF file
    assert record.dxf_version.startswith("AC")  # valid DXF version code (e.g. AC1032)
    assert len(record.source_sha256) == 64  # SHA-256 hex
    assert record.converted_sha256 is not None
    assert record.converted_at
    assert isinstance(record.warnings, list)


def test_dwg_input_through_cli_end_to_end(sample_dwg: Path, tmp_path: Path) -> None:
    """CLI accepts DWG input, converts it, and produces a report with conversion info."""
    if not sample_dwg.is_file():
        pytest.skip(f"组委会 DWG 不存在: {sample_dwg}")

    project_dir = Path(__file__).resolve().parents[1]
    settings = AppSettings.load(project_dir / "config" / "default_config.yaml", crs="EPSG:3857")
    converter = DWGConverter(settings.dwg)
    if converter.detect() is None:
        pytest.skip("本机无可用 DWG 转换器")

    from cad2gis.cli import main

    output_dir = tmp_path / "output"
    exit_code = main([
        str(sample_dwg),
        "--crs", "EPSG:3857",
        "--output-dir", str(output_dir),
        "--verbose",
    ])
    assert exit_code == 0

    # Verify report JSON contains DWG conversion info
    import json
    report_files = list(output_dir.glob("*_report.json"))
    assert len(report_files) >= 1, "未生成报告 JSON"
    report = json.loads(report_files[0].read_text(encoding="utf-8"))
    assert report["dwg_conversion"] is not None
    assert report["dwg_conversion"]["converter_name"] in {
        "AutoCAD accoreconsole", "AutoCAD COM", "ODA File Converter", "LibreDWG",
    }
