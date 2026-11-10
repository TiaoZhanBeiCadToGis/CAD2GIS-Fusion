"""Portable, cancellable orchestration for explicitly admitted research surveys.

Survey manifests contain data and stage request options, never commands. The
only executable stages are the fixed scripts below, inside the selected cold
runtime. Native presentation/export is delegated to its bundled export hook.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import csv
import hashlib
import json
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid


FORMAT = 'fiberweave.multisource-survey.v1'
PROJECTS = {'Plan', 'EJA02'}
LAYER_NAMES = {'SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO'}
PATH_KEYS = {'path', 'directory', 'image_metadata', 'source_metadata', 'building_contract',
             'road_contract', 'research_patch_config', 'model_config', 'survey_manifest'}
CONFIG_PATH_KEYS = {'base_inputs', 'latest_interpretation', 'osm_buildings', 'osm_roads',
                    'jpeg', 'geotiff', 'metadata', 'contract_directory', 'input_directory',
                    'boundary_regularization_config', 'road_review_config', 'three_class_config',
                    'plan_ground_footprint_config', 'reference_surface_directory', 'road_building_review_config','generic_input'}
BLOCKED_WORDS = ('BUILDING_ENTRY_BLOCKED', 'PM_ACCESS_NOT_FOUND', 'MISSING_OWNED_ENTRY',
                 'FIXED_TERMINAL', 'NO_ADMITTED_ROUTING_SURFACE', 'NO_ADMITTED_OWNED_ENTRY',
                 'SURFACE_ADMISSION_REJECTED', 'SCOPE_REMOVED_ALL_ACCESS', 'ENTRY_UNKNOWN',
                 'BOUNDARY_REVIEW_REQUIRED', 'BOUNDARY_REGULARIZATION_BLOCKED')


def _read(path):
    def invalid(value):
        raise ValueError('NONFINITE_JSON_VALUE:' + value)
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), parse_constant=invalid)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _select_primary_provider(manifest, request):
    """Bind a user's analysis-image choice without changing the source manifest."""
    selected = deepcopy(manifest)
    config = selected.setdefault('config', {})
    provider = request.get('primary_provider', config.get('primary_provider',
        'Esri' if selected['project_id'] == 'Plan' else 'Google'))
    if provider not in {'Google', 'Esri'}:
        raise ValueError('PRIMARY_PROVIDER_MUST_BE_GOOGLE_OR_ESRI')
    config['primary_provider'] = provider
    selected['_primary_provider_explicit'] = 'primary_provider' in request
    return selected


def _select_surface_model(manifest,request):
    selected=deepcopy(manifest);config=selected.setdefault('config',{})
    model=request.get('surface_model',config.get('surface_model','VISION'))
    if model not in {'PRIMITIVES','VISION'}:raise ValueError('UNKNOWN_SURFACE_MODEL')
    config['surface_model']=model
    return selected


def _shared_entry_option(context,project_id):
    value=context.get('allow_shared_boundary_entry',context.get('config',{}).get(
        'allow_shared_boundary_entry',project_id=='Plan'))
    if type(value) is not bool:raise ValueError('SHARED_ENTRY_OPTION_REQUIRES_BOOLEAN')
    return value


def _select_shared_entry_option(manifest,request):
    selected=deepcopy(manifest)
    value=request.get('allow_shared_boundary_entry',_shared_entry_option(manifest,manifest['project_id']))
    if type(value) is not bool:raise ValueError('SHARED_ENTRY_OPTION_REQUIRES_BOOLEAN')
    selected.setdefault('config',{})['allow_shared_boundary_entry']=value
    return selected


def _atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
    os.replace(temporary, path)


def _phase(key, label, category, script, request_key, args=(), timeout=300, **extra):
    return dict(key=key, name=key, label=label, category=category, script=script,
                request_key=request_key, arguments=list(args), timeout_seconds=timeout, **extra)


