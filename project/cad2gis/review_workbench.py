"""Portable offline map, source-evidence review and reproducible GT assistance.

Predictions and human labels are separate. Stratification covers both formal
outputs and source primitives, so an output-only audit cannot hide omissions.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path

from shapely.geometry import mapping


def map_payload(ctx, features, samples):
    """Display coordinates only; preserve frozen source/delivery evidence verbatim."""
    from shapely.geometry import shape
    from shapely.ops import transform
    from shapely.affinity import affine_transform
    from pyproj import Transformer
    output_epsg = ctx.target_epsg or ctx.source_epsg
    converters = {}
    def geographic(geometry, source=False):
        epsg = ctx.source_epsg if source else output_epsg
        if not epsg:
            return None
        try:
            geom = shape(geometry)
            geodata = ctx.stats.get("geodata_transform", {})
            if source and geodata.get("applied"):
                geom = affine_transform(geom, geodata["matrix"])
            if epsg not in converters:
                converters[epsg] = Transformer.from_crs(epsg, 4326, always_xy=True)
            geom = transform(converters[epsg].transform, geom)
            if geom.is_empty:
                return None
            west, south, east, north = geom.bounds
            if not (-180 <= west <= east <= 180 and -85.05 <= south <= north <= 85.05):
                return None
            return mapping(geom)
        except (ValueError, TypeError, RuntimeError):
            return None
    mapped = {r["id"]: geographic(r["geometry"], r["frame"] == "source") for r in [*features, *samples]}
    overlays = {r["id"]: geographic(r["source"]["geometry"], True)
                for r in samples if r.get("source") and r["source"].get("geometry")}
    return {"geographic": bool(output_epsg and any(mapped.get(r["id"]) for r in features)),
            "source_epsg": ctx.source_epsg, "output_epsg": output_epsg,
            "geometries": mapped, "source_overlays": overlays}


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=str).replace("</", "<\\/")


def build_workbench(ctx, output_dir):
    root = Path(output_dir) / "audit"
    root.mkdir(parents=True, exist_ok=True)
    source_hash = hashlib.sha256(Path(ctx.input_path).read_bytes()).hexdigest()
    features = []
    groups = defaultdict(list)
    for i, feat in enumerate(ctx.gis_features):
        record = {"id": f"output:{feat.layer}:{feat.handle}:{i}", "handle": feat.handle,
                  "layer": feat.layer, "geometry": mapping(feat.geometry),
                  "properties": feat.to_geojson_properties(), "frame": "output"}
        features.append(record)
        groups[feat.layer].append(record)
    source = {p.handle: p for p in [*ctx.primitives, *ctx.annotations]}
    sampled = []
    def take(rows, count=20):
        return sorted(rows, key=lambda r: hashlib.sha256((source_hash+r["id"]).encode()).hexdigest())[:count]
    for layer, rows in sorted(groups.items()):
        for row in take(rows):
            prim = source.get(row["handle"])
            sampled.append({**row, "population": len(rows), "stratum": layer,
                "source": {"layer": prim.layer, "text": prim.text_content,
                           "block": prim.block_name, "attributes": prim.block_attrs,
                           "geometry": mapping(prim.geometry)} if prim and prim.geometry is not None else None})
    source_groups = defaultdict(list)
    for prim in ctx.primitives:
        if prim.geometry is None or prim.geometry.is_empty:
            continue
        source_groups[prim.layer].append({"id": f"source:{prim.handle}", "handle": prim.handle,
            "layer": prim.layer, "geometry": mapping(prim.geometry), "frame": "source",
            "properties": {"text": prim.text_content, "block": prim.block_name,
                           "attributes": prim.block_attrs}})
    source_sample = []
    for layer, rows in sorted(source_groups.items()):
        for row in take(rows, 3):
            source_sample.append({**row, "population": len(rows), "stratum": "source:"+layer})
    samples = sampled + source_sample
    suggestions = {}
    model_objects = []
    candidates = {p.handle: p for p in ctx.cleaned_primitives}
    derived_candidates = {p.handle: p for p in ctx.review_features}
    for advice in ctx.stats.get('llm_candidates', []):
        if advice.get('status') != 'PENDING_HUMAN_REVIEW':
            continue
        key = advice['signature']
        group = suggestions.setdefault(key, {'signature': key, 'status': 'PENDING_HUMAN_REVIEW',
            'proposal': advice['proposal'], 'evidence_card': advice.get('evidence_card', {}),
            'handles': [], 'scope': advice.get('scope')})
        group['handles'].append(advice['handle'])
        is_derived = advice.get('scope') == 'derived_family_review'
        obj = (derived_candidates if is_derived else candidates).get(advice['handle'])
        if obj is not None and obj.geometry is not None and not obj.geometry.is_empty:
            model_objects.append({'id': 'model:' + obj.handle, 'handle': obj.handle,
                'layer': obj.layer, 'geometry': mapping(obj.geometry),
                'frame': 'output' if is_derived else 'source',
                'properties': {'model_suggestion': advice['proposal'], 'evidence_card': advice.get('evidence_card', {})}})
    mapping_path = root / 'mapping_suggestions.json'
    mapping_path.write_text(_json({'version': 'mapping-review-v1', 'source_sha256': source_hash,
        'status': 'UNREVIEWED', 'automatic_rule_installation': False,
        'groups': list(suggestions.values())}), encoding='utf-8')
    ctx.stats['mapping_suggestions'] = str(mapping_path.resolve())
    contract = {"version": "review-v1", "source_sha256": source_hash,
        "source_file": Path(ctx.input_path).name, "samples": samples,
        "sampling": "SHA256(source_hash + object_id), 20/output layer; 3/source CAD layer",
        "scope": "output classification/geometry/attributes/topology plus source omission triage",
        "status": "UNLABELLED", "accuracy": None,
        "model_assistance": ctx.stats.get("llm_candidates", [])}
    manifest_hash = hashlib.sha256(_json(contract).encode()).hexdigest()
    contract["manifest_sha256"] = manifest_hash
    (root / "review_manifest.json").write_text(_json(contract), encoding="utf-8")
    payload = {"manifest": contract, "features": features, 'model_objects': model_objects,
               "map": map_payload(ctx, features, [*samples, *model_objects]),
               "health": getattr(ctx.health_report, "score_breakdown", {}),
               "llm": ctx.stats.get("llm_context", {})}
    template = Path(__file__).with_name("review_workbench.html").read_text(encoding="utf-8")
    assets = Path(__file__).parent / "static/leaflet"
    # Inline the pinned, licensed renderer so QGIS file:// review also works offline.
    template = template.replace("__LEAFLET_CSS__", (assets / "leaflet.css").read_text(encoding="utf-8"))
    template = template.replace("__LEAFLET_JS__", (assets / "leaflet.js").read_text(encoding="utf-8"))
    template = template.replace("<head>", "<head><!--\n" + (assets / "LICENSE").read_text(encoding="utf-8") + "\n-->", 1)
    page = root / "review.html"
    page.write_text(template.replace("__PAYLOAD__", _json(payload)), encoding="utf-8")
    ctx.stats["review_workbench"] = str(page.resolve())
    ctx.stats["review_manifest"] = str((root / "review_manifest.json").resolve())
    return page


def evaluate_labels(manifest, labels):
    """Evaluate explicitly reviewed labels against frozen predictions, never LLM GT."""
    if not isinstance(labels, dict) or not isinstance(labels.get("labels"), list):
        raise ValueError("标注文件必须包含 labels 数组")
    frozen = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    if hashlib.sha256(_json(frozen).encode()).hexdigest() != manifest["manifest_sha256"]:
        raise ValueError("冻结样本内容已变化")
    if labels.get("manifest_sha256") != manifest["manifest_sha256"]:
        raise ValueError("标注不属于本次冻结样本")
    if not str(labels.get("reviewer", "")).strip():
        raise ValueError("需要记录人工复核人")
    known = {row["id"]: row for row in manifest["samples"]}
    seen = set()
    totals = defaultdict(lambda: {"reviewed": 0, "correct": 0})
    for row in labels.get("labels", []):
        if not isinstance(row, dict):
            raise ValueError("每条标注必须是对象")
        key = row.get("id")
        if key not in known or key in seen:
            raise ValueError("未知或重复样本 ID")
        seen.add(key)
        if row.get("verdict") not in {"correct", "incorrect", "unknown"}:
            raise ValueError("非法人工判定")
        if row["verdict"] == "unknown":
            continue
        if not str(row.get("evidence", "")).strip():
            raise ValueError("每条人工判定需要 CAD 对照证据说明")
        stratum = known[key]["stratum"]
        totals[stratum]["reviewed"] += 1
        totals[stratum]["correct"] += row["verdict"] == "correct"
    for value in totals.values():
        n = value["reviewed"]
        rate = value["correct"] / n
        z = 1.96
        center = (rate + z*z/(2*n)) / (1+z*z/n)
        radius = z * ((rate*(1-rate)/n + z*z/(4*n*n)) ** 0.5) / (1+z*z/n)
        value.update(sample_conformance=rate, wilson95=[max(0, center-radius), min(1, center+radius)])
    return {"status": "human_reviewed_sample", "source_sha256": manifest["source_sha256"],
            "manifest_sha256": manifest["manifest_sha256"], "reviewer": labels["reviewer"],
            "sample_size": sum(v["reviewed"] for v in totals.values()),
            "strata": dict(totals), "whole_drawing_accuracy": None,
            "note": "分层人工抽检结果；源图抽样只用于发现漏检，不能据此宣称整图对象召回率或赛题 90% 达标。"}
