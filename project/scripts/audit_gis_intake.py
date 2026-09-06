#!/usr/bin/env python3
"""Audit and optionally promote reviewed GIS intake materials by SHA-256."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = PROJECT_ROOT.parent
sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.intake_governance import (  # noqa: E402
    apply_promotions,
    audit_intake,
    load_policy,
    serialise_report,
    verify_promotions,
)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--policy",
        type=Path,
        default=PROJECT_ROOT / "config" / "gis_intake_promotions.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            PROJECT_ROOT
            / "data"
            / "output"
            / "validation"
            / "ReferenceIntakeAudit"
            / "intake_audit.json"
        ),
    )
    parser.add_argument(
        "--apply-reviewed-promotions",
        action="store_true",
        help="Copy only policy-listed files whose source and predecessor hashes match.",
    )
    return parser.parse_args()


def markdown(report: dict) -> str:
    summary = report["summary"]
    lines = [
        "# GIS intake hash audit",
        "",
        "This report covers reference-material governance only. It does not alter "
        "CAD classification, topology, CRS, identifiers, QGIS layers, or deliveries.",
        "",
        f"- Candidate files: {summary['candidate_files']}",
        f"- Exact duplicates: {summary['exact_duplicates']}",
        f"- Unique pending review: {summary['unique_pending_review']}",
        f"- Reviewed promotions exact: {summary['promoted_exact']}/"
        f"{summary['reviewed_promotions']}",
        "",
        "## Reviewed promotions",
        "",
        "| Source | Canonical | Status | SHA-256 |",
        "|---|---|---|---|",
    ]
    for item in report["promotions"]:
        lines.append(
            f"| `{item['source']}` | `{item['canonical']}` | "
            f"{item['status']} | `{item['sha256']}` |"
        )
    lines.extend(["", "## Exact duplicate candidates", ""])
    duplicates = [
        item for item in report["intake"] if item["status"] == "EXACT_DUPLICATE"
    ]
    if not duplicates:
        lines.append("None.")
    else:
        for item in duplicates:
            matches = ", ".join(f"`{path}`" for path in item["canonical_matches"])
            lines.append(f"- `{item['candidate']}` -> {matches}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    args = arguments()
    policy = load_policy(args.policy)
    promotions = (
        apply_promotions(REPOSITORY_ROOT, policy)
        if args.apply_reviewed_promotions
        else verify_promotions(REPOSITORY_ROOT, policy)
    )
    intake = audit_intake(
        REPOSITORY_ROOT,
        [REPOSITORY_ROOT / path for path in policy["candidate_roots"]],
        [REPOSITORY_ROOT / path for path in policy["canonical_roots"]],
    )
    report = serialise_report(intake, promotions)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    args.output.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
