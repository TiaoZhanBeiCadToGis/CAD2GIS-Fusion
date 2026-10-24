"""Read existing conversion artifacts and bind their native QGIS features.

No synthetic provider, copied geometries, domain edits or new validation rules.
Object IDs identify source hash + delivery role + HANDLE within this adapter;
they are not a claim of a migrated G0 engineering package.
"""
import hashlib
import json
import math
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from qgis.core import QgsVectorLayer, QgsVariantUtils

from .layers import NAMES, OwnedLayers


def read_delivery(project):
    candidates = {}
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer) or layer.providerType() != 'ogr':
            continue
        source, *options = layer.source().split('|')
        path = Path(source).resolve()
        if path.suffix.lower() == '.shp':
            role = path.stem.upper()
        else:
            role = next((part.split('=', 1)[1].upper() for part in options if part.startswith('layername=')), '')
        if role not in NAMES:
            continue
        for parent in (path.parent, path.parent.parent):
            manifest = parent / 'conversion_manifest.json'
            if manifest.is_file():
                candidates.setdefault(manifest, []).append((role, path, layer))
                break
    if not candidates:
        raise ValueError('请打开 FiberWeave 结果工程，或先完成 CAD 转换。')
    if len(candidates) != 1:
        raise ValueError('当前工程包含多批转换结果，请只保留本次需要检查的一批。')
    manifest_path, bound = next(iter(candidates.items()))
    raw = manifest_path.read_bytes()
    manifest = json.loads(raw)
    if manifest.get('contract_version') != '1.0':
        raise ValueError('转换清单版本不支持。')
    source_hash = manifest.get('source', {}).get('sha256', '').lower()
    if len(source_hash) != 64:
        raise ValueError('转换清单缺少源文件指纹，无法确认对象身份。')
    root = manifest_path.parent
    gpkg = _artifact(root, manifest, 'geopackage', lambda path:
                     path.suffix.lower() == '.gpkg' and path.parent.name.lower() == 'gpkg')
    layers, roles = [], {}
    for role, path, layer in bound:
        if path != gpkg and path != (root / 'Shape' / f'{role}.shp').resolve():
            continue
        if role in roles:
            raise ValueError(f'{role} 有重复结果图层，请保留一个显示副本。')
        if not layer.isValid() or layer.isEditable():
            raise ValueError(f'{role} 无效或正在编辑；请先结束编辑再检查。')
        if layer.featureCount() != manifest.get('layer_counts', {}).get(role):
            raise ValueError(f'{role} 与转换清单的对象数量不一致，请重新加载完整结果。')
        roles[role] = layer
        layers.append(layer)
    if set(roles) != set(NAMES):
        raise ValueError('八个业务图层尚未完整加载；请打开转换生成的 QGZ 工程。')
    report_name = Path(manifest['source']['name']).stem + '_report.json'
    report_path = _artifact(root, manifest, 'audit_report_json', lambda path: path.name == report_name)
    if not report_path.is_file():
        raise ValueError('转换审核报告缺失，当前结果尚不能完成问题定位。')
    report_raw = report_path.read_bytes()
    report = json.loads(report_raw)
    records, index, handles = {}, {}, {}
    aliases_path = Path(__file__).resolve().parents[3] / 'config' / 'field_truncation_aliases.json'
    aliases = json.loads(aliases_path.read_text(encoding='utf-8'))
    digest = hashlib.sha256(raw + report_raw)
    for role, layer in roles.items():
        canonical = QgsVectorLayer(f'{gpkg}|layername={role}', role, 'ogr')
        if not canonical.isValid() or canonical.fields().indexFromName('HANDLE') < 0:
            raise ValueError(f'{role} 缺少源 HANDLE，不能可靠关联问题。')
        by_code, by_handle, unnumbered = {}, {}, []
        for source_feature in canonical.getFeatures():
            handle = str(_plain(source_feature['HANDLE']) or '')
            if not handle or handle in by_handle:
                raise ValueError(f'{role} 存在缺失或重复的源 HANDLE，不能可靠定位。')
            by_handle[handle] = source_feature
            code = _plain(source_feature['CODE'])
            if code is None or not str(code).strip():
                unnumbered.append(source_feature)
            elif code in by_code:
                raise ValueError(f'{role} 的标准结果 CODE 不唯一，不能关联显示对象。')
            else:
                by_code[code] = source_feature
        is_shape = Path(layer.source().split('|')[0]).suffix.lower() == '.shp'
        encoding = layer.dataProvider().encoding() if is_shape else None
        matched = set()
        for feature in layer.getFeatures():
            # HANDLE owns identity. Shape exports may omit it and a business
            # CODE may legitimately be unknown: geometry AND all serialized
            # fields must then identify exactly one canonical source record.
            code = _plain(feature['CODE'])
            if layer.fields().indexFromName('HANDLE') >= 0:
                candidate = by_handle.get(str(_plain(feature['HANDLE']) or ''))
                choices = [candidate] if candidate is not None else []
            elif code is not None and str(code).strip():
                candidate = by_code.get(code)
                choices = [candidate] if candidate is not None else []
            else:
                choices = unnumbered
            matches = [candidate for candidate in choices
                       if _display_matches(feature, candidate, aliases, encoding)]
            if len(matches) != 1:
                raise ValueError(f'{role}/{code or "未编号"} 的地图几何/属性无法唯一对应标准结果。')
            source_feature = matches[0]
            fields = {field.name(): _plain(source_feature[field.name()]) for field in canonical.fields()}
            handle = str(fields.get('HANDLE') or '')
            if handle in matched:
                raise ValueError(f'{role} 多个地图对象对应同一源 HANDLE，不能可靠定位。')
            matched.add(handle)
            ref = str(uuid5(NAMESPACE_URL, f'fiberweave:conversion:{source_hash}:{role}:{handle}'))
            record = {'object_id': ref, 'role': role, 'handle': handle,
                      'code': str(fields.get('CODE') or handle), 'fields': fields,
                      'source': str(manifest['source'].get('name', '')), 'layer_id': layer.id()}
            records[ref] = record
            index[ref] = (layer, feature.id())
            handles[(role, handle)] = ref
            digest.update(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode('utf-8'))
            digest.update(bytes(feature.geometry().asWkb()))
        if len(matched) != len(by_handle):
            raise ValueError(f'{role} 的标准结果存在未加载的对象。')
    issues = []
    for finding in report.get('findings', []):
        if finding.get('severity') not in ('WARNING', 'ERROR', 'BLOCKER'):
            continue
        ref = handles.get((finding.get('layer'), str(finding.get('handle') or '')))
        issues.append({**finding, 'object_ids': [ref] if ref else []})
    target = manifest.get('crs', {}).get('target_epsg')
    map_allowed = bool(target and project.crs().isValid()
                       and all(layer.crs().isValid() and layer.crs().authid() == f'EPSG:{target}' for layer in layers))
    return {'manifest': manifest, 'manifest_path': manifest_path, 'report_path': report_path,
            'fingerprint': digest.hexdigest(), 'records': records, 'index': index,
            'layers': layers, 'issues': issues, 'map_allowed': map_allowed}


