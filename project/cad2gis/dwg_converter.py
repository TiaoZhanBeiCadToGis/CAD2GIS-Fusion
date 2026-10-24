# -*- coding: utf-8 -*-
"""
dwg_converter.py — DWG→DXF格式转换

优先调用 AutoCAD accoreconsole（无头 AutoCAD 引擎）实现转换，
降级到 ODA File Converter 或 LibreDWG 命令行工具。

accoreconsole 检测顺序：
  1. 环境变量 ACCORECONSOLE
  2. PATH 查找
  3. Windows 注册表（Autodesk\\AutoCAD\\<ver>\\<lang>\\AcadLocation）
  4. 注册表 COM CLSID LocalServer32 → 父目录
  5. 全盘扫描 <drive>:\\Autodesk\\AutoCAD *\\accoreconsole.exe
  6. 项目 tools/ 目录（团队共享可执行文件）

参照：docs/references/cad_to_gis_convert/services/dwg_support.py 的逻辑
"""

from __future__ import annotations

import logging
import os
import shutil
import string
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
    if _is_file(oda) and not str(oda).lower().endswith('.lnk'):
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
            os.path.join(base, vendor)
            for base in (
                os.environ.get("ProgramFiles"),
                os.environ.get("ProgramFiles(x86)"),
            )
            if base
            for vendor in ("ODA", "Open Design Alliance")
        ]
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            roots[0:0] = [
                os.path.join(local_app_data, "Programs", vendor)
                for vendor in ("ODA", "Open Design Alliance")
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


# ── accoreconsole 查找（AutoCAD 无头引擎）──

def _get_tools_dir() -> Optional[str]:
    """定位项目 tools/ 目录（project/tools/）"""
    # dwg_converter.py 位于 project/cad2gis/，向上两级到 project/
    project_dir = os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))
    )
    tools_dir = os.path.join(project_dir, "tools")
    return tools_dir if os.path.isdir(tools_dir) else None


def _find_in_tools(*names: str) -> Optional[str]:
    """在项目 tools/ 目录中查找可执行文件"""
    tools_dir = _get_tools_dir()
    if not tools_dir:
        return None
    for name in names:
        direct = os.path.join(tools_dir, name)
        if os.path.isfile(direct):
            return os.path.abspath(direct)
        # 递归搜索子目录
        for base, _dirs, files in os.walk(tools_dir):
            if name in files:
                return os.path.abspath(os.path.join(base, name))
    return None


def find_accoreconsole() -> Optional[str]:
    """
    查找 AutoCAD accoreconsole.exe（无头 AutoCAD 引擎）

    检测顺序：
      1. 环境变量 ACCORECONSOLE
      2. PATH 查找
      3. Windows 注册表（Autodesk\\AutoCAD\\<ver>\\<lang>\\AcadLocation）
      4. 注册表 COM CLSID LocalServer32 → 父目录
      5. 全盘扫描 <drive>:\\Autodesk\\AutoCAD *\\accoreconsole.exe
      6. 项目 tools/ 目录
    """
    # 1) 环境变量显式指定
    env_path = os.environ.get("ACCORECONSOLE")
    if _is_file(env_path):
        return os.path.abspath(env_path)

    # 2) PATH 查找
    for name in ("accoreconsole", "accoreconsole.exe"):
        p = _which(name)
        if _is_file(p):
            return os.path.abspath(p)

    # 非 Windows 平台不支持 accoreconsole
    if os.name != "nt":
        return None

    # 3) 注册表：Autodesk\AutoCAD\<ver>\<lang>\AcadLocation
    reg_path = _find_accoreconsole_via_registry()
    if reg_path:
        return reg_path

    # 4) 注册表：COM CLSID LocalServer32 → 父目录
    com_path = _find_accoreconsole_via_com_clsid()
    if com_path:
        return com_path

    # 5) 全盘扫描
    drive_path = _find_accoreconsole_via_drive_scan()
    if drive_path:
        return drive_path

    # 6) 项目 tools/ 目录（最后兜底）
    return _find_in_tools("accoreconsole.exe", "accoreconsole")


def _find_accoreconsole_via_registry() -> Optional[str]:
    """通过注册表 Autodesk\\AutoCAD\\<ver>\\<lang>\\AcadLocation 定位"""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Autodesk\AutoCAD"
        ) as key:
            vi = 0
            while True:
                try:
                    ver = winreg.EnumKey(key, vi)
                    vi += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(key, ver) as vkey:
                        li = 0
                        while True:
                            try:
                                lang = winreg.EnumKey(vkey, li)
                                li += 1
                            except OSError:
                                break
                            exe = _accore_from_langkey(vkey, lang)
                            if exe:
                                return exe
                except OSError:
                    pass
    except OSError:
        pass
    return None


