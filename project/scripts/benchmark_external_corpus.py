"""Replay provenance-pinned external CAD through the actual QGIS plugin worker.

Public download does not imply an open redistribution license. Raw CAD remains
in an ignored local cache. Results are diagnostics, never human ground truth.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.request import urlopen

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))


def main():
    from qgis_plugin.tracenet_cad2gis.adapter import PluginConversionRequest, WorkerBackend

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=PROJECT / "config/external_corpus.json")
    parser.add_argument("--cache", type=Path, default=PROJECT / "data/temp/external_corpus_cache")
    parser.add_argument("--output", type=Path, required=True, help="New diagnostic directory")
    parser.add_argument("--download", action="store_true", help="Fetch the listed public files and verify SHA256")
    parser.add_argument("--python", default=sys.executable, help="Worker Python executable")
    args = parser.parse_args()
    output = args.output.resolve()
    if "final" in {part.lower() for part in output.parts}:
        parser.error("External diagnostic runs cannot overwrite formal final deliveries")
    output.mkdir(parents=True, exist_ok=False)
    args.cache.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    reports = []
    for source in manifest["samples"]:
        sample_id = source["id"]
        if Path(sample_id).name != sample_id or sample_id in {".", ".."} or "/" in sample_id or "\\" in sample_id:
            raise ValueError("Sample id must be one path component")
        path = args.cache / (sample_id + ".dwg")
        sample_output = output / sample_id
        sample_output.mkdir()
        started = time.perf_counter()
        report = {"source": source, "validation_scope": "PLUGIN_WORKER_DIAGNOSTIC",
                  "human_accuracy": None, "enable_llm": False, "semantic_profile": None}
        try:
            if not path.exists() and args.download:
                with urlopen(source["download_url"], timeout=45) as response:
                    payload = response.read(50 * 1024 * 1024 + 1)
                if len(payload) > 50 * 1024 * 1024:
                    raise ValueError("Sample exceeds 50 MiB limit")
                if hashlib.sha256(payload).hexdigest() != source["sha256"]:
                    raise ValueError("Downloaded sample changed; review the manifest before reuse")
                path.write_bytes(payload)
            if hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
                raise ValueError("Local sample SHA256 mismatch")
            conversion_started = time.perf_counter()
            with (sample_output / "worker.log").open("w", encoding="utf-8") as log:
                result = WorkerBackend().run(PluginConversionRequest(
                    input_path=str(path), output_dir=str(sample_output / "delivery"),
                    engine_root=str(PROJECT), python_executable=args.python,
                ), on_progress=lambda message: log.write(message + "\n"))
            report.update(status="completed", conversion_wall_seconds=round(time.perf_counter() - conversion_started, 3), result=result)
        except Exception as exc:
            report.update(status="failed", error=str(exc))
        report["total_wall_seconds"] = round(time.perf_counter() - started, 3)
        (sample_output / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        reports.append(report)
        print(sample_id, report["status"], report.get("conversion_wall_seconds"), flush=True)
    engine_files = sorted((PROJECT / "cad2gis").rglob("*.py"))
    engine_files += sorted(path for path in (PROJECT / "config").rglob("*") if path.is_file())
    engine_hashes = {path.relative_to(PROJECT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in engine_files}
    summary = {"manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
               "engine_and_config_hashes": engine_hashes, "samples": reports}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return int(any(row["status"] != "completed" for row in reports))


if __name__ == "__main__":
    raise SystemExit(main())
