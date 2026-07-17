from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "src"))


def profile_dir() -> Path:
    return PROJECT_DIR / "config" / "profiles" / "ftth"
