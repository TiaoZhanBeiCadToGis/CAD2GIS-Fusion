"""Main-thread, JSON-only map tools. Source providers are never edited.

Mutation proposals bind the complete project/selection snapshot. Approved
geometries live in independent owned memory layers, with conflict-aware undo.
"""
import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4

from qgis.PyQt.QtCore import QThread, QTimer, QVariant
from qgis.PyQt.QtGui import QColor
from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem,
    QgsCoordinateTransform, QgsDistanceArea, QgsFeature, QgsField, QgsGeometry,
    QgsLineSymbol, QgsPointXY, QgsSingleSymbolRenderer, QgsVectorLayer, QgsWkbTypes)
from qgis.gui import QgsRubberBand

from .delivery import _plain, read_delivery
from .layers import NAMES
from .agent_evidence import EvidenceTools


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, default=str).encode()).hexdigest()


class AgentBridge(EvidenceTools):
    METRIC_RADIUS_M = 100000
    METRIC_METHOD = 'Local WGS84 ellipsoidal AEQD; planar distances approximate ground metres within a 100 km radius'
    TOOLS = ('get_context', 'inspect_selection', 'layer_summary', 'measure_selection',
             'prepare_move', 'undo', 'shortest_path', 'flash_result', 'remove_result',
             'reproject_layer', 'infrastructure_connectivity', 'coverage',
             'reuse_summary', 'service_relations', 'review_plan', 'locate_review_action',
             'source_evidence', 'length_evidence', 'explain_review_issue', 'prepare_boundary_revision',
             'calibration_status', 'prepare_calibration', 'query_features', 'prepare_review_workspace', 'cancel_edit_proposals')

    def __init__(self, workbench):
        self.wb = workbench
        self.project, self.canvas = workbench.project, workbench.canvas
        self.owner = uuid4().hex
        self.proposals, self.results, self.undos = {}, {}, {}
        self._epoch, self._disposed = 0, False
        self._timer, self._band, self._flash = None, None, []
        self._flash_layer_id = None
        self._review_state = None
        self.project.cleared.connect(self._reload)
        self.project.readProject.connect(self._reload)
        self.project.layersWillBeRemoved.connect(self._layers_removed)

    def _reload(self, *args):
        self._epoch += 1
        self._review_state = None
        self.cancel_proposals()
        self._stop_flash()

    def _layers_removed(self, layer_ids):
        if self._flash_layer_id and self._flash_layer_id in layer_ids:
            self._stop_flash()

    def _main(self):
        if QThread.currentThread() != QgsApplication.instance().thread():
            raise ValueError('QGIS tools must run on the main thread')
        if self._disposed:
            raise ValueError('AgentBridge has been disposed')

    def schemas(self):
        from cad2gis.agent.protocol import tool_schemas
        return tool_schemas()

    def current_review_summary(self):
        """Rebind the latest rule results before every answer, including undo."""
        self._main()
        from collections import Counter
        from .network import capture
        state = self._review_state
        if state is None:
            return {'review_state': 'NOT_REVIEWED', 'engineering_approval': False}
        try:
            fingerprint = capture(self.project)['fingerprint']
        except (ValueError, OSError, RuntimeError, KeyError):
            return {'review_state': 'STALE', 'engineering_approval': False}
        if state['fingerprint'] != fingerprint:
            return {'review_state': 'STALE', 'engineering_approval': False}
        assurance = state['assurance']
        issues = Counter((row['rule_id'], row.get('issue_code'), row['severity'])
                         for row in assurance['findings'])
        return dict(review_state='CURRENT', input_fingerprint=state['fingerprint'],
            rule_status_counts=dict(Counter(row['status'] for row in assurance['checks'])),
            blocking_rule_count=sum(row['status']=='FAIL' for row in assurance['checks']),
            blocking_finding_count=sum(row['severity']=='BLOCKER' for row in assurance['findings']),
            rules=[dict(rule_id=row.get('rule_id', row.get('id')), status=row['status'])
                   for row in assurance['checks']],
            issues=[dict(rule_id=rule, issue_code=code, severity=severity, count=count)
                    for (rule, code, severity), count in issues.items()], engineering_approval=False)

    def execute(self, name, args=None):
        try:
            self._main()
            if name not in self.TOOLS:
                raise ValueError('Unknown or unauthorized tool: ' + str(name))
            if not isinstance(args or {}, dict):
                raise ValueError('Tool arguments must be an object')
            result = getattr(self, '_' + name)(**(args or {}))
            result = {'ok': True, **result}
            json.dumps(result, allow_nan=False)
            return self._bounded(result)
        except Exception as exc:
            return self._bounded({'ok': False, 'error': str(exc), 'error_type': type(exc).__name__})

    def _bounded(self, result):
        """Bound model detail without altering scalar statistics or source data."""
        for list_limit, string_limit in ((20, 1024), (10, 512), (5, 256), (1, 128)):
            truncated = []
            def compact(value, path):
                if isinstance(value, dict):
                    return {key: compact(item, path + '.' + key) for key, item in value.items()}
                if isinstance(value, (list, tuple)):
                    if len(value) > list_limit:
                        truncated.append({'path': path, 'original_count': len(value), 'shown_count': list_limit})
                    return [compact(item, path + '[' + str(index) + ']') for index, item in enumerate(value[:list_limit])]
                if isinstance(value, str) and len(value) > string_limit:
                    truncated.append({'path': path, 'original_characters': len(value), 'shown_characters': string_limit})
                    return value[:string_limit] + ' [TRUNCATED]'
                return value
            output = compact(result, '$')
            if (result.get('schema_version') == 'fiberweave-review-plan-1'
                    and len(output.get('items', [])) < len(result.get('items', []))):
                # The chat payload limit must not silently skip action groups
                # when a caller asks for a page larger than the UI can return.
                output['next_offset'] = result['offset'] + len(output['items'])
            if not truncated and len(json.dumps(output, ensure_ascii=False)) <= 20000:
                return output
            output['output_limited'] = True
            output['truncation_count'] = len(truncated)
            output['truncation'] = truncated[:30]
            output['detail_note'] = 'Aggregate statistics are complete; list/string details are explicit previews. Inspect native layer attributes for complete service relations, or narrow selection.'
            if len(json.dumps(output, ensure_ascii=False)) <= 20000:
                return output
        return {'ok': False, 'error': 'Result exceeds 20000 characters even with bounded details; narrow the selected layer or objects',
                'error_type': 'OutputLimit', 'need_input': 'narrow_selection'}

    def _vectors(self):
        return sorted((l for l in self.project.mapLayers().values()
                       if isinstance(l, QgsVectorLayer)), key=lambda l: l.id())

    def _source_layers(self):
        return [l for l in self._vectors() if not l.customProperty('fiberweave/agent_owner', '')]

    def _layer(self, layer_id=None, selected=False):
        if layer_id:
            matches = [l for l in self._vectors() if l.id() == layer_id]
            if not matches:
                matches = [l for l in self._vectors() if l.name() == layer_id]
        else:
            matches = [l for l in self._vectors() if l.selectedFeatureCount()] if selected else self._source_layers()
        if len(matches) != 1:
            raise ValueError('Specify one unambiguous layer_id. Candidates: ' + json.dumps(
                [{'layer_id': l.id(), 'name': l.name()} for l in matches], ensure_ascii=False))
        return matches[0]

    def _role(self, layer):
        role = str(layer.customProperty('fiberweave/edit_role', ''))
        if role in NAMES:
            return role
        for part in layer.source().split('|')[1:]:
            if part.startswith('layername=') and part[10:].upper() in NAMES:
                return part[10:].upper()
        name = Path(layer.source().split('|')[0]).stem.upper()
        if name in NAMES:
            return name
        return layer.name().upper() if layer.name().upper() in NAMES else None

    def _feature(self, layer, feature):
        props = {f.name(): _plain(feature[f.name()]) for f in layer.fields()}
        geometry = feature.geometry()
        return {'id': layer.id() + ':' + str(feature.id()), 'layer_id': layer.id(),
                'fid': feature.id(), 'role': self._role(layer),
                'code': props.get('CODE'), 'handle': props.get('HANDLE'),
                'properties': props,
                'geometry': None if geometry.isNull() else json.loads(geometry.asJson()),
                'has_z': QgsWkbTypes.hasZ(geometry.wkbType()),
                'has_m': QgsWkbTypes.hasM(geometry.wkbType()),
                'geometry_encoding_note': 'GeoJSON carries XY/Z; M is preserved in native geometry and lossless source_wkb',
                'source_wkb': bytes(geometry.asWkb()).hex()}

    def _evidence(self):
        """Bind formal SHP rows to lossless GPKG by verified geometry/attributes.

        A failed binding is an error: truncated fields must never hide an edit.
        Generic user layers continue to use explicit layer ID/FID identities.
        """
        formal = False
        for layer in self._source_layers():
            if layer.providerType() == 'ogr' and self._role(layer):
                path = Path(layer.source().split('|')[0])
                formal = formal or any((parent / 'conversion_manifest.json').is_file()
                                       for parent in (path.parent, path.parent.parent))
        if not formal:
            return {}
        delivery = read_delivery(self.project)
        return {(layer.id(), fid): delivery['records'][ref]
                for ref, (layer, fid) in delivery['index'].items()}

    def _bind_evidence(self, row, evidence):
        canonical = evidence.get((row['layer_id'], row['fid']))
        if canonical:
            row.update(id=canonical['object_id'], handle=canonical['handle'],
                       properties=canonical['fields'], code=canonical['fields'].get('CODE'),
                       identity_status='verified_source_handle', source=canonical['source'])
        else:
            row['identity_status'] = 'layer_id_and_fid'
        return row

    def _layer_token(self, layer):
        return _digest({'source': layer.source(), 'crs': layer.crs().toWkt(),
            'fields': [(f.name(), f.typeName(), f.length(), f.precision()) for f in layer.fields()],
            'features': [self._feature(layer, f) for f in layer.getFeatures()]})

    def _token(self):
        return _digest({'epoch': self._epoch, 'project': self.project.fileName(),
            'crs': self.project.crs().toWkt(), 'layers': [
                (l.id(), self._layer_token(l), sorted(l.selectedFeatureIds())) for l in self._vectors()]})

    def _get_context(self):
        return {'context_token': self._token(), 'project': self.project.fileName(),
            'crs': self.project.crs().authid() or self.project.crs().toWkt(),
            'layer_count': len(self._vectors()),
            'selection_count': sum(l.selectedFeatureCount() for l in self._vectors()),
            'layers': [{'layer_id': l.id(), 'name': l.name(), 'role': self._role(l),
                'feature_count': l.featureCount(), 'selection_count': l.selectedFeatureCount(),
                'scope': 'WORKING' if l.customProperty('fiberweave/edit_role','') else 'SOURCE_OR_REFERENCE',
                'crs': l.crs().authid() or l.crs().toWkt()} for l in self._vectors()]}

    def _selection(self, layer_id=None):
        layers = [self._layer(layer_id)] if layer_id else self._vectors()
        return [(l, f) for l in layers for f in l.getSelectedFeatures()]

    def _valid_crs(self, layer):
        if not layer.crs().isValid():
            raise ValueError(layer.name() + ' has unknown CRS; spatial calculation refused')

    def _transform(self, geometry, source, target):
        result = QgsGeometry(geometry)
        if not result.isNull():
            if result.transform(QgsCoordinateTransform(source, target, self.project)) != 0:
                raise ValueError('Coordinate transform failed')
        if QgsWkbTypes.hasZ(geometry.wkbType()) != QgsWkbTypes.hasZ(result.wkbType()) or QgsWkbTypes.hasM(geometry.wkbType()) != QgsWkbTypes.hasM(result.wkbType()):
            raise ValueError('Coordinate transform would lose Z/M')
        return result

    def _metric(self, layer):
        self._valid_crs(layer)
        # A CRS unit named metre says nothing about its local ground scale
        # (Web Mercator at latitude 60 has a scale factor close to two).
        layer.updateExtents()
        center = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem('EPSG:4326'), self.project).transform(layer.extent().center())
        lon, lat = center.x(), center.y()
        if not math.isfinite(lon + lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError('Layer extent cannot be located on Earth')
        crs = QgsCoordinateReferenceSystem()
        crs.createFromProj(f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs')
        if not crs.isValid():
            raise ValueError('Cannot establish local metric CRS')
        self._check_metric_region(layer, crs)
        return crs

    def _check_metric_region(self, layer, metric):
        if not layer.featureCount():
            return
        self._valid_crs(layer)
        layer.updateExtents()
        extent = layer.extent()
        transform = QgsCoordinateTransform(layer.crs(), metric, self.project)
        for x in (extent.xMinimum(), extent.center().x(), extent.xMaximum()):
            for y in (extent.yMinimum(), extent.center().y(), extent.yMaximum()):
                point = transform.transform(QgsPointXY(x, y))
                self._check_metric_xy(point.x(), point.y())

    def _check_metric_xy(self, x, y):
        if not math.isfinite(x + y) or math.hypot(x, y) > self.METRIC_RADIUS_M:
            raise ValueError('Local ground-metric analysis is limited to a 100 km radius; narrow the input region')

    def _inspect_selection(self, layer_id=None):
        rows = []
        selected = self._selection(layer_id)
        if len(selected) > 100:
            return {'need_input': 'narrow_selection', 'count': len(selected), 'selection_limit': 100,
                    'message': 'Select at most 100 objects for one inspection'}
        evidence = self._evidence()
        for layer, feature in selected:
            row = self._bind_evidence(self._feature(layer, feature), evidence)
            row['source_crs'] = layer.crs().authid() or layer.crs().toWkt()
            row['coordinates_source'] = row['geometry']
            row['coordinates_wgs84'] = None
            if layer.crs().isValid() and not feature.geometry().isEmpty():
                transformed = self._transform(feature.geometry(), layer.crs(), QgsCoordinateReferenceSystem('EPSG:4326'))
                geo = json.loads(transformed.asJson())
                row['coordinates_wgs84'] = geo['coordinates'] if geo['type'] == 'Point' else geo
            else:
                row['coordinate_status'] = 'unknown_crs_or_empty'
            rows.append(row)
        return {'features': rows, 'count': len(rows), 'context_token': self._token()}

    def _business_layers(self, role=None):
        """Use one current business scope, excluding duplicate source copies."""
        from .editing import working_layers
        working = working_layers(self.project)
        layers = list(working.values()) if working else [l for l in self._source_layers() if self._role(l)]
        if role:
            layers = [l for l in layers if self._role(l) == role]
        roles = [self._role(l) for l in layers]
        if len(roles) != len(set(roles)):
            raise ValueError('存在同角色多图层，请用get_context确认后指定layer_id。')
        return layers

    def _query_features(self, layer_id=None, role=None, field=None, value=None,
                        match='exact', offset=0, limit=5, select=False):
        if role is not None and role not in NAMES:
            raise ValueError('Unknown business role')
        if match not in ('exact', 'contains') or not isinstance(offset, int) or offset < 0 or not isinstance(limit, int) or not 1 <= limit <= 10:
            raise ValueError('Invalid query pagination or match mode')
        if not isinstance(select, bool):
            raise ValueError('select must be boolean')
        if value is not None and not isinstance(value, str):
            raise ValueError('value must be text')
        layers = [self._layer(layer_id)] if layer_id else self._business_layers(role)
        if not layers:
            raise ValueError('没有可查询的业务图层；请提供get_context中的明确layer_id。')
        if field and any(l.fields().indexFromName(field) < 0 for l in layers):
            raise ValueError('字段不存在：' + str(field) + '；请指定含该字段的layer_id。')
        rows, counts, chosen, bounds = [], {}, [], None
        count, empty, unknown = 0, 0, 0
        wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
        for layer in layers:
            count_here, ids = 0, []
            keys = [field] if field else [f.name() for f in layer.fields() if
                any(word in f.name().upper() for word in ('CODE','NAME','NOM','LABEL','HANDLE','FW_UUID'))]
            # Business searches must not match random UUID fragments, source
            # handle lists or CODE_STATUS metadata. Those remain available via
            # an explicit field query and in the evidence returned below.
            search_keys = [field] if field else [key for key in keys if key.upper() in
                ('CODE', 'NAME', 'NOM', 'NOM_BATIMENT', 'DISPLAY_LABEL', 'SOURCE_PREMISE_LABEL')]
            for feature in layer.getFeatures():
                values = [str(v) if v is not None else '' for v in (_plain(feature[key]) for key in search_keys)]
                if value is not None:
                    needle = value.casefold()
                    if not any(needle == item.casefold() if match == 'exact' else needle in item.casefold() for item in values):
                        continue
                count += 1
                count_here += 1
                ids.append(feature.id())
                geometry = feature.geometry()
                transformed = None
                if geometry.isEmpty() or geometry.isNull():
                    empty += 1
                elif not layer.crs().isValid():
                    unknown += 1
                else:
                    transformed = self._transform(geometry, layer.crs(), wgs84)
                    box = transformed.boundingBox()
                    if not all(math.isfinite(x) for x in (box.xMinimum(),box.yMinimum(),box.xMaximum(),box.yMaximum())):
                        raise ValueError('坐标变换产生非有限值，不能给出范围。')
                    if bounds is None:
                        bounds = box
                    else:
                        bounds.combineExtentWith(box)
                if offset < count <= offset + limit:
                    props = {f.name(): _plain(feature[f.name()]) for f in layer.fields()}
                    identity = {key: props[key] for key in keys if props.get(key) is not None}
                    for key in ('BPE_CODE', 'CODE_PTC', 'TYPE', 'CAPACITE', 'NB_LOGEMENT', 'STATUT', 'REF_PM',
                                'SOURCE_PREMISE_LABEL', 'ORIGINAL_X', 'ORIGINAL_Y'):
                        if key in props:
                            identity[key] = props[key]
                    rows.append(dict(layer_id=layer.id(), fid=feature.id(), role=self._role(layer),
                        object_id=props.get('fw_uuid'), properties=identity,
                        coordinates_wgs84=(json.loads(transformed.asJson()) if transformed is not None and transformed.type()==QgsWkbTypes.PointGeometry else None)))
            counts[layer.id()] = dict(name=layer.name(), role=self._role(layer), count=count_here)
            chosen.append((layer, ids))
        selected_count = 0
        if select and count:
            from qgis.core import QgsRectangle
            extent = None
            for layer, ids in chosen:
                if ids:
                    self._valid_crs(layer)
            # A query defines a new selection, so stale selections on other layers clear.
            for layer in self._vectors():
                layer.removeSelection()
            for layer, ids in chosen:
                layer.selectByIds(ids)
                selected_count += len(ids)
                if ids:
                    self._valid_crs(layer)
                    box = QgsCoordinateTransform(layer.crs(), self.canvas.mapSettings().destinationCrs(), self.project).transformBoundingBox(layer.boundingBoxOfSelected())
                    if extent is None:
                        extent = QgsRectangle(box)
                    else:
                        extent.combineExtentWith(box)
            if extent is not None:
                if extent.width() == 0 or extent.height() == 0:
                    extent.grow(max(self.canvas.mapUnitsPerPixel()*40, 1e-9))
                extent.scale(1.2)
                self.canvas.setExtent(extent)
                self.canvas.refresh()
        return dict(count=count, layers=counts, features=rows, offset=offset,
            next_offset=offset+len(rows) if offset+len(rows)<count else None,
            bounds_wgs84=(dict(west=bounds.xMinimum(), south=bounds.yMinimum(), east=bounds.xMaximum(), north=bounds.yMaximum()) if bounds is not None else None),
            bounds_complete=unknown==0, empty_geometry_count=empty, unknown_crs_count=unknown,
            bounds_method='All matched geometries transformed to EPSG:4326; not a sample or a field survey',
            selected_count=selected_count, source_modified=False)

    def _layer_summary(self, layer_id=None):
        contract = json.loads((Path(__file__).resolve().parents[3] / 'config/layer_fields.json').read_text(encoding='utf-8'))
        aliases = json.loads((Path(__file__).resolve().parents[3] / 'config/field_truncation_aliases.json').read_text(encoding='utf-8'))
        layers = [self._layer(layer_id)] if layer_id else self._business_layers()
        rows = []
        for layer in layers:
            role = self._role(layer)
            names = [f.name() for f in layer.fields()]
            canonical = {}
            for name in names:
                standard = aliases.get(name, name)
                if not isinstance(standard, str):
                    standard = name
                if standard in canonical:
                    raise ValueError('Ambiguous field aliases: ' + standard)
                canonical[standard] = name
            required = [f['name'] for f in contract.get(role, {}).get('fields', [])
                        if f.get('required') == 'O' or f.get('rule_required') in ('O', True)]
            missing = [name for name in required if name not in canonical]
            nulls = {name: 0 for name in required if name in canonical}
            codes = {}
            for feature in layer.getFeatures():
                for name in nulls:
                    value = _plain(feature[canonical[name]])
                    nulls[name] += value is None or str(value).strip() == ''
                if 'CODE' in names:
                    code = _plain(feature['CODE'])
                    if code is not None and str(code).strip():
                        codes[str(code)] = codes.get(str(code), 0) + 1
            rows.append({'layer_id': layer.id(), 'name': layer.name(), 'role': role,
                'feature_count': layer.featureCount(), 'fields': names, 'required_fields': required,
                'field_count': len(names), 'required_field_count': len(required), 'missing_field_count': len(missing),
                'missing_fields': missing, 'null_counts': nulls, 'field_mapping': canonical,
                'duplicate_codes': {c: n for c, n in codes.items() if n > 1}})
        # Working copies carry many provenance fields. Listing every field map
        # for all eight layers used to exhaust the payload budget and remove
        # whole layers, including their counts. Keep totals independently and
        # request one layer explicitly when detailed field metadata is needed.
        counts = {}
        for row in rows:
            key = row['role'] or row['name']
            counts[key] = counts.get(key, 0) + row['feature_count']
            if layer_id is None:
                for key in ('fields', 'required_fields', 'field_mapping'):
                    row.pop(key, None)
                row['null_counts'] = {key: value for key, value in row['null_counts'].items() if value}
                duplicates = row.pop('duplicate_codes')
                row['duplicate_code_count'] = len(duplicates)
                row['duplicate_codes_preview'] = dict(list(duplicates.items())[:10])
        return {'layers': rows, 'counts_by_role': counts, 'total_features': sum(counts.values()),
                'layer_count': len(rows), 'counts_complete': True,
                'missing_roles': sorted(set(NAMES) - {r['role'] for r in rows}),
                'field_detail_note': 'Pass layer_id for field names, aliases and detailed field checks.',
                'meaning': 'Observed counts and field contract checks; not engineering acceptance'}

    def _measure_selection(self, layer_id=None):
        selected = self._selection(layer_id)
        if not selected:
            raise ValueError('Select at least one feature')
        rows, points = [], []
        for layer, feature in selected:
            self._valid_crs(layer)
            measure = QgsDistanceArea()
            measure.setSourceCrs(layer.crs(), self.project.transformContext())
            measure.setEllipsoid('WGS84')
            geometry = feature.geometry()
            rows.append({'layer_id': layer.id(), 'fid': feature.id(),
                'length_m': measure.measureLength(geometry), 'area_m2': measure.measureArea(geometry)})
            if geometry.type() == QgsWkbTypes.PointGeometry and not geometry.isMultipart():
                points.append(self._transform(geometry, layer.crs(), QgsCoordinateReferenceSystem('EPSG:4326')).asPoint())
        result = {'measurements': rows, 'method': 'WGS84 ellipsoidal', 'unit': 'metres'}
        if len(points) == 2:
            distance = QgsDistanceArea()
            distance.setSourceCrs(QgsCoordinateReferenceSystem('EPSG:4326'), self.project.transformContext())
            distance.setEllipsoid('WGS84')
            result['distance_m'] = distance.measureLine(points[0], points[1])
        return result

    def _prepare_move(self, dx_m, dy_m, layer_id=None):
        dx, dy = float(dx_m), float(dy_m)
        if not math.isfinite(dx + dy):
            raise ValueError('Move components must be finite metres')
        layer = self._layer(layer_id, selected=True)
        selected = list(layer.getSelectedFeatures())
        if not selected:
            raise ValueError('Select objects in the target layer')
        metric = self._metric(layer)
        geometries = {}
        for feature in selected:
            original = feature.geometry()
            if original.isEmpty():
                raise ValueError('Cannot move empty geometry')
            moved = self._transform(original, layer.crs(), metric)
            if moved.translate(dx, dy) != 0:
                raise ValueError('Geometry translation failed')
            bounds = moved.boundingBox()
            for x in (bounds.xMinimum(), bounds.xMaximum()):
                for y in (bounds.yMinimum(), bounds.yMaximum()):
                    self._check_metric_xy(x, y)
            geometries[feature.id()] = self._transform(moved, metric, layer.crs())
        proposal_id = uuid4().hex
        self.proposals[proposal_id] = {'token': self._token(), 'layer_id': layer.id(), 'geometries': geometries}
        return {'requires_approval': True, 'proposal_id': proposal_id,
            'preview': {'source_layer_id': layer.id(), 'feature_ids': sorted(geometries),
                'dx_m': dx, 'dy_m': dy, 'metric_crs': metric.authid() or metric.toProj(),
                'metric_method': self.METRIC_METHOD, 'metric_radius_limit_m': self.METRIC_RADIUS_M,
                'output': 'independent Agent memory working copy', 'count': len(geometries),
                'source_crs': layer.crs().authid() or layer.crs().toWkt(),
                'features': [{'fid': fid, 'before': json.loads(layer.getFeature(fid).geometry().asJson()),
                              'after': json.loads(geometry.asJson()),
                              'after_wkb': bytes(geometry.asWkb()).hex()}
                             for fid, geometry in geometries.items()]}}

    def _copy(self, layer, target_crs=None):
        target = target_crs or layer.crs()
        copy = QgsVectorLayer(QgsWkbTypes.displayString(layer.wkbType()), 'Agent · ' + layer.name(), 'memory')
        if not copy.isValid():
            raise ValueError('Cannot create lossless geometry copy')
        copy.setCrs(target)
        provider = copy.dataProvider()
        if len(layer.fields()) and not provider.addAttributes(list(layer.fields())):
            raise ValueError('Cannot copy fields')
        copy.updateFields()
        mapping, features = {}, []
        for source in layer.getFeatures():
            feature = QgsFeature(copy.fields())
            feature.setAttributes(source.attributes())
            feature.setGeometry(self._transform(source.geometry(), layer.crs(), target) if target_crs else QgsGeometry(source.geometry()))
            features.append(feature)
            mapping[source.id()] = len(features) - 1
        ok, inserted = provider.addFeatures(features)
        if not ok or len(inserted) != len(features):
            raise ValueError('Cannot copy all source features')
        mapping = {fid: inserted[index].id() for fid, index in mapping.items()}
        for original, feature in zip(layer.getFeatures(), inserted):
            if original.geometry().wkbType() != feature.geometry().wkbType():
                raise ValueError('Copy would lose Z/M or geometry type')
        copy.updateExtents()
        return copy, mapping

    def _own(self, layer, kind, source_token=None, segments=None):
        result_id = uuid4().hex
        layer.setCustomProperty('fiberweave/agent_owner', self.owner)
        layer.setCustomProperty('fiberweave/agent_result', result_id)
        layer.setCustomProperty('fiberweave/agent_kind', kind)
        if kind in ('route', 'service_relations'):
            style = ({'line_color': '#98182e', 'line_width': '1.2', 'line_width_unit': 'MM'}
                     if kind == 'route' else
                     {'line_color': '#7946b0', 'line_width': '0.4', 'line_width_unit': 'MM', 'line_style': 'dash'})
            layer.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple(style)))
        self.project.addMapLayer(layer)
        self.results[result_id] = {'layer_id': layer.id(), 'source_token': source_token,
                                   'segments': segments or [], 'revision': 0, 'connections': [],
                                   'baseline_revision': 0, 'baseline_token': self._layer_token(layer)}
        for signal in (layer.geometryChanged, layer.attributeValueChanged, layer.featureAdded,
                       layer.featureDeleted, layer.dataChanged, layer.editingStarted, layer.editingStopped):
            callback = lambda *args, rid=result_id: self._touch(rid)
            signal.connect(callback)
            self.results[result_id]['connections'].append((signal, callback))
        return {'layer_id': layer.id(), 'result_id': result_id}

    def _touch(self, result_id):
        if result_id in self.results:
            self.results[result_id]['revision'] += 1

    def approve(self, proposal_id):
        try:
            self._main()
            proposal = self.proposals.pop(proposal_id, None)
            if proposal is None:
                raise ValueError('Proposal is missing or expired')
            if proposal['token'] != self._token():
                raise ValueError('Project, selection or data changed; create a new proposal')
            if proposal.get('kind') == 'evidence_scenario':
                return self._approve_evidence_scenario(proposal)
            layer = self._layer(proposal['layer_id'])
            copy, ids = self._copy(layer)
            original = {ids[fid]: QgsGeometry(layer.getFeature(fid).geometry()) for fid in proposal['geometries']}
            if not copy.dataProvider().changeGeometryValues({ids[fid]: g for fid, g in proposal['geometries'].items()}):
                raise ValueError('Cannot apply geometries to working copy')
            copy.updateExtents()
            owned = self._own(copy, 'move', proposal['token'])
            undo_id = uuid4().hex
            self.undos[undo_id] = {'result_id': owned['result_id'], 'original': original,
                'token': self._layer_token(copy), 'revision': self.results[owned['result_id']]['revision']}
            return {'ok': True, **owned, 'undo_id': undo_id, 'count': len(original),
                    'temporary_memory_layer': True, 'export_to_save': True,
                    'storage_note': 'Independent memory working copy. Export this layer to a separate GeoPackage to preserve it after QGIS closes.'}
        except Exception as exc:
            return self._bounded({'ok': False, 'error': str(exc), 'error_type': type(exc).__name__})

    def cancel_proposals(self):
        self.proposals.clear()

    def _owned(self, result_id):
        record = self.results.get(result_id)
        if not record:
            raise ValueError('Result is not owned by this Agent')
        layer = self.project.mapLayer(record['layer_id'])
        if not layer or layer.customProperty('fiberweave/agent_owner', '') != self.owner:
            raise ValueError('Owned result layer is missing or ownership changed')
        return record, layer

    def _undo(self, undo_id=None):
        if undo_id is None and self.undos:
            undo_id = next(reversed(self.undos))
        undo = self.undos.get(undo_id)
        if not undo:
            raise ValueError('Undo task is missing or already applied')
        if undo.get('kind') == 'evidence_scenario':
            return self._undo_evidence_scenario(undo_id, undo)
        record, layer = self._owned(undo['result_id'])
        if layer.isEditable() or record['revision'] != undo['revision'] or self._layer_token(layer) != undo['token']:
            raise ValueError('Working copy has subsequent external changes; undo refused')
        if not layer.dataProvider().changeGeometryValues(undo['original']):
            raise ValueError('Undo failed')
        layer.updateExtents()
        layer.triggerRepaint()
        record['baseline_revision'] = record['revision']
        record['baseline_token'] = self._layer_token(layer)
        del self.undos[undo_id]
        return {'undo_id': undo_id, 'layer_id': layer.id(), 'restored_count': len(undo['original'])}

    def _reproject_layer(self, layer_id=None, target_crs=None):
        if not target_crs:
            return {'need_input': 'target_crs', 'message': 'Please specify the target CRS (for example EPSG:32649)'}
        layer = self._layer(layer_id)
        self._valid_crs(layer)
        target = QgsCoordinateReferenceSystem(str(target_crs))
        if not target.isValid():
            raise ValueError('Invalid target CRS')
        copy, _ = self._copy(layer, target)
        return {**self._own(copy, 'reprojection', self._token()),
                'source_crs': layer.crs().authid(), 'target_crs': target.authid() or target.toWkt(),
                'feature_count': copy.featureCount(), 'operation': 'coordinate transformation'}

    def _reject_dimensions(self, layer):
        if QgsWkbTypes.hasZ(layer.wkbType()) or QgsWkbTypes.hasM(layer.wkbType()):
            raise ValueError('This 2D analysis cannot preserve Z/M; provide an explicitly reviewed 2D analysis layer')

    def _shortest_path(self, road_layer_id=None, start=None, end=None, max_snap_m=25):
        from cad2gis.agent.analysis import shortest_path
        road = self._layer(road_layer_id or 'highway')
        if road.geometryType() != QgsWkbTypes.LineGeometry:
            raise ValueError('highway must be a line layer')
        self._reject_dimensions(road)
        metric = self._metric(road)
        if (start is None) != (end is None):
            raise ValueError('Supply both start and end, or omit both and select two points')
        if start is None or end is None:
            selected = self._selection()
            if len(selected) != 2:
                raise ValueError('Select exactly two point features, or supply start/end XY in road CRS')
            endpoints = []
            for layer, feature in selected:
                self._valid_crs(layer)
                self._reject_dimensions(layer)
                if feature.geometry().type() != QgsWkbTypes.PointGeometry or feature.geometry().isMultipart():
                    raise ValueError('Route endpoints must be individual points')
                p = self._transform(feature.geometry(), layer.crs(), metric).asPoint()
                self._check_metric_xy(p.x(), p.y())
                endpoints.append([p.x(), p.y()])
            start, end = endpoints
        else:
            endpoints = []
            for xy in (start, end):
                p = QgsCoordinateTransform(road.crs(), metric, self.project).transform(QgsPointXY(float(xy[0]), float(xy[1])))
                self._check_metric_xy(p.x(), p.y())
                endpoints.append([p.x(), p.y()])
            start, end = endpoints
        lines = []
        for feature in road.getFeatures():
            geometry = self._transform(feature.geometry(), road.crs(), metric)
            props = self._feature(road, feature)['properties']
            direction = props.get('direction', props.get('DIRECTION', 'BOTH')) or 'BOTH'
            lines.append({'id': str(feature.id()), 'geometry': json.loads(geometry.asJson()),
                          'direction': direction, 'properties': {'direction': direction}})
        result = shortest_path(lines, start, end, max_snap_m=float(max_snap_m))
        if result.get('ok') is False:
            raise ValueError(result.get('error', 'No route'))
        geometry = result.get('geometry')
        if not geometry:
            raise ValueError('No reachable route geometry')
        output = QgsVectorLayer('LineString', 'Agent · shortest path', 'memory')
        output.setCrs(metric)
        from shapely.geometry import shape
        qgeometry = QgsGeometry()
        qgeometry.fromWkb(shape(geometry).wkb)
        feature = QgsFeature()
        feature.setGeometry(qgeometry)
        if not output.dataProvider().addFeatures([feature])[0]:
            raise ValueError('Cannot create route result')
        output.updateExtents()
        segments = result.get('segments') or []
        measure = QgsDistanceArea()
        measure.setSourceCrs(metric, self.project.transformContext())
        measure.setEllipsoid('WGS84')
        return {**result, **self._own(output, 'route', self._token(), segments),
                'crs': metric.authid() or metric.toProj(), 'unit': 'metres',
                'metric_method': self.METRIC_METHOD, 'metric_radius_limit_m': self.METRIC_RADIUS_M,
                'ellipsoidal_route_length_m': measure.measureLength(qgeometry),
                'direction_rule': 'BOTH/FORWARD/REVERSE in direction field; absent means undirected'}

    def _stop_flash(self):
        if self._timer:
            self._timer.stop()
            self._timer.deleteLater()
            self._timer = None
        if self._band:
            self._band.reset(QgsWkbTypes.LineGeometry)
            self.canvas.scene().removeItem(self._band)
            self._band = None
        self._flash = []
        self._flash_layer_id = None

    def _flash_result(self, result_id, interval_ms=400):
        record, layer = self._owned(result_id)
        self._stop_flash()
        geometries = []
        # Route geometry vertex order is authoritative, including split junctions.
        for feature in layer.getFeatures():
            geometry = feature.geometry()
            if geometry.type() == QgsWkbTypes.LineGeometry:
                parts = geometry.asMultiPolyline() if geometry.isMultipart() else [geometry.asPolyline()]
                for part in parts:
                    geometries.extend(QgsGeometry.fromPolylineXY([a, b]) for a, b in zip(part, part[1:]))
        if not geometries:
            raise ValueError('Result contains no path segments to flash')
        # A real route may detour far beyond the two selected endpoints.
        # Frame the entire result before flashing so every segment is visible.
        destination = self.canvas.mapSettings().destinationCrs()
        if not destination.isValid():
            destination = layer.crs()
            self.canvas.setDestinationCrs(destination)
        extent = QgsCoordinateTransform(layer.crs(), destination, self.project).transformBoundingBox(layer.extent())
        padding = max(extent.width(), extent.height()) * .1
        if padding > 0:
            extent.grow(padding)
            self.canvas.setExtent(extent)
            self.canvas.refresh()
        self._band = QgsRubberBand(self.canvas, QgsWkbTypes.LineGeometry)
        self._band.setColor(QColor(255, 90, 0, 230))
        self._band.setWidth(5)
        self._flash = geometries
        layer_id = layer.id()
        self._flash_layer_id = layer_id
        self._flash_index = 0
        self._timer = QTimer()
        def tick():
            source_layer = self.project.mapLayer(layer_id)
            if source_layer is None or source_layer.customProperty('fiberweave/agent_owner', '') != self.owner:
                self._stop_flash()
                return
            if self._flash_index >= len(self._flash) * 2:
                self._stop_flash()
                return
            geometry = self._flash[self._flash_index // 2]
            self._band.setToGeometry(geometry, source_layer)
            self._band.setVisible(self._flash_index % 2 == 0)
            self._flash_index += 1
        self._timer.timeout.connect(tick)
        self._timer.start(max(20, min(5000, int(interval_ms))))
        tick()
        return {'result_id': result_id, 'segments': len(geometries), 'status': 'flashing_in_path_order'}

    def _remove_result(self, result_id):
        record, layer = self._owned(result_id)
        if (layer.isEditable() or layer.isModified() or
                record['revision'] != record['baseline_revision'] or
                self._layer_token(layer) != record['baseline_token']):
            raise ValueError('Result has subsequent external edits; removal refused. Export or resolve those edits explicitly in QGIS.')
        self._stop_flash()
        self._disconnect_result(record)
        self.project.removeMapLayer(layer.id())
        del self.results[result_id]
        self.undos = {k: v for k, v in self.undos.items() if v['result_id'] != result_id}
        return {'removed_result_id': result_id}

    def _disconnect_result(self, record):
        for signal, callback in record.get('connections', []):
            try:
                signal.disconnect(callback)
            except (TypeError, RuntimeError):
                pass
        record['connections'] = []

    def _objects(self, layer_id=None):
        layers = [self._layer(layer_id)] if layer_id else self._business_layers()
        if not layers:
            raise ValueError('No business layers found')
        roles = [self._role(l) for l in layers]
        if len(roles) != len(set(roles)):
            raise ValueError('Multiple layers for the same role; choose one project delivery')
        nonempty = next((l for l in layers if l.featureCount()), layers[0])
        metric = self._metric(nonempty)
        objects = []
        evidence = self._evidence()
        for layer in layers:
            self._valid_crs(layer)
            self._check_metric_region(layer, metric)
            self._reject_dimensions(layer)
            for feature in layer.getFeatures():
                row = self._feature(layer, feature)
                if layer.customProperty('fiberweave/edit_role', ''):
                    row['id'] = str(row['properties'].get('fw_uuid') or row['id'])
                    row['identity_status'] = 'current_working_copy'
                else:
                    row = self._bind_evidence(row, evidence)
                if row['identity_status'] == 'verified_source_handle':
                    row['properties'] = dict(row['properties'], fw_origin='CAD')
                geometry = self._transform(feature.geometry(), layer.crs(), metric)
                row['geometry'] = None if geometry.isNull() else json.loads(geometry.asJson())
                objects.append(row)
        return objects, metric

    def _infrastructure_connectivity(self, tolerance_m=.5):
        from cad2gis.agent.analysis import infrastructure_connectivity
        objects, metric = self._objects()
        result = infrastructure_connectivity([o for o in objects if o['role'] == 'PTECH'],
            [o for o in objects if o['role'] == 'INFRASTRUCTURE'], tolerance_m=float(tolerance_m))
        return {**result, 'metric_crs': metric.authid() or metric.toProj(),
                'metric_method': self.METRIC_METHOD, 'metric_radius_limit_m': self.METRIC_RADIUS_M,
                'network': 'physical INFRASTRUCTURE/PTECH only'}

    def _coverage(self, capacity_unit=None):
        from cad2gis.agent.analysis import coverage
        objects, metric = self._objects()
        return {**coverage(objects, capacity_unit=capacity_unit), 'metric_crs': metric.authid() or metric.toProj(),
                'metric_method': self.METRIC_METHOD, 'metric_radius_limit_m': self.METRIC_RADIUS_M}

    def _reuse_summary(self):
        from cad2gis.agent.analysis import reuse_summary
        objects, metric = self._objects()
        return {**reuse_summary(objects), 'metric_crs': metric.authid() or metric.toProj(),
                'metric_method': self.METRIC_METHOD, 'metric_radius_limit_m': self.METRIC_RADIUS_M}

    def _service_relations(self):
        from cad2gis.agent.analysis import service_relations
        objects, metric = self._objects()
        result = service_relations(objects)
        relations = result.get('relations', result.get('features', result.get('map_features', [])))
        output = QgsVectorLayer('LineString', 'Agent · candidate service relations (not construction routes)', 'memory')
        output.setCrs(metric)
        provider = output.dataProvider()
        fields = ['premise_id', 'boite_id', 'bpe_code', 'prem_handle', 'boite_handle', 'meaning']
        provider.addAttributes([QgsField(field, QVariant.String) for field in fields])
        provider.addAttributes([QgsField('straight_distance_m', QVariant.Double)])
        output.updateFields()
        features = []
        by_id = {row['id']: row for row in objects}
        from shapely.geometry import shape
        for relation in relations:
            geo = relation.get('geometry')
            if not geo:
                continue
            geometry = QgsGeometry()
            geometry.fromWkb(shape(geo).wkb)
            if geometry.type() != QgsWkbTypes.LineGeometry:
                continue
            feature = QgsFeature(output.fields())
            feature.setGeometry(geometry)
            feature.setAttributes([str(relation.get('premise_id') or ''), str(relation.get('boite_id') or ''),
                str(relation.get('bpe_code') or ''), str(by_id.get(relation.get('premise_id'), {}).get('handle') or ''),
                str(by_id.get(relation.get('boite_id'), {}).get('handle') or ''),
                'candidate association; not surveyed fibre', relation.get('straight_distance_m')])
            features.append(feature)
        if features and not provider.addFeatures(features)[0]:
            raise ValueError('Cannot create service relation layer')
        output.updateExtents()
        result = {key: value for key, value in result.items() if key not in ('relations', 'features', 'map_features')}
        result['relation_preview'] = [{key: value for key, value in relation.items() if key != 'geometry'}
                                      for relation in relations[:10]]
        result['relation_detail_count'] = len(relations)
        result['relation_preview_count'] = min(10, len(relations))
        result['detail_location'] = 'Complete identities, BPE codes and geometry are stored on the owned result layer'
        return {**result, **self._own(output, 'service_relations', self._token()),
            'created_features': len(features), 'metric_crs': metric.authid() or metric.toProj(),
            'result_fields': fields + ['straight_distance_m'],
            'metric_method': self.METRIC_METHOD, 'metric_radius_limit_m': self.METRIC_RADIUS_M,
            'meaning': 'Candidate logical associations; straight lines are not surveyed fibre or construction routes'}

    def _review_plan(self, offset=0, limit=20):
        from .network import capture
        from .editing import working_layers
        from cad2gis.design.live_assurance import assess_design
        from cad2gis.agent.review_plan import plan_from_assurance
        if not working_layers(self.project):
            return dict(status='INPUT_REQUIRED', need_input='working_layers',
                        message='请先在编辑页创建工程工作层，再执行当前设计校核。', engineering_approval=False)
        snapshot = capture(self.project)
        assurance = assess_design(snapshot)
        try:
            assurance = self._review_evidence_assurance(assurance, snapshot)
        except (ValueError, OSError, KeyError) as error:
            # A missing/tampered bundle cannot hide current structural checks.
            assurance['evidence_binding'] = {'source_evidence_status': 'UNAVAILABLE',
                                           'source_evidence_error': str(error)}
        plan = plan_from_assurance(assurance, offset=offset, limit=limit)
        self._review_state = dict(fingerprint=snapshot['fingerprint'], assurance=assurance,
                                  epoch=self._epoch)
        return plan

    def _prepare_review_workspace(self):
        """Create the same independent working copy as the editor, without edits."""
        from .editing import create_working_copy, working_layers
        existing = working_layers(self.project)
        if existing:
            return dict(created=False, project=self.project.fileName(), source_modified=False,
                        message='已有工作层，将直接分析当前工作层。')
        delivery = read_delivery(self.project)
        directory = delivery['manifest_path'].parent / 'engineering' / ('agent-' + uuid4().hex[:12])
        result = create_working_copy(self.project, delivery, directory)
        if hasattr(self.wb, 'refresh'):
            self.wb.refresh()
        return dict(created=True, project=str(result['project']), geopackage=str(result['gpkg']),
                    source_modified=False, engineering_approval=False,
                    message='已准备独立工程工作副本用于审查；原图和转换成果保留。未修改任何业务属性或几何。')

    def _cancel_edit_proposals(self):
        count = len(self.proposals)
        self.cancel_proposals()
        return dict(cancelled_count=count, source_modified=False, message='待批准提案已取消；未应用任何修改。')

    def _locate_review_action(self, action_id, input_fingerprint):
        from .network import capture
        from .editing import working_layers
        from cad2gis.agent.review_plan import plan_from_assurance
        state = self._review_state
        if (not state or state['epoch'] != self._epoch or input_fingerprint != state['fingerprint']
                or capture(self.project)['fingerprint'] != state['fingerprint']):
            raise ValueError('STALE_REVIEW · 工程已变化或没有当前校核，请重新执行 review_plan。')
        all_items = []
        offset = 0
        while True:
            page = plan_from_assurance(state['assurance'], offset=offset, limit=100)
            all_items.extend(page['items'])
            if page['next_offset'] is None:
                break
            offset = page['next_offset']
        action = next((row for row in all_items if row['action_id'] == action_id), None)
        if action is None:
            raise ValueError('Unknown review action; use an action_id from the current review_plan')
        refs = {ref for row in state['assurance']['findings']
                if row['rule_id'] == action['rule_id'] and row.get('object_id')
                and ('FAIL' if row['severity'] == 'BLOCKER' else 'UNVERIFIABLE') == action['status']
                for ref in (row.get('related_object_ids') or [row['object_id']])}
        if not refs:
            return dict(selected_count=0, message='该项需要补充资料，没有可定位的具体对象。')
        selections = []
        found = set()
        for layer in working_layers(self.project).values():
            ids = []
            for feature in layer.getFeatures():
                ref = str(feature['fw_uuid'])
                if ref in refs:
                    ids.append(feature.id())
                    found.add(ref)
            selections.append((layer, ids))
        if found != refs:
            raise ValueError('STALE_REVIEW · 部分对象身份无法定位，请重新校核。')
        extent = None
        for layer, ids in selections:
            layer.selectByIds(ids)
            if ids:
                box = QgsCoordinateTransform(layer.crs(), self.canvas.mapSettings().destinationCrs(), self.project).transformBoundingBox(layer.boundingBoxOfSelected())
                if extent is None:
                    extent = box
                else:
                    extent.combineExtentWith(box)
                self.canvas.flashFeatureIds(layer, ids)
        if extent is not None:
            if extent.width() == 0 or extent.height() == 0:
                extent.grow(max(self.canvas.mapUnitsPerPixel() * 40, 1e-9))
            extent.scale(1.2)
            self.canvas.setExtent(extent)
            self.canvas.refresh()
        return dict(action_id=action_id, input_fingerprint=input_fingerprint, selected_count=len(found),
                    source_modified=False, selection_only=True)

    def dispose(self):
        if self._disposed:
            return
        self._main()
        self._stop_flash()
        self.cancel_proposals()
        # Closing the conversation must never discard an approved working copy
        # or an analysis layer which the user may now be inspecting/editing.
        for record in self.results.values():
            self._disconnect_result(record)
        self.project.cleared.disconnect(self._reload)
        self.project.readProject.disconnect(self._reload)
        self.project.layersWillBeRemoved.disconnect(self._layers_removed)
        self._disposed = True