def _accore_from_langkey(vkey, lang: str) -> Optional[str]:
    """从注册表版本键的 lang 子键中查找 accoreconsole.exe"""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(vkey, lang) as lkey:
            for value_name in ("AcadLocation", "AcadLocationPath"):
                try:
                    loc, _ = winreg.QueryValueEx(lkey, value_name)
                    if loc:
                        exe = os.path.join(loc, "accoreconsole.exe")
                        if os.path.isfile(exe):
                            return os.path.abspath(exe)
                except OSError:
                    pass
            # OEUPILocation 通常指向 <install_dir>/ACAOE，上一级即安装目录
            try:
                upi_loc, _ = winreg.QueryValueEx(lkey, "OEUPILocation")
                if upi_loc:
                    install_dir = os.path.dirname(upi_loc)
                    exe = os.path.join(install_dir, "accoreconsole.exe")
                    if os.path.isfile(exe):
                        return os.path.abspath(exe)
            except OSError:
                pass
    except OSError:
        pass
    return None


def _find_accoreconsole_via_com_clsid() -> Optional[str]:
    """通过 AutoCAD COM CLSID LocalServer32 定位 accoreconsole"""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, r"AutoCAD.Application\CLSID"
        ) as key:
            clsid, _ = winreg.QueryValueEx(key, "")
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, f"CLSID\\{clsid}\\LocalServer32"
        ) as key:
            server_path, _ = winreg.QueryValueEx(key, "")
        # LocalServer32 可能含引号或命令行参数，提取 exe 路径
        server_path = server_path.strip().strip('"')
        if " " in server_path:
            server_path = server_path.split(" ", 1)[0]
        install_dir = os.path.dirname(server_path)
        exe = os.path.join(install_dir, "accoreconsole.exe")
        if os.path.isfile(exe):
            return os.path.abspath(exe)
    except OSError:
        pass
    return None


def _find_accoreconsole_via_drive_scan() -> Optional[str]:
    """全盘扫描所有盘根目录的 Autodesk\\AutoCAD *\\accoreconsole.exe"""
    for letter in string.ascii_uppercase:
        drive_root = f"{letter}:\\"
        if not os.path.isdir(drive_root):
            continue
        autodesk_dir = os.path.join(drive_root, "Autodesk")
        if not os.path.isdir(autodesk_dir):
            continue
        for entry in os.listdir(autodesk_dir):
            entry_path = os.path.join(autodesk_dir, entry)
            if not os.path.isdir(entry_path):
                continue
            if not entry.lower().startswith("autocad"):
                continue
            exe = os.path.join(entry_path, "accoreconsole.exe")
            if os.path.isfile(exe):
                return os.path.abspath(exe)
    return None


def detect_dwg_converter() -> str:
    """
    返回可用的DWG转换器标识（按优先级检测）

    Returns:
        'autocad' | 'oda' | 'libredwg' | ''
    """
    if find_accoreconsole():
        return "autocad"
    if find_oda():
        return "oda"
    if find_libredwg():
        return "libredwg"
    return ""


# ── 转换实现 ──

def _write_accoreconsole_script(script_path: str, dxf_path: str):
    """写 AutoCAD 脚本；Unicode 目标路径失败时降级到 ASCII 临时路径。

    AutoCAD 的 ``.scr`` 文件在部分 Windows 安装中按系统代码页读取，
    直接把中文路径写入 ASCII 脚本会触发 UnicodeEncodeError。仅在这一
    个兼容点做降级，正常的 ASCII 路径仍沿用原有行为。
    """
    target = os.path.abspath(dxf_path).replace("\\", "/")
    fallback_dir = None

    try:
        with open(script_path, "w", encoding="ascii") as f:
            f.write(f'DXFOUT\n"{target}"\n16\n')
    except UnicodeEncodeError:
        try:
            fallback_dir = tempfile.mkdtemp(prefix="cad2gis_dwg_ascii_")
            fallback_path = os.path.join(fallback_dir, "output.dxf")
            fallback_target = fallback_path.replace("\\", "/")
            with open(script_path, "w", encoding="ascii") as f:
                f.write(f'DXFOUT\n"{fallback_target}"\n16\n')
        except Exception as ex:
            if fallback_dir:
                shutil.rmtree(fallback_dir, ignore_errors=True)
            raise DWGConvertError(
                f"AutoCAD Unicode路径兼容处理失败: {ex}",
                source_file=dxf_path,
            )

    return fallback_dir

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
            "ODA转换完成但未生成DXF文件", source_file=dwg_path,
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


