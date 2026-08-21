# -*- coding: utf-8 -*-
"""Create small, georeferenced local context images for a CAD2GIS project.

OpenStreetMap is downloaded through the OSM data API for the tiny project
extent and rendered locally.  This deliberately does *not* pre-seed or scrape
the public raster tile service.  Satellite context uses Esri World Imagery's
documented export endpoint.  The resulting PNG + world-file pairs make QGIS
pan/zoom independent of remote tile latency.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import io
import json
import math
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import requests
from PIL import Image
from pyproj import CRS


USER_AGENT = "CAD2GIS-Fusion/7.0 (local engineering basemap cache)"


def _business_extent(gpkg: Path) -> tuple[float, float, float, float]:
    layers = gpd.list_layers(gpkg)["name"].tolist()
    frames = []
    for name in ("BOITE", "PTECH", "SITE", "IMB", "CABLE", "INFRASTRUCTURE"):
        if name not in layers:
            continue
        frame = gpd.read_file(gpkg, layer=name)
        if frame.empty or frame.crs is None:
            continue
        frames.append(frame.to_crs(4326))
    if not frames:
        raise RuntimeError("No georeferenced business geometry is available")
    xmin = min(frame.total_bounds[0] for frame in frames)
    ymin = min(frame.total_bounds[1] for frame in frames)
    xmax = max(frame.total_bounds[2] for frame in frames)
    ymax = max(frame.total_bounds[3] for frame in frames)
    width = max(xmax - xmin, 0.0002)
    height = max(ymax - ymin, 0.0002)
    # Context around the operational extent, but keep OSM API requests small.
    # A few hundred metres of context are necessary to recognise the site in
    # a city map.  The previous 15 m minimum produced an almost blank OSM image
    # around compact Morocco plans and made the layer toggle appear ineffective.
    pad_x = max(width * 0.18, 0.0015)
    pad_y = max(height * 0.18, 0.0015)
    return xmin - pad_x, ymin - pad_y, xmax + pad_x, ymax + pad_y


def _write_sidecars(image: Path, bbox: tuple[float, float, float, float], size: tuple[int, int]) -> None:
    xmin, ymin, xmax, ymax = bbox
    width, height = size
    pixel_x = (xmax - xmin) / width
    pixel_y = (ymax - ymin) / height
    # World files store the centre of the upper-left pixel.
    image.with_suffix(".pgw").write_text(
        "\n".join([
            f"{pixel_x:.15f}", "0.0", "0.0", f"{-pixel_y:.15f}",
            f"{xmin + pixel_x / 2:.15f}", f"{ymax - pixel_y / 2:.15f}",
        ]) + "\n",
        encoding="ascii",
    )
    image.with_suffix(".prj").write_text(CRS.from_epsg(4326).to_wkt(), encoding="utf-8")


def _find_gdal_tool(name: str) -> Path | None:
    """Find GDAL shipped with QGIS without tying the project to one install."""
    executable = f"{name}.exe" if os.name == "nt" else name
    discovered = shutil.which(executable) or shutil.which(name)
    if discovered:
        return Path(discovered)
    candidates: list[Path] = []
    for variable in ("QGIS_PREFIX_PATH", "OSGEO4W_ROOT"):
        value = os.environ.get(variable)
        if value:
            root = Path(value)
            candidates.extend((root / "bin" / executable, root / executable))
    if os.name == "nt":
        for drive in ("C:/", "D:/"):
            root = Path(drive)
            candidates.extend(root.glob(f"QGIS */bin/{executable}"))
            candidates.extend(root.glob(f"Program Files/QGIS */bin/{executable}"))
    return next((path for path in candidates if path.exists()), None)


def _write_geotiff(
    image: Path,
    bbox: tuple[float, float, float, float],
) -> Path | None:
    """Embed CRS/geotransform and build overviews for instant QGIS zooming.

    A PNG world file carries pixel placement but not a reliably portable CRS;
    some GDAL/QGIS builds consequently load it as an unreferenced valid raster.
    GeoTIFF makes both facts intrinsic and its pyramids avoid a full 3k image
    resample after every map-scale change.
    """
    translate = _find_gdal_tool("gdal_translate")
    addo = _find_gdal_tool("gdaladdo")
    if translate is None:
        return None
    xmin, ymin, xmax, ymax = bbox
    target = image.with_suffix(".tif")
    subprocess.run(
        [
            str(translate), "-q", "-of", "GTiff", "-a_srs", "EPSG:4326",
            "-a_ullr", str(xmin), str(ymax), str(xmax), str(ymin),
            "-co", "TILED=YES", "-co", "COMPRESS=DEFLATE",
            "-co", "PREDICTOR=2", "-co", "BIGTIFF=IF_SAFER",
            str(image), str(target),
        ],
        check=True,
    )
    if addo is not None:
        subprocess.run(
            [
                str(addo), "-q", "-r", "average", "--config",
                "COMPRESS_OVERVIEW", "DEFLATE", str(target),
                "2", "4", "8", "16", "32", "64",
            ],
            check=True,
        )
    return target


def _render_osm(xml_data: bytes, output: Path, bbox: tuple[float, float, float, float], pixels: int) -> dict:
    root = ET.fromstring(xml_data)
    nodes = {
        node.attrib["id"]: (float(node.attrib["lon"]), float(node.attrib["lat"]))
        for node in root.findall("node")
    }
    ways = []
    for way in root.findall("way"):
        coords = [nodes[nd.attrib["ref"]] for nd in way.findall("nd") if nd.attrib["ref"] in nodes]
        tags = {tag.attrib["k"]: tag.attrib["v"] for tag in way.findall("tag")}
        if len(coords) >= 2:
            ways.append((coords, tags))

    xmin, ymin, xmax, ymax = bbox
    aspect = max((xmax - xmin) / max(ymax - ymin, 1e-9), 0.25)
    width = pixels
    height = max(512, round(pixels / aspect))
    dpi = 100
    fig, ax = plt.subplots(figsize=(width / dpi, height / dpi), dpi=dpi)
    ax.set_facecolor("#F3F1EC")
    fig.patch.set_facecolor("#F3F1EC")

    # Draw polygons first, then paths.  This intentionally stays restrained:
    # business symbology and labels must remain visually dominant.
    for coords, tags in ways:
        if coords[0] != coords[-1]:
            continue
        xs, ys = zip(*coords)
        if "building" in tags:
            ax.fill(xs, ys, color="#DDD7D0", edgecolor="#C7BEB5", linewidth=0.45, zorder=1)
        elif tags.get("landuse") in {"grass", "recreation_ground", "village_green"} or "leisure" in tags:
            ax.fill(xs, ys, color="#DCE8D4", edgecolor="#C9D9C0", linewidth=0.35, zorder=0)
        elif tags.get("natural") == "water" or tags.get("waterway") == "riverbank":
            ax.fill(xs, ys, color="#C9E4F2", edgecolor="#A8D0E5", linewidth=0.35, zorder=0)

    road_widths = {
        "motorway": 4.4, "trunk": 4.0, "primary": 3.6, "secondary": 3.1,
        "tertiary": 2.7, "residential": 2.2, "service": 1.45,
        "unclassified": 1.7, "footway": 0.8, "path": 0.7,
    }
    for coords, tags in ways:
        xs, ys = zip(*coords)
        highway = tags.get("highway")
        if highway:
            line_width = road_widths.get(highway, 1.2)
            ax.plot(xs, ys, color="#C6C2BC", linewidth=line_width + 1.0, zorder=2, solid_capstyle="round")
            ax.plot(xs, ys, color="#FFFFFF", linewidth=line_width, zorder=3, solid_capstyle="round")
        elif "railway" in tags:
            ax.plot(xs, ys, color="#AAA5A0", linewidth=1.0, zorder=2)
        elif "waterway" in tags:
            ax.plot(xs, ys, color="#9CCFE8", linewidth=1.1, zorder=2)

    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    fig.subplots_adjust(0, 0, 1, 1)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi, facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    actual_size = Image.open(output).size
    _write_sidecars(output, bbox, actual_size)
    geotiff = _write_geotiff(output, bbox)
    return {
        "nodes": len(nodes), "ways": len(ways), "pixels": list(actual_size),
        "qgis_raster": geotiff.name if geotiff else output.name,
    }


def _cache_osm(output: Path, bbox: tuple[float, float, float, float], pixels: int) -> dict:
    url = "https://api.openstreetmap.org/api/0.6/map"
    response = requests.get(
        url,
        params={"bbox": ",".join(f"{value:.8f}" for value in bbox)},
        headers={"User-Agent": USER_AGENT},
        timeout=45,
    )
    response.raise_for_status()
    result = _render_osm(response.content, output, bbox, pixels)
    result.update({"source": response.url, "attribution": "© OpenStreetMap contributors"})
    return result


def _cache_satellite(output: Path, bbox: tuple[float, float, float, float], pixels: int) -> dict:
    # The public export endpoint caps a single response by byte size even
    # though the service metadata advertises a larger pixel dimension.  Build
    # one georeferenced high-resolution image from 512 px exports instead.
    tile_size = 512
    grid = max(1, math.ceil(pixels / tile_size))
    url = "https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
    xmin, ymin, xmax, ymax = bbox
    dx = (xmax - xmin) / grid
    dy = (ymax - ymin) / grid

    def fetch(col: int, row: int) -> tuple[int, int, Image.Image]:
        tile_bbox = (
            xmin + col * dx,
            ymax - (row + 1) * dy,
            xmin + (col + 1) * dx,
            ymax - row * dy,
        )
        last_error: Exception | None = None
        # World Imagery occasionally rejects a dense 512 px export with an
        # ArcGIS "bytes" error. Retry at a smaller response size and resample
        # into the fixed mosaic cell instead of leaving a blank tile.
        for request_size in (512, 384, 256):
            for attempt in range(3):
                try:
                    response = requests.get(
                        url,
                        params={
                            "bbox": ",".join(f"{value:.10f}" for value in tile_bbox),
                            "bboxSR": "4326", "imageSR": "4326",
                            "size": f"{request_size},{request_size}",
                            "format": "jpg", "transparent": "false", "f": "image",
                        },
                        headers={"User-Agent": USER_AGENT},
                        timeout=45,
                    )
                    response.raise_for_status()
                    tile = Image.open(io.BytesIO(response.content)).convert("RGB")
                    if tile.size != (tile_size, tile_size):
                        tile = tile.resize((tile_size, tile_size), Image.Resampling.LANCZOS)
                    return col, row, tile
                except (requests.RequestException, OSError) as exc:
                    last_error = exc
                    time.sleep(0.25 * (attempt + 1))
        raise RuntimeError(f"Satellite tile {col},{row} failed") from last_error

    image = Image.new("RGB", (grid * tile_size, grid * tile_size))
    with ThreadPoolExecutor(max_workers=min(4, grid * grid)) as executor:
        futures = [executor.submit(fetch, col, row) for row in range(grid) for col in range(grid)]
        for future in as_completed(futures):
            col, row, tile = future.result()
            image.paste(tile, (col * tile_size, row * tile_size))
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG", optimize=True)
    _write_sidecars(output, bbox, image.size)
    geotiff = _write_geotiff(output, bbox)
    return {
        "source": url,
        "attribution": "Esri, Maxar, Earthstar Geographics, and the GIS User Community",
        "pixels": list(image.size), "tile_grid": [grid, grid],
        "qgis_raster": geotiff.name if geotiff else output.name,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("gpkg", type=Path)
    parser.add_argument("output", type=Path, help="Output cache directory")
    parser.add_argument("--pixels", type=int, default=3072)
    args = parser.parse_args()
    bbox = _business_extent(args.gpkg.resolve())
    args.output.mkdir(parents=True, exist_ok=True)
    report = {
        "bbox_wgs84": list(bbox),
        "osm": _cache_osm(args.output / "openstreetmap_local.png", bbox, args.pixels),
        "satellite": _cache_satellite(args.output / "satellite_imagery_local.png", bbox, args.pixels),
    }
    (args.output / "basemap_cache.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
