"""Refresh review presentation without changing frozen samples or business data."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cad2gis.review_workbench import _json, map_payload


def refresh(page):
    raw = page.read_text(encoding="utf-8-sig")
    payload, _ = json.JSONDecoder().raw_decode(raw.split("const DATA=", 1)[1])
    reports = list(page.parent.parent.glob("*_report.json"))
    report = next((data for p in reports if "crs" in (data := json.loads(p.read_text(encoding="utf-8")))), {})
    crs = report.get("crs", {})
    ctx = SimpleNamespace(source_epsg=crs.get("source_epsg"), target_epsg=crs.get("target_epsg"),
        stats={"geodata_transform": report.get("coordinate_transform") or {}})
    if not payload.get("map"):
        payload["map"] = map_payload(ctx, payload["features"],
            [*payload["manifest"]["samples"], *payload.get("model_objects", [])])
    core = Path(__file__).resolve().parents[1] / "cad2gis"
    template = (core / "review_workbench.html").read_text(encoding="utf-8-sig")
    for marker, name in (("__LEAFLET_CSS__", "leaflet.css"), ("__LEAFLET_JS__", "leaflet.js")):
        template = template.replace(marker, (core / "static/leaflet" / name).read_text(encoding="utf-8"))
    template = template.replace("<head>", "<head><!--\n" + (core / "static/leaflet/LICENSE").read_text(encoding="utf-8") + "\n-->", 1)
    backup = page.with_suffix(".before-map-upgrade.html")
    if not backup.exists():
        backup.write_text(raw, encoding="utf-8")
    page.write_text(template.replace("__PAYLOAD__", _json(payload)), encoding="utf-8")
    return {"page": str(page), "geographic": payload["map"]["geographic"],
            "frozen_manifest": payload["manifest"]["manifest_sha256"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", nargs="+", type=Path)
    args = parser.parse_args()
    for page in args.pages:
        print(json.dumps(refresh(page), ensure_ascii=False))
