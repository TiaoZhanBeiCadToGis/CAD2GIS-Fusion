"""Allowlisted, portable QGIS gallery. No user supplied paths or shell commands."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent
ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,63}$")


def project_path(item: dict) -> Path:
    root = (PROJECT_ROOT / "data/gallery").resolve()
    path = (PROJECT_ROOT / item["project_path"]).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != ".qgz":
        raise ValueError("Gallery project is outside its managed data directory")
    return path


def package_path(item: dict) -> Path:
    for media in (REPO_ROOT / "web/dist/media/gallery", REPO_ROOT / "web/public/media/gallery"):
        path = media / f"{item['id']}.zip"
        if path.is_file():
            return path
    return REPO_ROOT / "web/public/media/gallery" / f"{item['id']}.zip"


def load_catalog() -> dict:
    document = json.loads((PROJECT_ROOT / "config/deliverable_gallery.json").read_text(encoding="utf-8"))
    seen = set()
    for item in document["items"]:
        identifier = item["id"]
        if not ID_PATTERN.fullmatch(identifier) or identifier in seen:
            raise ValueError("Invalid or repeated gallery identifier")
        seen.add(identifier)
        project_path(item)
    return document


def find_item(identifier: str) -> dict:
    if not ID_PATTERN.fullmatch(identifier):
        raise KeyError(identifier)
    return next((item for item in load_catalog()["items"] if item["id"] == identifier), None) or _missing(identifier)


def _missing(identifier: str):
    raise KeyError(identifier)


def public_item(item: dict) -> dict:
    # Keep build inputs and absolute paths out of HTTP responses.
    public = {key: value for key, value in item.items() if key not in {"project_path", "source_project", "extras"}}
    public.update(available=project_path(item).is_file(),
                  download_available=package_path(item).is_file(),
                  preview_url=f"/media/gallery/{item['id']}.png",
                  download_url=f"/media/gallery/{item['id']}.zip",
                  open_url=f"/api/gallery/{item['id']}/open")
    return public


def qgis_executable() -> Path | None:
    candidates = []
    configured = os.environ.get("FIBERWEAVE_QGIS_EXE")
    if configured:
        candidates.append(Path(configured))
    if os.name == "nt":
        for root in (Path("D:/"), Path(os.environ.get("ProgramFiles", "C:/Program Files")),
                     Path("C:/OSGeo4W"), Path("C:/OSGeo4W64")):
            if root.exists():
                candidates.extend(root.glob("QGIS*/bin/qgis*-bin.exe"))
                if root.name.startswith("OSGeo"):
                    candidates.extend(root.glob("bin/qgis*-bin.exe"))
    else:
        found = shutil.which("qgis")
        if found:
            candidates.append(Path(found))
    return next((p.resolve() for p in candidates if p.is_file()
                 and p.name.lower() in {"qgis-ltr-bin.exe", "qgis-bin.exe", "qgis"}), None)


def desktop_capability(local_request: bool = True) -> dict:
    available = local_request and qgis_executable() is not None
    return {"available": available, "reason": "" if available else (
        "Open the locally running FiberWeave website to launch QGIS." if not local_request
        else "QGIS was not found on this computer. Download the complete project and open it in QGIS.")}


def is_loopback(host: str | None) -> bool:
    if host and host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def launch_project(item: dict) -> int:
    path = project_path(item)
    if not path.is_file():
        raise FileNotFoundError("The portable gallery project is missing. Reinstall the complete web package.")
    executable = qgis_executable()
    if executable is None:
        raise RuntimeError("QGIS was not found on this computer.")
    env = os.environ.copy()
    # The Windows QGIS distribution provides the same environment for its launcher.
    environment_file = executable.with_suffix(".env")
    allowed = {"PATH", "GDAL_DATA", "GDAL_DRIVER_PATH", "GDAL_FILENAME_IS_UTF8", "PDAL_DRIVER_PATH",
               "GISBASE", "GRASS_PROJSHARE", "GRASS_PYTHON", "PROJ_DATA", "PROJ_LIB", "PYTHONHOME",
               "PYTHONPATH", "QGIS_PREFIX_PATH", "QT_PLUGIN_PATH", "VSI_CACHE", "VSI_CACHE_SIZE"}
    if environment_file.is_file():
        for line in environment_file.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key in allowed:
                env[key] = value
    process = subprocess.Popen([str(executable), "--project", str(path)],
                               cwd=str(path.parent), env=env, shell=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return process.pid


def local_browser_request(request) -> bool:
    """Check actual peer, Host and Origin; forwarded headers cannot grant access."""
    if not request.client or not is_loopback(request.client.host) or not is_loopback(request.url.hostname):
        return False
    origin = request.headers.get("origin")
    if origin:
        try:
            parsed = urlsplit(origin)
            if (parsed.scheme not in {"http", "https"} or not is_loopback(parsed.hostname)
                    or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
                return False
        except ValueError:
            return False
    return request.headers.get("sec-fetch-site") != "cross-site"