def convert_with_accoreconsole(dwg_path: str, out_dir: str) -> str:
    """通过 AutoCAD accoreconsole.exe 将 DWG 转为 DXF"""
    exe = find_accoreconsole()
    if not exe:
        raise DWGConvertError(
            "AutoCAD accoreconsole.exe 未找到。请安装 AutoCAD 后设置 "
            "ACCORECONSOLE 环境变量，或将 accoreconsole.exe 放入 PATH "
            "或 project/tools/ 目录。",
            source_file=dwg_path,
        )

    base = os.path.splitext(os.path.basename(dwg_path))[0]
    dxf_path = os.path.join(out_dir, base + ".dxf")
    script_path = os.path.join(out_dir, base + "_dxfout.scr")

    # AutoCAD 脚本：DXFOUT 命令，输出路径用正斜杠，16 位精度
    fallback_dir = _write_accoreconsole_script(script_path, dxf_path)

    try:
        cmd = [
            exe,
            "/i", os.path.abspath(dwg_path),
            "/s", os.path.abspath(script_path),
            "/l", "en-US",
        ]
        result = subprocess.run(
            cmd,
            # AutoCAD helpers may outlive conversion. Never let their current
            # directory hold the installed plugin tree open on Windows.
            cwd=tempfile.gettempdir(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=300,
        )
        if fallback_dir:
            fallback_dxf = os.path.join(fallback_dir, "output.dxf")
            if os.path.isfile(fallback_dxf):
                try:
                    shutil.move(fallback_dxf, dxf_path)
                except Exception as ex:
                    raise DWGConvertError(
                        f"Unicode路径输出回写失败: {ex}",
                        source_file=dwg_path,
                    )
    except subprocess.TimeoutExpired:
        raise DWGConvertError(
            "accoreconsole 转换超时（300秒）", source_file=dwg_path,
        )
    except Exception as ex:
        raise DWGConvertError(
            f"accoreconsole 执行失败: {ex}", source_file=dwg_path,
        )
    finally:
        try:
            os.unlink(script_path)
        except OSError:
            pass
        if fallback_dir:
            shutil.rmtree(fallback_dir, ignore_errors=True)

    if not os.path.isfile(dxf_path):
        tail = (result.stdout or "")[-2000:]
        raise DWGConvertError(
            f"accoreconsole 转换完成但未生成 DXF 文件。\n"
            f"Exit code: {result.returncode}\nOutput:\n{tail}",
            source_file=dwg_path,
        )

    logger.info("DWG→DXF 转换成功（AutoCAD accoreconsole）: %s", dxf_path)
    return dxf_path


# ── 公开API ──

def dwg_to_dxf(dwg_path: str,
               prefer: str = "auto",
               dxf_version: str = "ACAD2013") -> str:
    """
    DWG→DXF转换（自动选择可用工具）

    优先调用 AutoCAD accoreconsole（转换质量最高），降级到 ODA / LibreDWG。

    Args:
        dwg_path: DWG文件路径
        prefer: 'auto' | 'autocad' | 'oda' | 'libredwg'
            auto（默认）: 优先 AutoCAD，自动降级
            autocad: 只用 accoreconsole，不可用则报错
            oda: 只用 ODA File Converter
            libredwg: 只用 LibreDWG
        dxf_version: ODA使用的DXF版本（默认ACAD2013，accoreconsole忽略此参数）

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
        if prefer == "autocad":
            return convert_with_accoreconsole(dwg_path, tmpdir)
        if prefer == "oda":
            return convert_with_oda(dwg_path, tmpdir,
                                   dxf_version=dxf_version)
        if prefer == "libredwg":
            return convert_with_libredwg(dwg_path, tmpdir)

        # auto: 先试 AutoCAD accoreconsole，再试 ODA，再试 LibreDWG
        try:
            return convert_with_accoreconsole(dwg_path, tmpdir)
        except DWGConvertError:
            pass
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
            "未找到可用的DWG转换工具。请安装 AutoCAD（accoreconsole）、"
            "ODA File Converter 或 LibreDWG (dwg2dxf)，或将可执行文件"
            "放入 project/tools/ 目录。",
            source_file=dwg_path,
        )
    except DWGConvertError:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
