"""Generic, evidence-preserving project import UI; no drawing-specific defaults.

Integration: ``dialog = GenericProjectDialog(plugin_root, parent)``; after
``dialog.exec_() == QDialog.Accepted`` consume ``dialog.created_project`` and
``dialog.manifest_path``. Importer/solver validation remains authoritative.
"""
from copy import deepcopy
import csv
import io
import json
import sys
from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsGeometry, QgsProject, QgsProviderRegistry, QgsVectorLayer)

CANONICAL = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')
SURFACES = ('buildings', 'roads', 'design_scope', 'unknown_ground', 'obstacles_static')
SOURCE_UPSTREAM_POLICIES = ('STRICT_VERIFIED', 'PRESERVE_PENDING_CONTEXT')
ROLE_LABELS = {'SITE': 'SITE · PM / 站点', 'BOITE': 'BOITE · 固定盒体 / PBO',
    'IMB': 'IMB · 楼栋需求点', 'PTECH': 'PTECH · 支撑点', 'CABLE': 'CABLE · 原线路',
    'INFRASTRUCTURE': 'INFRASTRUCTURE · 原承载', 'ZPM': 'ZPM · PM 分区',
    'ZNRO': 'ZNRO · NRO 分区', 'buildings': '建筑轮廓（必需）', 'roads': '道路',
    'design_scope': '设计范围（必需）', 'unknown_ground': '未知地面', 'obstacles_static': '静态障碍'}
FIELDS = {'SITE': ('CODE', 'TYPE', 'CAPACITE'),
    'BOITE': ('CODE', 'TYPE', 'CAPACITE', 'REF_PM', 'CODE_PTC', 'REF_BPE'),
    'IMB': ('CODE', 'NB_LOC_TOT', 'BPE_CODE', 'REF_PM', 'GROUP_ID'),
    'PTECH': ('CODE', 'TYPE'), 'CABLE': ('CODE', 'TYPE', 'CAPACITE', 'REF_PM', 'CODE_INFRA'),
    'INFRASTRUCTURE': ('CODE', 'TYPE', 'MODE_POSE'), 'ZPM': ('CODE', 'REF_SRO'),
    'ZNRO': ('CODE', 'REF_NRO'), 'buildings': ('CODE', 'GROUP_ID'),
    'roads': ('CODE', 'TYPE'), 'design_scope': ('CODE',),
    'unknown_ground': ('CODE', 'TYPE'), 'obstacles_static': ('CODE', 'TYPE')}


def _present(value):
    return value is not None and str(value).strip() not in ('', 'NULL', 'None')


def _boolean(value):
    if type(value) is bool:
        return value
    text = str(value).strip().lower()
    if text in ('true', '1', 'yes', '是'):
        return True
    if text in ('false', '0', 'no', '否'):
        return False
    raise ValueError('入口标记只接受 true / false、1 / 0、是 / 否')


def _binding(row):
    result = {k: str(row[k]).strip() for k in ('imb_code', 'pbo_code', 'pm_code') if _present(row.get(k))}
    if 'imb_code' not in result and _present(row.get('premise_code')):
        result['imb_code'] = str(row['premise_code']).strip()
    if _present(row.get('is_entry')):
        result['is_entry'] = _boolean(row['is_entry'])
    if _present(row.get('allocated_units')):
        value = float(row['allocated_units'])
        if value < 0 or not value.is_integer():
            raise ValueError('分配需求必须是非负整数')
        result['allocated_units'] = int(value)
    for key in ('source', 'evidence', '_source'):
        if key in row:
            result[key] = deepcopy(row[key])
    return result


def read_bindings_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    if not {'pbo_code'} <= set(reader.fieldnames or ()) or not ({'imb_code', 'premise_code'} & set(reader.fieldnames or ())):
        raise ValueError('CSV 必须含 imb_code（或 premise_code）、pbo_code；可含 pm_code、is_entry、allocated_units')
    rows = []
    for number, row in enumerate(reader, 2):
        if not any(_present(v) for v in row.values()):
            continue
        item = _binding(row)
        if not item.get('imb_code') or not item.get('pbo_code'):
            raise ValueError('CSV 第 %s 行缺少楼栋或 PBO 编码' % number)
        item['_source'] = {'kind': 'EXPLICIT_CSV', 'line': number}
        rows.append(item)
    return rows


def explicit_service_bindings(layers, relationships=None):
    """Use declared references only. Geometry, nearest nodes and counts play no role."""
    boxes = {str(f.get('properties', {}).get('CODE')): f.get('properties', {}) for f in layers.get('BOITE', [])}
    declared = relationships.get('premise_pbo', []) if isinstance(relationships, dict) else (relationships or [])
    rows = [_binding(row) for row in declared]
    covered = {r.get('imb_code') for r in rows}
    for feature in layers.get('IMB', []):
        props = feature.get('properties', {})
        if _present(props.get('CODE')) and _present(props.get('BPE_CODE')) and str(props['CODE']) not in covered:
            rows.append({'imb_code': str(props['CODE']), 'pbo_code': str(props['BPE_CODE']),
                         '_source': {'kind': 'EXPLICIT_IMB_BPE_CODE'}})
    for row in rows:
        if not row.get('pm_code'):
            pm = boxes.get(row.get('pbo_code'), {}).get('REF_PM')
            if _present(pm):
                row['pm_code'] = str(pm)
    return rows


def groups_from_footprints(features):
    groups = {}
    for feature in features:
        props = feature.get('properties', {})
        if _present(props.get('GROUP_ID')) and _present(props.get('CODE')):
            members = groups.setdefault(str(props['GROUP_ID']), [])
            if str(props['CODE']) not in members:
                members.append(str(props['CODE']))
    return [{'id': key, 'buildings': members} for key, members in groups.items()]


