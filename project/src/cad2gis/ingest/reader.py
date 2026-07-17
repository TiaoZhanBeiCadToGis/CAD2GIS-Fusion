"""DXF reader and explicit DWG hand-off boundary."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import ezdxf
from ezdxf import path as ezdxf_path

from cad2gis.contracts import CADPrimitive, SourceRef
from cad2gis.settings import AppSettings
from cad2gis.utils import sha256_file


class CADReader:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.entity_counts: dict[str, int] = {}
        self.unsupported_entity_counts: dict[str, int] = {}

    def read(self, input_file: Path) -> list[CADPrimitive]:
        suffix = input_file.suffix.lower()
        if suffix == ".dwg":
            raise ValueError(
                "DWG 必须先通过 QGIS/ODA 等已批准工具转换为 DXF；"
                "请把转换后的 DXF 作为输入，并在报告中保留转换日志。"
            )
        if suffix != ".dxf":
            raise ValueError(f"仅支持 DXF 输入，收到: {input_file.suffix}")
        try:
            document = ezdxf.readfile(input_file)
        except (IOError, ezdxf.DXFStructureError) as error:
            raise ValueError(f"无法读取 DXF: {input_file}") from error
        digest = sha256_file(input_file)
        entity_counts: Counter[str] = Counter()
        unsupported_counts: Counter[str] = Counter()
        primitives = list(
            self._iter_entities(document.modelspace(), input_file, digest, entity_counts, unsupported_counts)
        )
        self.entity_counts = dict(sorted(entity_counts.items()))
        self.unsupported_entity_counts = dict(sorted(unsupported_counts.items()))
        return primitives

    def _iter_entities(
        self,
        modelspace: Iterable[Any],
        path: Path,
        digest: str,
        entity_counts: Counter[str],
        unsupported_counts: Counter[str],
    ) -> Iterable[CADPrimitive]:
        for entity in modelspace:
            entity_type = entity.dxftype()
            entity_counts[entity_type] += 1
            primitive = self._to_primitive(entity, path, digest)
            if primitive is not None:
                yield primitive
            else:
                unsupported_counts[entity_type] += 1

    def _to_primitive(self, entity: Any, path: Path, digest: str) -> CADPrimitive | None:
        entity_type = entity.dxftype()
        dxf = entity.dxf
        source = SourceRef(str(path), None, str(getattr(dxf, "handle", "")), digest)
        layer = str(getattr(dxf, "layer", "0"))
        raw: dict[str, Any] = {"closed": bool(getattr(entity, "closed", False))}
        geometry: dict[str, Any] | None = None
        text: str | None = None
        block_name: str | None = None

        if entity_type == "POINT":
            geometry = _point(dxf.location)
        elif entity_type == "LINE":
            geometry = _line([dxf.start, dxf.end])
        elif entity_type == "LWPOLYLINE":
            geometry = _curve_line(entity, self.settings.ingest.curve_flattening_distance)
            raw["closed"] = bool(entity.closed)
        elif entity_type == "POLYLINE":
            geometry = _curve_line(entity, self.settings.ingest.curve_flattening_distance)
            raw["closed"] = bool(entity.is_closed)
        elif entity_type == "INSERT":
            geometry = _point(dxf.insert)
            block_name = str(dxf.name)
            raw["attributes"] = {attribute.dxf.tag: attribute.dxf.text for attribute in entity.attribs}
            raw["rotation"] = float(getattr(dxf, "rotation", 0.0))
            raw["scale"] = [
                float(getattr(dxf, "xscale", 1.0)),
                float(getattr(dxf, "yscale", 1.0)),
                float(getattr(dxf, "zscale", 1.0)),
            ]
        elif entity_type == "TEXT":
            geometry = _point(dxf.insert)
            text = str(dxf.text)
        elif entity_type == "MTEXT":
            geometry = _point(dxf.insert)
            text = str(entity.plain_text())
        elif entity_type == "CIRCLE":
            geometry = _curve_line(entity, self.settings.ingest.curve_flattening_distance)
            raw["closed"] = True
        elif entity_type == "ARC":
            geometry = _curve_line(entity, self.settings.ingest.curve_flattening_distance)
        elif entity_type in {"ELLIPSE", "SPLINE"}:
            geometry = _curve_line(entity, self.settings.ingest.curve_flattening_distance)
            coordinates = geometry.get("coordinates", []) if geometry else []
            raw["closed"] = bool(coordinates and coordinates[0] == coordinates[-1])
        elif entity_type in {"3DFACE", "SOLID", "TRACE"}:
            geometry = _face_polygon(entity)
            raw["closed"] = True
        else:
            return None
        if geometry is None:
            return None
        return CADPrimitive(source, entity_type, layer, geometry, block_name, text, raw)


def _point(value: Any) -> dict[str, Any]:
    return {"type": "Point", "coordinates": [float(value[0]), float(value[1])]}


def _line(values: Iterable[Any]) -> dict[str, Any] | None:
    coordinates = [[float(value[0]), float(value[1])] for value in values]
    return {"type": "LineString", "coordinates": coordinates} if len(coordinates) >= 2 else None


def _curve_line(entity: Any, flattening_distance: float) -> dict[str, Any] | None:
    """Flatten supported ezdxf paths while preserving polyline bulges and true curves."""
    try:
        curve = ezdxf_path.make_path(entity)
        return _line(curve.flattening(distance=max(flattening_distance, 1e-6)))
    except (AttributeError, TypeError, ValueError, ezdxf.DXFError):
        entity_type = entity.dxftype()
        if entity_type == "LWPOLYLINE":
            return _line(entity.get_points("xy"))
        if entity_type == "POLYLINE":
            return _line(entity.points())
        if entity_type == "CIRCLE":
            return _line(_circle_points(entity.dxf.center, float(entity.dxf.radius)))
        if entity_type == "ARC":
            return _line(
                _arc_points(
                    entity.dxf.center,
                    float(entity.dxf.radius),
                    float(entity.dxf.start_angle),
                    float(entity.dxf.end_angle),
                )
            )
        return None


def _face_polygon(entity: Any) -> dict[str, Any] | None:
    vertices: list[list[float]] = []
    for name in ("vtx0", "vtx1", "vtx2", "vtx3"):
        value = getattr(entity.dxf, name, None)
        if value is None:
            continue
        point = [float(value[0]), float(value[1])]
        if not vertices or vertices[-1] != point:
            vertices.append(point)
    if len(vertices) < 3:
        return None
    if vertices[0] != vertices[-1]:
        vertices.append(vertices[0])
    return {"type": "Polygon", "coordinates": [vertices]}


def _circle_points(center: Any, radius: float, segments: int = 32) -> list[tuple[float, float]]:
    return [
        (float(center[0]) + radius * math.cos(2 * math.pi * index / segments), float(center[1]) + radius * math.sin(2 * math.pi * index / segments))
        for index in range(segments + 1)
    ]


def _arc_points(center: Any, radius: float, start: float, end: float, segments: int = 24) -> list[tuple[float, float]]:
    if end < start:
        end += 360
    return [
        (float(center[0]) + radius * math.cos(math.radians(start + (end - start) * index / segments)), float(center[1]) + radius * math.sin(math.radians(start + (end - start) * index / segments)))
        for index in range(segments + 1)
    ]
