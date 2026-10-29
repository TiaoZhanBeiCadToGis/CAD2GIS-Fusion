"""Source-bound review sessions shared by web jobs and the current corpus.

The parent delivery is read-only. Mutable point tables, hashed previews and
derived packages live in a separate workspace. Numerical validation never
grants engineering approval.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from uuid import uuid4

import numpy as np
from pyproj import CRS, Transformer
from shapely.affinity import affine_transform
from shapely.geometry import box, mapping, shape
from shapely.ops import transform

from .control_points import fit_control_points, calibrate_geometries, verify_report, digest
from .design.locking import interprocess_lock, InterprocessLockError
from .source_replay import load_bundle, file_hash, source_handles


LAYERS = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')
SCHEMA = 'fiberweave-delivery-review-1'


class DeliveryReviewError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def atomic_json(path, value):
    path = Path(path)
    if os.path.normcase(str(path.absolute())) != os.path.normcase(str(path.resolve(strict=False))):
        raise DeliveryReviewError('Review output path contains a symbolic link or directory junction')
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.write-' + uuid4().hex[:12] + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def safe_path(root, relative, *, exists=True):
    root = Path(root)
    text = str(relative).replace('\\', '/')
    parts = PurePosixPath(text)
    if parts.is_absolute() or '..' in parts.parts or ':' in text or not text:
        raise DeliveryReviewError('Invalid artifact path')
    candidate = root.joinpath(*parts.parts)
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root.resolve()) or os.path.normcase(str(candidate.absolute())) != os.path.normcase(str(resolved)):
        raise DeliveryReviewError('Artifact path contains a link or escapes its delivery')
    if exists and not resolved.exists():
        raise DeliveryReviewError('Artifact does not exist', 404)
    return resolved


def json_value(value):
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if isinstance(value, np.generic):
        return json_value(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def bounds(geometries):
    values = [shape(g).bounds for g in geometries if g]
    values = [v for v in values if len(v) == 4 and all(map(math.isfinite, v))]
    return [min(v[0] for v in values), min(v[1] for v in values), max(v[2] for v in values), max(v[3] for v in values)] if values else None


def inverse_affine(matrix):
    if len(matrix) != 6 or not all(math.isfinite(float(v)) for v in matrix):
        raise DeliveryReviewError('Invalid recorded source affine')
    a, b, d, e, x, y = map(float, matrix)
    determinant = a * e - b * d
    if abs(determinant) < 1e-15:
        raise DeliveryReviewError('Recorded source affine is singular')
    return [e/determinant, -b/determinant, -d/determinant, a/determinant,
            (b*y-e*x)/determinant, (d*x-a*y)/determinant]


class DeliveryReview:
    def __init__(self, output_root, project_root, job_resolver=None, registered_deliveries=None):
        self.output_root = Path(output_root).resolve()
        self.project_root = Path(project_root).resolve()
        self.corpus_root = self.project_root / 'data/cad_input'
        self.workspace = safe_path(self.output_root, '_delivery_reviews', exists=False)
        self.job_resolver = job_resolver
        self.registered_deliveries = {key: Path(value).resolve() for key, value in (registered_deliveries or {}).items()}
        self._cache = {}

    @staticmethod
    def identifier(value):
        if (not isinstance(value, str) or not 1 <= len(value) <= 180 or not value[0].isalnum()
                or any(not (c.isalnum() or c in '_.-') for c in value) or value in {'.', '..'}):
            raise DeliveryReviewError('Invalid review identifier')
        return value

    @staticmethod
    def api_base(kind, identifier):
        return f'/delivery-review/{kind}/{identifier}'

    def catalog(self):
        path = self.corpus_root / 'current.json'
        if not path.is_file():
            return {'schema_version': SCHEMA, 'phase': None, 'drawings': [], 'items': []}
        current = read_json(path)
        entries = [dict(kind='corpus', id=row['id'], title=row.get('title') or row['id'],
                        source_sha256=row['source_sha256'], api_base=self.api_base('corpus', row['id']))
                   for row in current.get('drawings', [])
                   if safe_path(self.corpus_root, row['delivery'], exists=False).is_dir()]
        return {'schema_version': SCHEMA, 'phase': current.get('phase'), 'drawings': entries, 'items': entries}

    def _root(self, kind, identifier):
        identifier = self.identifier(identifier)
        if kind == 'gallery':
            from . import deliverable_gallery
            item = deliverable_gallery.find_item(identifier)
            return deliverable_gallery.prepare_project(item).parent, item.get('phase'), item.get('source_sha256')
        if kind == 'package':
            if identifier not in self.registered_deliveries:
                raise DeliveryReviewError('Delivery is not registered in this local session', 404)
            return self.registered_deliveries[identifier], None, None
        if kind == 'job':
            root = safe_path(self.output_root, identifier)
            if self.job_resolver:
                resolved = Path(self.job_resolver(identifier)).resolve()
                if resolved != root:
                    raise DeliveryReviewError('Job directory differs from its registered output', 409)
            elif read_json(safe_path(root, 'job.json')).get('status') != 'completed':
                raise DeliveryReviewError('Job has not completed', 409)
            return root, None, None
        if kind == 'corpus':
            current = read_json(safe_path(self.corpus_root, 'current.json'))
            row = next((row for row in current.get('drawings', []) if row['id'] == identifier), None)
            if row is None:
                raise DeliveryReviewError('Drawing is not in the current corpus', 404)
            root = safe_path(self.corpus_root, row['delivery'])
            return root, current.get('phase'), row['source_sha256'].lower()
        if kind == 'version':
            version = read_json(safe_path(self.workspace, f'versions/{identifier}/version.json'))
            if version.get('id') != identifier or version.get('status') not in {'DERIVED_DELIVERY_REVIEW_REQUIRED'}:
                raise DeliveryReviewError('Derived version is incomplete or unavailable', 409)
            return safe_path(self.workspace, f'versions/{identifier}/delivery'), version.get('phase'), version['source_sha256']
        raise DeliveryReviewError('Review kind must be job, corpus or version')

    def load(self, kind, identifier):
        root, phase, expected_hash = self._root(kind, identifier)
        manifest = read_json(safe_path(root, 'conversion_manifest.json'))
        source_hash = str(manifest.get('source', {}).get('sha256') or '').lower()
        if not re.fullmatch('[a-f0-9]{64}', source_hash) or expected_hash and expected_hash != source_hash:
            raise DeliveryReviewError('Current source binding does not match the delivery', 409)
        binding = read_json(safe_path(root, 'audit/review-workspace/binding.json'))
        if binding.get('source_sha256', '').lower() != source_hash:
            raise DeliveryReviewError('Review workspace belongs to another source', 409)
        evidence = safe_path(root, 'audit/source_evidence')
        try:
            index = load_bundle(evidence, source_hash)
        except (ValueError, OSError, KeyError) as exc:
            raise DeliveryReviewError('Source evidence changed: ' + str(exc), 409) from exc
        index_file_hash = file_hash(safe_path(evidence, 'source_index.json'))
        if binding.get('source_index_sha256') != index_file_hash:
            raise DeliveryReviewError('Source occurrence index differs from the review binding', 409)
        gpkg_root = safe_path(root, 'gpkg')
        candidates = sorted(gpkg_root.glob('*.gpkg'))
        if len(candidates) != 1:
            raise DeliveryReviewError('Delivery must contain exactly one business GeoPackage')
        gpkg = safe_path(root, candidates[0].relative_to(root))
        gpkg_hash = file_hash(gpkg)
        version = read_json(self.workspace / 'versions' / identifier / 'version.json') if kind == 'version' else None
        if version and gpkg_hash != version.get('delivery_sha256'):
            raise DeliveryReviewError('Derived delivery was modified', 409)
        if version:
            for relative, expected in version.get('artifact_hashes', {}).items():
                if file_hash(safe_path(root, relative)) != expected:
                    raise DeliveryReviewError('Derived artifact was modified: ' + relative, 409)
        fingerprint = digest(dict(binding=binding, source_index_sha256=index_file_hash,
                                  gpkg_sha256=gpkg_hash, manifest_sha256=file_hash(root/'conversion_manifest.json'), phase=phase))
        return dict(kind=kind, id=identifier, root=root, phase=phase or binding.get('phase'), manifest=manifest,
                    binding=binding, source_sha256=source_hash, index=index, gpkg=gpkg,
                    source_index_sha256=index_file_hash,gpkg_sha256=gpkg_hash, binding_sha256=fingerprint, version=version)

    def _session(self, context):
        identity = context['kind'] + ':' + context['id'] + ':' + context['binding_sha256']
        key = hashlib.sha256(identity.encode()).hexdigest()[:24]
        return safe_path(self.workspace, 'sessions/' + key, exists=False)

    @contextmanager
    def operation(self, kind, identifier):
        context = self.load(kind, identifier)
        session = self._session(context)
        session.mkdir(parents=True, exist_ok=True)
        try:
            with interprocess_lock(session/'operation', timeout_seconds=30):
                yield self.load(kind, identifier)
        except InterprocessLockError as exc:
            raise DeliveryReviewError('Another review operation is running', 409) from exc

    def _state(self, context):
        path = self._session(context) / 'state.json'
        if path.exists():
            state = read_json(safe_path(self._session(context), 'state.json'))
            if state['binding_sha256'] != context['binding_sha256']:
                raise DeliveryReviewError('Parent delivery changed; previous review state is stale', 409)
            return state
        if context['version']:
            inherited_path = safe_path(context['root'], 'audit/review-workspace/controls.json')
            inherited = read_json(inherited_path)
            inherited.update(binding_sha256=context['binding_sha256'], revision=0, preview=None, versions=[])
            return inherited
        crs = context['binding'].get('crs', {})
        epsg = None
        for candidate in (crs.get('target_epsg'), crs.get('source_epsg')):
            if candidate:
                reference = CRS.from_user_input(candidate)
                if reference.is_projected and all(abs(a.unit_conversion_factor-1)<1e-12 for a in reference.axis_info[:2]):
                    epsg = candidate
                    break
        return dict(schema_version=SCHEMA, revision=0, binding_sha256=context['binding_sha256'],
                    source_sha256=context['source_sha256'], points=[], source_crs='LOCAL',
                    target_crs=f'EPSG:{epsg}' if epsg else '', tolerance_m=None, method='similarity',
                    report=None, preview=None, versions=[], engineering_approval=False)

    def state(self, kind, identifier):
        return self._state(self.load(kind, identifier))

    def _selection(self, context):
        path = self._session(context) / 'selection.json'
        if not path.exists():
            return dict(revision=0, version_id=None, binding_sha256=context['binding_sha256'])
        selection = read_json(path)
        if selection['binding_sha256'] != context['binding_sha256']:
            raise DeliveryReviewError('Parent changed; select a delivery again', 409)
        return selection

    def selected(self, kind, identifier):
        """Resolve the adopted package without rewriting either immutable delivery."""
        context = self.load(kind, identifier)
        if context['version']:
            return context
        selection = self._selection(context)
        if not selection.get('version_id'):
            return context
        selected = self.load('version', selection['version_id'])
        if selected['binding_sha256'] != selection['selected_binding_sha256']:
            raise DeliveryReviewError('Selected delivery changed; compare and select again', 409)
        return selected

    def handover(self, kind, identifier):
        context = self.load(kind, identifier)
        state = self._state(context)
        selection = self._selection(context)
        validation = context['root'] / 'qgis-validation.json'
        packaged = validation.is_file() and read_json(validation).get('passed') is True
        report = state.get('report') or {}
        ready = report.get('status') == 'VALIDATED_AT_CHECK_POINTS'
        versions = []
        for version in state['versions']:
            comparison = version.get('comparison', {})
            versions.append(dict(id=version['id'], api_base=version['api_base'],
                created_at=version['created_at'], selected=selection.get('version_id') == version['id'],
                qgis_passed=version.get('qgis_status', {}).get('passed') is True,
                comparison=comparison, accuracy_class=version.get('accuracy_class')))
        selected = self.selected(kind, identifier)
        selected_api = self.api_base(selected['kind'], selected['id'])
        action = 'inspect'
        message = '核对原图与业务对象；源坐标已随交付保留，可按项目需要补充配准点。'
        if state['points'] and not report:
            action, message = 'fit', '点表已保存，下一步拟合并检查独立残差。'
        elif report and not ready:
            action, message = 'registration', '检查点未通过；请检查点表、坐标系与容差后重新拟合。'
        elif ready and not state.get('preview'):
            action, message = 'preview', '独立检查点通过，下一步在地图查看配准预览。'
        elif ready and state.get('preview'):
            action, message = 'apply', '配准预览已生成，下一步生成并验证独立交付版本。'
        if versions and versions[-1]['qgis_passed'] and not versions[-1]['selected']:
            action, message = 'versions', '新版本已通过 QGIS 重载；比较后可采用为当前交付。'
        if selection.get('version_id'):
            action, message = 'download', '当前交付已采用所选版本，可下载完整工程；父版可随时恢复。'
        if context['version']:
            action, message = 'parent', '当前为独立配准版本；返回父版可比较、采用或继续修订点表。'
        return dict(schema_version='fiberweave-handover-1', source_sha256=context['source_sha256'],
            binding_sha256=context['binding_sha256'], selection=selection, versions=versions,
            next_action=dict(id=action, message=message),
            stages=[dict(id='source', label='原件绑定', status='完成'),
                    dict(id='evidence', label='八层与证据', status='可审阅'),
                    dict(id='registration', label='配准复核', status='已应用' if context['version'] else '检查通过' if ready else '检查未通过' if report else '源坐标交付'),
                    dict(id='package', label='QGIS 重载', status='通过' if packaged else '未通过或未生成'),
                    dict(id='selection', label='当前交付', status='采用配准版本' if selection.get('version_id') else '原转换版本')],
            selected=dict(kind=selected['kind'], id=selected['id'], api_base=selected_api,
                          bundle=self.api_base(kind, identifier)+'/selected/bundle'),
            source_crs=context['manifest'].get('crs'), layer_counts=context['manifest'].get('layer_counts', {}),
            engineering_approval=False)

    def adopt(self, kind, identifier, payload):
        with self.operation(kind, identifier) as context:
            if context['version']:
                raise DeliveryReviewError('Select delivery versions from their parent', 409)
            selection = self._selection(context)
            if (type(payload.get('expected_selection_revision')) is not int
                    or payload['expected_selection_revision'] != selection['revision']
                    or payload.get('binding_sha256') != context['binding_sha256']):
                raise DeliveryReviewError('Selection changed; reload the versions', 409)
            target = context
            version_id = payload.get('version_id')
            if version_id is not None:
                state = self._state(context)
                if not any(v['id'] == version_id for v in state['versions']):
                    raise DeliveryReviewError('Version does not belong to this parent', 409)
                target = self.load('version', version_id)
                parent = target['version']['parent']
                if parent['binding_sha256'] != context['binding_sha256']:
                    raise DeliveryReviewError('Version was created from a different parent', 409)
                if target['version'].get('qgis_status', {}).get('passed') is not True:
                    raise DeliveryReviewError('Version must pass QGIS validation before adoption', 409)
            selection = dict(revision=selection['revision']+1, version_id=version_id,
                binding_sha256=context['binding_sha256'], selected_binding_sha256=target['binding_sha256'],
                source_sha256=context['source_sha256'], engineering_approval=False,
                selected_at=datetime.now(timezone.utc).isoformat())
            atomic_json(self._session(context)/'selections'/f"{selection['revision']:06}.json", selection)
            atomic_json(self._session(context)/'selection.json', selection)
            return selection

    def _token(self, context, state, payload, *, report=False):
        if type(payload.get('expected_revision')) is not int or payload['expected_revision'] != state['revision']:
            raise DeliveryReviewError('Review revision changed; reload the point table', 409)
        if payload.get('binding_sha256') != context['binding_sha256']:
            raise DeliveryReviewError('Source or parent delivery changed; reload the review', 409)
        if report:
            self._validate_point_frames(context, state['points'], state['target_crs'])
            current = state.get('report')
            if not current or payload.get('report_sha256') != current.get('report_sha256'):
                raise DeliveryReviewError('Fitted report changed; fit the current point table', 409)
            verify_report(current)
            if state.get('fit_points_sha256') != digest(state['points']):
                raise DeliveryReviewError('Saved point provenance changed; refit before preview', 409)
            if current.get('source_sha256') != context['source_sha256']:
                raise DeliveryReviewError('Calibration report belongs to another drawing', 409)
            # Recompute the kernel input digest so a modified state file cannot
            # reuse a still-valid report from an earlier point table.
            keys = ('id','role','evidence','source_x','source_y','target_x','target_y')
            values = []
            for point in state['points']:
                normalized = {key: str(point.get(key,'')).strip() if key in ('id','role','evidence') else float(point[key]) for key in keys}
                values.append(normalized)
            if digest(sorted(values,key=lambda p:p['id'])) != current.get('input_sha256'):
                raise DeliveryReviewError('Point table differs from the fitted report; refit before preview', 409)

    @staticmethod
    def _validate_point_frames(context, points, target_crs):
        occurrences = {row['occurrence_id']: row for row in context['index']['records']}
        target = CRS.from_user_input(target_crs) if target_crs else None
        for point in points:
            occurrence_id = point.get('source_occurrence_id')
            if occurrence_id:
                occurrence = occurrences.get(occurrence_id)
                if occurrence is None:
                    raise DeliveryReviewError('Point source occurrence is absent from this drawing')
                if occurrence.get('layout') != 'Model':
                    raise DeliveryReviewError('Calibration source points must belong to the Model layout, not paper space')
            point_crs = point.get('target_crs')
            if point_crs and (target is None or not CRS.from_user_input(point_crs).equals(target)):
                raise DeliveryReviewError('Point target CRS differs from the control table target CRS; convert or repick the target coordinates')

    def save_state(self, kind, identifier, payload):
        with self.operation(kind, identifier) as context:
            state = self._state(context)
            self._token(context, state, payload)
            if context['version']:
                raise DeliveryReviewError('This derived version is already calibrated; reopen its parent', 409)
            if str(payload.get('source_sha256', '')).lower() != context['source_sha256']:
                raise DeliveryReviewError('Control table belongs to a different drawing')
            if payload.get('source_crs', 'LOCAL') != 'LOCAL':
                raise DeliveryReviewError('Web source points must use native LOCAL drawing coordinates')
            points = payload.get('points')
            if not isinstance(points, list) or len(points) > 1000:
                raise DeliveryReviewError('Control points must be a list of at most 1000 rows')
            occurrences = {r['occurrence_id'] for r in context['index']['records']}
            parsed, seen = [], set()
            for raw in points:
                if not isinstance(raw, dict):
                    raise DeliveryReviewError('Every control point must be an object')
                point = deepcopy(raw)
                point['id'] = str(point.get('id', '')).strip()
                if not point['id'] or point['id'] in seen or len(point['id']) > 200:
                    raise DeliveryReviewError('Every control point needs a unique ID')
                seen.add(point['id'])
                if point.get('role') not in {'control', 'check'}:
                    raise DeliveryReviewError('Every point needs a control/check role')
                if str(point.get('source_sha256', '')).lower() != context['source_sha256']:
                    raise DeliveryReviewError('Point belongs to a different source drawing')
                if point.get('reference_kind') not in {'survey', 'basemap', 'other'}:
                    raise DeliveryReviewError('Point reference_kind must be survey, basemap or other')
                if point.get('source_occurrence_id') and point['source_occurrence_id'] not in occurrences:
                    raise DeliveryReviewError('Point source occurrence is absent from this drawing')
                for key in ('source_x', 'source_y', 'target_x', 'target_y'):
                    if point.get(key) in (None, ''):
                        point[key] = None
                        continue
                    point[key] = float(point[key])
                    if not math.isfinite(point[key]):
                        raise DeliveryReviewError('Point coordinates must be finite')
                point['source_sha256'] = context['source_sha256']
                parsed.append(point)
            method = payload.get('method', 'similarity')
            if method not in {'similarity', 'affine'}:
                raise DeliveryReviewError('Unknown calibration method')
            target_crs = str(payload.get('target_crs', '')).strip()
            if target_crs:
                target = CRS.from_user_input(target_crs)
                if not target.is_projected or any(abs(a.unit_conversion_factor-1)>1e-12 for a in target.axis_info[:2]):
                    raise DeliveryReviewError('Target CRS must use projected metres')
            self._validate_point_frames(context, parsed, target_crs)
            tolerance = payload.get('tolerance_m')
            if tolerance is not None:
                tolerance = float(tolerance)
                if not math.isfinite(tolerance) or tolerance <= 0:
                    raise DeliveryReviewError('A positive project tolerance in metres is required')
            state.update(revision=state['revision']+1, points=parsed, source_crs='LOCAL', target_crs=target_crs,
                         tolerance_m=tolerance, method=method, report=None, preview=None,fit_points_sha256=None)
            atomic_json(self._session(context)/'state.json', state)
            return state

    def fit(self, kind, identifier, payload):
        with self.operation(kind, identifier) as context:
            state = self._state(context)
            self._token(context, state, payload)
            if not state['points']:
                raise DeliveryReviewError('Add independently sourced control/check points before fitting')
            if not state['target_crs'] or state['tolerance_m'] is None:
                raise DeliveryReviewError('Set a projected target CRS and the project tolerance before fitting')
            if state.get('source_crs') != 'LOCAL':
                raise DeliveryReviewError('Web source points must use native LOCAL drawing coordinates')
            self._validate_point_frames(context, state['points'], state['target_crs'])
            if any(not str(p.get('evidence','')).strip() or any(p.get(k) is None for k in ('source_x','source_y','target_x','target_y')) for p in state['points']):
                raise DeliveryReviewError('Complete every point pair and its evidence reference before fitting')
            report = fit_control_points(state['points'], source_crs='LOCAL', target_crs=state['target_crs'],
                        tolerance_m=state['tolerance_m'], method=state['method'], source_sha256=context['source_sha256'])
            # Keep canonical report hashing intact. Reference authority belongs
            # to the session/preview receipt, not an altered kernel report.
            state.update(report=report, preview=None,fit_points_sha256=digest(state['points']))
            atomic_json(self._session(context)/'reports'/f"{report['report_sha256'][:24]}.json", report)
            atomic_json(self._session(context)/'state.json', state)
            return state

    @staticmethod
    def _source_geometry(record):
        if record.get('wcs_error'):
            return None
        return record.get('geometry_wcs') or (record.get('geometry') if not record.get('insert_chain') else None)

    def _to_native(self, geometry, frame_crs, context):
        binding = context['binding']
        if binding.get('registration'):
            params = binding['registration']['parameters']
            a, origin, target = np.array(params['matrix']), np.array(params['source_origin']), np.array(params['target_origin'])
            inv = np.linalg.inv(a)
            shift = origin - inv @ target
            target_crs = binding['registration']['target_crs']
            if frame_crs is None:
                raise DeliveryReviewError('Calibrated delivery CRS is missing')
            geometry = transform(Transformer.from_crs(frame_crs, target_crs, always_xy=True).transform, geometry)
            return affine_transform(geometry, [*inv[0], *inv[1], *shift])
        crs = binding.get('crs', {})
        source_epsg = crs.get('source_epsg')
        if source_epsg:
            if frame_crs is None:
                raise DeliveryReviewError('Delivery CRS is missing; native inverse cannot be proven')
            geometry = transform(Transformer.from_crs(frame_crs, source_epsg, always_xy=True).transform, geometry)
        elif frame_crs is not None:
            raise DeliveryReviewError('Source CRS is missing; native inverse cannot be proven')
        geodata = binding.get('geodata_transform')
        if not isinstance(geodata, dict) or type(geodata.get('applied')) is not bool:
            raise DeliveryReviewError('Recorded GEODATA transform status is missing')
        if geodata['applied']:
            geometry = affine_transform(geometry, inverse_affine(geodata.get('matrix', [])))
        return geometry

    def _business(self, context):
        key = context['binding_sha256']
        if key in self._cache:
            return deepcopy(self._cache[key])
        import pyogrio
        occurrences = {}
        for record in context['index']['records']:
            root = (record.get('insert_chain') or [record['handle']])[0]
            for handle in {root, record['handle']}:
                occurrences.setdefault(handle, []).append(record['occurrence_id'])
        features, errors = [], []
        present = {name for name, _ in pyogrio.list_layers(context['gpkg'])}
        for layer in LAYERS:
            if layer not in present:
                continue
            frame = pyogrio.read_dataframe(context['gpkg'], layer=layer, fid_as_index=True)
            projector = Transformer.from_crs(frame.crs, 4326, always_xy=True) if frame.crs else None
            for fid, row in frame.iterrows():
                geometry = row.geometry
                if geometry is None or geometry.is_empty:
                    continue
                props = json_value({k: row[k] for k in frame.columns if k != frame.geometry.name})
                handles = source_handles(props)
                native = None
                try:
                    native = mapping(self._to_native(geometry, frame.crs, context))
                except (ValueError, TypeError) as exc:
                    errors.append(str(exc))
                geographic = mapping(transform(projector.transform, geometry)) if projector else None
                ids = sorted({o for handle in handles for o in occurrences.get(handle, [])})
                features.append(dict(type='Feature', id=f'{layer}:{fid}', layer=layer,
                    geometry=json_value(geographic), native_geometry=json_value(native),
                    delivery_geometry=json_value(mapping(geometry)), delivery_crs=str(frame.crs) if frame.crs else None,
                    properties=props, source_handles=handles, source_occurrence_ids=ids, source_occurrences=ids))
        result = dict(type='FeatureCollection', features=features, coordinate_reference='EPSG:4326',
            native_coordinate_reference='NATIVE_LAYOUT_WCS', source_sha256=context['source_sha256'],
            binding_sha256=key, native_errors=sorted(set(errors)), total=len(features))
        if len(self._cache) >= 8:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = deepcopy(result)
        return result

    def business(self, kind, identifier):
        return self._business(self.load(kind, identifier))

    def source(self, kind, identifier, *, layout='Model', bbox=None, q='', offset=0, limit=1000, occurrence_ids=None, handles=None):
        context = self.load(kind, identifier)
        if offset < 0 or not 1 <= limit <= 5000:
            raise DeliveryReviewError('Use offset >= 0 and limit between 1 and 5000')
        window = None
        if bbox:
            values = [float(v) for v in bbox.split(',')] if isinstance(bbox, str) else list(bbox)
            if len(values)!=4 or not all(map(math.isfinite, values)) or values[0]>values[2] or values[1]>values[3]:
                raise DeliveryReviewError('bbox must contain ordered native xmin,ymin,xmax,ymax')
            window = box(*values)
        occurrence_ids = set(occurrence_ids or [])
        handles = {h.upper() for h in handles or []}
        business_by_occurrence = {}
        for feature in self._business(context)['features']:
            for occurrence in feature['source_occurrence_ids']:
                business_by_occurrence.setdefault(occurrence, []).append(feature['id'])
        matches, total, unsupported = [], 0, 0
        for record in context['index']['records']:
            if layout and record['layout'] != layout:
                continue
            total += 1
            geometry = self._source_geometry(record)
            if not geometry:
                unsupported += 1
            root = (record.get('insert_chain') or [record['handle']])[0]
            if occurrence_ids and record['occurrence_id'] not in occurrence_ids:
                continue
            if handles and record['handle'] not in handles and root not in handles:
                continue
            if q and q.casefold() not in json.dumps({k:record.get(k) for k in ('handle','layer','effective_layer','text','block_name','type')}, ensure_ascii=False).casefold():
                continue
            if window is not None and (not geometry or not shape(geometry).intersects(window)):
                continue
            props = {k:v for k,v in record.items() if k not in {'geometry','geometry_wcs','bounds'}}
            props.update(root_handle=root, business_ids=business_by_occurrence.get(record['occurrence_id'], []))
            matches.append(dict(type='Feature', id=record['occurrence_id'], geometry=geometry, properties=props))
        page = matches[offset:offset+limit]
        return dict(type='FeatureCollection', features=page, source_sha256=context['source_sha256'],
                    binding_sha256=context['binding_sha256'], total=total, matched=len(matches), offset=offset,
                    limit=limit, returned=len(page), has_more=offset+len(page)<len(matches), unsupported_count=unsupported,
                    coordinate_reference='NATIVE_LAYOUT_WCS')

    def metadata(self, kind, identifier):
        context = self.load(kind, identifier)
        state = self._state(context)
        business = self._business(context)
        layouts = context['index']['layout_counts']
        layout_bounds = {layout: bounds(self._source_geometry(r) for r in context['index']['records'] if r['layout']==layout) for layout in layouts}
        api = self.api_base(kind, identifier)
        candidates = dict(original_cad='audit/source_evidence/'+context['index'].get('original_file','original.dwg'),
                          source_dxf='audit/source_evidence/source.dxf', qgis_project='FiberWeave.qgz',
                          source_qgis_project='SourceCAD.qgz', workflow='workflow.html',
                          geopackage=context['gpkg'].relative_to(context['root']).as_posix(),
                          source_index='audit/source_evidence/source_index.json')
        artifacts = {key:api+'/files/'+path for key,path in candidates.items() if (context['root']/path).is_file()}
        version = context['version']
        return dict(schema_version=SCHEMA, kind=kind, id=identifier, title=context['manifest']['source']['name'],
            source_name=context['manifest']['source']['name'], source_sha256=context['source_sha256'],
            source_index_sha256=context['source_index_sha256'], binding_sha256=context['binding_sha256'],
            phase=context['phase'], crs=context['binding'].get('crs'), geodata_transform=context['binding'].get('geodata_transform'),
            coordinate_note=context['binding'].get('coordinate_note', ''),
            coordinate_evidence=context['binding'].get('coordinate_evidence', {}),
            layouts=layouts, layout_bounds=layout_bounds, source_count=len(context['index']['records']),
            business_bounds=bounds(f['geometry'] for f in business['features']),
            layer_counts={layer:sum(f['layer']==layer for f in business['features']) for layer in LAYERS},
            native_errors=business['native_errors'], status='REVIEW_REQUIRED', engineering_approval=False,
            registration_applied=bool(version), state_revision=state['revision'], versions=state['versions'],
            parent=version.get('parent') if version else None, artifacts=artifacts, api_base=api,
            qgis_status=version.get('qgis_status') if version else None,
            limitations=context['index'].get('limitations', []))

    @staticmethod
    def accuracy_class(state):
        return 'SURVEY_REFERENCES_REQUIRE_HUMAN_REVIEW' if state['points'] and all(p.get('reference_kind')=='survey' for p in state['points']) else 'RELATIVE_REFERENCE_ONLY'

    def _preview(self, context, state):
        report = state['report']
        original = self._business(context)
        if original['native_errors'] or any(f['native_geometry'] is None for f in original['features']):
            raise DeliveryReviewError('Native inverse is unavailable: ' + '; '.join(original['native_errors']))
        geometries = calibrate_geometries([f['native_geometry'] for f in original['features']], report)
        projector = Transformer.from_crs(report['target_crs'], 4326, always_xy=True)
        features = []
        for feature, geometry in zip(original['features'], geometries):
            features.append({**feature, 'geometry':json_value(mapping(transform(projector.transform,geometry))),
                             'delivery_geometry':json_value(mapping(geometry)), 'delivery_crs':report['target_crs']})
        receipt = dict(report_sha256=report['report_sha256'], revision=state['revision'],
                       binding_sha256=context['binding_sha256'], features=features,
                       status='PREVIEW_ONLY', engineering_approval=False, absolute_accuracy_verified=False,
                       accuracy_class=self.accuracy_class(state), feature_count=len(features))
        receipt['preview_sha256'] = digest(receipt)
        return receipt

    def preview(self, kind, identifier, payload):
        with self.operation(kind, identifier) as context:
            state = self._state(context)
            self._token(context, state, payload, report=True)
            if context['version']:
                raise DeliveryReviewError('Derived version is already calibrated; reopen the parent', 409)
            receipt = self._preview(context, state)
            atomic_json(self._session(context)/'previews'/f"{receipt['preview_sha256'][:24]}.json", receipt)
            state['preview'] = {key:receipt[key] for key in ('preview_sha256','report_sha256','feature_count','revision')}
            atomic_json(self._session(context)/'state.json', state)
            return receipt

    def _package_qgis(self, delivery):
        from .runtime_paths import find_qgis_python
        try:
            executable = find_qgis_python()
        except FileNotFoundError as exc:
            return dict(status='UNAVAILABLE', message=str(exc), passed=False)
        env = os.environ.copy()
        env.update(QT_QPA_PLATFORM='offscreen', PYTHONIOENCODING='utf-8')
        script = Path(__file__).resolve().parents[1]/'scripts/package_corpus_qgis.py'
        try:
            result = subprocess.run([str(executable), str(script), '--delivery', str(delivery), '--rebuild'],
                env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            report_path = delivery/'qgis-validation.json'
            report = read_json(report_path) if report_path.is_file() else {}
            passed = result.returncode==0 and report.get('passed') is True
            return dict(status='COMPLETED' if passed else 'FAILED', passed=passed,
                        message=(result.stdout+result.stderr)[-3000:])
        except (OSError, subprocess.TimeoutExpired) as exc:
            return dict(status='FAILED', passed=False, message=str(exc))

    def apply(self, kind, identifier, payload):
        with self.operation(kind, identifier) as context:
            if context['version']:
                raise DeliveryReviewError('Derived version already contains calibration; reopen the parent', 409)
            state = self._state(context)
            self._token(context, state, payload, report=True)
            previous = state.get('preview') or {}
            if payload.get('preview_sha256') != previous.get('preview_sha256') or not previous:
                raise DeliveryReviewError('Preview changed; review the current transformed geometry', 409)
            receipt = self._preview(context, state)
            if receipt['preview_sha256'] != payload['preview_sha256']:
                raise DeliveryReviewError('Preview no longer matches the current delivery', 409)
            # A retry of the same approved payload returns its existing result.
            existing = next((v for v in state['versions'] if v.get('preview_sha256')==receipt['preview_sha256']), None)
            if existing:
                self.load('version',existing['id'])
                return dict(version=existing, engineering_approval=False, reused=True)
            version_id = uuid4().hex
            version_root = safe_path(self.workspace, 'versions/'+version_id, exists=False)
            version_root.mkdir(parents=True, exist_ok=False)
            delivery = version_root/'delivery'
            delivery.mkdir()
            parent = dict(kind=kind,id=identifier,api_base=self.api_base(kind,identifier),binding_sha256=context['binding_sha256'])
            version = dict(id=version_id,kind='version',api_base=self.api_base('version',version_id),
                status='PREPARING',created_at=datetime.now(timezone.utc).isoformat(),parent=parent,
                phase=context['phase'],source_sha256=context['source_sha256'],preview_sha256=receipt['preview_sha256'],
                report_sha256=state['report']['report_sha256'],engineering_approval=False,
                absolute_accuracy_verified=False,accuracy_class=receipt['accuracy_class'])
            version['comparison'] = dict(feature_count=receipt['feature_count'],
                parent_crs=context['manifest'].get('crs'), target_crs=state['report']['target_crs'],
                control_statistics=state['report'].get('control_statistics'),
                check_statistics=state['report'].get('check_statistics'),
                tolerance_m=state['tolerance_m'], method=state['method'],
                source_preserved=True, parent_preserved=True)
            atomic_json(version_root/'version.json',version)
            try:
                import geopandas as gpd
                import pyogrio
                # Copy source evidence and explanatory audits only. Parent
                # business maps, validation reports and QGZ are not passed off
                # as views of the new geometry.
                for relative in ('audit/source_evidence','audit/source_cad','audit/symbols'):
                    candidate = context['root']/relative
                    if candidate.is_dir():
                        for path in candidate.rglob('*'):
                            safe_path(context['root'],path.relative_to(context['root']))
                        shutil.copytree(candidate,delivery/relative)
                for relative in ('audit/stages.json','audit/partition_evidence.json','audit/asset_naming.json'):
                    if (context['root']/relative).is_file():
                        target=delivery/relative;target.parent.mkdir(parents=True,exist_ok=True)
                        shutil.copy2(safe_path(context['root'],relative),target)
                (delivery/'gpkg').mkdir()
                destination = delivery/'gpkg'/context['gpkg'].name
                transformed = {f['id']:f for f in receipt['features']}
                report = state['report']
                present = {name:kind for name,kind in pyogrio.list_layers(context['gpkg'])}
                exported_frames={}
                for layer in LAYERS:
                    if layer in present:
                        frame = pyogrio.read_dataframe(context['gpkg'],layer=layer,fid_as_index=True)
                        old_crs = frame.crs
                        updated=[]
                        for fid,row in frame.iterrows():
                            entry=transformed.get(f'{layer}:{fid}')
                            if entry is None and row.geometry is not None and not row.geometry.is_empty:
                                raise DeliveryReviewError('Preview omitted a business feature')
                            updated.append(shape(entry['delivery_geometry']) if entry else row.geometry)
                        frame=frame.copy();frame.geometry=updated
                        from shapely import wkt
                        for field in ('DELIVERY_FOOTPRINT_WKT','DELIVERY_PORTS_WKT','DELIVERY_ANCHOR_WKT'):
                            if field in frame:
                                values=[]
                                for value in frame[field]:
                                    if value is None or not str(value).strip() or str(value)=='nan':
                                        values.append(value);continue
                                    native=self._to_native(wkt.loads(str(value)),old_crs,context)
                                    values.append(calibrate_geometries([native],report)[0].wkt)
                                frame[field]=values
                        frame=frame.set_crs(report['target_crs'],allow_override=True)
                    else:
                        frame=gpd.GeoDataFrame({'HANDLE':[],'CODE':[]},geometry=[],crs=report['target_crs'])
                    frame['FW_CALIBRATION_ID']=report['report_sha256']
                    frame.to_file(destination,layer=layer,driver='GPKG',engine='pyogrio')
                    exported_frames[layer]=frame
                from .output_writer import write_template_geodataframes
                write_template_geodataframes(exported_frames,delivery/'Shape')
                derived_manifest=deepcopy(context['manifest'])
                derived_manifest['parent_quality_gate']=derived_manifest.get('quality_gate')
                derived_manifest.update(conversion_run_id=version_id,publication_status='STAGING',engineering_approval=False,
                    crs={**derived_manifest.get('crs',{}),'target_epsg':CRS.from_user_input(report['target_crs']).to_epsg()},
                    artifacts={},parent_review=parent,registration=dict(report_sha256=report['report_sha256'],
                    status='APPLIED_REVIEW_REQUIRED',accuracy_class=receipt['accuracy_class'],engineering_approval=False,
                    attribute_review_note='Source quantities remain source evidence. Geometry-dependent quantities and engineering constraints require review after calibration.'),
                    quality_gate=dict(passed=None,status='DERIVED_GEOMETRY_RECHECK_REQUIRED'))
                atomic_json(delivery/'conversion_manifest.json',derived_manifest)
                binding=deepcopy(context['binding'])
                binding.update(registration=report,parent=parent)
                atomic_json(delivery/'audit/review-workspace/binding.json',binding)
                atomic_json(delivery/'audit/review-workspace/calibration.json',report)
                atomic_json(delivery/'audit/review-workspace/controls.json',state)
                atomic_json(delivery/'audit/review-workspace/receipt.json',{k:v for k,v in receipt.items() if k!='features'})
                version['qgis_status']=self._package_qgis(delivery)
                # Recheck after writing; an external edit cannot be published
                # under the already reviewed parent fingerprint.
                if self.load(kind,identifier)['binding_sha256']!=context['binding_sha256']:
                    raise DeliveryReviewError('Parent changed while generating the derived delivery',409)
                artifact_hashes={path.relative_to(delivery).as_posix():file_hash(path)
                    for path in delivery.rglob('*') if path.is_file() and
                    (path.suffix.lower() in {'.qgz','.qml','.qmd','.shp','.shx','.dbf','.prj','.cpg'}
                     or path.name in {'conversion_manifest.json','binding.json','calibration.json','controls.json','receipt.json','qgis-validation.json'})}
                version.update(status='DERIVED_DELIVERY_REVIEW_REQUIRED',delivery_sha256=file_hash(destination),artifact_hashes=artifact_hashes)
                atomic_json(version_root/'version.json',version)
                state['versions'].append(version)
                atomic_json(self._session(context)/'state.json',state)
                return dict(version=version,engineering_approval=False,reused=False)
            except Exception as exc:
                version.update(status='FAILED',error=str(exc))
                atomic_json(version_root/'version.json',version)
                raise

    def file(self,kind,identifier,path):
        return safe_path(self.load(kind,identifier)['root'],path)

    def point(self,kind,identifier,payload):
        self.load(kind,identifier)
        lon,lat=float(payload['longitude']),float(payload['latitude'])
        if not math.isfinite(lon) or not math.isfinite(lat) or not -180<=lon<=180 or not -90<=lat<=90:
            raise DeliveryReviewError('Longitude/latitude must be finite WGS84 coordinates')
        target=CRS.from_user_input(payload['target_crs'])
        if not target.is_projected or any(abs(a.unit_conversion_factor-1)>1e-12 for a in target.axis_info[:2]):
            raise DeliveryReviewError('Target CRS must use projected metres')
        x,y=Transformer.from_crs(4326,target,always_xy=True).transform(lon,lat,errcheck=True)
        return dict(target_x=x,target_y=y,target_crs=target.to_string(),longitude=lon,latitude=lat,
                    reference_kind='basemap',accuracy_class='RELATIVE_REFERENCE_ONLY',engineering_approval=False)
