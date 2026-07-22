from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "src"))

# CAD2GIS root = PROJECT_DIR.parent (project/ → CAD2GIS/)
CAD2GIS_ROOT = PROJECT_DIR.parent


def profile_dir() -> Path:
    return PROJECT_DIR / "config" / "profiles" / "ftth"


@pytest.fixture
def sample_dwg() -> Path:
    """组委会提供的真实 FTTH DWG 文件路径。"""
    return (
        CAD2GIS_ROOT
        / "项目资料"
        / "组委会提供资料"
        / "赛题二参考CAD图"
        / "APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg"
    )
