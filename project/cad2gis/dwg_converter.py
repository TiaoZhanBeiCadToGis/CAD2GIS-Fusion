# -*- coding: utf-8 -*-
"""
dwg_converter.py — DWG→DXF格式转换

独立实现，不依赖开源插件。本质是调用ODA File Converter或LibreDWG命令行工具。

参照：docs/references/cad_to_gis_convert/services/dwg_support.py 的逻辑
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from typing import Optional

from .exceptions import DWGConvertError

logger = logging.getLogger(__name__)


# ── 工具查找 ──

def _is_file(p: Optional[str]) -> bool:
    return bool(p) and os.path.isfile(p)


def _which(cmd: str) -> Optional[str]:
    """跨平台which命令"""
    for path in os.environ.get("PATH", "").split(os.pathsep):
        p = os.path.join(path.strip('"'), cmd)
        if os.path.isfile(p):
            return os.path.abspath(p)
        if os.name == "nt":
            p_exe = p if p.lower().endswith(".exe") else p + ".exe"
            if os.path.isfile(p_exe):
                return os.path.abspath(p_exe)
    return None


def find_oda() -> Optional[str]:
    """查找ODA File Converter"""
    # 1) 环境变量显式指定
    oda = os.environ.get("ODA_CONVERTER")
    if _is_file(oda):
        return os.path.abspath(oda)

    # 2) PATH查找
    for name in ("ODAFileConverter.exe", "ODAFileConverter_x64.exe",
                 "ODAFileConverter"):
        p = _which(name)
        if _is_file(p):
            return os.path.abspath(p)

    # 3) Windows常见安装路径
    if os.name == "nt":
        roots = [
            r"C:\Program Files\ODA",
            r"C:\Program Files (x86)\ODA",
            r"C:\Program Files\Open Design Alliance",
            r"C:\Program Files (x86)\Open Design Alliance",
        ]
        for root in roots:
            if os.path.isdir(root):
                for base, _dirs, files in os.walk(root):
                    for exe in ("ODAFileConverter.exe",
                                "ODAFileConverter_x64.exe"):
                        if exe in files:
                            return os.path.abspath(
                                os.path.join(base, exe))
    return None


def find_libredwg() -> Optional[str]:
    """查找LibreDWG的dwg2dxf"""
    for name in ("dwg2dxf", "dwg2dxf.exe"):
        p = _which(name)
        if _is_file(p):
            return os.path.abspath(p)
    return None


def detect_dwg_converter() -> str:
    """
    返回可用的DWG转换器标识

    Returns:
        'oda' | 'libredwg' | ''
    """
    if find_oda():
        return "oda"
    if find_libredwg():
        return "libredwg"
    return ""


# ── 转换实现 ──

def convert_with_oda(dwg_path: str, out_dir: str,
                     dxf_version: str = "ACAD2013") -> str:
    """通过ODA File Converter将DWG转为DXF"""
    exe = find_oda()
    if not exe:
        raise DWGConvertError(
            "ODA File Converter 未找到。请安装后设置 ODA_CONVERTER "
            "环境变量或加入PATH。",
            source_file=dwg_path,
        )

    in_folder = os.path.dirname(os.path.abspath(dwg_path)) or "."
    # ODA CLI 参数顺序: input output version type recurse audit filter
    # (filter 在最后可选,默认 *.DWG;*.DXF;此处显式 *.dwg 只转 DWG)
    # audit=1 转换前自动修复 DWG 错误(recurse=0 不递归子目录)
    cmd = [
        exe, in_folder, out_dir, dxf_version, "DXF", "0", "1", "*.dwg",
    ]
    try:
        res = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True,
        )
    except Exception as ex:
        raise DWGConvertError(
            f"ODA执行失败: {ex}", source_file=dwg_path,
        )

    if res.returncode != 0:
        raise DWGConvertError(
            f"ODA转换失败 (code {res.returncode}): {res.stdout}",
            source_file=dwg_path,
        )

    # 查找输出DXF
    base = os.path.splitext(os.path.basename(dwg_path))[0] + ".dxf"
    out_path = os.path.join(out_dir, base)
    if os.path.isfile(out_path):
        return out_path

    # ODA可能写到子目录
    found = []
    for b, _d, f in os.walk(out_dir):
        for fn in f:
            if (fn.lower().endswith(".dxf")
                    and os.path.splitext(fn)[0].lower()
                    == os.path.splitext(base)[0].lower()):
                found.append(os.path.join(b, fn))

    if not found:
        # 宽松搜索：任何DXF
        for b, _d, f in os.walk(out_dir):
            for fn in f:
                if fn.lower().endswith(".dxf"):
                    found.append(os.path.join(b, fn))

    if not found:
        raise DWGConvertError(
            f"ODA转换完成但未生成DXF文件", source_file=dwg_path,
        )

    if found[0] != out_path:
        try:
            shutil.move(found[0], out_path)
        except Exception:
            out_path = found[0]
    return out_path


def convert_with_libredwg(dwg_path: str, out_dir: str) -> str:
    """通过LibreDWG将DWG转为DXF"""
    exe = find_libredwg()
    if not exe:
        raise DWGConvertError(
            "LibreDWG 'dwg2dxf' 未找到。请安装后加入PATH。",
            source_file=dwg_path,
        )

    out_path = os.path.join(
        out_dir,
        os.path.splitext(os.path.basename(dwg_path))[0] + ".dxf",
    )
    cmd = [exe, "-o", out_path, os.path.abspath(dwg_path)]
    try:
        res = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True,
        )
    except Exception as ex:
        raise DWGConvertError(
            f"dwg2dxf执行失败: {ex}", source_file=dwg_path,
        )

    if res.returncode != 0 or not os.path.isfile(out_path):
        raise DWGConvertError(
            f"dwg2dxf失败 (code {res.returncode}): {res.stdout}",
            source_file=dwg_path,
        )
    return out_path


# ── 公开API ──

def dwg_to_dxf(dwg_path: str,
               prefer: str = "auto",
               dxf_version: str = "ACAD2013") -> str:
    """
    DWG→DXF转换（自动选择可用工具）

    Args:
        dwg_path: DWG文件路径
        prefer: 'auto' | 'oda' | 'libredwg'
        dxf_version: ODA使用的DXF版本（默认ACAD2013）

    Returns:
        临时DXF文件路径，调用者负责清理临时目录

    Raises:
        DWGConvertError: 转换失败
        FileNotFoundError: DWG文件不存在
    """
    if not os.path.isfile(dwg_path):
        raise FileNotFoundError(f"DWG文件不存在: {dwg_path}")

    tmpdir = tempfile.mkdtemp(prefix="dwg2dxf_")
    try:
        if prefer == "oda":
            return convert_with_oda(dwg_path, tmpdir,
                                   dxf_version=dxf_version)
        if prefer == "libredwg":
            return convert_with_libredwg(dwg_path, tmpdir)

        # auto: 先试ODA，再试LibreDWG
        try:
            return convert_with_oda(dwg_path, tmpdir,
                                   dxf_version=dxf_version)
        except DWGConvertError:
            pass
        try:
            return convert_with_libredwg(dwg_path, tmpdir)
        except DWGConvertError:
            pass

        raise DWGConvertError(
            "未找到可用的DWG转换工具。请安装 ODA File Converter "
            "或 LibreDWG (dwg2dxf)。",
            source_file=dwg_path,
        )
    except DWGConvertError:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
