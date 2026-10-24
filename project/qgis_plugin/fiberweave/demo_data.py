"""Create a tiny, deterministic and entirely offline telecom DXF demo."""

from __future__ import annotations

from pathlib import Path


def _entity(kind: str, handle: str, layer: str, values: list[tuple[int, object]]) -> str:
    subclass = {
        "POINT": "AcDbPoint",
        "LWPOLYLINE": "AcDbPolyline",
        "TEXT": "AcDbText",
    }[kind]
    pairs = [
        (0, kind), (5, handle), (100, "AcDbEntity"), (8, layer),
        (100, subclass), *values,
    ]
    return "".join(f"{code}\n{value}\n" for code, value in pairs)


def ensure_demo_dxf(directory: str | Path) -> Path:
    """Write a synthetic sample with eight explicit semantic source layers.

    It carries no real project identifiers and does not claim a CRS.  The
    coordinates are intentionally local drawing coordinates.
    """

    target = Path(directory).expanduser().resolve() / "FiberWeave_offline_demo.dxf"
    target.parent.mkdir(parents=True, exist_ok=True)
    entities = [
        _entity("POINT", "10", "SITE", [(10, 20), (20, 50), (30, 0)]),
        _entity("POINT", "11", "BOITE", [(10, 50), (20, 50), (30, 0)]),
        _entity("POINT", "12", "PTECH", [(10, 80), (20, 50), (30, 0)]),
        _entity("POINT", "13", "IMB", [(10, 110), (20, 50), (30, 0)]),
        _entity(
            "LWPOLYLINE", "14", "CABLE",
            [(90, 4), (70, 0), (10, 20), (20, 50), (10, 50), (20, 50),
             (10, 80), (20, 50), (10, 110), (20, 50)],
        ),
        _entity(
            "LWPOLYLINE", "15", "INFRASTRUCTURE",
            [(90, 4), (70, 0), (10, 20), (20, 47), (10, 50), (20, 47),
             (10, 80), (20, 47), (10, 110), (20, 47)],
        ),
        _entity(
            "LWPOLYLINE", "16", "ZPM",
            [(90, 5), (70, 1), (10, 10), (20, 35), (10, 120), (20, 35),
             (10, 120), (20, 65), (10, 10), (20, 65), (10, 10), (20, 35)],
        ),
        _entity(
            "LWPOLYLINE", "17", "ZNRO",
            [(90, 5), (70, 1), (10, 0), (20, 25), (10, 130), (20, 25),
             (10, 130), (20, 75), (10, 0), (20, 75), (10, 0), (20, 25)],
        ),
        _entity(
            "TEXT", "18", "0",
            [(10, 12), (20, 80), (30, 0), (40, 3), (1, "FIBERWEAVE OFFLINE DEMO")],
        ),
    ]
    content = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n"
        "0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
        + "".join(entities)
        + "0\nENDSEC\n0\nEOF\n"
    )
    target.write_text(content, encoding="ascii", newline="\n")
    return target
