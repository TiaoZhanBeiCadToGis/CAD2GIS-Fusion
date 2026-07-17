from __future__ import annotations

import re
from pathlib import Path


WINDOWS_ABSOLUTE_LITERAL = re.compile(r"(?:r?[\"'])[A-Za-z]:[\\/]")
UNIX_ABSOLUTE_LITERAL = re.compile(r"(?:r?[\"'])/(?:home|Users|tmp|var|opt|usr)/")


def test_source_and_config_do_not_hardcode_absolute_paths() -> None:
    project_dir = Path(__file__).resolve().parents[1]
    suffixes = {".py", ".ps1", ".yaml", ".yml", ".json", ".toml"}
    violations: list[str] = []
    for path in project_dir.rglob("*"):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if any(part in {".venv", "data"} for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if WINDOWS_ABSOLUTE_LITERAL.search(text) or UNIX_ABSOLUTE_LITERAL.search(text):
            violations.append(str(path.relative_to(project_dir)))
    assert not violations, f"Hard-coded absolute paths found: {violations}"
