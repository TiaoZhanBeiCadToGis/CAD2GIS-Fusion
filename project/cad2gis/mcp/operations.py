"""Real domain operations invoked inside an owned local worker."""
import hashlib
import json
from pathlib import Path

from .contracts import ConvertArguments, InspectArguments, ToolError
from .storage import PROJECT_ROOT, atomic_json, file_digest, resolve_input


def configuration_digest() -> str:
    digest = hashlib.sha256()
    root = PROJECT_ROOT / 'config'
    for path in sorted(root.rglob('*')):
        if path.is_file() and path.suffix.lower() in {'.yaml', '.yml', '.json', '.csv', '.xlsx'}:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(file_digest(path).encode())
    return digest.hexdigest()


def dwg_available() -> bool:
    from cad2gis.dwg_converter import find_accoreconsole, find_libredwg, find_oda
    return bool(find_accoreconsole() or find_oda() or find_libredwg())


def prepare_request(settings, kind: str, arguments: dict) -> dict:
    model = {'INSPECT': InspectArguments, 'CONVERT': ConvertArguments}.get(kind)
    if model is None:
        raise ToolError('INVALID_REQUEST', 'Unsupported operation')
    request = model.model_validate(arguments).model_dump(exclude_none=True)
    request.pop('request_key', None)
    path = resolve_input(settings, request['input_path'])
    if path.suffix.lower() == '.dwg' and not dwg_available():
        raise ToolError('RUNTIME_NOT_AVAILABLE', 'DWG requires AutoCAD, ODA or LibreDWG',
                        required_information=['Install/configure a supported DWG converter'])
    if kind == 'CONVERT':
        profile = request['profile_id']
        if profile not in settings.profiles:
            raise ToolError('PROFILE_UNKNOWN', profile)
        request['semantic_profile'] = settings.profiles[profile]
        if request['delivery'] == 'qgis_project':
            from . import delivery
            try:
                delivery.find_qgis_python()
            except FileNotFoundError as exc:
                raise ToolError('RUNTIME_NOT_AVAILABLE', 'QGIS Python is required for qgis_project') from exc
    request.update(input_path=str(path), source_sha256=file_digest(path),
                   configuration_sha256=configuration_digest(),
                   input_roots=[str(root) for root in settings.input_roots],
                   cache_root=str(settings.state_root / 'intake-cache'))
    return request


def _verify_source(request):
    path = Path(request['input_path'])
    try:
        canonical = path.resolve(strict=True)
        allowed = any(canonical.is_relative_to(Path(root)) for root in request['input_roots'])
        if not allowed or file_digest(canonical) != request['source_sha256']:
            raise ToolError('SOURCE_CHANGED', 'Drawing changed after the request was prepared')
    except OSError as exc:
        raise ToolError('SOURCE_CHANGED', 'Drawing is no longer available') from exc
    if configuration_digest() != request['configuration_sha256']:
        raise ToolError('CONFIGURATION_CHANGED', 'Configuration changed after request preparation', True)


def run_operation(kind: str, request: dict, output_dir: Path, progress) -> dict:
    if kind == 'REVIEW':
        from cad2gis.review.workspace import ReviewWorkspace
        from .evidence import snapshot_conversion
        expected_config = request.get('configuration_sha256')
        if expected_config is not None and expected_config != configuration_digest():
            raise ToolError('CONFIGURATION_CHANGED', 'Review configuration changed after submission', True)
        progress('Copying verified conversion snapshot')
        snapshot_conversion(request['source_output'], request['source_artifacts'], output_dir)
        workspace = ReviewWorkspace.open(output_dir, profile_name=request.get('review_profile_id'))
        progress('Running deterministic rules; no human decisions are recorded')
        workspace.analyze('CONVERSION')
        if expected_config is not None and expected_config != configuration_digest():
            raise ToolError('CONFIGURATION_CHANGED', 'Review configuration changed during execution', True)
        summary = workspace.summary()
        summary['finding_count'] = len(summary.pop('findings'))
        for evaluation in summary['evaluations']:
            evaluation['finding_count'] = len(evaluation.pop('finding_ids'))
        return dict(conversion_job_id=request.get('conversion_job_id'), summary=summary)
    _verify_source(request)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    progress('Checking source evidence')
    if kind == 'INSPECT':
        from cad2gis.intake import inspect_drawing
        inspection = inspect_drawing(request['input_path'], cache_root=request['cache_root'])
        _verify_source(request)
        atomic_json(output_dir / 'inspection.json', inspection)
        return dict(inspection=inspection)
    if kind != 'CONVERT':
        raise ToolError('INVALID_REQUEST', 'Unsupported operation')
    from cad2gis.application import ConversionRequest, convert
    result = convert(ConversionRequest(
        input_path=request['input_path'], output_dir=str(output_dir),
        output_format=request['output_format'], enable_llm=False,
        semantic_profile=request.get('semantic_profile'),
        source_epsg=request.get('source_epsg'), target_epsg=request.get('target_epsg'),
    ), on_progress=progress)
    _verify_source(request)
    qgis_build = dict(status='NOT_REQUESTED')
    if request['delivery'] == 'qgis_project':
        from .delivery import build_delivery
        progress('Building and validating QGIS delivery')
        qgis_build = build_delivery(output_dir, result.summary.get('stats', {}).get('drawing_profile', 'generic'))
        _verify_source(request)
    manifest = json.loads((output_dir / 'conversion_manifest.json').read_text(encoding='utf-8'))
    summary = {name: manifest[name] for name in ('crs', 'layer_counts', 'quality_gate', 'publication_status', 'capabilities')}
    summary['profile_resolution'] = manifest['converter'].get('profile_resolution')
    return dict(source_sha256=request['source_sha256'], summary=summary, qgis_build=qgis_build)