def _plain(value):
    if QgsVariantUtils.isNull(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _artifact(root, manifest, name, predicate):
    # Both curated releases (named artifacts) and current pipeline runs
    # (file_NNN keys) implement conversion manifest 1.0.
    artifacts = manifest.get('artifacts', {})
    if artifacts.get(name):
        choices = [root / artifacts[name]]
    else:
        choices = [root / value for value in artifacts.values() if predicate(Path(value))]
    if len(choices) != 1:
        raise ValueError(f'转换清单无法唯一确定 {name}，请重新生成完整结果。')
    path = choices[0].resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f'转换清单引用的 {name} 缺失或不在本批结果目录中。')
    return path


def _display_matches(feature, canonical, aliases, dbf_encoding):
    if not feature.geometry().isGeosEqual(canonical.geometry()):
        return False
    fields = canonical.fields()
    for field in feature.fields():
        name = field.name()
        target = name if fields.indexFromName(name) >= 0 else aliases.get(name, name)
        if fields.indexFromName(target) < 0 or not _equivalent(
                _plain(feature[name]), _plain(canonical[target]),
                dbf_width=field.length() if dbf_encoding else None,
                dbf_encoding=dbf_encoding):
            return False
    return True


def _equivalent(actual, expected, *, dbf_width=None, dbf_encoding=None):
    if actual == expected or actual in (None, '') and expected in (None, ''):
        return True
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        # DBF serialization can round floating coordinates, not business edits.
        return math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-10)
    if (isinstance(actual, str) and isinstance(expected, str)
            and dbf_encoding and dbf_width == 254):
        try:
            encoded = expected.encode(dbf_encoding)
            # DBF widths count bytes and padding spaces disappear on read.
            # A split multibyte character is corruption, not a safe exemption.
            serialized = encoded[:dbf_width].decode(dbf_encoding).rstrip(' ')
            return actual == serialized
        except (LookupError, UnicodeError):
            return False
    return False


class DeliveryLayers(OwnedLayers):
    """Reuse map operations while leaving project layers and geometries owned by QGIS."""
    def bind(self, delivery):
        self.clear()
        self.layers = list(delivery['layers'])
        self._index = dict(delivery['index'])
        self._reverse = {(layer.id(), fid): ref for ref, (layer, fid) in self._index.items()}
        for layer in self.layers:
            layer.selectionChanged.connect(self._changed)

    def feature_uuid(self, layer, feature):
        return self._reverse.get((layer.id(), feature.id()))

    def _changed(self, *_):
        # A just-created feature is selectable before the delayed workbench
        # refresh has indexed its new FID. Do not erase that native selection.
        if any((layer.id(), fid) not in self._reverse for layer in self._live_layers()
               for fid in layer.selectedFeatureIds()):
            return
        super()._changed()

    def selected_uuids(self):
        return {self._reverse[(layer.id(), fid)] for layer in self._live_layers()
                for fid in layer.selectedFeatureIds() if (layer.id(), fid) in self._reverse}

    def clear(self):
        # These providers belong to the open project. Detaching/rebinding an
        # adapter must not mutate their native selection; explicit clearing is
        # handled by DeliveryWorkbench.clear_selection()/select([]).
        for layer in self._live_layers():
            try:
                layer.selectionChanged.disconnect(self._changed)
            except (TypeError, RuntimeError):
                pass
        self.layers = []
        self._index = {}
        self._reverse = {}