def load_design_records(document, source_path=None):
    """Read standard design records / generic draft without mutating the input."""
    data = deepcopy(document)
    if not isinstance(data.get('layers'), dict):
        raise ValueError('输入需为含 layers 的标准八层 design-records JSON 或通用项目草稿')
    crs = data.get('crs')
    if isinstance(crs, dict):
        crs = crs.get('properties', {}).get('name')
    data['crs'] = crs or ''
    for role in CANONICAL:
        rows = data['layers'].setdefault(role, [])
        if isinstance(rows, dict) and rows.get('type') == 'FeatureCollection':
            rows = data['layers'][role] = rows.get('features', [])
        if not isinstance(rows, list):
            raise ValueError('%s 必须为 Feature 列表' % role)
        for index, feature in enumerate(rows):
            if source_path:
                feature.setdefault('_source', {'path': str(source_path), 'role': role,
                    'feature_id': feature.get('id', index), 'crs': data['crs']})
    data.setdefault('surfaces', {'crs': data['crs'], 'layers': {}})
    data.setdefault('settings', {})
    data['service_bindings'] = explicit_service_bindings(data['layers'], data.get('service_bindings', data.get('relationships')))
    data.setdefault('groups', groups_from_footprints(data['surfaces'].get('layers', {}).get('buildings', [])))
    if source_path:
        data.setdefault('source_files', [])
        if str(source_path) not in data['source_files']:
            data['source_files'].append(str(source_path))
    return data


