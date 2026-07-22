"""DWG→DXF conversion via AutoCAD accoreconsole (primary) or ODA / LibreDWG (fallback).

This module is a preprocessing step: when the CLI receives a ``.dwg`` file it
calls :class:`DWGConverter` to produce a temporary ``.dxf`` which then enters
the normal :class:`~cad2gis.ingest.reader.CADReader` pipeline.  The reader
itself is unchanged and still only accepts DXF.

AutoCAD conversion uses ``accoreconsole.exe`` (the headless AutoCAD engine)
rather than COM Automation.  COM ``Dispatch`` triggers a fatal
``RPC_E_CALL_REJECTED`` (0x80010001) process crash that cannot be caught by
Python ``try/except``; accoreconsole avoids COM entirely while still using the
same AutoCAD engine, satisfying the "调用 AutoCAD 组件" requirement.
"""

from __future__ import annotations

import os
import shutil
import string
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cad2gis.contracts import ConversionRecord
from cad2gis.settings import DWGSettings
from cad2gis.utils import sha256_file


class DWGConverter:
    """Convert DWG to DXF, preferring AutoCAD accoreconsole and falling back to ODA / LibreDWG."""

    def __init__(self, settings: DWGSettings) -> None:
        self.settings = settings

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------
    def detect(self) -> str | None:
        """Return the best available converter id or ``None``.

        Returns one of ``'autocad'``, ``'oda'``, ``'libredwg'``.
        """
        pref = self.settings.converter_preference
        if pref == "autocad":
            return "autocad" if (self._find_accoreconsole() or self._find_autocad()) else None
        if pref == "oda":
            return "oda" if self._find_oda() else None
        if pref == "libredwg":
            return "libredwg" if self._find_libredwg() else None
        # auto – try each in priority order
        if self._find_accoreconsole() or self._find_autocad():
            return "autocad"
        if self._find_oda():
            return "oda"
        if self._find_libredwg():
            return "libredwg"
        return None

    def _find_autocad(self) -> str | None:
        """Check whether the AutoCAD COM server is registered (without launching it)."""
        try:
            import winreg
        except ImportError:
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, self.settings.autocad_progid):
                return self.settings.autocad_progid
        except OSError:
            return None

    def _find_accoreconsole(self) -> str | None:
        """Locate AutoCAD's headless ``accoreconsole.exe`` for DWG→DXF conversion."""
        # 1. Explicit environment variable override.
        env_path = os.environ.get("ACCORECONSOLE")
        if env_path and Path(env_path).is_file():
            return env_path
        # 2. PATH lookup.
        found = shutil.which("accoreconsole") or shutil.which("accoreconsole.exe")
        if found:
            return found
        if os.name != "nt":
            return None
        # 3. Registry: Autodesk\AutoCAD\<ver>\<lang>\AcadLocation / OEUPILocation.
        reg_path = self._find_accoreconsole_via_autodesk_registry()
        if reg_path:
            return reg_path
        # 4. Registry: COM CLSID LocalServer32 → parent directory.
        com_path = self._find_accoreconsole_via_com_clsid()
        if com_path:
            return com_path
        # 5. Brute-force: scan all drive roots for Autodesk\AutoCAD *\accoreconsole.exe.
        return self._find_accoreconsole_via_drive_scan()

    def _find_accoreconsole_via_autodesk_registry(self) -> str | None:
        try:
            import winreg
        except ImportError:
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Autodesk\AutoCAD") as key:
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
                                exe = self._accore_from_langkey(vkey, lang)
                                if exe:
                                    return exe
                    except OSError:
                        pass
        except OSError:
            pass
        return None

    @staticmethod
    def _accore_from_langkey(vkey: Any, lang: str) -> str | None:
        """Given an opened registry version-key, try to locate accoreconsole under *lang*."""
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
                            exe = Path(loc) / "accoreconsole.exe"
                            if exe.is_file():
                                return str(exe)
                    except OSError:
                        pass
                # OEUPILocation is typically <install_dir>/ACAOE — go one level up.
                try:
                    upi_loc, _ = winreg.QueryValueEx(lkey, "OEUPILocation")
                    if upi_loc:
                        install_dir = Path(upi_loc).parent
                        exe = install_dir / "accoreconsole.exe"
                        if exe.is_file():
                            return str(exe)
                except OSError:
                    pass
        except OSError:
            pass
        return None

    def _find_accoreconsole_via_com_clsid(self) -> str | None:
        """Derive accoreconsole path from the AutoCAD COM LocalServer32 registration."""
        try:
            import winreg
        except ImportError:
            return None
        try:
            with winreg.OpenKey(
                winreg.HKEY_CLASSES_ROOT, f"{self.settings.autocad_progid}\\CLSID"
            ) as key:
                clsid, _ = winreg.QueryValueEx(key, "")
            with winreg.OpenKey(
                winreg.HKEY_CLASSES_ROOT, f"CLSID\\{clsid}\\LocalServer32"
            ) as key:
                server_path, _ = winreg.QueryValueEx(key, "")
            # LocalServer32 may contain quotes or flags; extract the exe path.
            server_path = server_path.strip().strip('"')
            # Handle possible command-line args after the exe path.
            if " " in server_path:
                server_path = server_path.split(" ", 1)[0]
            install_dir = Path(server_path).parent
            exe = install_dir / "accoreconsole.exe"
            if exe.is_file():
                return str(exe)
        except OSError:
            pass
        return None

    @staticmethod
    def _find_accoreconsole_via_drive_scan() -> str | None:
        """Scan all available drive roots for Autodesk\\AutoCAD *\\accoreconsole.exe."""
        for letter in string.ascii_uppercase:
            drive_root = Path(f"{letter}:/")
            if not drive_root.is_dir():
                continue
            autodesk_dir = drive_root / "Autodesk"
            if not autodesk_dir.is_dir():
                continue
            for entry in autodesk_dir.iterdir():
                if not entry.is_dir() or not entry.name.lower().startswith("autocad"):
                    continue
                exe = entry / "accoreconsole.exe"
                if exe.is_file():
                    return str(exe)
        return None

    def _find_oda(self) -> str | None:
        """Locate the ODA File Converter executable."""
        if self.settings.oda_path and Path(self.settings.oda_path).is_file():
            return self.settings.oda_path
        oda_env = os.environ.get("ODA_CONVERTER")
        if oda_env and Path(oda_env).is_file():
            return oda_env
        for name in ("ODAFileConverter.exe", "ODAFileConverter_x64.exe", "ODAFileConverter"):
            found = shutil.which(name)
            if found:
                return found
        if os.name == "nt":
            for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
                if not base:
                    continue
                for vendor_dir in ("ODA", "Open Design Alliance"):
                    root = Path(base) / vendor_dir
                    if root.is_dir():
                        for exe in root.rglob("ODAFileConverter*.exe"):
                            return str(exe)
        return None

    def _find_libredwg(self) -> str | None:
        """Locate the LibreDWG ``dwg2dxf`` executable."""
        for name in ("dwg2dxf", "dwg2dxf.exe"):
            found = shutil.which(name)
            if found:
                return found
        return None

    # ------------------------------------------------------------------
    # Conversion
    # ------------------------------------------------------------------
    def convert(self, dwg_path: Path, output_dir: Path) -> ConversionRecord:
        """Convert *dwg_path* to DXF inside *output_dir* and return a record."""
        if not dwg_path.is_file():
            raise FileNotFoundError(f"DWG file not found: {dwg_path}")

        converter = self.detect()
        if converter is None:
            raise RuntimeError(
                "No DWG converter available. Install AutoCAD or ODA File Converter, "
                "or set converter_preference explicitly."
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        source_sha = sha256_file(dwg_path)
        start = time.monotonic()
        warnings: list[str] = []

        if converter == "autocad":
            return self._convert_with_autocad(dwg_path, output_dir, source_sha, start, warnings)
        if converter == "oda":
            return self._convert_with_oda(dwg_path, output_dir, source_sha, start, warnings)
        return self._convert_with_libredwg(dwg_path, output_dir, source_sha, start, warnings)

    def _convert_with_autocad(
        self,
        dwg_path: Path,
        output_dir: Path,
        source_sha: str,
        start: float,
        warnings: list[str],
    ) -> ConversionRecord:
        """Convert via AutoCAD ``accoreconsole.exe`` (headless, no COM)."""
        exe = self._find_accoreconsole()
        if not exe:
            raise RuntimeError(
                "AutoCAD accoreconsole.exe not found. "
                "Set ACCORECONSOLE env var or reinstall AutoCAD."
            )

        dxf_path = output_dir / (dwg_path.stem + ".dxf")
        script_path = output_dir / (dwg_path.stem + "_dxfout.scr")
        # AutoCAD script: DXFOUT with forward-slash path and 16-digit precision.
        dxf_path_str = str(dxf_path.resolve()).replace("\\", "/")
        script_path.write_text(f'DXFOUT\n"{dxf_path_str}"\n16\n', encoding="ascii")

        try:
            cmd = [
                exe,
                "/i", str(dwg_path.resolve()),
                "/s", str(script_path.resolve()),
                "/l", "en-US",
            ]
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                timeout=300,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("accoreconsole conversion timed out after 300 s.")
        finally:
            try:
                script_path.unlink()
            except OSError:
                pass

        if not dxf_path.is_file():
            tail = (result.stdout or "")[-2000:]
            raise RuntimeError(
                f"accoreconsole conversion finished but no DXF was produced.\n"
                f"Exit code: {result.returncode}\nOutput:\n{tail}"
            )

        converter_version = self._get_autocad_version()
        return self._build_record(
            dwg_path, dxf_path, "AutoCAD accoreconsole", converter_version,
            source_sha, start, warnings,
        )

    def _convert_with_oda(
        self,
        dwg_path: Path,
        output_dir: Path,
        source_sha: str,
        start: float,
        warnings: list[str],
    ) -> ConversionRecord:
        exe = self._find_oda()
        if not exe:
            raise RuntimeError("ODA File Converter not found.")

        in_folder = str(dwg_path.parent.resolve())
        out_folder = str(output_dir.resolve())
        cmd = [
            exe, in_folder, out_folder, "*",
            self.settings.dxf_version, "DXF", "0",
            str(dwg_path.resolve()),
        ]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"ODA converter failed (code {result.returncode}).\n{result.stdout}")

        dxf_path = output_dir / (dwg_path.stem + ".dxf")
        if not dxf_path.is_file():
            for found in output_dir.rglob("*.dxf"):
                if found.stem.lower() == dwg_path.stem.lower():
                    shutil.move(str(found), str(dxf_path))
                    break
            else:
                dxfs = list(output_dir.rglob("*.dxf"))
                if dxfs:
                    shutil.move(str(dxfs[0]), str(dxf_path))
                else:
                    raise RuntimeError("ODA conversion finished but no DXF was produced.")

        converter_version: str | None = None
        try:
            ver = subprocess.run(
                [exe, "--version"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10,
            )
            converter_version = ver.stdout.strip() or None
        except Exception:
            pass

        return self._build_record(
            dwg_path, dxf_path, "ODA File Converter", converter_version, source_sha, start, warnings
        )

    def _convert_with_libredwg(
        self,
        dwg_path: Path,
        output_dir: Path,
        source_sha: str,
        start: float,
        warnings: list[str],
    ) -> ConversionRecord:
        exe = self._find_libredwg()
        if not exe:
            raise RuntimeError("LibreDWG dwg2dxf not found.")

        dxf_path = output_dir / (dwg_path.stem + ".dxf")
        cmd = [exe, "-o", str(dxf_path), str(dwg_path.resolve())]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if result.returncode != 0 or not dxf_path.is_file():
            raise RuntimeError(f"dwg2dxf failed (code {result.returncode}).\n{result.stdout}")

        return self._build_record(
            dwg_path, dxf_path, "LibreDWG", None, source_sha, start, warnings
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _get_autocad_version(self) -> str | None:
        """Read AutoCAD product version from the registry."""
        try:
            import winreg
        except ImportError:
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Autodesk\AutoCAD") as key:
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
                                try:
                                    with winreg.OpenKey(vkey, lang) as lkey:
                                        prod_ver, _ = winreg.QueryValueEx(lkey, "CoreProductVersion")
                                        try:
                                            upi, _ = winreg.QueryValueEx(lkey, "UPIRELEASE")
                                            return f"AutoCAD {upi} ({prod_ver})"
                                        except OSError:
                                            return f"AutoCAD {ver} ({prod_ver})"
                                except OSError:
                                    pass
                    except OSError:
                        pass
        except OSError:
            pass
        return None

    @staticmethod
    def _detect_dxf_version(dxf_path: Path) -> str:
        """Read the ``$ACADVER`` / dxfversion from the converted DXF file."""
        if not dxf_path.is_file():
            return "unknown"
        try:
            import ezdxf

            doc = ezdxf.readfile(str(dxf_path))
            return doc.dxfversion or "unknown"
        except Exception:
            return "unknown"

    def _build_record(
        self,
        dwg_path: Path,
        dxf_path: Path,
        converter_name: str,
        converter_version: str | None,
        source_sha: str,
        start: float,
        warnings: list[str],
    ) -> ConversionRecord:
        converted_sha = sha256_file(dxf_path) if dxf_path.is_file() else None
        actual_dxf_version = self._detect_dxf_version(dxf_path)
        return ConversionRecord(
            source_file=str(dwg_path),
            converted_file=str(dxf_path),
            converter_name=converter_name,
            converter_version=converter_version,
            dxf_version=actual_dxf_version,
            source_sha256=source_sha,
            converted_sha256=converted_sha,
            converted_at=datetime.now(timezone.utc).isoformat(),
            duration_seconds=round(time.monotonic() - start, 3),
            warnings=warnings,
        )
