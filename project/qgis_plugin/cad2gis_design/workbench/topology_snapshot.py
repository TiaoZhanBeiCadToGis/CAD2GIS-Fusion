"""Main-thread, read-only boundary for source and working topology views."""
import json
from pathlib import Path

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform,
                       QgsGeometry, QgsVectorLayer)

from cad2gis.design.live_network import fingerprint
from .delivery import _plain, read_delivery
from .editing import NAMES, ROLE_KEY, working_layers
from .network import capture as capture_working


def _role(layer):
    role = str(layer.customProperty(ROLE_KEY, ''))
    if role in NAMES:
        return role
    source, *options = layer.source().split('|')
    path = Path(source)
    role = path.stem.upper() if path.suffix.lower() == '.shp' else next(
        (p.split('=', 1)[1].upper() for p in options if p.startswith('layername=')), '')
    if role not in NAMES:
        role = layer.name().upper()
    return role if role in NAMES else None


def _binding(layer, feature, role):
    return {'layer_id': layer.id(), 'fid': int(feature.id()), 'role': role}


def _identity_issues(snapshot):
    seen_ids, seen_codes, issues = set(), set(), []
    for row in snapshot['objects']:
        identity, code = row['id'], str(row.get('code') or '').strip()
        if not identity or identity in seen_ids:
            issues.append('对象身份缺失或重复，不能计算已验证连接。')
        seen_ids.add(identity)
        if code and (row['role'], code) in seen_codes:
            issues.append('同类型 CODE 重复，不能计算已验证连接：' + code)
        if code:
            seen_codes.add((row['role'], code))
    return issues


