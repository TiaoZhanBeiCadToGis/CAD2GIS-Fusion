"""Real DWG comparison; keep experiment artifacts separate from deliveries."""
from pathlib import Path
import argparse
import json
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cad2gis.application import ConversionRequest, convert
from cad2gis.pipeline import Pipeline

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="")
    parser.add_argument("--name", required=True)
    parser.add_argument("--drawing", choices=["indonesia", "morocco"], default="indonesia")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    filename, profile = (("APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg", "gorontalo_dmph.yaml")
                         if args.drawing == "indonesia" else ("AGA-Al Baraka TR2-含坐标系.dwg", "aga_alb_tr2.yaml"))
    output = root / "data/temp/skill_model_benchmark" / args.name
    original = Pipeline._stage7_report
    def capture(self, ctx, output_path):
        original(self, ctx, output_path)
        semantics = {s.handle: s for s in ctx.semantic_results}
        rows = [{"handle": f.handle, "layer": f.layer, "code": f.standard_code,
                 "matched_semantic": f.handle in semantics, "props": f.fixed_props}
                for f in ctx.gis_features]
        (output / "feature_audit.json").write_text(json.dumps(rows, ensure_ascii=False, default=str), encoding="utf-8")
        pending = [{"handle": p.handle, "layer": p.layer, "block": p.block_name,
                    "geometry": p.geometry_type_name, "text": p.text_content,
                    "attrs": p.block_attrs, "role": p.attributes.get("object_role")}
                   for p in ctx.cleaned_primitives
                   if p.handle in semantics and semantics[p.handle].review_required]
        (output / "pending_audit.json").write_text(json.dumps(pending, ensure_ascii=False, default=str), encoding="utf-8")
    Pipeline._stage7_report = capture
    start = time.perf_counter()
    result = convert(ConversionRequest(str(root / "data/cad_input" / filename), str(output),
                     semantic_profile=str(root / "config/semantic_profiles" / profile),
                     enable_llm=bool(args.model), llm_model=args.model or None), on_progress=lambda msg: print(msg, flush=True))
    data = result.to_dict()
    data["wall_seconds"] = round(time.perf_counter() - start, 3)
    (output / "benchmark.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"wall_seconds": data["wall_seconds"], "llm": data.get("stats", {}).get("llm_context")}, ensure_ascii=False, default=str), flush=True)

if __name__ == "__main__":
    main()
