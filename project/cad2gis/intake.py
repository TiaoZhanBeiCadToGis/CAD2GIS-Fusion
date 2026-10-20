"""Evidence-only drawing inspection shared by the plugin and HTTP host."""
from pathlib import Path
import hashlib
import json
import shutil


def inspect_drawing(input_path, *, cache_root=None):
    import ezdxf
    from .utils import detect_crs
    from .dwg_converter import dwg_to_dxf
    from .config import PROJECT_ROOT
    path = Path(input_path).resolve()
    if not path.is_file() or path.suffix.lower() not in {".dwg", ".dxf"}:
        raise ValueError("请选择存在的 DWG/DXF")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    from .reviewed_profiles import drawing_profile
    match = drawing_profile(path)
    profile_note = {k: v for k, v in match.items() if k != "path"} if match else None
    cache = (Path(cache_root) if cache_root is not None else PROJECT_ROOT / "data/temp/intake") / digest
    cache.mkdir(parents=True, exist_ok=True)
    report = cache / "inspection.json"
    if report.is_file():
        return {**json.loads(report.read_text(encoding="utf-8")), "input_path": str(path), "reviewed_drawing": profile_note}
    dxf = path
    if path.suffix.lower() == ".dwg":
        # Immutable hash key prevents stale CRS reuse after replacing a drawing.
        dxf = cache / "drawing.dxf"
        if not dxf.exists():
            converted = Path(dwg_to_dxf(str(path)))
            shutil.copy2(converted, dxf)
    detected = detect_crs(ezdxf.readfile(dxf))
    embedded = detected.get("embedded_geodata") or {}
    epsg = embedded.get("epsg")
    result = {"input_path": str(path), "source_sha256": digest, "reviewed_drawing": profile_note,
              "source_epsg": epsg, "status": "embedded" if epsg else "unknown",
              "note": detected.get("note", "未找到明确 CRS 声明；保持未知"),
              "detection": detected}
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