def _source_capture(project, delivery):
    records = delivery['records']
    index = delivery['index']
    if not delivery['map_allowed']:
        raise ValueError('坐标参考系未验证，只能查看当前对象属性。')
    first = next((r for r in records.values() if r['role'] == 'SITE'), None)
    first = first or next((r for r in records.values() if r['role'] == 'IMB'), None)
    if first is None:
        raise ValueError('当前成果缺少可用于确定米制分析范围的 SITE/IMB。')
    layer, fid = index[first['object_id']]
    center = layer.getFeature(fid).geometry().boundingBox().center()
    geographic = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem('EPSG:4326'), project).transform(center)
    if not (-180 <= geographic.x() <= 180 and -80 <= geographic.y() <= 84):
        raise ValueError('工程范围不适合米制分析，请核对 CRS。')
    zone = min(60, max(1, int((geographic.x() + 180) // 6) + 1))
    metric = QgsCoordinateReferenceSystem(f'EPSG:{(32600 if geographic.y() >= 0 else 32700) + zone}')
    snapshot = {'crs': metric.authid(), 'source_crs': {}, 'objects': [], 'unsaved': False}
    bindings = {}
    for identity, record in records.items():
        layer, fid = index[identity]
        feature = layer.getFeature(fid)
        props = dict(record['fields'])
        props.update(fw_uuid=identity, fw_origin='CAD', fw_status='DRAFT')
        geometry = QgsGeometry(feature.geometry())
        raw_wkb = bytes(geometry.asWkb()).hex()
        if not geometry.isNull():
            geometry.transform(QgsCoordinateTransform(layer.crs(), metric, project))
        snapshot['source_crs'][record['role']] = layer.crs().authid() or layer.crs().toWkt()
        snapshot['objects'].append({'id': identity, 'role': record['role'],
                                    'code': str(props.get('CODE') or ''), 'properties': props,
                                    'geometry': json.loads(geometry.asJson()) if not geometry.isNull() else None,
                                    'source_wkb': raw_wkb})
        bindings[identity] = _binding(layer, feature, record['role'])
    return snapshot, bindings


def _diagnostic_capture(project, reason):
    """Show actual map records, never substitute canonical records after rejection."""
    snapshot = {'crs': None, 'source_crs': {}, 'objects': [], 'unsaved': False}
    bindings = {}
    layers = [layer for layer in project.mapLayers().values()
              if isinstance(layer, QgsVectorLayer) and layer.isValid()]
    # A rejected working snapshot must not silently mix in its source copies.
    has_working = any(str(layer.customProperty(ROLE_KEY, '')) in NAMES for layer in layers)
    for layer in layers:
        if has_working and str(layer.customProperty(ROLE_KEY, '')) not in NAMES:
            continue
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
            continue
        role = _role(layer)
        if role is None:
            continue
        snapshot['source_crs'][layer.id()] = layer.crs().authid() if layer.crs().isValid() else None
        snapshot['unsaved'] |= layer.isModified()
        for feature in layer.getFeatures():
            identity = f'map:{layer.id()}:{feature.id()}'
            props = {f.name(): _plain(feature[f.name()]) for f in layer.fields()}
            geometry = feature.geometry()
            snapshot['objects'].append({'id': identity, 'role': role,
                                        'code': str(props.get('CODE') or ''), 'properties': props,
                                        'geometry': json.loads(geometry.asJson()) if not geometry.isNull() else None,
                                        'unverified': True})
            bindings[identity] = _binding(layer, feature, role)
    # Derived, detached point contacts are available only in a validated metre CRS.
    # Keep raw geometry and source properties intact; the solver never sees these
    # diagnostic snapshots. SOURCE/WORKING captures keep their existing fingerprint.
    _metric_contacts(project, snapshot, bindings)
    snapshot['fingerprint'] = fingerprint(snapshot)
    map_allowed = bool(bindings) and project.crs().isValid() and all(
        project.mapLayer(binding['layer_id']).crs().isValid() for binding in bindings.values())
    return {'snapshot': snapshot, 'bindings': bindings, 'scope': 'DIAGNOSTIC',
            'label': '未验证的当前地图对象', 'valid': False, 'map_allowed': map_allowed,
            'fingerprint': snapshot['fingerprint'],
            'diagnostics': [str(reason)] + _identity_issues(snapshot)}


def _metric_contacts(project, snapshot, bindings):
    if not project.crs().isValid():
        return
    points = [r for r in snapshot['objects'] if r['role'] in ('PTECH', 'BOITE')
              and r.get('geometry', {}) and r['geometry'].get('type') == 'Point']
    if not points:
        return
    try:
        first = points[0]
        binding = bindings[first['id']]
        layer = project.mapLayer(binding['layer_id'])
        if not layer.crs().isValid():
            return
        center = layer.getFeature(binding['fid']).geometry().boundingBox().center()
        geographic = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem('EPSG:4326'), project).transform(center)
        if not (-180 <= geographic.x() <= 180 and -80 <= geographic.y() <= 84):
            return
        zone = min(60, max(1, int((geographic.x() + 180) // 6) + 1))
        metric = QgsCoordinateReferenceSystem(f'EPSG:{(32600 if geographic.y() >= 0 else 32700) + zone}')
        converted = {}
        for row in points:
            binding = bindings[row['id']]
            layer = project.mapLayer(binding['layer_id'])
            if not layer.crs().isValid():
                return
            geometry = QgsGeometry(layer.getFeature(binding['fid']).geometry())
            geometry.transform(QgsCoordinateTransform(layer.crs(), metric, project))
            converted[row['id']] = json.loads(geometry.asJson())
        snapshot['metric_crs'] = metric.authid()
        for row in points:
            row['metric_geometry'] = converted[row['id']]
    except (ValueError, TypeError, RuntimeError):
        return


def capture_topology(project):
    """Return detached input and separately owned native feature bindings."""
    try:
        roles = working_layers(project)
        if roles:
            snapshot = capture_working(project)
            bindings = {}
            for role, layer in roles.items():
                for feature in layer.getFeatures():
                    identity = str(feature['fw_uuid'])
                    bindings[identity] = _binding(layer, feature, role)
            scope, label = 'WORKING', '当前工程工作层'
        else:
            delivery = read_delivery(project)
            snapshot, bindings = _source_capture(project, delivery)
            scope, label = 'SOURCE', delivery['manifest']['source']['name']
        diagnostics = _identity_issues(snapshot)
        snapshot['fingerprint'] = fingerprint(snapshot)
        return {'snapshot': snapshot, 'bindings': bindings, 'scope': scope, 'label': label,
                'valid': not diagnostics, 'map_allowed': True,
                'fingerprint': snapshot['fingerprint'], 'diagnostics': diagnostics}
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
        return _diagnostic_capture(project, error)
