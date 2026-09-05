from __future__ import annotations

import re
from pathlib import Path


CORE_DISPATCH_FILES = (
    "pipeline.py",
    "network_postprocessor.py",
    "semantic_mapper.py",
    "service_strategy.py",
)


def test_core_execution_does_not_branch_on_country_profile_name():
    cad2gis_dir = Path(__file__).resolve().parents[1] / "cad2gis"
    forbidden = re.compile(
        r"(?:profile|drawing_profile)[^\n]{0,100}?[!=]=[^\n]{0,30}?"
        r"['\"](?:morocco|indonesia)['\"]",
        re.I,
    )

    violations = []
    for name in CORE_DISPATCH_FILES:
        text = (cad2gis_dir / name).read_text(encoding="utf-8")
        for match in forbidden.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            violations.append(f"{name}:{line}:{match.group(0)}")

    assert violations == []
