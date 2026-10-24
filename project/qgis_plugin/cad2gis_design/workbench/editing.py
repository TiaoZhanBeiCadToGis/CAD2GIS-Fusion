"""Persistent engineering copies and native QGIS edit-buffer operations.

Conversion artifacts stay immutable. Working copies retain full GPKG fields,
source handles and stable identities; their current content is the next topology
input. Geometry editing alone never certifies connectivity or engineering safety.
"""
import hashlib
import json
import math
import sqlite3
from pathlib import Path
from uuid import uuid4

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QVariant
from qgis.core import (QgsDefaultValue, QgsFeature, QgsField, QgsFieldConstraints, QgsGeometry,
    QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes)

from .delivery import _artifact, _plain
from .layers import NAMES


ROLE_KEY = 'fiberweave/edit_role'
PROTECTED = {'fid', 'fw_uuid', 'fw_origin', 'fw_status', 'HANDLE', 'SOURCE_LAYER',
             'SOURCE_ENTITY_TYPE', 'ENTITY_TYPE'}
ORDER = ('SITE', 'BOITE', 'PTECH', 'IMB', 'INFRASTRUCTURE', 'CABLE', 'ZPM', 'ZNRO')


def working_layers(project):
    result = {}
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        role = str(layer.customProperty(ROLE_KEY, ''))
        if role in NAMES:
            if role in result:
                raise ValueError(f'{role} 存在多个工程工作层，请只保留一个编辑工程。')
            result[role] = layer
    return result


