"""Compare model-space optical walks with delivered junction geometry.

This is a fixed-corpus audit, not a selector used by the conversion pipeline.
The case identities live in the regression contract, outside generic rules.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import ezdxf
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from shapely.geometry import LineString, Point


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dxf", type=Path, required=True)
    parser.add_argument("--candidate-root", type=Path, required=True)
    parser.add_argument("--before-root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    contract = json.loads((Path(__file__).parents[1] / "config/delivery_regression_contract.json").read_text(encoding="utf-8"))
    cases = contract["countries"]["Indonesia"]["invariants"]["model_walk_junctions"]
    doc = ezdxf.readfile(args.dxf)

    def frames(root):
        package = next((root / "Indonesia/gpkg").glob("*.gpkg"))
        return {name: gpd.read_file(package, layer=name).to_crs(3857)
                for name in ("SITE", "BOITE", "PTECH", "CABLE")}

    current = frames(args.candidate_root)
    previous = frames(args.before_root) if args.before_root else None
    preserved_slices = 0
    for _, cable in current["CABLE"].iterrows():
        if cable.ASSEMBLY_RULE_ID != "SOURCE_WALK_DEVICE_PATH_V3":
            continue
        handles = json.loads(cable.SOURCE_CABLE_HANDLES)
        assert len(handles) == 1
        entity = doc.entitydb[handles[0]]
        assert entity.dxf.owner == doc.modelspace().block_record_handle
        start, end = int(cable.SOURCE_WALK_VERTEX_START), int(cable.SOURCE_WALK_VERTEX_END)
        vertices = list(entity.get_points("xy"))[min(start, end):max(start, end)+1]
        if start > end:
            vertices.reverse()
        assert len(vertices) == len(cable.geometry.coords)
        assert cable.geometry.equals_exact(LineString(vertices), .001), cable.CODE
        preserved_slices += 1
    args.output.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(len(cases), 3 if previous else 2, figsize=(15, 9), squeeze=False)
    evidence = []
    for row_index, case in enumerate(cases):
        source = doc.entitydb[case["source_handle"]]
        assert source.dxf.owner == doc.modelspace().block_record_handle
        coords = list(source.get_points("xy"))
        root = current["SITE"].set_index("CODE").loc[case["excluded_site"]].geometry
        pole = current["PTECH"].set_index("CODE").loc[case["via_ptech"]].geometry
        a = current["BOITE"].set_index("CODE").loc[case["upstream"]].geometry
        b = current["BOITE"].set_index("CODE").loc[case["downstream"]].geometry
        indices = []
        for device in (a, b):
            hits = [i for i, xy in enumerate(coords) if Point(xy).distance(device) < .001]
            assert len(hits) == 1
            indices.append(hits[0])
        start, end = indices
        raw_return = LineString(coords[min(start, end):max(start, end) + 1])
        if start > end:
            raw_return = LineString(list(raw_return.coords)[::-1])
        new = current["CABLE"].set_index("EXTREMITE").loc[case["downstream"]]
        assert new.ORIGINE == case["upstream"]
        assert new.geometry.equals_exact(raw_return, .001)
        assert len(new.geometry.coords) == len(raw_return.coords)
        assert new.geometry.distance(root) > 1
        record = {**case, "source_vertex_indices": indices,
                  "source_return_distance_to_site_m": raw_return.distance(root),
                  "delivered_return_distance_to_site_m": new.geometry.distance(root),
                  "delivered_distance_to_junction_m": new.geometry.distance(pole),
                  "source_entity": source.dxftype(), "source_layer": source.dxf.layer,
                  "source_modelspace": True}
        record["source_vertex_slice_exact"] = True
        panels = [("Model-space source", LineString(coords), raw_return)]
        if previous:
            old = previous["CABLE"].set_index("EXTREMITE").loc[case["downstream"]]
            record["previous_origin"] = old.ORIGINE
            record["previous_return_distance_to_site_m"] = old.geometry.distance(root)
            panels.append(("Previous delivery", None, old.geometry))
        panels.append(("Corrected delivery", None, new.geometry))
        for col, (title, background, returning) in enumerate(panels):
            ax = axes[row_index, col]
            def draw(line, color, width, label=None):
                x, y = line.xy
                ax.plot([v - pole.x for v in x], [v - pole.y for v in y],
                        color=color, lw=width, label=label)
            if background is not None:
                draw(background, "#197ec0", 2, "Source optical walk")
            else:
                data = previous if title == "Previous delivery" else current
                for _, cable in data["CABLE"].iterrows():
                    if case["source_handle"] in str(cable.SOURCE_CABLE_HANDLES):
                        draw(cable.geometry, "#197ec0", 2)
            draw(returning, "#d73240", 1.6, "Returning cable")
            for p, label, marker in [(pole, case["via_ptech"].split(".")[-1], "o"),
                                     (root, case["excluded_site"], "h")]:
                ax.scatter(p.x-pole.x, p.y-pole.y, s=90, marker=marker, c="#182937", zorder=5)
                ax.annotate(label, (p.x-pole.x, p.y-pole.y), xytext=(8, -8), textcoords="offset points")
            ax.set(xlim=(-18, 18), ylim=(-16, 30), aspect="equal", title=title,
                   xlabel="East offset (m)", ylabel="North offset (m)")
            ax.grid(alpha=.18)
        axes[row_index, 0].legend(loc="upper left", fontsize=8)
        evidence.append(record)
    fig.suptitle("Continuous optical return paths at two model-space junctions\nRed: returning cable; blue: other portions of the same source HANDLE", fontsize=13)
    fig.tight_layout(rect=(0, 0, 1, .94))
    fig.savefig(args.output / "model-junction-comparison.png", dpi=170)
    result = {"schema_version": 1, "dxf_sha256": hashlib.sha256(args.dxf.read_bytes()).hexdigest(),
              "all_source_vertex_slices_verified": preserved_slices,
              "cases": evidence, "scope": "Two source-evidenced junctions; not whole-drawing human accuracy"}
    (args.output / "model-junction-evidence.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