def plan_phases(project_id,maximum_entries_per_group=2,*,solver_kind=None):
    """UI-safe phase descriptions; no manifest-supplied command is executed."""
    if solver_kind=='GENERIC':
        return [_phase('prepare','校验并冻结本项目输入','PREPARE','generic_project_job.py','generic',('PREPARE','{request}')),
                _phase('solve','比较适用策略并完整回放','SOLVE','generic_project_job.py','generic',('SOLVE','{request}')),
                _phase('export','导出并重开成本与长度候选','EXPORT','generic_project_job.py','generic',('EXPORT','{request}'))]
    if project_id not in PROJECTS:
        raise ValueError('UNSUPPORTED_PROJECT_ID:' + str(project_id))
    if type(maximum_entries_per_group) is not int or not 1<=maximum_entries_per_group<=3:
        raise ValueError('SHARED_ENTRY_LIMIT_MUST_BE_ONE_TO_THREE')
    primary_variant={1:'ONE',2:'TWO',3:'THREE'}[maximum_entries_per_group]
    rows = [_phase('prepare_inputs', '准备并冻结项目输入', 'PREPARE', 'prepare_project_job.py', 'prepare_inputs', timeout=120)]
    for provider in ('Google', 'Esri'):
        suffix = provider.lower()
        rows.append(_phase('vision_prepare_' + suffix, '准备' + provider + '影像', 'PREPARE',
            'vision_sources.py', 'vision', ('prepare', '{request}', provider), vision=True))
        for mode in ('BUILDING', 'ROAD'):
            rows.append(_phase('vision_' + suffix + '_' + mode.lower(), provider + '本地' + mode + '推理',
                'PREPARE', 'vision_sources.py', 'vision', ('infer', '{request}', provider, mode), vision=True))
    rows += [_phase('surfaces', '多源地表准入及未知区排除', 'PREPARE', 'prepare_surfaces.py', 'surfaces', ('{request}',)),
             _phase('research_review', '应用具名研究假设并保留待核', 'PREPARE', 'research_ground_review.py',
                    'research_review', ('{request}',), optional=True),
             _phase('boundary_regularization', '规整研究边界并重新核验准入', 'PREPARE', 'boundary_regularization.py',
                    'boundary_regularization', ('{request}',)),
             _phase('plan_ground_footprints', '重建连续建筑占地面并核对固定点', 'PREPARE', 'plan_ground_footprints.py',
                    'plan_ground_footprints', ('{request}',)),
             _phase('three_class_surfaces', '按 OSM 核对道路并生成三类地面', 'PREPARE', 'three_class_surfaces.py',
                    'three_class_surfaces', ('{request}',)),
             _phase('export_surfaces', '导出通行面预览与阻塞图层', 'PREPARE', 'export_multisource.py',
                    'export', ('surfaces', '{request}'), timeout=180)]
    script = 'plan_solver.py' if project_id == 'Plan' else 'eja_solver.py'
    if project_id == 'Plan':
        rows.append(_phase('init', '初始化全新研究求解输入', 'SOLVE', script, 'solver', ('init', '{request}'), timeout=120))
    rows.append(_phase('graph', '从新地表生成公共图', 'SOLVE', script, 'solver', ('graph', '{request}')))
    if project_id == 'Plan':
        rows.extend([_phase('choose', '选择容量受约束的源入口', 'SOLVE', script, 'solver', ('choose', '{request}')),
                     _phase('prepare', '配置完整源需求 · '+primary_variant, 'SOLVE', script, 'solver', ('prepare', '{request}'),
                            request_defaults={'variant':primary_variant},optional_candidate=True),
                     _phase('prepare_activation', '配置院内连通候选 · ACTIVATION', 'SOLVE', script, 'solver', ('prepare', '{request}'),
                            request_defaults={'variant':'ACTIVATION'},optional_candidate=True)])
    for mode in ('COST', 'LENGTH'):
        suffix=mode.lower()
        if project_id=='EJA02':
            guides=['MST_NEAR','COST_SHARE' if mode=='COST' else 'LENGTH_SHARE','COURTYARD_NEAR','COURTYARD_SINGLE_SHARED','COURTYARD_SHARED','COURTYARD_PAIRED_NEAR']
            for index,guide in enumerate(guides):
                key='screen_'+suffix+('' if index==0 else '_shared' if index==1 else '_'+guide.lower())
                rows.append(_phase(key,'筛选'+mode+' · '+guide,'SOLVE',script,'solver',('screen','{request}',mode),
                    request_defaults={'guides':{mode:[guide]},'screen_append':True},optional_candidate=True))
            for index in range(3):
                rows.append(_phase('refine_'+suffix+'_'+str(index),'需求反馈、汇合点和馈线交换 · '+mode+' '+str(index+1),
                    'SOLVE',script,'solver',('refine','{request}',mode),
                    request_defaults={'refinement_start':index,'refinement_limit':1},optional_candidate=True))
            for guide in ['COURTYARD_NEAR','COURTYARD_SINGLE_SHARED','COURTYARD_SHARED','COURTYARD_PAIRED_NEAR']:
                rows.append(_phase('refine_'+suffix+'_'+guide.lower(),'单入口共管候选优化 · '+mode+' '+guide,
                    'SOLVE',script,'solver',('refine','{request}',mode),
                    request_defaults={'refinement_start':0,'refinement_limit':1,'refinement_guide':guide,
                                      'refinement_label':guide.lower()},optional_candidate=True))
            rows.append(_phase('replay_'+suffix,'完整回放'+mode+'资源及约束','SOLVE',script,'solver',('replay','{request}',mode)))
        else:
            aliases=['INCREMENTAL_CURRENT','ROOT_CURRENT'] if mode=='COST' else ['SHARED_LENGTH_CURRENT','ROOT_CURRENT']
            for variant in (primary_variant,'ACTIVATION'):
                for alias in aliases:
                    for action,label in [('screen','构建候选'),('portfolio','完整报价比较馈线归档'),('portfolio_review','当前井审查及九类核验')]:
                        key=action+'_'+suffix+'_'+variant.lower()+'_'+alias.lower()
                        rows.append(_phase(key,label+' · '+variant+' '+mode+' '+alias,'SOLVE',script,'solver',
                            (action,'{request}',mode,alias),request_defaults={'variant':variant},optional_candidate=True))
    if project_id == 'Plan':
        rows.append(_phase('deliver', '核验并选择两种目标候选', 'SOLVE', script, 'solver', ('deliver', '{request}')))
    rows.append(_phase('export_results', '导出已核验候选成果', 'SOLVE', 'export_multisource.py', 'export', ('results', '{request}'), timeout=180))
    return deepcopy(rows)


def select_phases(manifest, mode, request):
    """Select a typed pipeline; manual revisions never get overwritten by inference."""
    if request.get('manual_revision_directory'):
        if mode != 'PREPARE':
            raise ValueError('MANUAL_REVISION_REQUIRES_PREPARE')
        rows=plan_phases(manifest['project_id'])
        return [rows[0], _phase('manual_revision_apply','复核并应用人工修订','PREPARE',
            'manual_surface_review.py','manual_revision_apply',('{request}',)),
            next(row for row in rows if row['key']=='export_surfaces')]
    cap=manifest.get('config',{}).get('maximum_shared_boundary_entries_per_group',2)
    available=plan_phases(manifest['project_id'],cap)
    model=request.get('surface_model',manifest.get('config',{}).get('surface_model','VISION'))
    if model not in {'PRIMITIVES','VISION'}:raise ValueError('UNKNOWN_SURFACE_MODEL')
    if model=='PRIMITIVES' and mode!='SOLVE':
        rows=[available[0],_phase('primitive_surfaces','生成简化建筑与矩形道路参考面','PREPARE',
            'primitive_reference_surfaces.py','primitive_surfaces',('{request}',)),
            next(row for row in available if row['key']=='export_surfaces')]
        if mode=='ALL':rows.extend(row for row in available if row['category']=='SOLVE')
        return rows
    def enabled(key):
        value=manifest.get('config',{}).get(key,{})
        if isinstance(value,str):value=_read(value)
        return isinstance(value,dict) and value.get('enabled') is True
    ground=manifest['project_id']=='Plan' and enabled('plan_ground_footprint_config')
    three=enabled('three_class_config')
    rows=[]
    for row in available:
        key=row['key']
        if key=='plan_ground_footprints' and not ground:continue
        if key=='three_class_surfaces' and not three:continue
        if key=='prepare_inputs' or mode=='ALL' or row['category']==mode or (mode=='SOLVE' and key=='export_surfaces'):
            rows.append(row)
    return rows


def _is_path(key):
    return key in PATH_KEYS or key.endswith(('_path', '_file', '_directory'))


def _inside(path, root, message):
    path = Path(path).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError(message + ':' + str(path))
    return path


def _resolve_data(value, base, key='', path_context=False):
    if isinstance(value, dict):
        return {k: _resolve_data(v, base, k, path_context or key == 'paths') for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_data(v, base, key, path_context) for v in value]
    if isinstance(value, str) and (path_context or _is_path(key)):
        candidate = Path(value).expanduser()
        return str(_inside(candidate if candidate.is_absolute() else base / candidate,
                           base, 'MANIFEST_PATH_OUTSIDE_BUNDLE'))
    return deepcopy(value)


