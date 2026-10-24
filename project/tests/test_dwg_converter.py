# -*- coding: utf-8 -*-
"""
test_dwg_converter.py — DWG→DXF 转换器单元测试

测试策略：用 mock，不依赖真实 AutoCAD/ODA/LibreDWG 安装。
所有环境都应通过。
"""

from __future__ import annotations

import os
from unittest.mock import patch, MagicMock

import pytest

from cad2gis.dwg_converter import (
    find_accoreconsole,
    find_oda,
    detect_dwg_converter,
    convert_with_accoreconsole,
    dwg_to_dxf,
    _find_in_tools,
)
from cad2gis.exceptions import DWGConvertError


# ── find_accoreconsole 检测 ──


def test_find_oda_detects_per_user_install(tmp_path, monkeypatch):
    exe = (
        tmp_path / "Programs" / "ODA" / "ODAFileConverter 27.1.0"
        / "ODAFileConverter.exe"
    )
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fixture")
    monkeypatch.delenv("ODA_CONVERTER", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PATH", "")

    assert find_oda() == str(exe.resolve())

def test_find_accoreconsole_env_var(tmp_path, monkeypatch):
    """环境变量 ACCORECONSOLE 指定的路径被正确检测"""
    fake_exe = tmp_path / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")
    monkeypatch.setenv("ACCORECONSOLE", str(fake_exe))
    monkeypatch.setenv("PATH", "")
    result = find_accoreconsole()
    assert result is not None
    assert os.path.isfile(result)


def test_find_accoreconsole_not_found(monkeypatch):
    """无任何 accoreconsole 时返回 None"""
    monkeypatch.delenv("ACCORECONSOLE", raising=False)
    monkeypatch.setenv("PATH", "")
    with patch("cad2gis.dwg_converter._find_accoreconsole_via_registry", return_value=None), \
         patch("cad2gis.dwg_converter._find_accoreconsole_via_com_clsid", return_value=None), \
         patch("cad2gis.dwg_converter._find_accoreconsole_via_drive_scan", return_value=None), \
         patch("cad2gis.dwg_converter._find_in_tools", return_value=None):
        assert find_accoreconsole() is None


# ── tools/ 目录发现 ──

def test_find_in_tools_finds_exe(tmp_path):
    """tools/ 目录中的可执行文件被发现"""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    fake_exe = tools_dir / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")

    with patch("cad2gis.dwg_converter._get_tools_dir", return_value=str(tools_dir)):
        result = _find_in_tools("accoreconsole.exe")
        assert result is not None
        assert os.path.isfile(result)


def test_find_in_tools_no_dir():
    """无 tools/ 目录时返回 None"""
    with patch("cad2gis.dwg_converter._get_tools_dir", return_value=None):
        assert _find_in_tools("accoreconsole.exe") is None


def test_find_accoreconsole_via_tools(tmp_path, monkeypatch):
    """系统路径未找到时，从 tools/ 目录发现 accoreconsole"""
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    fake_exe = tools_dir / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")

    monkeypatch.delenv("ACCORECONSOLE", raising=False)
    monkeypatch.setenv("PATH", "")
    with patch("cad2gis.dwg_converter._find_accoreconsole_via_registry", return_value=None), \
         patch("cad2gis.dwg_converter._find_accoreconsole_via_com_clsid", return_value=None), \
         patch("cad2gis.dwg_converter._find_accoreconsole_via_drive_scan", return_value=None), \
         patch("cad2gis.dwg_converter._get_tools_dir", return_value=str(tools_dir)):
        result = find_accoreconsole()
        assert result is not None
        assert "accoreconsole" in result.lower()


# ── convert_with_accoreconsole 转换 ──

def test_convert_no_exe_raises(tmp_path):
    """无 accoreconsole 时抛出 DWGConvertError"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=None):
        with pytest.raises(DWGConvertError, match="未找到"):
            convert_with_accoreconsole(str(dwg), str(tmp_path))


def test_convert_success(tmp_path):
    """转换成功：mock subprocess 并模拟 DXF 生成"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    fake_exe = tmp_path / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")

    def fake_run(cmd, **kwargs):
        import tempfile
        assert kwargs["cwd"] == tempfile.gettempdir()
        # 模拟 accoreconsole 生成 DXF
        dxf_path = os.path.join(str(out_dir), "test.dxf")
        with open(dxf_path, "w") as f:
            f.write("fake dxf content")
        result = MagicMock()
        result.returncode = 0
        result.stdout = "success"
        return result

    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=str(fake_exe)), \
         patch("cad2gis.dwg_converter.subprocess.run", side_effect=fake_run):
        result = convert_with_accoreconsole(str(dwg), str(out_dir))
        assert result.endswith("test.dxf")
        assert os.path.isfile(result)