def _json_value(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        from qgis.core import QgsVariantUtils
        if QgsVariantUtils.isNull(value):
            return None
    except (ImportError, TypeError):
        pass
    if hasattr(value, 'toString'):
        return value.toString(Qt.ISODate)
    return str(value)


def extract_qgis_layer(layer, role, mapping, target_crs):
    """Copy geometry into declared project CRS, retaining IDs and original aliases."""
    if not layer or not layer.isValid():
        raise ValueError('%s 图层无效' % role)
    source_crs = layer.crs()
    target = QgsCoordinateReferenceSystem(target_crs)
    if not source_crs.isValid() or not target.isValid():
        raise ValueError('%s 缺少有效源坐标系或统一坐标系，请先明确 CRS' % role)
    transform = QgsCoordinateTransform(source_crs, target, QgsProject.instance().transformContext())
    fields = [field.name() for field in layer.fields()]
    rows = []
    for feature in layer.getFeatures():
        props = {name: _json_value(feature[name]) for name in fields}
        raw = deepcopy(props)
        for canonical, source_field in mapping.items():
            if source_field:
                if source_field not in fields:
                    raise ValueError('%s 源字段已不存在：%s' % (role, source_field))
                props[canonical] = raw[source_field]
        geometry = QgsGeometry(feature.geometry())
        if geometry.isNull() or geometry.isEmpty():
            raise ValueError('%s 要素 %s 缺少几何' % (role, feature.id()))
        if source_crs != target:
            geometry.transform(transform)
        rows.append({'type': 'Feature', 'id': feature.id(), 'geometry': json.loads(geometry.asJson(17)),
            'properties': props, '_source': {'kind': 'QGIS_LAYER', 'path': layer.source(),
            'layer_name': layer.name(), 'layer_id': layer.id(), 'provider': layer.providerType(),
            'feature_id': feature.id(), 'crs': source_crs.authid() or source_crs.toWkt(),
            'field_mapping': dict(mapping), 'properties': raw}})
    return rows


def payload_blockers(payload):
    """User-facing preflight; importer performs geometry and engineering validation."""
    issues = []
    if not payload.get('name', '').strip():
        issues.append('填写项目名称')
    if not payload.get('output_directory', '').strip():
        issues.append('选择成果目录')
    if not QgsCoordinateReferenceSystem(payload.get('crs', '')).isValid():
        issues.append('填写有效统一坐标系，如 EPSG:4547；不自动猜测源 CRS')
    layers = payload.get('layers', {})
    for role in ('SITE', 'BOITE', 'IMB'):
        rows = layers.get(role, [])
        if not rows:
            issues.append('缺少 %s 必需点层' % role)
        seen = set()
        for feature in rows:
            props = feature.get('properties', {}); code = props.get('CODE')
            if not _present(code):
                issues.append('%s 存在空 CODE，请映射唯一身份字段' % role)
            elif str(code) in seen:
                issues.append('%s 编码重复：%s' % (role, code))
            seen.add(str(code))
            if role == 'IMB':
                demand = props.get('NB_LOC_TOT')
                try:
                    if demand is None or float(demand) < 0 or not float(demand).is_integer():
                        raise ValueError()
                except (TypeError, ValueError):
                    issues.append('IMB %s 缺少有效非负整数需求 NB_LOC_TOT；请明确映射源需求字段' % code)
    surfaces = payload.get('surfaces', {}).get('layers', {})
    for role in ('buildings', 'design_scope'):
        if not surfaces.get(role):
            issues.append('缺少%s' % ROLE_LABELS[role])
    settings = payload.get('settings', {})
    if settings.get('source_upstream_policy','STRICT_VERIFIED')not in SOURCE_UPSTREAM_POLICIES:
        issues.append('选择明确的既有上联处理口径；缺少资料不会自动转为待核背景')
    if settings.get('plan_nro_upstream')is True:
        nros=[f for f in layers.get('SITE',[])if f.get('properties',{}).get('TYPE')=='NRO']
        if not nros:issues.append('重新设计上联需要导入固定NRO站点及其实际位置')
        elif len(nros)>1 and not settings.get('pm_nro_assignments'):
            issues.append('存在多个NRO，请填写每个PM的明确上联归属，系统不会按距离猜测')
    if not surfaces.get('roads') and not settings.get('no_roads_confirmed'):
        issues.append('缺少道路；确实无道路时须勾选“已确认范围内无道路”')
    if not settings.get('confirmed_inputs'):
        issues.append('尚未确认输入边界已复核与研究假设口径')
    bindings = payload.get('service_bindings', [])
    for feature in layers.get('IMB', []):
        code = str(feature.get('properties', {}).get('CODE', ''))
        rows = [r for r in bindings if r.get('imb_code') == code and r.get('pbo_code')]
        if not rows:
            issues.append('楼栋 %s 缺少显式 PBO 服务归属' % code)
        elif any(not row.get('pm_code') for row in rows):
            issues.append('楼栋 %s 的服务归属缺少 PM 编码（可在表中填写）' % code)
        if rows and sum(row.get('is_entry') is True for row in rows) != 1:
            issues.append('楼栋 %s 需要明确选择且只选择一个入口 PBO' % code)
    return list(dict.fromkeys(issues))


class GenericProjectDialog(QDialog):
    def __init__(self, plugin_root, parent=None, existing_manifest=None):
        super().__init__(parent)
        self.plugin_root = Path(plugin_root)
        self.created_project = None; self.manifest_path = None; self.last_result = None
        self._base = {'layers': {r: [] for r in CANONICAL}, 'surfaces': {'layers': {}}, 'settings': {}}
        self._sources = {}; self._mappings = {}; self._relation_metadata = []
        self.setWindowTitle('新建 / 导入通用设计项目')
        self.resize(880, 700); self.setMinimumSize(560, 400)
        outer = QVBoxLayout(self)
        note = QLabel('固定点位、完整需求与原线路随项目冻结。服务归属和入口由源数据或工程人员明确；缺项列为阻断。')
        note.setWordWrap(True); outer.addWidget(note)
        self.tabs = QTabWidget(); outer.addWidget(self.tabs, 1)
        project = self._page('1 项目与来源'); form = QFormLayout()
        self.name = QLineEdit(); self.project_id = QLineEdit(); self.project_id.setPlaceholderText('留空自动生成安全 ID；不使用固定项目名')
        self.output_directory = QLineEdit(str(Path.home() / 'Documents/FiberWeave/通用设计项目'))
        self.crs = QLineEdit(); self.crs.setPlaceholderText('统一源 CRS，例如 EPSG:4547；不猜测')
        self.metric_crs = QLineEdit(); self.metric_crs.setPlaceholderText('可选；留空由导入器选择米制投影')
        form.addRow('项目名称', self.name); form.addRow('项目 ID', self.project_id)
        form.addRow('成果目录', self._path_row(self.output_directory, folder=True))
        form.addRow('统一坐标系', self.crs); form.addRow('米制计算坐标系', self.metric_crs); project.addLayout(form)
        row = QHBoxLayout(); project.addLayout(row)
        self._button(row, '导入八层 JSON / 草稿', self.choose_records)
        self._button(row, '添加 GIS 文件', self.choose_vector)
        self._button(row, '刷新当前 QGIS 图层', self.refresh_sources)
        label = QLabel('支持 GPKG（选择子图层）、SHP、GeoJSON；仅在对话框中读取，不向当前地图写入。每种角色可选一个源层；混合 CRS 复制转换到统一 CRS，保留原始身份与字段。')
        label.setWordWrap(True); project.addWidget(label)
        self.source_table = QTableWidget(len(CANONICAL + SURFACES), 3)
        self.source_table.setHorizontalHeaderLabels(['目标角色', '源图层（留空保留 JSON）', '字段映射'])
        self.source_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.source_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.source_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.source_table.setMinimumHeight(350); self.role_combos = {}
        for index, role in enumerate(CANONICAL + SURFACES):
            self.source_table.setItem(index, 0, QTableWidgetItem(ROLE_LABELS[role]))
            combo = QComboBox(); combo.addItem('保留 JSON / 未选择', None)
            self.role_combos[role] = combo; self.source_table.setCellWidget(index, 1, combo)
            combo.currentIndexChanged.connect(lambda _, r=role: self._source_changed(r))
            button = QPushButton('映射…'); button.clicked.connect(lambda _, r=role: self.edit_mapping(r))
            self.source_table.setCellWidget(index, 2, button)
        self.source_table.setEditTriggers(QAbstractItemView.NoEditTriggers); project.addWidget(self.source_table)
        self.source_summary = QLabel(); self.source_summary.setWordWrap(True); project.addWidget(self.source_summary)

        relationship = self._page('2 服务归属与组团')
        text = QLabel('逐行填写 IMB → PBO → PM。可多 PBO 分配，入口列显式选“是”；分配需求留空仅允许导入器有充分证据时补全。读取源引用仅使用 IMB.BPE_CODE 和 BOITE.REF_PM / premise_pbo，不按距离推断。')
        text.setWordWrap(True); relationship.addWidget(text)
        row = QHBoxLayout(); relationship.addLayout(row)
        self._button(row, '读取源显式关系', self.populate_source_relationships)
        self._button(row, '导入关系 CSV', self.choose_bindings)
        self._button(row, '添加关系行', lambda: self._add_binding({}))
        self._button(row, '删除选中关系', lambda: self._remove_selected(self.bindings_table))
        self.bindings_table = QTableWidget(0, 5)
        self.bindings_table.setHorizontalHeaderLabels(['IMB 编码', 'PBO 编码', 'PM 编码', '入口 PBO', '分配需求'])
        self.bindings_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.bindings_table.setMinimumHeight(230); relationship.addWidget(self.bindings_table)
        row = QHBoxLayout(); relationship.addLayout(row)
        self._button(row, '读取轮廓 GROUP_ID', self.populate_groups)
        self._button(row, '导入组团 CSV', self.choose_groups)
        self._button(row, '添加组团', lambda: self._add_group({}))
        self._button(row, '删除选中组团', lambda: self._remove_selected(self.groups_table))
        self.groups_table = QTableWidget(0, 4); self.groups_table.setHorizontalHeaderLabels(['组团 ID', '楼栋 CODE（英文逗号分隔）', '最多入口数（正整数）','入口计数方式'])
        self.groups_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.groups_table.setMinimumHeight(160); relationship.addWidget(self.groups_table)

        assumptions = self._page('3 地面与研究口径'); form = QFormLayout(); assumptions.addLayout(form)
        self.surfaces_json = QLineEdit(); self.geotiff = QLineEdit(); self.price_catalog = QLineEdit(); self.currency = QLineEdit()
        self.surfaces_json.setPlaceholderText('可选：已复核 surfaces JSON；加载时保留其声明的 CRS')
        form.addRow('已复核通行面 JSON', self._path_row(self.surfaces_json, callback=self.choose_surfaces))
        form.addRow('本地 GeoTIFF', self._path_row(self.geotiff, filter_='GeoTIFF (*.tif *.tiff);;所有文件 (*)'))
        form.addRow('计价目录 JSON', self._path_row(self.price_catalog, filter_='JSON (*.json)'))
        self.currency.setPlaceholderText('可选；随价格目录明确填写，如 CNY / MAD')
        form.addRow('币种', self.currency)
        self.source_upstream_policy=QComboBox()
        self.source_upstream_policy.addItem('严格核验既有上联（默认）','STRICT_VERIFIED')
        self.source_upstream_policy.addItem('既有上联仅作待核背景，概算只含本次设计','PRESERVE_PENDING_CONTEXT')
        self.source_upstream_policy.setToolTip('需明确选择并随项目冻结。待核背景保留原始上联字段和几何，不视为已验证连通，不计入本次设计目标及概算。')
        form.addRow('既有上联处理口径',self.source_upstream_policy)
        self.plan_upstream=QCheckBox('重新设计 NRO—PM 上联，与下游联合比较共管、成本和长度')
        self.plan_upstream.setToolTip('使用固定NRO和PM生成新光缆及连续承载。旧上联单独保留对照；实际NRO可用端口、扩容设备与费用缺依据时仍待核。')
        form.addRow(self.plan_upstream)
        self.pm_nro_assignments=QLineEdit()
        self.pm_nro_assignments.setPlaceholderText('单一NRO可留空；多个NRO填写完整JSON，如 {"PM1":"NRO1"}')
        form.addRow('PM上联归属',self.pm_nro_assignments)
        self.service_zone_policy=QComboBox()
        self.service_zone_policy.addItem('模板式完整闭合分区','CONTIGUOUS_CLOSED_REGION')
        self.service_zone_policy.addItem('既有资产包络口径','OWNED_ASSET_FOOTPRINT')
        self.service_zone_policy.setToolTip('完整闭合分区包含所属服务建筑、设备和线路；区域表示服务范围，不新增通行或施工许可。')
        form.addRow('服务区域',self.service_zone_policy)
        self.no_roads = QCheckBox('已确认设计范围内无道路（缺道路数据不等于无道路）')
        self.confirmed = QCheckBox('已复核输入边界，并接受具名研究假设和待核项')
        self.allow_indoor = QCheckBox('缺少源楼内线路时，允许生成标记为“系统提议”的二维楼内路线')
        self.shared_boundary = QCheckBox('允许主干沿共边入群（仅限本项目显式工程规则）')
        self.pm_reassignment=QCheckBox('允许优化PM服务分配，整栋唯一归属并保留容量与路径校验')
        self.pm_reassignment.setChecked(True)
        for widget in (self.no_roads, self.confirmed, self.allow_indoor, self.shared_boundary,self.pm_reassignment):
            assumptions.addWidget(widget)
        label = QLabel('影像可选；已复核 GIS 地面可独立使用。计价目录留空时采用引擎具名研究假设默认值，结果应按目录和币种复核；成本不含预备费。系统提议不代表实测楼高或施工许可。')
        label.setWordWrap(True); assumptions.addWidget(label); assumptions.addStretch()

        review = self._page('4 校验与保存'); self.issues = QPlainTextEdit(); self.issues.setReadOnly(True)
        self.issues.setPlaceholderText('点击“检查输入”查看缺项；导入器进一步检查几何、身份、需求及工程约束。')
        review.addWidget(self.issues)
        row = QHBoxLayout(); review.addLayout(row); self._button(row, '检查输入', self.validate_inputs)
        self._button(row, '保存草稿', self.choose_save_draft)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText('校验并创建项目')
        self.buttons.accepted.connect(self.accept); self.buttons.rejected.connect(self.reject); outer.addWidget(self.buttons)
        self.refresh_sources()
        if existing_manifest is not None:
            try:
                self.restore(existing_manifest)
            except Exception as error:
                self.issues.setPlainText('无法读取项目：' + str(error)); self.tabs.setCurrentIndex(3)

    def _page(self, title):
        scroll = QScrollArea(); scroll.setWidgetResizable(True); body = QWidget(); layout = QVBoxLayout(body)
        scroll.setWidget(body); self.tabs.addTab(scroll, title)
        return layout

    def _button(self, layout, text, callback):
        button = QPushButton(text); button.clicked.connect(lambda _=False: callback()); layout.addWidget(button)
        return button

    def _path_row(self, field, folder=False, filter_='所有文件 (*)', callback=None):
        widget = QWidget(); row = QHBoxLayout(widget); row.setContentsMargins(0, 0, 0, 0); row.addWidget(field)
        def choose():
            path = QFileDialog.getExistingDirectory(self, '选择目录', field.text()) if folder else QFileDialog.getOpenFileName(self, '选择文件', field.text(), filter_)[0]
            if path:
                field.setText(path)
        self._button(row, '选择', callback or choose)
        return widget

    def _error(self, error):
        self.issues.setPlainText(str(error)); self.tabs.setCurrentIndex(3)

    def refresh_sources(self):
        for layer in QgsProject.instance().mapLayers().values():
            if isinstance(layer, QgsVectorLayer) and layer.isValid():
                self._sources[layer.id()] = layer
        for role, combo in self.role_combos.items():
            current = combo.currentData(); combo.blockSignals(True); combo.clear(); combo.addItem('保留 JSON / 未选择', None)
            for key, layer in self._sources.items():
                combo.addItem('%s [%s; %s 个]' % (layer.name(), layer.crs().authid() or 'CRS 缺失', layer.featureCount()), key)
            combo.setCurrentIndex(max(0, combo.findData(current))); combo.blockSignals(False)
        self._update_summary()

    def _source_changed(self, role):
        key = self.role_combos[role].currentData(); layer = self._sources.get(key)
        self._mappings[role] = {field: field for field in FIELDS[role] if layer and field in layer.fields().names()}
        self._update_summary()

    def _update_summary(self):
        if hasattr(self, 'source_summary'):
            self.source_summary.setText('JSON 已读入：' + '；'.join('%s %s' % (r, len(self._base.get('layers', {}).get(r, []))) for r in CANONICAL) + '\n图层选择会替换对应角色；不会追加重复对象。源文件保持原样。')

    def choose_vector(self):
        paths = QFileDialog.getOpenFileNames(self, '添加 GIS 源文件', '', 'GIS 数据 (*.gpkg *.shp *.geojson *.json);;所有文件 (*)')[0]
        for path in paths:
            try:
                candidates = QgsProviderRegistry.instance().querySublayers(path)
                if not candidates:
                    raise ValueError('无法读取矢量图层：' + path)
                choice = candidates[0]
                if len(candidates) > 1:
                    labels = ['%s · %s' % (item.name(), item.geometryColumnName()) for item in candidates]
                    selected, ok = QInputDialog.getItem(self, '选择文件子图层', '可多次添加同一 GPKG 选择其他层', labels, 0, False)
                    if not ok:
                        continue
                    choice = candidates[labels.index(selected)]
                layer = QgsVectorLayer(choice.uri(), choice.name(), choice.providerKey())
                if not layer.isValid():
                    raise ValueError('图层无效：' + path)
                self._sources[layer.id()] = layer; self.refresh_sources()
            except Exception as error:
                self._error(error)

    def edit_mapping(self, role):
        layer = self._sources.get(self.role_combos[role].currentData())
        if not layer:
            self._error('请先为 %s 选择源图层；JSON 已使用标准字段，无需再次映射。' % role); return
        dialog = QDialog(self); dialog.setWindowTitle(ROLE_LABELS[role] + ' 字段映射')
        layout = QVBoxLayout(dialog); form = QFormLayout(); layout.addLayout(form); boxes = {}
        label = QLabel('所有原始字段保留；只将明确选择的列复制为标准字段。未选字段保持缺失，不填造默认值。')
        label.setWordWrap(True); layout.addWidget(label)
        for field in FIELDS[role]:
            combo = QComboBox(); combo.addItem('未映射', '')
            for name in layer.fields().names():
                combo.addItem(name, name)
            combo.setCurrentIndex(max(0, combo.findData(self._mappings.get(role, {}).get(field, ''))))
            boxes[field] = combo; form.addRow(field, combo)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        if dialog.exec_() == QDialog.Accepted:
            self._mappings[role] = {field: box.currentData() for field, box in boxes.items() if box.currentData()}

    def restore(self, value):
        path = Path(value) if isinstance(value, (str, Path)) else None
        data = json.loads(path.read_text('utf-8-sig')) if path else deepcopy(value)
        frozen_upstream=data.get('config',{}).get('source_upstream_policy')
        frozen_plan=data.get('config',{}).get('plan_nro_upstream')
        frozen_zone=data.get('config',{}).get('service_zone_policy')
        # Importer's manifest may point to its private, original request snapshot.
        if 'layers' not in data and path:
            data_root = Path(str(data.get('data_directory', path.parent)).replace('${SURVEY_ROOT}', str(path.parent)))
            if not data_root.is_absolute():
                data_root = path.parent / data_root
            candidates = [data.get(key) for key in ('request_path', 'source_request_path', 'input_request')]
            candidates.append(data.get('config', {}).get('generic_input'))
            candidates += ['inputs/request.json', 'source-request.json', 'request.json']
            for candidate in candidates:
                if not isinstance(candidate, str):
                    continue
                candidate = candidate.replace('${DATA_ROOT}', str(data_root)).replace('${SURVEY_ROOT}', str(path.parent))
                request_path = Path(candidate) if Path(candidate).is_absolute() else path.parent / candidate
                if request_path.is_file() and request_path != path:
                    proposed = json.loads(request_path.read_text('utf-8-sig'))
                    if 'layers' in proposed:
                        data = proposed; break
        if frozen_upstream is not None:
            requested=data.setdefault('settings',{}).get('source_upstream_policy')
            if requested is not None and requested!=frozen_upstream:
                raise ValueError('冻结清单与原始请求的既有上联处理口径不一致')
            data['settings']['source_upstream_policy']=frozen_upstream
        if frozen_plan is not None:
            requested=data.setdefault('settings',{}).get('plan_nro_upstream',False)
            if type(frozen_plan)is not bool or requested!=frozen_plan:
                raise ValueError('冻结清单与原始请求的新增上联设计选项不一致')
            data['settings']['plan_nro_upstream']=frozen_plan
        if frozen_zone is not None:
            requested=data.setdefault('settings',{}).get('service_zone_policy','CONTIGUOUS_CLOSED_REGION')
            if requested!=frozen_zone:raise ValueError('冻结清单与原始请求的服务区域口径不一致')
            data['settings']['service_zone_policy']=frozen_zone
        self._base = load_design_records(data, path)
        self.name.setText(str(data.get('name', path.stem if path else '')))
        self.project_id.setText(str(data.get('project_id', '')))
        self.output_directory.setText(str(data.get('output_directory', self.output_directory.text())))
        self.crs.setText(str(self._base.get('crs', ''))); self.metric_crs.setText(str(data.get('metric_crs') or ''))
        settings = data.get('settings', {})
        upstream=settings.get('source_upstream_policy','STRICT_VERIFIED')
        self.source_upstream_policy.setCurrentIndex(self.source_upstream_policy.findData(upstream))
        if upstream not in SOURCE_UPSTREAM_POLICIES:
            raise ValueError('既有上联处理口径无效，须明确选择严格核验或待核背景')
        self.no_roads.setChecked(bool(settings.get('no_roads_confirmed')))
        self.confirmed.setChecked(bool(settings.get('confirmed_inputs', settings.get('accepted_research_assumptions', False))))
        self.allow_indoor.setChecked(bool(settings.get('allow_generated_indoor_plan')))
        self.shared_boundary.setChecked(bool(settings.get('allow_shared_boundary_entry')))
        self.pm_reassignment.setChecked(bool(settings.get('allow_pm_reassignment',False)))
        self.plan_upstream.setChecked(settings.get('plan_nro_upstream',False)is True)
        self.pm_nro_assignments.setText(json.dumps(settings['pm_nro_assignments'],ensure_ascii=False)if settings.get('pm_nro_assignments')is not None else'')
        zone=settings.get('service_zone_policy','CONTIGUOUS_CLOSED_REGION')
        zone_index=self.service_zone_policy.findData(zone)
        if zone_index<0:raise ValueError('服务区域生成口径无效')
        self.service_zone_policy.setCurrentIndex(zone_index)
        self.currency.setText(str(settings.get('currency') or ''))
        self.price_catalog.setText(settings.get('price_catalog', '') if isinstance(settings.get('price_catalog', ''), str) else '')
        self.geotiff.setText(str(settings.get('local_geotiff') or ''))
        self.bindings_table.setRowCount(0)
        for binding in self._base.get('service_bindings', []):
            self._add_binding(binding)
        self.groups_table.setRowCount(0)
        for group in self._base.get('groups', []):
            self._add_group(group)
        for combo in self.role_combos.values():
            combo.setCurrentIndex(0)
        self._update_summary()

    def choose_records(self):
        path = QFileDialog.getOpenFileName(self, '导入标准八层 JSON / 项目草稿', '', 'JSON (*.json)')[0]
        if path:
            try:
                self.restore(path)
            except Exception as error:
                self._error(error)

    def choose_surfaces(self):
        path = QFileDialog.getOpenFileName(self, '已复核通行面 JSON', '', 'JSON (*.json)')[0]
        if path:
            try:
                data = json.loads(Path(path).read_text('utf-8-sig')); surfaces = data.get('surfaces', data)
                if not isinstance(surfaces.get('layers'), dict) or not surfaces.get('crs'):
                    raise ValueError('通行面 JSON 必须明确 crs 与 layers，角色为 buildings / roads / design_scope 等')
                self._base['surfaces'] = deepcopy(surfaces); self.surfaces_json.setText(path)
                self._base.setdefault('source_files', []).append(path)
            except Exception as error:
                self._error(error)

    def _add_binding(self, binding):
        row = self.bindings_table.rowCount(); self.bindings_table.insertRow(row)
        for col, key in ((0, 'imb_code'), (1, 'pbo_code'), (2, 'pm_code'), (4, 'allocated_units')):
            self.bindings_table.setItem(row, col, QTableWidgetItem(str(binding.get(key, ''))))
        entry = QComboBox(); entry.addItem('待确认', None); entry.addItem('是', True); entry.addItem('否', False)
        entry.setCurrentIndex(1 if binding.get('is_entry') is True else 2 if binding.get('is_entry') is False else 0)
        self.bindings_table.setCellWidget(row, 3, entry)
        self.bindings_table.item(row, 0).setData(Qt.UserRole, deepcopy(binding))

    def _add_group(self, group):
        row = self.groups_table.rowCount(); self.groups_table.insertRow(row)
        self.groups_table.setItem(row, 0, QTableWidgetItem(str(group.get('id', ''))))
        self.groups_table.setItem(row, 1, QTableWidgetItem(','.join(group.get('buildings', []))))
        self.groups_table.setItem(row, 2, QTableWidgetItem(str(group.get('maximum_entries', 2))))
        scope=QComboBox();scope.addItem('全部入口','ALL_ENTRIES');scope.addItem('共边入口，明显开口不计','SHARED_NONOPENING')
        scope.setToolTip('全部入口限制包含已有开口；共边模式依据已复核地面识别明显开口，只计非开口共边入口，不扩大通行范围。')
        value=group.get('entry_count_scope','ALL_ENTRIES')
        if value not in {'ALL_ENTRIES','SHARED_NONOPENING'}:raise ValueError('组团入口计数方式不支持：'+str(value))
        scope.setCurrentIndex(scope.findData(value));self.groups_table.setCellWidget(row,3,scope)
        self.groups_table.item(row, 0).setData(Qt.UserRole, deepcopy(group))

    @staticmethod
    def _remove_selected(table):
        for row in sorted({i.row() for i in table.selectedIndexes()}, reverse=True):
            table.removeRow(row)

    @staticmethod
    def _cell(table, row, col):
        item = table.item(row, col)
        return item.text().strip() if item else ''

    def _extract_sources(self):
        layers = deepcopy(self._base.get('layers', {})); surfaces = deepcopy(self._base.get('surfaces', {'layers': {}}))
        surfaces.setdefault('layers', {}); surfaces.setdefault('crs', self.crs.text().strip())
        for role, combo in self.role_combos.items():
            layer = self._sources.get(combo.currentData())
            if layer:
                # Imported surface JSON may use a distinct CRS. Normalize selected
                # QGIS surface layers to that CRS; design records use project CRS.
                target = self.crs.text().strip() if role in CANONICAL else surfaces['crs']
                rows = extract_qgis_layer(layer, role, self._mappings.get(role, {}), target)
                (layers if role in CANONICAL else surfaces['layers'])[role] = rows
        for role in CANONICAL:
            layers.setdefault(role, [])
        return layers, surfaces

    def populate_source_relationships(self):
        try:
            layers, _ = self._extract_sources()
            rows = explicit_service_bindings(layers, self._base.get('relationships'))
            existing = {(self._cell(self.bindings_table, r, 0), self._cell(self.bindings_table, r, 1)) for r in range(self.bindings_table.rowCount())}
            for binding in rows:
                if (binding.get('imb_code'), binding.get('pbo_code')) not in existing:
                    self._add_binding(binding)
            self.issues.setPlainText('已读取 %s 条源显式关系。请在服务归属页明确 PM、入口和分配需求。' % len(rows))
        except Exception as error:
            self._error(error)

    def populate_groups(self):
        try:
            _, surfaces = self._extract_sources(); existing = {self._cell(self.groups_table, r, 0) for r in range(self.groups_table.rowCount())}
            for group in groups_from_footprints(surfaces['layers'].get('buildings', [])):
                if group['id'] not in existing:
                    self._add_group(group)
        except Exception as error:
            self._error(error)

    def choose_bindings(self):
        path = QFileDialog.getOpenFileName(self, '导入显式服务关系 CSV', '', 'CSV (*.csv)')[0]
        if path:
            try:
                for row in read_bindings_csv(Path(path).read_text('utf-8-sig')):
                    row['_source']['path'] = path; self._add_binding(row)
            except Exception as error:
                self._error(error)

    def choose_groups(self):
        path = QFileDialog.getOpenFileName(self, '组团 CSV（id,buildings；可含 maximum_entries；多楼栋用英文分号）', '', 'CSV (*.csv)')[0]
        if path:
            try:
                reader = csv.DictReader(io.StringIO(Path(path).read_text('utf-8-sig')))
                if not {'id', 'buildings'} <= set(reader.fieldnames or []):
                    raise ValueError('组团 CSV 必须含 id,buildings；buildings 使用英文分号分隔 CODE')
                for row in reader:
                    group={'id': row['id'], 'buildings': [c.strip() for c in row['buildings'].split(';') if c.strip()],
                           'maximum_entries': row.get('maximum_entries', '').strip() or 2}
                    if row.get('entry_count_scope','').strip():group['entry_count_scope']=row['entry_count_scope'].strip()
                    self._add_group(group)
            except Exception as error:
                self._error(error)

    def build_payload(self):
        layers, surfaces = self._extract_sources(); bindings = []
        for row in range(self.bindings_table.rowCount()):
            values = {key: self._cell(self.bindings_table, row, col) for col, key in ((0, 'imb_code'), (1, 'pbo_code'), (2, 'pm_code'), (4, 'allocated_units'))}
            entry = self.bindings_table.cellWidget(row, 3).currentData()
            if not any(values.values()) and entry is None:
                continue
            if entry is not None:
                values['is_entry'] = entry
            original = self.bindings_table.item(row, 0).data(Qt.UserRole) or {}
            for key in ('_source', 'source', 'evidence'):
                if key in original:
                    values[key] = original[key]
            item = _binding(values)
            if original and any(item.get(key) != original.get(key) for key in ('imb_code', 'pbo_code', 'pm_code', 'is_entry', 'allocated_units')):
                item['_source'] = {'kind': 'EXPLICIT_UI_CONFIRMATION', 'original_binding': original}
            item.setdefault('_source', {'kind': 'EXPLICIT_UI_CONFIRMATION'})
            bindings.append(item)
        groups = []
        for row in range(self.groups_table.rowCount()):
            key = self._cell(self.groups_table, row, 0); members = self._cell(self.groups_table, row, 1)
            if key or members:
                limit = self._cell(self.groups_table, row, 2)
                if not limit.isascii() or not limit.isdecimal() or int(limit) < 1:
                    raise ValueError('组团 %s 的最多入口数必须是正整数' % (key or row + 1))
                original = self.groups_table.item(row, 0).data(Qt.UserRole) or {}
                group = deepcopy(original)
                group.update(id=key, buildings=[code.strip() for code in members.replace('，', ',').split(',') if code.strip()],
                             maximum_entries=int(limit))
                scope=self.groups_table.cellWidget(row,3).currentData()
                if scope=='SHARED_NONOPENING'or 'entry_count_scope'in original:group['entry_count_scope']=scope
                if scope=='ALL_ENTRIES'and group.get('unrestricted_openings_basis')=='DERIVED_COUNTING_EXEMPTION_ON_ALREADY_ADMITTED_PUBLIC_GROUND':
                    for field in ['unrestricted_openings','unrestricted_openings_basis','unrestricted_openings_derivation']:group.pop(field,None)
                groups.append(group)
        settings = deepcopy(self._base.get('settings', {}))
        settings.update(confirmed_inputs=self.confirmed.isChecked(), accepted_research_assumptions=self.confirmed.isChecked(),
            no_roads_confirmed=self.no_roads.isChecked(), allow_generated_indoor_plan=self.allow_indoor.isChecked(),
            allow_shared_boundary_entry=self.shared_boundary.isChecked(),allow_pm_reassignment=self.pm_reassignment.isChecked())
        upstream=self.source_upstream_policy.currentData()
        if upstream not in SOURCE_UPSTREAM_POLICIES:
            raise ValueError('须明确选择既有上联处理口径')
        settings['source_upstream_policy']=upstream
        settings['plan_nro_upstream']=self.plan_upstream.isChecked()
        settings['service_zone_policy']=self.service_zone_policy.currentData()
        if self.pm_nro_assignments.text().strip():
            mapping=json.loads(self.pm_nro_assignments.text())
            if not isinstance(mapping,dict):raise ValueError('PM上联归属必须为完整JSON对象')
            settings['pm_nro_assignments']=mapping
        else:settings.pop('pm_nro_assignments',None)
        if self.currency.text().strip():
            settings['currency'] = self.currency.text().strip()
        if self.price_catalog.text().strip():
            path = Path(self.price_catalog.text().strip())
            catalog = json.loads(path.read_text('utf-8-sig'))
            if not isinstance(catalog, dict):
                raise ValueError('计价目录必须为 JSON 对象')
            settings['price_catalog'] = str(path)
        if self.geotiff.text().strip():
            path = Path(self.geotiff.text().strip())
            if not path.is_file():
                raise ValueError('本地 GeoTIFF 不存在：' + str(path))
            settings['local_geotiff'] = str(path)
        # Carry evidence registries, declared absence reasons and relationship
        # metadata into the private request snapshot, alongside raw aliases.
        payload = deepcopy(self._base)
        source_files = deepcopy(self._base.get('source_files', []))
        for combo in self.role_combos.values():
            layer = self._sources.get(combo.currentData())
            if layer:
                path = layer.source().split('|', 1)[0]
                if Path(path).is_file() and path not in source_files:
                    source_files.append(path)
        payload.update({'name': self.name.text().strip(), 'output_directory': self.output_directory.text().strip(),
            'crs': self.crs.text().strip(), 'layers': layers, 'surfaces': surfaces,
            'service_bindings': bindings, 'groups': groups, 'settings': settings,
            'source_files': source_files})
        if self.project_id.text().strip():
            payload['project_id'] = self.project_id.text().strip()
        if self.metric_crs.text().strip():
            payload['metric_crs'] = self.metric_crs.text().strip()
        return payload

    def validate_inputs(self):
        try:
            payload = self.build_payload(); issues = payload_blockers(payload)
            self.issues.setPlainText('\n'.join('• ' + issue for issue in issues) if issues else '界面预检通过。创建时继续执行冻结清单、地面几何与工程约束校验。')
            self.tabs.setCurrentIndex(3)
            return payload, issues
        except Exception as error:
            self._error(error); return None, [str(error)]

    def save_draft(self, path):
        payload = self.build_payload(); payload['format'] = 'fiberweave.generic-project-draft.v1'
        Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        return str(path)

    def choose_save_draft(self):
        path = QFileDialog.getSaveFileName(self, '保存项目草稿', 'generic-project-draft.json', 'JSON (*.json)')[0]
        if path:
            try:
                self.save_draft(path); self.issues.setPlainText('草稿已保存：' + path)
            except Exception as error:
                self._error(error)

    def accept(self):
        payload, issues = self.validate_inputs()
        if issues:
            return
        try:
            runtime_modules = str(self.plugin_root / 'engine/cold_runtime/multisource_runtime')
            added = runtime_modules not in sys.path
            if added:
                sys.path.insert(0, runtime_modules)
            try:
                from generic_project_import import create_project
            finally:
                if added:
                    sys.path.remove(runtime_modules)
            result = create_project(payload, runtime_root=self.plugin_root / 'engine/cold_runtime')
            self.last_result = result; self.manifest_path = result.get('manifest_path')
            blocking = result.get('blocking_issues', [])
            if str(result.get('status', '')).upper() == 'BLOCKED' or blocking:
                self.issues.setPlainText('项目已保存为待完善草稿，尚不能求解。\n' + '\n'.join(str(x) for x in blocking)
                    + '\n报告：' + str(result.get('report_path', self.manifest_path or '')))
                self.tabs.setCurrentIndex(3); return
            if not self.manifest_path:
                raise ValueError('导入器未返回项目清单，未完成创建')
            self.created_project = result
            super().accept()
        except Exception as error:
            self._error(error)
