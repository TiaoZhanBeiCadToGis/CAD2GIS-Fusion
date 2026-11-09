"""Content identity for the single shared conversion implementation."""
from pathlib import Path
import hashlib


def engine_identity():
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for folder in ("cad2gis", "config"):
        for path in sorted((root / folder).rglob("*")):
            if path.suffix not in {".py", ".yaml", ".json"} or "__pycache__" in path.parts:
                continue
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return {"name": "CAD2GIS-Fusion", "sha256": digest.hexdigest(), "contract": "1.0"}
