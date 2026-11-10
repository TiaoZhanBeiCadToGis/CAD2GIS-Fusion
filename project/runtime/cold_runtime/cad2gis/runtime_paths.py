"""Host runtime discovery; machine-specific locations belong in environment/settings."""
import os
import shutil
from pathlib import Path


def find_qgis_python(explicit=None):
    candidates = [explicit, os.environ.get("CAD2GIS_QGIS_PYTHON"), os.environ.get("QGIS_PYTHON_BAT")]
    candidates += [shutil.which(name) for name in ("python-qgis-ltr.bat", "python-qgis.bat", "python-qgis")]
    if os.environ.get("OSGEO4W_ROOT"):
        candidates += [str(Path(os.environ["OSGEO4W_ROOT"]) / "bin" / name) for name in ("python-qgis-ltr.bat", "python-qgis.bat")]
    if os.name == "nt":
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for suffix in ("", "WOW6432Node\\"):
                try:
                    with winreg.OpenKey(hive, "SOFTWARE\\" + suffix + "Microsoft\\Windows\\CurrentVersion\\Uninstall") as parent:
                        for i in range(winreg.QueryInfoKey(parent)[0]):
                            try:
                                with winreg.OpenKey(parent, winreg.EnumKey(parent, i)) as key:
                                    name = str(winreg.QueryValueEx(key, "DisplayName")[0])
                                    if "QGIS" not in name.upper():
                                        continue
                                    folder = Path(winreg.QueryValueEx(key, "InstallLocation")[0])
                                    candidates += [str(folder / "bin" / n) for n in ("python-qgis-ltr.bat", "python-qgis.bat")]
                            except OSError:
                                continue
                except OSError:
                    pass
        # Portable/custom installs may not register an uninstall entry.
        # Enumerate existing drives, never a developer's fixed drive/version.
        import ctypes
        import string
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        roots = [Path(f"{letter}:/") for i, letter in enumerate(string.ascii_uppercase) if mask & (1 << i)]
        roots += [Path(os.environ[key]) for key in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(key)]
        for root in roots:
            for pattern in ("QGIS */bin/python-qgis*.bat", "Tools/QGIS */bin/python-qgis*.bat"):
                try:
                    candidates.extend(str(path) for path in sorted(root.glob(pattern), reverse=True))
                except OSError:
                    continue
    for value in candidates:
        if value and Path(value).is_file():
            return Path(value).resolve()
    raise FileNotFoundError("未检测到 QGIS Python；安装 QGIS 后将 QGIS_PYTHON_BAT 指向安装目录的 bin/python-qgis-ltr.bat")