def create_working_copy(project, delivery, directory):
    if working_layers(project):
        raise ValueError('已有工程工作层，无需重复创建。')
    if not delivery['map_allowed']:
        raise ValueError('请先确认业务图层的坐标参考系，再创建编辑工程。')
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    gpkg = directory / 'engineering.gpkg'
    project_path = directory / '工程编辑.qgz'
    root = delivery['manifest_path'].parent
    source_gpkg = _artifact(root, delivery['manifest'], 'geopackage', lambda p:
        p.suffix.lower() == '.gpkg' and p.parent.name.lower() == 'gpkg')
    refs = {(r['role'], r['handle']): ref for ref, r in delivery['records'].items()}
    originals = {}
    for layer in delivery['layers']:
        path, *options = layer.source().split('|')
        role = (Path(path).stem.upper() if Path(path).suffix.lower() == '.shp' else
                next((p.split('=', 1)[1].upper() for p in options if p.startswith('layername=')), ''))
        originals[role] = layer
    prepared = []
    # Complete every disk layer before modifying the open project.
    for role in ORDER:
        source = QgsVectorLayer(f'{source_gpkg}|layername={role}', role, 'ogr')
        if not source.isValid():
            raise ValueError(f'无法读取 {role} 标准数据。')
        geometry_type = QgsWkbTypes.displayString(source.wkbType())
        # Some converters write empty GPKG tables without a geometry column.
        # Their semantic role still defines the geometry for future additions.
        if source.geometryType() not in (QgsWkbTypes.PointGeometry, QgsWkbTypes.LineGeometry, QgsWkbTypes.PolygonGeometry):
            geometry_type = ('LineString' if role in ('CABLE', 'INFRASTRUCTURE') else
                             'Polygon' if role in ('ZPM', 'ZNRO') else 'Point')
        memory = QgsVectorLayer(geometry_type, role, 'memory')
        memory.setCrs(source.crs() if source.crs().isValid() else originals[role].crs())
        source_features = list(source.getFeatures())
        fields = [QgsField(field) for field in source.fields() if field.name().lower() != 'fid']
        # SQLite may hold source text longer than its declared VARCHAR width.
        # A QGIS memory layer enforces that width, so expand only the working
        # copy's declaration instead of rejecting or truncating source evidence.
        for field in fields:
            if field.type() == QVariant.String and field.length() > 0:
                required = max((len(value) for feature in source_features
                                if isinstance(value := _plain(feature[field.name()]), str)), default=0)
                if required > field.length():
                    field.setLength(required)
        fields += [QgsField('fw_uuid', QVariant.String, len=36),
                   QgsField('fw_origin', QVariant.String, len=16),
                   QgsField('fw_status', QVariant.String, len=16)]
        if not memory.dataProvider().addAttributes(fields):
            raise RuntimeError(f'{role} 字段创建失败。')
        memory.updateFields()
        features = []
        for src in source_features:
            feature = QgsFeature(memory.fields())
            feature.setGeometry(src.geometry())
            for field in fields[:-3]:
                feature[field.name()] = src[field.name()]
            feature['fw_uuid'] = refs[(role, str(src['HANDLE']))]
            feature['fw_origin'] = 'CAD'
            feature['fw_status'] = 'DRAFT'
            features.append(feature)
        if features and not memory.dataProvider().addFeatures(features)[0]:
            raise RuntimeError(f'{role} 对象复制失败。')
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName, options.layerName = 'GPKG', role
        options.actionOnExistingFile = (QgsVectorFileWriter.CreateOrOverwriteLayer
                                       if gpkg.exists() else QgsVectorFileWriter.CreateOrOverwriteFile)
        result = QgsVectorFileWriter.writeAsVectorFormatV3(memory, str(gpkg), project.transformContext(), options)
        if result[0] != QgsVectorFileWriter.NoError:
            raise RuntimeError(f'{role} 写入失败：{result[1]}')
        layer = QgsVectorLayer(f'{gpkg}|layername={role}', role, 'ogr')
        if not layer.isValid() or layer.featureCount() != source.featureCount():
            raise RuntimeError(f'{role} 保存后回读失败。')
        style = originals.get(role)
        if style is not None:
            layer.setRenderer(style.renderer().clone())
            if style.labeling():
                layer.setLabeling(style.labeling().clone())
            layer.setLabelsEnabled(style.labelsEnabled())
            for field in style.fields():
                index = layer.fields().indexFromName(field.name())
                if index >= 0:
                    layer.setEditorWidgetSetup(index, style.editorWidgetSetup(style.fields().indexFromName(field.name())))
        layer.setCustomProperty(ROLE_KEY, role)
        layer.setCustomProperty('fiberweave/workspace', str(directory))
        layer.setCustomProperty('fiberweave/topology_status', 'NEEDS_REBUILD')
        configure_fields(layer, role)
        prepared.append(layer)
    metadata = {'version': 1, 'workspace_id': str(uuid4()), 'manifest': delivery['manifest'],
                'source_project': project.fileName(), 'source_fingerprint': delivery['fingerprint'],
                'source_report': str(delivery['report_path'])}
    _install_storage_constraints(gpkg, prepared)
    (directory / 'workspace.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    group = project.layerTreeRoot().insertGroup(0, 'Working')
    group.setCustomProperty('fiberweave/group', 'working')
    for layer in prepared:
        project.addMapLayer(layer, False)
        group.addLayer(layer).setExpanded(False)
    for layer in delivery['layers']:
        node = project.layerTreeRoot().findLayer(layer.id())
        if node:
            node.setItemVisibilityChecked(False)
            node.setExpanded(False)
    normalize_work_tree(project)
    if not project.write(str(project_path)):
        raise RuntimeError(f'工作层已保存，但工程保存失败：{project_path}')
    return {'gpkg': gpkg, 'project': project_path}


def normalize_work_tree(project):
    """Canonical names and a collapsed source group, without duplicating layers."""
    root = project.layerTreeRoot()
    roles = working_layers(project)
    if not roles:
        return
    parents = {root.findLayer(l.id()).parent() for l in roles.values() if root.findLayer(l.id())}
    if len(parents) == 1 and root not in parents:
        group = next(iter(parents))
        group.setName('Working')
        group.setCustomProperty('fiberweave/group', 'working')
        for position,role in enumerate(ORDER):
            node=root.findLayer(roles[role].id())
            if group.children().index(node)!=position:
                group.insertChildNode(position,node.clone())
                group.removeChildNode(node)
    for role, layer in roles.items():
        layer.setName(role)
    source_group = root.findGroup('Source')
    try:
        workspace=Path(next(iter(roles.values())).customProperty('fiberweave/workspace'))
        metadata=json.loads((workspace/'workspace.json').read_text(encoding='utf-8'))
        source_directory=Path(metadata['source_project']).resolve().parent
    except (ValueError,OSError,KeyError):
        source_directory=None
    for layer in list(project.mapLayers().values()):
        if not isinstance(layer, QgsVectorLayer) or layer in roles.values():
            continue
        if layer.customProperty('fiberweave/result', ''):
            continue
        path, *options = layer.source().split('|')
        if source_directory is None or Path(path).resolve().parent!=source_directory:
            continue
        role = Path(path).stem.upper() if Path(path).suffix.lower() == '.shp' else ''
        if role not in ORDER:
            continue
        node = root.findLayer(layer.id())
        if node is None:
            continue
        if source_group is None:
            source_group = root.insertGroup(1, 'Source')
        layer.setName(role)
        node.setItemVisibilityChecked(False)
        node.setExpanded(False)
        if node.parent() != source_group:
            source_group.addChildNode(node.clone())
            node.parent().removeChildNode(node)
    if source_group:
        source_group.setExpanded(False)


def _install_storage_constraints(gpkg, layers):
    """Provider-level invariants also protect native QGIS saves and reloads.

QGIS 3.x does not expose setAllowCommit to Python. A beforeCommitChanges slot
alone cannot veto writes; these SQLite constraints actually reject them.
"""
    def quoted(name):
        return '"' + name.replace('"', '""') + '"'
    with sqlite3.connect(str(gpkg)) as connection:
        for layer in layers:
            role = str(layer.customProperty(ROLE_KEY))
            table = quoted(role)
            connection.execute(f'CREATE UNIQUE INDEX "fw_{role}_code" ON {table}("CODE") '
                               'WHERE "CODE" IS NOT NULL AND length(trim("CODE")) > 0')
            connection.execute(f'CREATE UNIQUE INDEX "fw_{role}_uuid" ON {table}("fw_uuid")')
            limit = layer.fields().field('CODE').length()
            empty_code = '(NEW."CODE" IS NULL OR length(trim(NEW."CODE")) = 0)'
            invalid = 'NEW."fw_uuid" IS NULL OR length(NEW."fw_uuid") <> 36'
            if limit > 0:
                invalid += f' OR length(NEW."CODE") > {limit}'
            invalid += ' OR ' + ' OR '.join(
                f'EXISTS (SELECT 1 FROM {quoted(other)} WHERE "fw_uuid" = NEW."fw_uuid")'
                for other in ORDER if other != role)
            for operation in ('INSERT', 'UPDATE'):
                # Only an unchanged, already inherited CAD value may remain
                # empty. New rows and clearing an existing code stay forbidden.
                code_invalid = empty_code
                if operation == 'UPDATE':
                    code_invalid += ' AND NOT (OLD."fw_origin" = \'CAD\' AND NEW."CODE" IS OLD."CODE")'
                connection.execute(f'''CREATE TRIGGER "fw_{role}_{operation.lower()}_identity"
                    BEFORE {operation} ON {table} WHEN ({code_invalid}) OR {invalid}
                    BEGIN SELECT RAISE(ABORT, 'FiberWeave: CODE/UUID must be valid and nonempty'); END''')
            protected = [field.name() for field in layer.fields()
                         if field.name() in PROTECTED or field.name().startswith('SOURCE_')]
            changed = ' OR '.join(f'NEW.{quoted(name)} IS NOT OLD.{quoted(name)}' for name in protected)
            connection.execute(f'''CREATE TRIGGER "fw_{role}_immutable_source"
                BEFORE UPDATE ON {table} WHEN {changed}
                BEGIN SELECT RAISE(ABORT, 'FiberWeave: source and identity fields are immutable'); END''')


def configure_fields(layer, role):
    config = layer.editFormConfig()
    for i, field in enumerate(layer.fields()):
        if field.name() in PROTECTED or field.name().startswith('SOURCE_'):
            config.setReadOnly(i, True)
    layer.setEditFormConfig(config)
    for name in ('CODE', 'fw_uuid'):
        index = layer.fields().indexFromName(name)
        if name == 'fw_uuid':
            layer.setFieldConstraint(index, QgsFieldConstraints.ConstraintNotNull)
        else:
            layer.removeFieldConstraint(index, QgsFieldConstraints.ConstraintNotNull)
        layer.setFieldConstraint(index, QgsFieldConstraints.ConstraintUnique)
    for name, expression in {
        'fw_uuid': "uuid('WithoutBraces')", 'fw_origin': "'MANUAL'", 'fw_status': "'DRAFT'",
        'CODE': f"'FW-{role}-' || upper(substr(replace(uuid(), '-', ''), 2, 12))",
    }.items():
        layer.setDefaultValueDefinition(layer.fields().indexFromName(name), QgsDefaultValue(expression))


def read_working_delivery(project):
    roles = working_layers(project)
    if not roles:
        return None
    if set(roles) != set(NAMES):
        raise ValueError('工程工作层不完整，请重新打开保存的编辑工程。')
    paths = {Path(layer.source().split('|')[0]).resolve() for layer in roles.values()}
    if len(paths) != 1:
        raise ValueError('工程工作层来自不同数据包。')
    metadata_path = next(iter(paths)).parent / 'workspace.json'
    raw = metadata_path.read_bytes()
    metadata = json.loads(raw)
    if metadata.get('version') != 1:
        raise ValueError('编辑工程版本不支持。')
    # A review package or scenario can be moved as a directory. Provider paths
    # are resolved by QGIS; refresh the workspace locator from that real path.
    for layer in roles.values():
        if layer.customProperty('fiberweave/workspace','') != str(metadata_path.parent):
            layer.setCustomProperty('fiberweave/workspace', str(metadata_path.parent))
    records, index = {}, {}
    digest = hashlib.sha256(raw)
    for role in ORDER:
        layer = roles[role]
        if not layer.isValid() or any(layer.fields().indexFromName(n) < 0
                                      for n in ('fw_uuid', 'CODE', 'fw_origin', 'fw_status')):
            raise ValueError(f'{role} 工作层无效或缺少身份字段。')
        for feature in layer.getFeatures():
            fields = {f.name(): _plain(feature[f.name()]) for f in layer.fields()}
            ref = fields['fw_uuid']
            if not ref or ref in records:
                raise ValueError(f'{role} 的对象 UUID 缺失或重复，请撤销最近的属性修改。')
            record = {'object_id': ref, 'role': role, 'code': str(fields['CODE'] or '未编号'),
                      'handle': str(fields.get('HANDLE') or ''), 'fields': fields,
                      'source': metadata['manifest']['source']['name'] if fields['fw_origin'] == 'CAD' else '人工设计',
                      'layer_id': layer.id()}
            records[ref] = record
            index[ref] = (layer, feature.id())
            digest.update(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode('utf-8'))
            digest.update(bytes(feature.geometry().asWkb()))
    return {'working': True, 'manifest': metadata['manifest'], 'manifest_path': metadata_path,
            'report_path': metadata['source_report'], 'fingerprint': digest.hexdigest(),
            'records': records, 'index': index, 'layers': list(roles.values()), 'issues': [],
            'map_allowed': project.crs().isValid() and all(l.crs().isValid() for l in roles.values()),
            'workspace': str(metadata_path.parent)}


def validate_geometry(geometry, layer):
    if geometry.isNull() or geometry.isEmpty() or geometry.type() != layer.geometryType():
        raise ValueError('图元为空或几何类型与目标图层不符。')
    if not all(math.isfinite(p.x()) and math.isfinite(p.y()) for p in geometry.vertices()):
        raise ValueError('图元包含无效坐标。')
    if not geometry.isGeosValid():
        raise ValueError('几何无效（可能存在自交），请调整顶点后重试。')
    if geometry.type() == QgsWkbTypes.LineGeometry and geometry.length() <= 0:
        raise ValueError('线路长度必须大于零。')
    if geometry.type() == QgsWkbTypes.PolygonGeometry and geometry.area() <= 0:
        raise ValueError('区域面积必须大于零。')


class EditSession:
    """One active layer, with QGIS native undo and provider-backed persistence."""
    def __init__(self, project):
        self.project, self.layer = project, None
        self._guards = {}
        self.last_error = ''
        self.attach()

    def attach(self):
        for layer in working_layers(self.project).values():
            old = self._guards.get(layer.id())
            if old and old[0] is layer and not sip.isdeleted(old[0]):
                continue
            configure_fields(layer, str(layer.customProperty(ROLE_KEY)))
            guard = lambda *_, current=layer: current.setCustomProperty('fiberweave/topology_status', 'NEEDS_REBUILD')
            layer.afterCommitChanges.connect(guard)
            self._guards[layer.id()] = (layer, guard)

    def begin(self, role):
        roles = working_layers(self.project)
        layer = roles.get(role)
        if layer is None or not layer.isValid():
            raise ValueError('请先创建或打开工程工作层。')
        if self.layer is not None and not sip.isdeleted(self.layer) and self.layer != layer and self.layer.isEditable():
            if self.layer.isModified():
                raise ValueError('当前图层有未保存修改，请先保存或放弃，再切换类型。')
            self.layer.rollBack()
        self.attach()
        if not layer.isEditable() and not layer.startEditing():
            raise RuntimeError('无法开始编辑，请检查数据文件的写入权限。')
        self.layer = layer
        return layer

    def _require(self):
        if self.layer is None or sip.isdeleted(self.layer) or not self.layer.isEditable():
            raise ValueError('请先选择设施类型并开始编辑。')
        return self.layer

    def _command(self, label, callback):
        layer = self._require()
        layer.beginEditCommand(label)
        try:
            result = callback(layer)
            if result is False:
                raise RuntimeError('QGIS 拒绝了本次编辑。')
            layer.endEditCommand()
            layer.updateExtents()
            layer.triggerRepaint()
            return result
        except Exception:
            layer.destroyEditCommand()
            raise

    def add_geometry(self, geometry, attributes=None, prefix='FW'):
        layer = self._require()
        geometry = QgsGeometry(geometry)
        validate_geometry(geometry, layer)
        if QgsWkbTypes.isMultiType(layer.wkbType()) and not geometry.isMultipart():
            geometry.convertToMultiType()
        role = str(layer.customProperty(ROLE_KEY))
        prefix = str(prefix).strip() or 'FW'
        if len(prefix) > 16 or any(not (c.isalnum() or c in '-_') for c in prefix):
            raise ValueError('编号前缀限 16 个字母、数字、短横线或下划线。')
        used = {str(f['CODE']) for f in layer.getFeatures()}
        number = 1
        while f'{prefix}-{role}-{number:04d}' in used:
            number += 1
        feature = QgsFeature(layer.fields())
        feature.setGeometry(geometry)
        feature['CODE'] = f'{prefix}-{role}-{number:04d}'
        feature['fw_uuid'], feature['fw_origin'], feature['fw_status'] = str(uuid4()), 'MANUAL', 'DRAFT'
        for name, value in (attributes or {}).items():
            self._check_field(name)
            feature[name] = value
        self._check_code(feature['CODE'])
        def add(current):
            if not current.addFeature(feature):
                return False
            return feature.id()
        return self._command(f'新增{NAMES[role]} · {feature["CODE"]}', add)

    def _check_field(self, name):
        layer = self._require()
        if name in PROTECTED or name.startswith('SOURCE_') or layer.fields().indexFromName(name) < 0:
            raise ValueError(f'{name} 为来源/身份字段或不存在，不可修改。')

    def _check_code(self, code, fid=None):
        layer = self._require()
        text = str(code or '').strip()
        limit = layer.fields().field('CODE').length()
        if not text or (limit > 0 and len(text) > limit):
            raise ValueError('编号不能为空，也不能超过字段长度。')
        if any(str(f['CODE']).strip() == text and f.id() != fid for f in layer.getFeatures()):
            raise ValueError('编号已存在，请使用本图层内唯一的编号。')

    def change_attributes(self, fid, values):
        layer = self._require()
        if not layer.getFeature(fid).isValid():
            raise ValueError('所选对象已不存在。')
        for name, value in values.items():
            self._check_field(name)
            if name == 'CODE':
                self._check_code(value, fid)
        def change(current):
            return all(current.changeAttributeValue(fid, current.fields().indexFromName(name), value)
                       for name, value in values.items())
        self._command('修改属性', change)

    def change_geometry(self, fid, geometry):
        layer = self._require()
        if not layer.getFeature(fid).isValid():
            raise ValueError('所选对象已不存在。')
        validate_geometry(geometry, layer)
        geometry = QgsGeometry(geometry)
        if QgsWkbTypes.isMultiType(layer.wkbType()) and not geometry.isMultipart():
            geometry.convertToMultiType()
        self._command('调整图元位置', lambda current: current.changeGeometry(fid, geometry))

    def delete(self, fids):
        layer = self._require()
        fids = list(dict.fromkeys(fids))
        if not fids or any(not layer.getFeature(fid).isValid() for fid in fids):
            raise ValueError('请先在地图上选择有效对象。')
        self._command(f'删除 {len(fids)} 个图元', lambda current: current.deleteFeatures(fids))

    def validate(self, layer):
        fields = layer.fields()
        if {f.name() for f in fields} != {f.name() for f in layer.dataProvider().fields()}:
            raise ValueError('工程工作层暂不支持增删字段，请撤销字段结构修改。')
        if any(fields.indexFromName(n) < 0 for n in ('fw_uuid', 'fw_origin', 'fw_status', 'CODE')):
            raise ValueError('缺少工程身份字段，不能保存。')
        # Read committed features independently: only newly drawn/changed
        # geometry is validated, so inherited CAD defects remain reviewable.
        baseline = {f.id(): f for f in layer.dataProvider().getFeatures()}
        codes = set()
        refs = {str(f['fw_uuid']) for other in working_layers(self.project).values()
                if other.id() != layer.id() for f in other.getFeatures()
                if other.fields().indexFromName('fw_uuid') >= 0}
        for feature in layer.getFeatures():
            code, ref = _plain(feature['CODE']), _plain(feature['fw_uuid'])
            old = baseline.get(feature.id())
            empty_code = code is None or not str(code).strip()
            inherited_empty = (old is not None and _plain(old['fw_origin']) == 'CAD'
                               and code == _plain(old['CODE']))
            if (empty_code and not inherited_empty) or (not empty_code and code in codes):
                raise ValueError('存在空编号或重复编号，请修正后保存。')
            if not ref or ref in refs:
                raise ValueError('存在缺失或重复的 UUID，请撤销身份字段修改。')
            if not empty_code:
                codes.add(code)
            refs.add(ref)
            if old:
                for field in fields:
                    name = field.name()
                    if name in PROTECTED or name.startswith('SOURCE_'):
                        if old.fields().indexFromName(name) < 0 or _plain(feature[name]) != _plain(old[name]):
                            raise ValueError(f'{code} 的来源/身份字段 {name} 被修改，请撤销。')
            if old is None or bytes(old.geometry().asWkb()) != bytes(feature.geometry().asWkb()):
                validate_geometry(feature.geometry(), layer)

    def save(self):
        layer = self._require()
        self.validate(layer)
        if not layer.commitChanges():
            raise RuntimeError(self.last_error or '；'.join(layer.commitErrors()))
        layer.setCustomProperty('fiberweave/topology_status', 'NEEDS_REBUILD')
        self.project.setDirty(True)
        if self.project.fileName() and not self.project.write():
            raise RuntimeError('图层已保存，但工程文件保存失败，请用“工程另存为”保存。')

    def rollback(self):
        layer = self._require()
        if not layer.rollBack():
            raise RuntimeError('放弃编辑失败，未清除编辑缓冲。')

    def dispose(self):
        # Never discard edit buffers on close/unload: QGIS owns their lifecycle.
        for layer, guard in self._guards.values():
            if not sip.isdeleted(layer):
                try:
                    layer.afterCommitChanges.disconnect(guard)
                except (TypeError, RuntimeError):
                    pass
        self._guards.clear()
