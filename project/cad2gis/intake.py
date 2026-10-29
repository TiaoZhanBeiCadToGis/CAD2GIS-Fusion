"""Evidence-only drawing inspection shared by the plugin and HTTP host."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import os
import shutil
import tempfile
import time

from .source_audit import SCHEMA_VERSION, audit_document

INSPECTION_VERSION = 'fiberweave-intake-3'


def _digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@contextmanager
def _cache_lock(path, timeout=120):
    """Serialize publication of the DXF/report pair across processes/threads.

    OS locks release on process exit; an abandoned lock file is harmless.
    """
    with Path(path).open('a+b') as stream:
        stream.seek(0,2)
        if not stream.tell():stream.write(b'0');stream.flush()
        deadline=time.monotonic()+timeout
        while True:
            try:
                stream.seek(0)
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic()>=deadline:raise TimeoutError('Drawing inspection is busy; retry after the current inspection finishes')
                time.sleep(.05)
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def inspect_drawing(input_path, *, cache_root=None):
    import ezdxf
    from .utils import detect_crs
    from .dwg_converter import dwg_to_dxf
    from .config import PROJECT_ROOT
    path = Path(input_path).resolve()
    if not path.is_file() or path.suffix.lower() not in {".dwg", ".dxf"}:
        raise ValueError("请选择存在的 DWG/DXF")
    digest = _digest(path)
    from .reviewed_profiles import drawing_profile
    match = drawing_profile(path)
    profile_note = {k: v for k, v in match.items() if k != "path"} if match else None
    cache = (Path(cache_root) if cache_root is not None else PROJECT_ROOT / "data/temp/intake") / digest
    cache.mkdir(parents=True, exist_ok=True)
    with _cache_lock(cache/'inspection.lock'):
        return _inspect_locked(path,digest,cache,profile_note)


def _inspect_locked(path,digest,cache,profile_note):
    import ezdxf
    from .utils import detect_crs
    from .dwg_converter import dwg_to_dxf
    report = cache / "inspection.json"
    if report.is_file():
        try:
            cached = json.loads(report.read_text(encoding="utf-8"))
            if (cached.get('inspection_version') == INSPECTION_VERSION
                    and cached.get('source_audit', {}).get('schema_version') == SCHEMA_VERSION
                    and cached.get('source_sha256') == digest
                    and (path.suffix.lower() == '.dxf' or
                         (cache / 'drawing.dxf').is_file() and
                         cached.get('parsed_dxf_sha256') == _digest(cache / 'drawing.dxf'))):
                from .source_context import source_context
                return {**cached, "input_path": str(path), "reviewed_drawing": profile_note,
                        "source_context": source_context(path,cached.get('detection',{}))}
        except (ValueError, OSError):
            pass  # Old, partial or corrupted cache is not intake evidence.
    dxf = path
    if path.suffix.lower() == ".dwg":
        # Immutable hash key prevents stale CRS reuse after replacing a drawing.
        dxf = cache / "drawing.dxf"
        converted = Path(dwg_to_dxf(str(path)))
        with tempfile.NamedTemporaryFile(dir=cache,suffix='.dxf',delete=False) as stream:
            staged=Path(stream.name)
        try:
            shutil.copy2(converted,staged)
            ezdxf.readfile(staged)  # Never publish a partial/invalid converter output.
            staged.replace(dxf)
        finally:
            staged.unlink(missing_ok=True)
    doc = ezdxf.readfile(dxf)
    detected = detect_crs(doc)
    embedded = detected.get("embedded_geodata") or {}
    epsg = embedded.get("epsg")
    from .intake_location import location_evidence
    from .source_context import source_context
    result = {"inspection_version": INSPECTION_VERSION,
              "source_context": source_context(path,detected),
              "location_evidence": location_evidence(doc, detected),
              "input_path": str(path), "source_sha256": digest, "reviewed_drawing": profile_note,
              "source_epsg": epsg, "status": "embedded" if epsg else "unknown",
              "note": detected.get("note", "未找到明确 CRS 声明；保持未知"),
              "detection": detected, 'source_audit': audit_document(doc, detected),
              'parsed_dxf_sha256': _digest(dxf)}
    if _digest(path) != digest:
        raise ValueError('Source changed during inspection; inspect the new drawing again')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=cache, suffix='.json', delete=False) as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        temporary = Path(stream.name)
    temporary.replace(report)
    return result