def _resolve_config(value, data, bundle, key=''):
    if isinstance(value, dict):
        return {k: _resolve_config(v, data, bundle, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_config(v, data, bundle, key) for v in value]
    if isinstance(value, str) and (_is_path(key) or key in CONFIG_PATH_KEYS):
        candidate = Path(value).expanduser()
        return str(_inside(candidate if candidate.is_absolute() else data / candidate,
                           data, 'CONFIG_PATH_OUTSIDE_DATA_DIRECTORY'))
    return deepcopy(value)


def _verify_project_data(directory, hashes, *, excluded=()):
    """A declared data inventory binds every file, including fixed source facts."""
    root = Path(directory).resolve()
    if not isinstance(hashes, dict):
        raise ValueError('PROJECT_DATA_SHA256_MAPPING_REQUIRED')
    ignored = {os.path.normcase(str(Path(name))) for name in excluded}
    checked, names = {}, set()
    for name, expected in hashes.items():
        if not isinstance(name, str) or not name:
            raise ValueError('PROJECT_DATA_PATH_INVALID')
        relative = Path(name)
        if relative.is_absolute() or relative.anchor or '..' in relative.parts or not relative.parts:
            raise ValueError('PROJECT_DATA_PATH_OUTSIDE_DIRECTORY:' + name)
        key = os.path.normcase(str(relative))
        if key in names or key in ignored:
            raise ValueError('PROJECT_DATA_PATH_DUPLICATE_OR_MANIFEST:' + name)
        path = _inside(root / relative, root, 'PROJECT_DATA_PATH_OUTSIDE_DIRECTORY')
        if not isinstance(expected, str) or len(expected) != 64 or any(
                char not in '0123456789abcdef' for char in expected.lower()):
            raise ValueError('PROJECT_DATA_SHA256_INVALID:' + name)
        if not path.is_file():
            raise ValueError('PROJECT_DATA_FILE_MISSING:' + name)
        if _sha(path) != expected.lower():
            raise ValueError('PROJECT_DATA_HASH_MISMATCH:' + name)
        names.add(key)
        checked[relative.as_posix()] = expected.lower()
    actual = set()
    for path in root.rglob('*'):
        _inside(path, root, 'PROJECT_DATA_PATH_OUTSIDE_DIRECTORY')
        if path.is_symlink() and path.is_dir():
            raise ValueError('PROJECT_DATA_SYMLINK_DIRECTORY:' + str(path))
        if path.is_file():
            key = os.path.normcase(str(path.relative_to(root)))
            if key not in ignored:
                actual.add(key)
    if actual != names:
        raise ValueError('PROJECT_DATA_UNLISTED_FILES:' + ','.join(sorted(actual - names)))
    return checked


def resolve_manifest(path):
    path = Path(path).expanduser().resolve()
    raw = _read(path)
    if raw.get('format') != FORMAT:
        raise ValueError('UNSUPPORTED_MULTISOURCE_SURVEY_FORMAT')
    generic=raw.get('solver_kind')=='GENERIC'
    if generic and (not isinstance(raw.get('project_id'),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}',raw['project_id'])):
        raise ValueError('GENERIC_PROJECT_ID_INVALID')
    if not generic and raw.get('project_id') not in PROJECTS:
        raise ValueError('UNSUPPORTED_PROJECT_ID')
    phases = {p['key'] for p in plan_phases(raw['project_id'],solver_kind=raw.get('solver_kind'))}
    for name, options in raw.get('phases', {}).items():
        if name not in phases or not isinstance(options, dict):
            raise ValueError('PHASE_NOT_WHITELISTED:' + str(name))
        if set(options) - {'request', 'timeout_seconds', 'expected_outputs'}:
            raise ValueError('PHASE_EXECUTION_OVERRIDE_NOT_WHITELISTED:' + name)
    # Expected output names are relative to the job, not input bundle paths.
    options = deepcopy(raw.pop('phases', {}))
    config = raw.pop('config', {})
    model_config = raw.pop('model_config', {})
    declares_data_hashes = 'project_data_sha256' in raw
    data_hashes = raw.pop('project_data_sha256', None)
    result = _resolve_data(raw, path.parent)
    result['phases'] = options
    data = Path(result.get('data_directory', path.parent)).resolve()
    _inside(data, path.parent, 'SURVEY_DATA_OUTSIDE_BUNDLE')
    if not data.is_dir():
        raise ValueError('SURVEY_DATA_DIRECTORY_MISSING:' + str(data))
    if declares_data_hashes:
        excluded = [path.relative_to(data).as_posix()] if path.is_relative_to(data) else []
        result['project_data_sha256'] = _verify_project_data(data, data_hashes, excluded=excluded)
    result['config'] = _resolve_config(config, data, path.parent)
    # These are optional local dependency defaults, not bundled survey files.
    # Explicit request.dependency_config takes precedence and may name external
    # model environments/weights; no dependency is copied into survey-data.
    result['model_config'] = deepcopy(model_config)
    result.update(data_directory=str(data), manifest_path=str(path),
                  manifest_directory=str(path.parent), manifest_sha256=_sha(path))
    return result


def _copy_immutable_asset(source, destination):
    """Share read-only raster inputs; keep every mutable document private.

    Callers verify source/confinement and recheck hashes after copying. Never
    write metadata or bytes through a raster link: it aliases the source file.
    Unsupported/cross-volume links fall back to an ordinary private copy.
    """
    source, destination = Path(source), Path(destination)
    if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(destination)):
        raise ValueError('SURVEY_ASSET_SOURCE_IS_DESTINATION')
    share = source.suffix.lower() in {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.webp', '.bmp'}
    if destination.exists() or destination.is_symlink():
        if share and not destination.is_symlink() and destination.is_file():
            if source.samefile(destination) or (
                    source.stat().st_size == destination.stat().st_size
                    and _sha(source) == _sha(destination)):
                return str(destination)
        # Detach the destination before copy2: an earlier link must never turn
        # a private JSON replacement (or a fallback copy) into a source write.
        destination.unlink()
    if share:
        try:
            os.link(source, destination)
            return str(destination)
        except OSError:
            pass
    return shutil.copy2(source, destination)


def _copy_data(source, destination, bundle, *, project_data_sha256=None, manifest_path=None):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination == source or destination.is_relative_to(source):
        raise ValueError('OUTPUT_INSIDE_SURVEY_DATA')
    manifest = Path(manifest_path).resolve() if manifest_path else None
    excluded = [manifest.relative_to(source).as_posix()] if manifest and manifest.is_relative_to(source) else []
    if project_data_sha256 is not None:
        _verify_project_data(source, project_data_sha256, excluded=excluded)
    for path in source.rglob('*'):
        _inside(path, bundle, 'SURVEY_SYMLINK_OUTSIDE_BUNDLE')
    shutil.copytree(source, destination, dirs_exist_ok=True, copy_function=_copy_immutable_asset)
    if project_data_sha256 is not None:
        _verify_project_data(destination, project_data_sha256, excluded=excluded)


def _remap(value, old, new):
    if isinstance(value, dict):
        return {k: _remap(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_remap(v, old, new) for v in value]
    if isinstance(value, str):
        path = Path(value)
        if path.is_absolute() and path.is_relative_to(old):
            return str(new / path.relative_to(old))
    return value


def _dependency_config(request, manifest, request_base):
    value = request.get('dependency_config', manifest.get('model_config', {}))
    if isinstance(value, str):
        path = Path(value).expanduser()
        value = _read(path if path.is_absolute() else request_base / path)
    if not isinstance(value, dict):
        raise ValueError('DEPENDENCY_CONFIG_MUST_BE_OBJECT')
    # External machine paths are permitted only here and passed as data to the
    # trusted builder; they are never interpolated into a shell command.
    return deepcopy(value)


def _confirmed_review(manifest):
    value = manifest.get('research_patch_config', manifest.get('config', {}).get('research_patch_config'))
    if isinstance(value, str):
        value = _read(value)
    if not isinstance(value, dict):
        return False
    accepted = any(value.get(k) is True for k in ('confirmed', 'user_accepted', 'accepted_research_assumptions'))
    patches = value.get('patches', [])
    return bool(accepted and patches and all(isinstance(p, dict) and (p.get('id') or p.get('name')) for p in patches))


def _cache_directory(manifest, output):
    cache = manifest.get('prepared_cache')
    if not isinstance(cache, dict):
        return None
    source = Path(cache.get('directory', cache.get('data_directory', '')))
    hashes = cache.get('files_sha256', {})
    if not source.is_dir() or not isinstance(hashes, dict) or not hashes:
        raise ValueError('VISION_CACHE_HASH_MANIFEST_REQUIRED')
    checked = {}
    for name, expected in hashes.items():
        path = _inside(source / name, source, 'CACHE_PATH_OUTSIDE_BUNDLE')
        if not path.is_file() or _sha(path) != expected:
            raise ValueError('VISION_CACHE_HASH_MISMATCH:' + name)
        checked[name] = expected
    members = {Path(name).as_posix() for name in checked}
    required_images = {provider + '/imagery/source_imagery.tif' for provider in ('Google', 'Esri')}
    if not required_images <= members:
        raise ValueError('VISION_CACHE_ACTUAL_IMAGERY_REQUIRED:' + ','.join(sorted(required_images - members)))
    contracts = []
    for name in checked:
        if Path(name).name != 'candidate_contract.json':
            continue
        record = _read(source / name)
        if record.get('contract') != 'cad2gis.local_model_candidates.v1':
            raise ValueError('VISION_CACHE_NOT_A_MODEL_CONTRACT:' + name)
        values = set(checked.values())
        if any(record.get(k) not in values for k in ('source_image_sha256', 'source_geotiff_sha256', 'source_metadata_sha256')):
            raise ValueError('VISION_CACHE_UNBOUND_ACTUAL_INPUTS:' + name)
        contracts.append(name)
    if len(contracts) < 4:
        raise ValueError('VISION_CACHE_REQUIRES_FOUR_MODEL_CONTRACTS')
    destination = _inside(output / 'vision', output, 'CACHE_OUTPUT_OUTSIDE_JOB')
    destination.mkdir(parents=True, exist_ok=True)
    # Reuse only verified immutable images; JSON indexes remain private copies.
    for name in checked:
        if Path(name).suffix.lower() == '.onnx':
            raise ValueError('MODEL_WEIGHTS_MUST_REMAIN_LOCAL_DEPENDENCIES')
        target = _inside(destination / name, destination, 'CACHE_OUTPUT_OUTSIDE_JOB')
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_immutable_asset(source / name, target)
    index = destination / 'sources.json'
    if index.is_file():
        entries = _read(index)
        def rebind(value, key=''):
            if isinstance(value, dict):
                return {k: rebind(v, k) for k, v in value.items()}
            if isinstance(value, list):
                return [rebind(v, key) for v in value]
            if isinstance(value, str) and _is_path(key):
                parts = Path(value).parts
                for offset in range(len(parts)):
                    candidate = destination.joinpath(*parts[offset:])
                    if candidate.resolve().is_relative_to(destination.resolve()) and candidate.is_file():
                        return str(candidate.resolve())
                raise ValueError('CACHE_SOURCE_INDEX_PATH_NOT_RELOCATABLE:' + value)
            return value
        _atomic(index, rebind(entries))
    copied_hashes = {name: _sha(destination / name) for name in checked}
    for name, expected in checked.items():
        if Path(name).as_posix() != 'sources.json' and copied_hashes[name] != expected:
            raise ValueError('VISION_CACHE_CHANGED_DURING_COPY:' + name)
    _atomic(destination / 'cache-reuse-proof.json', dict(status='CACHE_REUSED',
        files_sha256=copied_hashes, upstream_files_sha256=checked, source_directory=str(source),
        sources_index_rebound_only=True, new_inference_performed=False, verified_utc=_utc()))
    return destination


def _terminate_owned_tree(child):
    """Never kill an application name or parent; scope to this created PID."""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        # Descendants may create their own sessions. Kill the descendant tree
        # as well as our dedicated process group, without touching QGIS above us.
        try:
            table = subprocess.check_output(['ps', '-e', '-o', 'pid=', '-o', 'ppid=', '-o', 'lstart='], text=True)
            processes = {}
            for line in table.splitlines():
                parts = line.split(None, 2)
                if len(parts) == 3:
                    processes[int(parts[0])] = (int(parts[1]), parts[2].strip())
            owned = {child.pid}
            while True:
                more = {pid for pid, (parent, _) in processes.items() if parent in owned}
                if more <= owned:
                    break
                owned |= more
            for pid in sorted(owned - {child.pid}, reverse=True):
                current = subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart='], text=True).strip()
                if current and current == processes[pid][1]:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if child.poll() is None:
        child.kill()
    child.wait()


def _run_stage(command, log_path, timeout, cancel, environment, emit, phase):
    messages = queue.Queue()
    with log_path.open('w', encoding='utf8') as log:
        child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf8', errors='replace', env=environment,
            start_new_session=os.name != 'nt', cwd=str(log_path.parent.parent))
        def pump():
            for line in child.stdout:
                log.write(line); log.flush(); messages.put(line.rstrip())
        thread = threading.Thread(target=pump, daemon=True); thread.start()
        started = time.perf_counter()
        reason = None
        while child.poll() is None:
            while not messages.empty():
                emit('RUNNING', event='STAGE_OUTPUT', phase=phase, message=messages.get_nowait(), persist=False)
            if cancel.exists():
                reason = 'CANCELLED'
            elif time.perf_counter() - started >= timeout:
                reason = 'TIMEOUT'
            if reason:
                _terminate_owned_tree(child)
                break
            time.sleep(.05)
        thread.join(timeout=1)
        while not messages.empty():
            emit('RUNNING', event='STAGE_OUTPUT', phase=phase, message=messages.get_nowait(), persist=False)
        return reason or ('PASS' if child.returncode == 0 else 'FAILED'), child.returncode


def _fresh(path, epoch):
    return Path(path).is_file() and Path(path).stat().st_mtime >= epoch - .01


def verify_native_export(output_directory, *, require_results=False):
    """Verify the native reopen receipt and every currently bound asset byte.

    This function has no QGIS dependency: the exporter performs native reopen,
    and this API verifies its receipt against the stored files before opening.
    It raises ValueError for missing, stale, malformed or escaping evidence.
    """
    output = Path(output_directory).expanduser().resolve()
    proof_path = output / 'native-export-proof.json'
    if not proof_path.resolve().is_relative_to(output):
        raise ValueError('NATIVE_EXPORT_PROOF_OUTSIDE_JOB')
    if not proof_path.is_file():
        raise ValueError('NATIVE_EXPORT_PROOF_REQUIRED')
    try:
        proof = _read(proof_path)
    except (OSError, ValueError, TypeError) as error:
        raise ValueError('NATIVE_EXPORT_PROOF_UNUSABLE:' + str(error)) from error
    if not isinstance(proof, dict) or proof.get('status') != 'NATIVE_REOPEN_VERIFIED':
        raise ValueError('NATIVE_REOPEN_PROOF_NOT_VERIFIED')
    projects, assets = proof.get('files_sha256'), proof.get('assets_sha256')
    required = {'通行网络与待核项.qgz'}
    if require_results:
        required |= {'候选_COST.qgz', '候选_LENGTH.qgz'}
    if not isinstance(projects, dict) or not required <= set(projects):
        raise ValueError('NATIVE_EXPORT_REQUIRED_PROJECTS_MISSING:' + ','.join(sorted(required)))
    if not isinstance(assets, dict) or not assets:
        raise ValueError('NATIVE_EXPORT_ASSET_BINDING_REQUIRED')
    for kind, members in [('PROJECT', projects), ('ASSET', assets)]:
        for relative, expected in members.items():
            if not isinstance(relative, str) or not relative:
                raise ValueError('NATIVE_EXPORT_INVALID_RELATIVE_PATH:' + kind)
            member = Path(relative)
            if member.is_absolute() or member.anchor or '..' in member.parts:
                raise ValueError('NATIVE_EXPORT_PATH_OUTSIDE_JOB:' + relative)
            path = _inside(output / member, output, 'NATIVE_EXPORT_PATH_OUTSIDE_JOB')
            if (not isinstance(expected, str) or len(expected) != 64
                    or any(c not in '0123456789abcdef' for c in expected.lower())):
                raise ValueError('NATIVE_EXPORT_INVALID_SHA256:' + relative)
            if not path.is_file() or _sha(path) != expected.lower():
                raise ValueError('NATIVE_EXPORT_' + kind + '_MISSING_OR_CHANGED:' + relative)
    return dict(proof, native_export_verified=True, output_directory=str(output),
                require_results=bool(require_results), proof_sha256=_sha(proof_path),
                verification_basis='NATIVE_REOPEN_RECEIPT_AND_CURRENT_PROJECT_AND_ASSET_HASHES')


def _geometry_blocked(directory, epoch, log_path=None):
    directory = Path(directory)
    candidates = [directory / name for name in ('admission.json', 'graph-failure.json', 'solve-status.json', 'preflight.json')]
    for path in candidates:
        if not _fresh(path, epoch):
            continue
        record = _read(path)
        status = str(record.get('status', ''))
        error = str(record.get('error', record.get('reason', '')))
        if status.startswith('BLOCKED') or any(word in error for word in BLOCKED_WORDS):
            return True
    if log_path and Path(log_path).is_file():
        tail = Path(log_path).read_text(encoding='utf8', errors='replace')[-30000:]
        if any(word in tail for word in BLOCKED_WORDS):
            return True
    return False


def _verify_prepared(directory, manifest):
    directory = Path(directory).expanduser().resolve()
    proof = _read(directory / 'prepared-proof.json')
    if proof.get('status') != 'PREPARED' or not proof.get('files_sha256'):
        raise ValueError('PREPARED_HASH_PROOF_REQUIRED')
    if proof.get('project_id') != manifest['project_id']:
        raise ValueError('PREPARED_PROJECT_ID_MISMATCH')
    if proof.get('surface_model','VISION')!=manifest.get('config',{}).get('surface_model','VISION'):
        raise ValueError('PREPARED_SURFACE_MODEL_MISMATCH')
    if _shared_entry_option(proof,manifest['project_id'])!=_shared_entry_option(manifest,manifest['project_id']):
        raise ValueError('PREPARED_SHARED_ENTRY_OPTION_MISMATCH: 共边规则已更改，请先重新生成参考面')
    if proof.get('survey_manifest_sha256') != manifest['manifest_sha256']:
        raise ValueError('PREPARED_SURVEY_MANIFEST_SHA256_MISMATCH')
    expected_provider = manifest.get('config', {}).get('primary_provider',
        'Esri' if manifest['project_id'] == 'Plan' else 'Google')
    if not proof.get('primary_provider') and manifest.get('_primary_provider_explicit'):
        raise ValueError('PREPARED_PRIMARY_IMAGERY_UNBOUND: 请按所选主影像重新生成通行网络')
    if proof.get('primary_provider') and proof['primary_provider'] != expected_provider:
        raise ValueError('PREPARED_PRIMARY_IMAGERY_MISMATCH: 换主影像后需重新生成通行网络')
    for name, expected in proof['files_sha256'].items():
        file = _inside(directory / name, directory, 'PREPARED_PATH_ESCAPE')
        if not file.is_file() or _sha(file) != expected:
            raise ValueError('PREPARED_FILES_CHANGED:' + name)
    surface=_read(directory/'design-surfaces.json')
    bound=surface.get('routing_policy',{}).get('allow_shared_boundary_entry',manifest['project_id']=='Plan')
    if type(bound) is not bool or bound!=_shared_entry_option(proof,manifest['project_id']):
        raise ValueError('PREPARED_SURFACE_SHARED_ENTRY_POLICY_MISMATCH')
    admission = _read(directory / 'admission.json')
    if admission.get('status') != 'ADMITTED_RESEARCH' or admission.get('blocking_reasons'):
        raise ValueError('PREPARED_GEOMETRY_BLOCKED')
    return directory


def _seal_prepared(directory, epoch, manifest, run_id):
    directory = Path(directory)
    for name in ('admission.json', 'design-surfaces.json'):
        if not _fresh(directory / name, epoch):
            raise ValueError('CURRENT_PREPARED_OUTPUT_MISSING:' + name)
    admission = _read(directory / 'admission.json')
    if admission.get('status') != 'ADMITTED_RESEARCH' or admission.get('blocking_reasons'):
        raise ValueError('PREPARED_GEOMETRY_BLOCKED')
    surface=_read(directory / 'design-surfaces.json')
    option=_shared_entry_option(manifest,manifest['project_id'])
    surface_option=surface.get('routing_policy',{}).get('allow_shared_boundary_entry',manifest['project_id']=='Plan')
    if type(surface_option) is not bool or surface_option!=option:
        raise ValueError('PREPARED_SURFACE_SHARED_ENTRY_POLICY_MISMATCH')
    files = {p.relative_to(directory).as_posix(): _sha(p) for p in directory.rglob('*')
             if p.is_file() and p.name != 'prepared-proof.json' and not p.name.endswith('.tmp')}
    proof = dict(status='PREPARED', run_id=run_id, project_id=manifest['project_id'], files_sha256=files,
                 surface_model=manifest.get('config',{}).get('surface_model','VISION'),
                 allow_shared_boundary_entry=option,
                 primary_provider=manifest.get('config', {}).get('primary_provider',
                    'Esri' if manifest['project_id']=='Plan' else 'Google'),
                 survey_manifest_sha256=manifest['manifest_sha256'], publication_status='PROVISIONAL', sealed_utc=_utc())
    _atomic(directory / 'prepared-proof.json', proof)
    return directory.resolve()


def _validate_results(directory, epoch):
    directory = Path(directory)
    hashes = {}
    for mode in ('COST', 'LENGTH'):
        base = directory / 'delivery' / mode
        for name in ('design-records.json', 'verification.json', 'accounting.json'):
            path = base / name
            if not _fresh(path, epoch):
                raise ValueError('CURRENT_SOLVER_RESULT_MISSING:' + mode + ':' + name)
            hashes[path.relative_to(directory).as_posix()] = _sha(path)
        package = _read(base / 'design-records.json')
        verification = _read(base / 'verification.json')
        accounting = _read(base / 'accounting.json')
        if set(package.get('layers', {})) != LAYER_NAMES or set(package.get('schema', {})) != LAYER_NAMES:
            raise ValueError('RESULT_EIGHT_LAYER_SCHEMA_REQUIRED:' + mode)
        if sum(len(fields) for fields in package['schema'].values()) != 141:
            raise ValueError('RESULT_141_BUSINESS_FIELDS_REQUIRED:' + mode)
        if package.get('publication_status') != 'PROVISIONAL' or verification.get('status') != 'PASS':
            raise ValueError('CURRENT_RESULT_VERIFICATION_NOT_PASS:' + mode)
        total = accounting.get('total_mad')
        if type(total) not in (int, float) or not math.isfinite(total) or total < 0:
            raise ValueError('CURRENT_ACCOUNTING_REQUIRED:' + mode)
    _atomic(directory / 'multisource-result-proof.json', dict(status='SOLVED', files_sha256=hashes,
        verified_utc=_utc(), publication_status='PROVISIONAL', native_export_verified=False))
    return directory / 'multisource-result-proof.json'


def run_job(request_path, runtime_root):
    """Return 0 prepared/solved, 1 failed, 2 cancelled, or 3 geometry-blocked."""
    out, lock = None, None
    run_id = uuid.uuid4().hex
    request_path, runtime = Path(request_path).resolve(), Path(runtime_root).resolve()
    def emit(status, persist=True, **details):
        data = dict(status=status, run_id=run_id, time_utc=_utc(),
                    output_directory=str(out) if out else None, **details)
        if persist and out:
            _atomic(out / 'run-status.json', data)
        print(json.dumps(data, ensure_ascii=False, allow_nan=False), flush=True)
        return data
    try:
        request = _read(request_path)
        mode = request.get('mode', 'ALL')
        if mode not in {'PREPARE', 'SOLVE', 'ALL'}:
            raise ValueError('MODE_MUST_BE_PREPARE_SOLVE_OR_ALL')
        if request.get('accepted_research_assumptions') is not True:
            raise ValueError('RESEARCH_ASSUMPTIONS_MUST_BE_EXPLICITLY_ACCEPTED')
        manifest_path = Path(request['survey_manifest'])
        manifest = resolve_manifest(manifest_path if manifest_path.is_absolute() else request_path.parent / manifest_path)
        if manifest.get('solver_kind') == 'GENERIC':
            sys.path.insert(0, str(runtime / 'multisource_runtime'))
            from generic_project_job import run_job as run_generic_job
            return run_generic_job(request_path, runtime)
        manifest = _select_primary_provider(manifest, request)
        manifest = _select_surface_model(manifest,request)
        manifest = _select_shared_entry_option(manifest,request)
        output = Path(request['output_directory']).expanduser()
        output = (output if output.is_absolute() else request_path.parent / output).resolve()
        if output == runtime or output.is_relative_to(runtime):
            raise ValueError('OUTPUT_CANNOT_WRITE_RUNTIME')
        if output == Path(manifest['data_directory']) or output.is_relative_to(manifest['data_directory']):
            raise ValueError('OUTPUT_INSIDE_SURVEY_DATA')
        prepared = None
        output.mkdir(parents=True, exist_ok=True)
        lock = output / '.multisource-job.lock'
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            lock = None
            raise ValueError('OUTPUT_JOB_ALREADY_RUNNING_OR_LOCKED')
        os.write(fd, run_id.encode()); os.close(fd)
        out = output
        parent_prepared = None
        parent_prepared_proof_sha = None
        if mode == 'SOLVE':
            value = Path(request['prepared_directory'])
            prepared = _verify_prepared(value if value.is_absolute() else request_path.parent / value, manifest)
            parent_prepared = prepared
            parent_prepared_proof_sha = _sha(prepared/'prepared-proof.json')
        logs = out / 'logs' / run_id; logs.mkdir(parents=True)
        stage_dir = out / 'stage-requests'; stage_dir.mkdir(exist_ok=True)
        executed = stage_dir / 'executed' / run_id; executed.mkdir(parents=True)
        _copy_data(manifest['data_directory'], out / 'survey-data', manifest['manifest_directory'],
            project_data_sha256=manifest.get('project_data_sha256'), manifest_path=manifest['manifest_path'])
        runtime_manifest = _remap(manifest, Path(manifest['data_directory']), out / 'survey-data')
        shutil.copy2(manifest['manifest_path'], out / 'survey-manifest.source.json')
        _atomic(out / 'resolved-survey.json', runtime_manifest)
        dependencies = _dependency_config(request, manifest, request_path.parent)
        phases = select_phases(runtime_manifest, mode, request)
        environment = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
            QT_QPA_PLATFORM='offscreen', FIBERWEAVE_SOLVER_ENGINE=str(runtime),
            FIBERWEAVE_MULTISOURCE_OUTPUT=str(out),
            PYTHONPATH=str(runtime) + os.pathsep + str(runtime.parent / 'vendor') + os.pathsep + os.environ.get('PYTHONPATH', ''))
        cancel = out / 'cancel.request'
        timings, stage_requests, geometry_blocked, cache = [], {}, False, None
        native_verified = False
        start_epoch = time.time()
        def timing(phase, status, started, started_utc, **values):
            row = dict(phase=phase['key'], label=phase['label'], status=status,
                started_utc=started_utc, finished_utc=_utc(), elapsed_seconds=time.perf_counter()-started,
                timeout_seconds=values.pop('timeout_seconds', phase['timeout_seconds']), clock='time.perf_counter', **values)
            timings.append(row)
            _atomic(out / 'stage-timings.json', timings)
            csv_path = out / 'stage-timings.csv'; temp = csv_path.with_suffix('.csv.tmp')
            columns = ('phase', 'label', 'status', 'started_utc', 'finished_utc', 'elapsed_seconds', 'timeout_seconds', 'exit_code', 'log')
            with temp.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore'); writer.writeheader(); writer.writerows(timings)
            os.replace(temp, csv_path)
        emit('RUNNING', event='JOB_STARTED', project_id=manifest['project_id'], mode=mode,
             primary_provider=manifest['config']['primary_provider'])
        for index, phase in enumerate(phases):
            key = phase['key']; started, started_utc = time.perf_counter(), _utc()
            if cancel.exists():
                emit('CANCELLED', phase=key); return 2
            if key == 'research_review' and not _confirmed_review(runtime_manifest):
                timing(phase, 'SKIPPED_NOT_CONFIGURED', started, started_utc); continue
            if phase.get('vision') and cache:
                timing(phase, 'CACHE_REUSED', started, started_utc, new_inference_performed=False)
                emit('RUNNING', event='STAGE_COMPLETED', phase=key, stage_status='CACHE_REUSED'); continue
            if geometry_blocked and phase['category'] == 'SOLVE':
                emit('BLOCKED_GEOMETRY', phase=key, prepared_directory=str(prepared) if prepared else None,
                     surface_preview_files=_preview_files(out)); return 3
            if (phase['category'] == 'SOLVE' or (mode == 'SOLVE' and key == 'export_surfaces')) and prepared:
                _verify_prepared(prepared, manifest)
            options = runtime_manifest.get('phases', {}).get(key, {})
            timeout = options.get('timeout_seconds', phase['timeout_seconds'])
            if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 300:
                raise ValueError('PHASE_TIMEOUT_OUT_OF_RANGE:' + key)
            if key == 'prepare_inputs':
                payload = dict(project_id=manifest['project_id'], mode=mode, job_mode=mode,
                    manifest=runtime_manifest, dependency_config=dependencies, output_directory=str(out),
                    job_output_directory=str(out), stage_request_directory=str(stage_dir), runtime_root=str(runtime),
                    prepared_directory=str(prepared) if prepared else None, job_request=request)
            else:
                file = stage_dir / (phase['request_key'] + '.json')
                if not file.is_file():
                    raise ValueError('PROJECT_REQUEST_BUILDER_OUTPUT_MISSING:' + str(file))
                payload = _read(file)
                payload.setdefault('job_output_directory', str(out))
                payload.setdefault('runtime_root', str(runtime))
                payload.setdefault('dependency_config', dependencies)
                payload.setdefault('accepted_research_assumptions', True)
                if prepared and phase['category'] == 'SOLVE':
                    payload.setdefault('surface_directory', str(prepared))
            payload.update(deepcopy(phase.get('request_defaults',{})))
            payload.update(deepcopy(options.get('request', {})))
            if phase['request_key'] in {'surfaces','primitive_surfaces','three_class_surfaces','manual_revision_apply','solver'}:
                payload['allow_shared_boundary_entry']=runtime_manifest['config']['allow_shared_boundary_entry']
            if phase['request_key'] in {'surfaces','export'}:
                # The user's analysis choice also controls the native preview;
                # stale per-stage manifest options cannot silently change it.
                payload['primary_provider']=runtime_manifest['config']['primary_provider']
            if key=='plan_ground_footprints':
                provider=runtime_manifest['config']['primary_provider']
                image=out/'vision'/provider/'imagery/source_imagery.tif'
                if not image.is_file():raise ValueError('GROUND_RECONSTRUCTION_PRIMARY_IMAGE_REQUIRED')
                payload['config']=dict(payload.get('config',{}),source_refs=[dict(path=str(image),
                    sha256=_sha(image),provider=provider,role='FROZEN_GROUND_RESEARCH_IMAGE_NOT_SURVEY')])
            if 'output_directory' in payload:
                _inside(payload['output_directory'], out, 'STAGE_OUTPUT_OUTSIDE_JOB')
            stage_requests[phase['request_key']] = payload
            file = executed / (key + '.json'); _atomic(file, payload)
            script = _inside(runtime / 'multisource_runtime' / phase['script'], runtime / 'multisource_runtime', 'STAGE_SCRIPT_OUTSIDE_RUNTIME')
            if not script.is_file():
                raise ValueError('BUNDLED_STAGE_SCRIPT_MISSING:' + phase['script'])
            arguments = phase['arguments'] or ['{request}']
            command = [sys.executable, '-u', '-B', str(script), *[str(file) if x == '{request}' else x for x in arguments]]
            log = logs / (key + '.log')
            emit('RUNNING', event='STAGE_STARTED', phase=key, label=phase['label'],
                 percent=round(index*100/len(phases)), log=str(log), timeout_seconds=timeout)
            epoch = time.time()
            status, exit_code = _run_stage(command, log, timeout, cancel, environment, emit, key)
            target = Path(payload.get('output_directory', out))
            blocked = _geometry_blocked(target, epoch, log)
            if blocked and not phase.get('optional_candidate'):
                geometry_blocked = True
            elif key in {'surfaces', 'research_review', 'boundary_regularization', 'plan_ground_footprints', 'three_class_surfaces', 'manual_revision_apply', 'primitive_surfaces'} and _fresh(target/'admission.json', epoch):
                geometry_blocked = _read(target/'admission.json').get('status') != 'ADMITTED_RESEARCH'
            candidate_rejected=phase.get('optional_candidate') and status not in {'PASS','CANCELLED'}
            timing(phase, 'REJECTED_CANDIDATE' if candidate_rejected else ('BLOCKED_GEOMETRY' if blocked else status), started, started_utc,
                   timeout_seconds=timeout, exit_code=exit_code, log=str(log))
            if status == 'CANCELLED':
                emit('CANCELLED', phase=key, log=str(log), surface_preview_files=_preview_files(out)); return 2
            if candidate_rejected:
                emit('RUNNING',event='CANDIDATE_REJECTED',phase=key,log=str(log),
                    reason='该搜索候选未完成或未通过；保留其它已核验候选，最终仍须完整核验。')
                continue
            pending_boundary_preview = (key == 'boundary_regularization' and blocked and status == 'FAILED'
                and all(_fresh(target/name, epoch) for name in ('admission.json','design-surfaces.json',
                    'boundary-regularization-ledger.json','design-surfaces-review-required.json'))
                and _read(target/'admission.json').get('status') == 'BLOCKED')
            if pending_boundary_preview:
                # A reviewed, blocked geometry can be shown, but cannot be
                # sealed for SOLVE. The mandatory guard above stops graphing.
                _read(target/'design-surfaces-review-required.json')
            pending_surface_preview=(key in {'plan_ground_footprints','three_class_surfaces','primitive_surfaces'}
                and geometry_blocked and all(_fresh(target/name,epoch) for name in ('admission.json','design-surfaces.json')))
            if status != 'PASS' and not (blocked and key in {'surfaces', 'research_review'}) and not pending_boundary_preview and not pending_surface_preview:
                emit('BLOCKED_GEOMETRY' if blocked else 'FAILED', phase=key, log=str(log),
                    reason='阶段超时' if status == 'TIMEOUT' else '阶段检查未通过',
                    prepared_directory=str(prepared) if prepared else None,
                    surface_preview_files=_preview_files(out) + _preview_files(prepared)); return 3 if blocked else 1
            if key == 'boundary_regularization':
                for name in ('admission.json', 'design-surfaces.json', 'boundary-regularization-ledger.json'):
                    if not _fresh(target/name, epoch):
                        raise ValueError('CURRENT_BOUNDARY_REGULARIZATION_OUTPUT_MISSING:' + name)
                    _read(target/name)
            for expected in options.get('expected_outputs', []):
                path = _inside(out/expected, out, 'EXPECTED_OUTPUT_OUTSIDE_JOB')
                if not _fresh(path, epoch):
                    raise ValueError('CURRENT_STAGE_OUTPUT_MISSING:' + expected)
            if key == 'prepare_inputs' and mode == 'SOLVE':
                export_request = _read(stage_dir/'export.json')
                clone = Path(export_request['prepared_directory'])
                clone = _inside(clone if clone.is_absolute() else out/clone, out, 'PREPARED_CLONE_OUTSIDE_JOB')
                _verify_prepared(parent_prepared, manifest)
                if _sha(parent_prepared/'prepared-proof.json') != parent_prepared_proof_sha:
                    raise ValueError('PARENT_PREPARED_PROOF_CHANGED_DURING_CLONE')
                prepared = _verify_prepared(clone, manifest)
                if _sha(prepared/'prepared-proof.json') != parent_prepared_proof_sha:
                    raise ValueError('PREPARED_CLONE_NOT_IDENTICAL_TO_PARENT_PROOF')
                parent_proof = _read(parent_prepared/'prepared-proof.json')
                _atomic(out/'prepared-parent-proof.json', dict(status='CLONED_FROZEN_PREPARATION_VERIFIED',
                    parent_prepared_directory=str(parent_prepared), parent_proof_sha256=parent_prepared_proof_sha,
                    cloned_prepared_directory=str(prepared), cloned_proof_sha256=_sha(prepared/'prepared-proof.json'),
                    parent_survey_manifest_sha256=parent_proof.get('survey_manifest_sha256'),
                    project_id=parent_proof['project_id'],
                    files_sha256=parent_proof['files_sha256'], parent_prepared_modified=False, verified_utc=_utc()))
            if key == 'prepare_inputs':
                cache_started, cache_utc = time.perf_counter(), _utc()
                cache_phase = _phase('vision_cache_validation', '验证并复制影像推理缓存',
                    'SOLVE' if mode == 'SOLVE' else 'PREPARE', '', '', timeout=300)
                key = cache_phase['key']
                try:
                    cache = _cache_directory(runtime_manifest, out)
                    if mode == 'SOLVE' and cache is None:
                        raise ValueError('SOLVE_VISION_CACHE_REQUIRED: frozen Google/Esri imagery must be available')
                except Exception as error:
                    timing(cache_phase, 'FAIL', cache_started, cache_utc,
                        new_inference_performed=False, error=str(error))
                    raise
                if cache:
                    timing(cache_phase, 'CACHE_REUSED', cache_started, cache_utc,
                        new_inference_performed=False, execution='CACHE_REUSED',
                        cache_reuse_proof=str(cache/'cache-reuse-proof.json'),
                        cache_reuse_proof_sha256=_sha(cache/'cache-reuse-proof.json'))
                key = phase['key']
            if key in {'surfaces', 'research_review', 'boundary_regularization', 'plan_ground_footprints', 'three_class_surfaces', 'manual_revision_apply','primitive_surfaces'}:
                prepared = target.resolve()
            if key in {'export_surfaces', 'export_results'}:
                native = verify_native_export(out, require_results=key == 'export_results')
                current_projects = ['通行网络与待核项.qgz'] if key == 'export_surfaces' else ['候选_COST.qgz', '候选_LENGTH.qgz']
                if not _fresh(out/'native-export-proof.json', epoch) or any(not _fresh(out/name, epoch) for name in current_projects):
                    raise ValueError('NATIVE_EXPORT_CURRENT_REOPEN_RECEIPT_REQUIRED')
                native_verified = native['native_export_verified']
            if key == 'export_surfaces' and not geometry_blocked and mode != 'SOLVE':
                prepared = _seal_prepared(prepared, start_epoch, manifest, run_id)
            emit('RUNNING', event='STAGE_COMPLETED', phase=key, stage_status='BLOCKED_GEOMETRY' if blocked else status)
        if geometry_blocked:
            emit('BLOCKED_GEOMETRY', phase='surfaces', prepared_directory=str(prepared) if prepared else None,
                 surface_preview_files=_preview_files(out), native_export_verified=native_verified); return 3
        if mode == 'PREPARE':
            native = verify_native_export(out)
            prepared = _seal_prepared(prepared, start_epoch, manifest, run_id)
            emit('PREPARED', percent=100, prepared_directory=str(prepared),
                 surface_preview_files=_preview_files(out), native_export_verified=native['native_export_verified'],
                 native_export_proof=str(out/'native-export-proof.json')); return 0
        if mode == 'ALL':
            _seal_prepared(prepared, start_epoch, manifest, run_id)
        solver = stage_requests.get('solver', {})
        proof = _validate_results(solver.get('output_directory', out/'solve'), start_epoch)
        native = verify_native_export(out, require_results=True)
        result_proof = _read(proof)
        result_proof.update(native_export_verified=True, native_export_proof_sha256=native['proof_sha256'])
        _atomic(proof, result_proof)
        emit('COMPLETE', percent=100, result_manifest=str(proof), prepared_directory=str(prepared),
             surface_preview_files=_preview_files(out), publication_status='PROVISIONAL',
             native_export_verified=native['native_export_verified'],
             native_export_proof=str(out/'native-export-proof.json')); return 0
    except Exception as error:
        emit('FAILED', phase=locals().get('key', 'request'), reason=str(error),
             log=str(locals().get('log', '')), surface_preview_files=_preview_files(out) if out else [])
        return 1
    finally:
        if lock and lock.exists():
            try:
                if lock.read_text() == run_id:
                    lock.unlink()
            except OSError:
                pass


def _preview_files(output):
    if not output:
        return []
    words = ('surface', 'preview', 'blocked', 'unknown', 'entry', 'hypotheses', 'review')
    return [str(p) for p in Path(output).rglob('*') if p.is_file()
            and p.suffix.lower() in {'.geojson', '.gpkg', '.png', '.html'}
            and any(word in p.name.lower() for word in words)
            and 'survey-data' not in p.parts and 'vision' not in p.parts]
