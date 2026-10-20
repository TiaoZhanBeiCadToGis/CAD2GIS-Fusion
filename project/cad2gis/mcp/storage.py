"""Filesystem boundaries, atomic records and hash-bound artifact pages."""
from dataclasses import dataclass, field
import hashlib
import json
import mimetypes
import os
from pathlib import Path
from uuid import uuid4

from .contracts import ToolError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TIMEOUTS = {'INSPECT': 600, 'CONVERT': 1800, 'REVIEW': 600}


@dataclass
class McpSettings:
    input_roots: tuple[Path, ...]
    state_root: Path
    timeouts: dict | None = None
    queue_limit: int = 16
    profiles: dict = field(init=False)

    def __post_init__(self):
        self.input_roots = tuple(Path(root).resolve(strict=True) for root in self.input_roots)
        if not self.input_roots or any(not root.is_dir() for root in self.input_roots):
            raise ToolError('INVALID_CONFIGURATION', 'At least one existing input directory is required')
        self.state_root = Path(self.state_root).resolve()
        self.timeouts = {**DEFAULT_TIMEOUTS, **(self.timeouts or {})}
        if (type(self.queue_limit) is not int or self.queue_limit < 1 or
                any(type(value) not in (float, int) or value <= 0
                    for value in self.timeouts.values())):
            raise ToolError('INVALID_CONFIGURATION', 'Queue limit and timeouts must be positive')
        self.profiles = {'auto': None, **{
            path.stem: str(path.resolve())
            for path in sorted((PROJECT_ROOT / 'config/semantic_profiles').glob('*.yaml'))
        }}


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f'.{path.name}.{uuid4().hex}.tmp')
    try:
        with staging.open('w', encoding='utf-8', newline='\n') as stream:
            json.dump(data, stream, ensure_ascii=False, allow_nan=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def resolve_input(settings: McpSettings, raw_path: str) -> Path:
    try:
        path = Path(raw_path).expanduser().resolve(strict=True)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ToolError('INPUT_NOT_FOUND', str(raw_path)) from exc
    if not any(path.is_relative_to(root) for root in settings.input_roots):
        raise ToolError('INPUT_OUTSIDE_ROOT', 'Input must belong to a configured input directory')
    if not path.is_file():
        raise ToolError('INPUT_NOT_FOUND', str(path))
    if path.suffix.lower() not in {'.dwg', '.dxf'}:
        raise ToolError('INPUT_FORMAT_UNSUPPORTED', 'Only DWG and DXF are supported')
    return path


def artifact_path(output_dir: Path, relative: str) -> Path:
    root = Path(output_dir).resolve(strict=True)
    raw = root / relative
    try:
        path = raw.resolve(strict=True)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ToolError('ARTIFACT_NOT_FOUND', relative) from exc
    if not path.is_relative_to(root) or not path.is_file():
        raise ToolError('ARTIFACT_NOT_FOUND', 'Artifact does not belong to this output directory')
    return path


def register_artifacts(output_dir: Path) -> list[dict]:
    records = []
    root = Path(output_dir).resolve(strict=True)
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
            raise ToolError('ARTIFACT_INVALID', 'Output links cannot be registered')
        if not path.is_file() or path.name.endswith('.tmp'):
            continue
        relative = path.relative_to(root).as_posix()
        artifact_path(root, relative)
        mime = {'gpkg': 'application/geopackage+sqlite3', 'qgz': 'application/zip'}.get(
            path.suffix.lstrip('.'), mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
        records.append(dict(artifact_id='A-' + hashlib.sha256(relative.encode()).hexdigest()[:16],
                            relative_path=relative, mime_type=mime, size=path.stat().st_size,
                            sha256=file_digest(path)))
    return records


def verified_artifact(output_dir: Path, record: dict) -> Path:
    path = artifact_path(output_dir, record['relative_path'])
    if path.stat().st_size != record['size'] or file_digest(path) != record['sha256']:
        raise ToolError('ARTIFACT_CHANGED', record['relative_path'])
    return path


def read_artifact(output_dir: Path, record: dict, offset: int = 0, limit: int = 16384) -> dict:
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 4 <= limit <= 65536:
        raise ToolError('INVALID_PAGE', 'offset >= 0 and 4 <= limit <= 65536 are required')
    path = verified_artifact(output_dir, record)
    result = {**record, 'local_path': str(path), 'text': None, 'offset': offset,
              'next_offset': None, 'has_more': False, 'trust': 'source_content'}
    text_suffixes = {'.json', '.jsonl', '.csv', '.txt', '.log', '.md', '.yaml', '.yml',
                     '.xml', '.qml', '.qmd', '.html', '.geojson', '.prj', '.cpg'}
    if path.suffix.lower() not in text_suffixes:
        verified_artifact(output_dir, record)
        return result
    if offset > record['size']:
        raise ToolError('INVALID_PAGE', 'Offset exceeds artifact size')
    with path.open('rb') as stream:
        stream.seek(offset)
        raw = stream.read(limit)
    verified_artifact(output_dir, record)
    for cut in range(min(3, len(raw)) + 1):
        candidate = raw if cut == 0 else raw[:-cut]
        try:
            text = candidate.decode('utf-8')
        except UnicodeDecodeError as exc:
            if exc.reason != 'unexpected end of data':
                raise ToolError('INVALID_TEXT_PAGE', 'Artifact is not UTF-8 or offset cuts a character') from exc
        else:
            next_offset = offset + len(candidate)
            result.update(text=text, next_offset=next_offset,
                          has_more=next_offset < record['size'])
            return result
    raise ToolError('INVALID_TEXT_PAGE', 'Cannot decode this UTF-8 page')