def test_convert_unicode_path_falls_back_to_ascii_script_target(tmp_path):
    """Unicode DWG/输出路径不应因 AutoCAD ASCII 脚本而失败"""
    dwg = tmp_path / "输入图纸.dwg"
    dwg.write_bytes(b"fake")
    out_dir = tmp_path / "输出目录"
    out_dir.mkdir()

    fake_exe = tmp_path / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")

    def fake_run(cmd, **kwargs):
        script_path = cmd[cmd.index("/s") + 1]
        script_lines = open(script_path, encoding="ascii").read().splitlines()
        target = script_lines[1].strip('"').replace("/", os.sep)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="ascii") as f:
            f.write("fake dxf content")
        result = MagicMock()
        result.returncode = 0
        result.stdout = "success"
        return result

    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=str(fake_exe)), \
         patch("cad2gis.dwg_converter.subprocess.run", side_effect=fake_run):
        result = convert_with_accoreconsole(str(dwg), str(out_dir))

    assert result == str(out_dir / "输入图纸.dxf")
    assert os.path.isfile(result)


def test_convert_no_output_raises(tmp_path):
    """转换未生成 DXF 时抛出 DWGConvertError"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    fake_exe = tmp_path / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")

    result_mock = MagicMock()
    result_mock.returncode = 0
    result_mock.stdout = "some output"

    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=str(fake_exe)), \
         patch("cad2gis.dwg_converter.subprocess.run", return_value=result_mock):
        with pytest.raises(DWGConvertError, match="未生成"):
            convert_with_accoreconsole(str(dwg), str(out_dir))


def test_convert_timeout_raises(tmp_path):
    """转换超时时抛出 DWGConvertError"""
    import subprocess
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    fake_exe = tmp_path / "accoreconsole.exe"
    fake_exe.write_bytes(b"fake")

    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=str(fake_exe)), \
         patch("cad2gis.dwg_converter.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="accoreconsole", timeout=300)):
        with pytest.raises(DWGConvertError, match="超时"):
            convert_with_accoreconsole(str(dwg), str(out_dir))


# ── detect_dwg_converter 优先级 ──

def test_detect_priority_autocad_first():
    """有 accoreconsole 时优先返回 autocad"""
    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value="fake_accoreconsole.exe"), \
         patch("cad2gis.dwg_converter.find_oda", return_value="fake_oda.exe"), \
         patch("cad2gis.dwg_converter.find_libredwg", return_value="fake_dwg2dxf"):
        assert detect_dwg_converter() == "autocad"


def test_detect_fallback_to_oda():
    """无 accoreconsole 时降级到 oda"""
    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=None), \
         patch("cad2gis.dwg_converter.find_oda", return_value="fake_oda.exe"), \
         patch("cad2gis.dwg_converter.find_libredwg", return_value="fake_dwg2dxf"):
        assert detect_dwg_converter() == "oda"


def test_detect_fallback_to_libredwg():
    """无 accoreconsole 和 oda 时降级到 libredwg"""
    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=None), \
         patch("cad2gis.dwg_converter.find_oda", return_value=None), \
         patch("cad2gis.dwg_converter.find_libredwg", return_value="fake_dwg2dxf"):
        assert detect_dwg_converter() == "libredwg"


def test_detect_none_available():
    """无任何转换器时返回空字符串"""
    with patch("cad2gis.dwg_converter.find_accoreconsole", return_value=None), \
         patch("cad2gis.dwg_converter.find_oda", return_value=None), \
         patch("cad2gis.dwg_converter.find_libredwg", return_value=None):
        assert detect_dwg_converter() == ""


# ── dwg_to_dxf 公开 API ──

def test_dwg_to_dxf_file_not_found():
    """DWG 文件不存在时抛出 FileNotFoundError"""
    with pytest.raises(FileNotFoundError):
        dwg_to_dxf("nonexistent.dwg")


def test_dwg_to_dxf_auto_uses_accoreconsole(tmp_path):
    """auto 模式优先使用 accoreconsole"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    expected_dxf = str(tmp_path / "test.dxf")

    with patch("cad2gis.dwg_converter.convert_with_accoreconsole", return_value=expected_dxf) as mock_acad:
        result = dwg_to_dxf(str(dwg), prefer="auto")
        assert result == expected_dxf
        mock_acad.assert_called_once()


