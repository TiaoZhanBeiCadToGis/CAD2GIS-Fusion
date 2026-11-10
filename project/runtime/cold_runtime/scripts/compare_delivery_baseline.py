#!/usr/bin/env python3
"""Generate or compare locked semantic delivery fingerprints."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = PROJECT_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.delivery_fingerprint import (  # noqa: E402
    build_delivery_set_fingerprint,
    compare_delivery_fingerprints,
    fingerprint_candidate_from_baseline,
)


LOCKED_REVISION = "44e7626a34eea45385849b64691d935fa6cdc2aa"
LOCKED_ARTIFACTS: Mapping[str, Mapping[str, str]] = {
    "Indonesia": {
        "gpkg": "Indonesia/gpkg/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.gpkg",
        "qgz": "Indonesia/Shape/Gorontalo_Indonesia.qgz",
    },
    "Morocco": {
        "gpkg": "Morocco/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg",
        "qgz": "Morocco/Shape/AGA_Morocco.qgz",
    },
}


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        payload = json.load(stream)
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return payload


def _git(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *arguments],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def assert_locked_delivery_source(source_root: Path, revision: str) -> None:
    """Refuse baseline generation unless final matches the locked revision."""

    if revision != LOCKED_REVISION:
        raise RuntimeError(
            f"Baseline revision must be the locked {LOCKED_REVISION}, got {revision}"
        )
    relative_source = source_root.resolve().relative_to(REPOSITORY_ROOT.resolve())
    if _git("cat-file", "-e", f"{revision}^{{commit}}").returncode != 0:
        raise RuntimeError(f"Locked revision is not available locally: {revision}")
    for arguments in (
        ("diff", "--quiet", "--", str(relative_source)),
        ("diff", "--cached", "--quiet", "--", str(relative_source)),
        ("diff", "--quiet", revision, "--", str(relative_source)),
    ):
        completed = _git(*arguments)
        if completed.returncode != 0:
            raise RuntimeError(
                "Tracked final delivery differs from the locked revision; "
                "baseline generation refused"
            )


def _comparison_payload(reference: Mapping[str, Any], candidate: Mapping[str, Any]) -> dict[str, Any]:
    comparison = compare_delivery_fingerprints(reference, candidate)
    country_results: dict[str, Any] = {}
    for country in sorted(reference.get("countries") or {}):
        prefix = f"{country}."
        errors = [error for error in comparison.errors if error.startswith(prefix)]
        country_results[country] = {"ok": not errors, "errors": errors}
    return {
        "ok": comparison.ok,
        "countries": country_results,
        "errors": list(comparison.errors),
        "allowed_differences": list(comparison.allowed_differences),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate-root", type=Path, required=True)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--baseline-revision", default=LOCKED_REVISION)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.generate:
            if arguments.contract is None:
                raise ValueError("--contract is required with --generate")
            assert_locked_delivery_source(
                arguments.candidate_root,
                arguments.baseline_revision,
            )
            contract = _read_json(arguments.contract)
            baseline = build_delivery_set_fingerprint(
                arguments.candidate_root,
                contract,
                LOCKED_ARTIFACTS,
                baseline_revision=arguments.baseline_revision,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            arguments.baseline.parent.mkdir(parents=True, exist_ok=True)
            arguments.baseline.write_text(
                json.dumps(baseline, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(json.dumps({"ok": True, "baseline": str(arguments.baseline)}, ensure_ascii=True))
            return 0

        baseline = _read_json(arguments.baseline)
        candidate = fingerprint_candidate_from_baseline(
            arguments.candidate_root,
            baseline,
        )
        payload = _comparison_payload(baseline, candidate)
        print(json.dumps(payload, ensure_ascii=True))
        return 0 if payload["ok"] else 1
    except Exception as exc:  # CLI boundary: always emit one machine-readable object.
        print(json.dumps({"ok": False, "countries": {}, "errors": [str(exc)], "allowed_differences": []}, ensure_ascii=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
