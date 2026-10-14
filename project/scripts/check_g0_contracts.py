"""Standalone G0 gate: only Python + Pydantic 2, no pytest/QGIS/GIS/Agent."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cad2gis.commands.assets import build_assets, example_parameters, validate_result
from cad2gis.commands.fixture_data import FIXTURE_NAMES, uid
from cad2gis.commands.mock import MockProvider
from cad2gis.commands.models import CommandRequest
from cad2gis.commands.registry import descriptors
from cad2gis.scene.models import EngineeringPackage, fingerprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-assets", action="store_true", help="regenerate reviewed JSON snapshots")
    args = parser.parse_args()
    # Bootstrap fixture files before generating the command goldens.
    if args.write_assets:
        for relative, record in build_assets(include_goldens=False).items():
            path = ROOT / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                            encoding="utf-8", newline="\n")
    expected = build_assets()
    for relative, record in expected.items():
        path = ROOT / relative
        if args.write_assets:
            path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                            encoding="utf-8", newline="\n")
        if json.loads(path.read_text(encoding="utf-8")) != record:
            raise ValueError(f"G0 asset drift: {relative}")
    for name in FIXTURE_NAMES:
        package = MockProvider(name).package()
        rebuilt = EngineeringPackage.model_validate_json(package.model_dump_json(by_alias=True))
        if fingerprint(package) != fingerprint(rebuilt):
            raise ValueError(f"G0 exchange drift: {name}")
    provider = MockProvider()
    for descriptor in descriptors():
        req = CommandRequest(request_id=uid(descriptor.command_id), command_id=descriptor.command_id,
                             actor_id="g0-gate", channel="SCRIPT", context=provider.context(),
                             parameters=example_parameters(descriptor.command_id))
        result = provider.request(req)
        if result.status == "FAILED":
            raise ValueError(f"G0 command failed: {descriptor.command_id}: {result.error}")
        validate_result(result)
    forbidden = [name for name in sys.modules if name.split(".")[0] in
                 {"qgis", "PyQt5", "PyQt6", "shapely", "geopandas", "ezdxf", "openai"}
                 or name.startswith(("cad2gis.design", "cad2gis.ai_design", "cad2gis.fibre_topology"))]
    if forbidden:
        raise ValueError(f"G0 imported domain/runtime dependencies: {forbidden}")
    print(f"G0 PASS: {len(descriptors())} commands, {len(FIXTURE_NAMES)} fixtures; schemas, goldens, round trips; no QGIS/Agent/algorithms")


if __name__ == "__main__":
    main()
