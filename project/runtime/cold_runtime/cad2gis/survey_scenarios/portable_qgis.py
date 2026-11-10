from __future__ import annotations

import re
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.etree import ElementTree

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import ScenarioError


_DRIVE_PATH = re.compile(r"(?i)(?:^|[>\"'=\s])[a-z]:[\\/]")


def _fail(message: str, **context: object) -> ScenarioError:
    return ScenarioError("QGIS_TEMPLATE_UNSAFE", message, context=context)


def _business_datasource(source: str) -> str | None:
    plain = source.split("|", 1)[0].strip()
    if not plain.lower().endswith(".shp"):
        return None
    return plain


def _validate_datasource(source: str) -> str | None:
    raw = source.strip()
    path_part = raw.split("|", 1)[0].strip()
    windows_path = PureWindowsPath(path_part)
    posix_path = PurePosixPath(path_part.replace("\\", "/"))
    if (
        windows_path.is_absolute()
        or posix_path.is_absolute()
        or path_part.startswith("\\\\")
        or raw.lower().startswith("file:")
    ):
        raise _fail("QGIS datasource contains an absolute filesystem reference", datasource=source)
    plain = _business_datasource(source)
    if plain is None:
        return None
    windows = PureWindowsPath(plain)
    posix = PurePosixPath(plain.replace("\\", "/"))
    if (
        windows.is_absolute()
        or posix.is_absolute()
        or ".." in posix.parts
        or plain.startswith("\\\\")
        or not plain.startswith("./")
    ):
        raise _fail("business layer datasource must be a sibling relative path", datasource=source)
    filename = posix.name
    expected = {f"{layer}.shp" for layer in BUSINESS_LAYERS}
    if filename.upper() not in {item.upper() for item in expected}:
        raise _fail("QGIS template references an unknown Shapefile", datasource=source)
    return filename.upper()


def _read_qgz(source: Path) -> tuple[str, bytes, dict[str, bytes]]:
    if not source.is_file() or source.suffix.lower() != ".qgz":
        raise _fail("QGIS project template must be an existing QGZ", template=str(source))
    try:
        with zipfile.ZipFile(source, "r") as archive:
            qgs_names = [name for name in archive.namelist() if name.lower().endswith(".qgs")]
            if len(qgs_names) != 1:
                raise _fail("QGZ must contain exactly one QGS document", entries=qgs_names)
            qgs_name = qgs_names[0]
            raw_xml = archive.read(qgs_name)
            retained = {
                name: archive.read(name)
                for name in archive.namelist()
                if name != qgs_name and not name.endswith("/")
            }
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        raise _fail("QGIS project template cannot be read", template=str(source)) from exc
    return qgs_name, raw_xml, retained


def _validated_root(raw_xml: bytes, source: Path) -> ElementTree.Element:
    try:
        root = ElementTree.fromstring(raw_xml)
    except ElementTree.ParseError as exc:
        raise _fail("QGIS project XML is invalid", template=str(source)) from exc

    seen: set[str] = set()
    for element in root.iter("datasource"):
        if element.text is not None:
            filename = _validate_datasource(element.text)
            if filename is not None:
                seen.add(filename)
    if seen != {f"{layer}.SHP" for layer in BUSINESS_LAYERS}:
        raise _fail(
            "QGIS template must reference every business Shapefile exactly by sibling path",
            missing=sorted({f"{layer}.SHP" for layer in BUSINESS_LAYERS} - seen),
        )
    decoded = raw_xml.decode("utf-8", errors="replace")
    if _DRIVE_PATH.search(decoded) or "file:///" in decoded.lower():
        raise _fail("QGIS project contains an absolute filesystem reference")
    return root


def validate_portable_qgz(path: Path) -> None:
    source = Path(path)
    _, raw_xml, _ = _read_qgz(source)
    _validated_root(raw_xml, source)


def write_portable_qgz(template: Path, destination: Path, project_title: str) -> Path:
    """Copy a QGZ template while enforcing portable business datasources."""
    source = Path(template)
    target = Path(destination)
    if not project_title.strip():
        raise _fail("QGIS project title cannot be empty")
    _, raw_xml, retained = _read_qgz(source)
    root = _validated_root(raw_xml, source)

    root.set("projectname", project_title)
    title = root.find("title")
    if title is None:
        title = ElementTree.Element("title")
        root.insert(0, title)
    title.text = project_title
    rewritten = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{target.stem}.qgs", rewritten)
            for name, payload in retained.items():
                archive.writestr(name, payload)
    except OSError as exc:
        raise _fail("portable QGIS project cannot be written", destination=str(target)) from exc
    return target


__all__ = ["validate_portable_qgz", "write_portable_qgz"]