def test_dwg_to_dxf_auto_fallback_to_oda(tmp_path):
    """accoreconsole 失败时降级到 ODA"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    expected_dxf = str(tmp_path / "test.dxf")

    with patch("cad2gis.dwg_converter.convert_with_accoreconsole",
               side_effect=DWGConvertError("no acad", source_file=str(dwg))), \
         patch("cad2gis.dwg_converter.convert_with_oda", return_value=expected_dxf) as mock_oda:
        result = dwg_to_dxf(str(dwg), prefer="auto")
        assert result == expected_dxf
        mock_oda.assert_called_once()


def test_dwg_to_dxf_auto_fallback_to_libredwg(tmp_path):
    """accoreconsole 和 ODA 都失败时降级到 LibreDWG"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    expected_dxf = str(tmp_path / "test.dxf")

    with patch("cad2gis.dwg_converter.convert_with_accoreconsole",
               side_effect=DWGConvertError("no acad", source_file=str(dwg))), \
         patch("cad2gis.dwg_converter.convert_with_oda",
               side_effect=DWGConvertError("no oda", source_file=str(dwg))), \
         patch("cad2gis.dwg_converter.convert_with_libredwg", return_value=expected_dxf) as mock_libre:
        result = dwg_to_dxf(str(dwg), prefer="auto")
        assert result == expected_dxf
        mock_libre.assert_called_once()


def test_dwg_to_dxf_auto_all_fail(tmp_path):
    """所有转换器都失败时抛出 DWGConvertError"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")

    with patch("cad2gis.dwg_converter.convert_with_accoreconsole",
               side_effect=DWGConvertError("no acad", source_file=str(dwg))), \
         patch("cad2gis.dwg_converter.convert_with_oda",
               side_effect=DWGConvertError("no oda", source_file=str(dwg))), \
         patch("cad2gis.dwg_converter.convert_with_libredwg",
               side_effect=DWGConvertError("no libre", source_file=str(dwg))):
        with pytest.raises(DWGConvertError, match="未找到"):
            dwg_to_dxf(str(dwg), prefer="auto")


def test_dwg_to_dxf_prefer_autocad(tmp_path):
    """prefer='autocad' 时只调用 accoreconsole"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")
    expected_dxf = str(tmp_path / "test.dxf")

    with patch("cad2gis.dwg_converter.convert_with_accoreconsole", return_value=expected_dxf) as mock_acad:
        result = dwg_to_dxf(str(dwg), prefer="autocad")
        assert result == expected_dxf
        mock_acad.assert_called_once()


def test_dwg_to_dxf_prefer_autocad_no_exe(tmp_path):
    """prefer='autocad' 但无 accoreconsole 时抛出 DWGConvertError"""
    dwg = tmp_path / "test.dwg"
    dwg.write_bytes(b"fake")

    with patch("cad2gis.dwg_converter.convert_with_accoreconsole",
               side_effect=DWGConvertError("no exe", source_file=str(dwg))):
        with pytest.raises(DWGConvertError):
            dwg_to_dxf(str(dwg), prefer="autocad")
