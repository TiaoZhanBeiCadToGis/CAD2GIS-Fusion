"""Portable native QGIS exports for declared generic FTTH projects.

Run inside an initialized, isolated PyQGIS process. The standard eight-layer
writer controls business fields; this module adds generic surfaces and current
hash-bound reopen evidence without requiring imagery or a map cache.
"""
from copy import deepcopy
from datetime import datetime, timezone
import gc
import hashlib
import json
import math
from pathlib import Path
import sys
from uuid import uuid4

from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union
import scripts.build_qgis_project  # Register the native Qt/GDAL DLL directories.
from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsProject, QgsRasterLayer,
                       QgsRectangle, QgsReferencedRectangle, QgsVectorLayer,
                       QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol)
from qgis.PyQt.QtGui import QFontDatabase

from export_multisource import add_vector, vector_file, style_fixed_asset_roles, seal_export


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _dump(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _inside(path, root):
    path = Path(path).expanduser().resolve()
    if not path.is_relative_to(root):
        raise ValueError('GENERIC_NATIVE_PATH_OUTSIDE_JOB:' + str(path))
    return path


def _rows(data, name):
    rows = data.get('layers', {}).get(name, [])
    return rows.get('features', []) if isinstance(rows, dict) else rows


def _union(rows):
    return unary_union([shape(row['geometry']) for row in rows if row.get('geometry')])


def _feature(code, geometry):
    return dict(type='Feature', properties=dict(CODE=code, BASIS='IMPORTED_OR_REVIEWED_PLANNING_SURFACE'), geometry=mapping(geometry))


def _load_source_upstream_context(request, root, inputs, facts):
    """Use only the explicit frozen policy; missing carriers never choose it."""
    from generic_source_context import source_upstream_policy,validate_source_context,source_context_metadata
    policy=source_upstream_policy(request.get('source_upstream_policy','STRICT_VERIFIED'))
    path=_inside(inputs/'source-upstream-context.json',root)
    if not path.is_file():
        observed=[row for row in _rows(facts,'CABLE')if row.get('properties',row).get('TYPE_CABLE')=='TRANSPORT']
        if policy=='PRESERVE_PENDING_CONTEXT'and observed:raise ValueError('GENERIC_NATIVE_UPSTREAM_CONTEXT_REQUIRED')
        return None
    context=_read(path)
    if context.get('policy')!=policy:raise ValueError('GENERIC_NATIVE_UPSTREAM_POLICY_CONFLICT')
    validation=validate_source_context(context,facts,policy=policy)
    if policy=='STRICT_VERIFIED':return None
    if context.get('status')=='NO_SOURCE_UPSTREAM_ASSETS':return None
    if context.get('original_records')!=facts:raise ValueError('GENERIC_NATIVE_UPSTREAM_ORIGINAL_RECORDS_CHANGED')
    original_path=_inside(inputs/'original-records.json',root)
    if not original_path.is_file()or _read(original_path)!=facts:raise ValueError('GENERIC_NATIVE_UPSTREAM_ORIGINAL_RECORDS_FILE_REQUIRED')
    return dict(context=context,metadata=source_context_metadata(context),validation=validation,
        artifact_path=path,artifact_sha256=_sha(path),original_records_path=original_path,
        original_records_file_sha256=_sha(original_path))


def _append_source_upstream_context(project,root,loaded,*,visible=True):
    """A separate source-only comparison group; never feeds the 8/141 writer."""
    if loaded is None:return None
    context=loaded['context'];folder=root/'evidence/source-upstream-context';folder.mkdir(parents=True,exist_ok=True)
    original=folder/'source-upstream-context.original.json'
    raw=loaded['artifact_path'].read_bytes()
    if hashlib.sha256(raw).hexdigest()!=loaded['artifact_sha256']:raise ValueError('GENERIC_NATIVE_UPSTREAM_ARTIFACT_CHANGED')
    original.write_bytes(raw)
    original_records=folder/'original-records.original.json'
    records_bytes=loaded['original_records_path'].read_bytes()
    if hashlib.sha256(records_bytes).hexdigest()!=loaded['original_records_file_sha256']:
        raise ValueError('GENERIC_NATIVE_UPSTREAM_ORIGINAL_RECORDS_FILE_CHANGED')
    original_records.write_bytes(records_bytes)
    group=project.layerTreeRoot().addGroup('既有上联 · 待核背景 · 不计本次设计概算')
    group.setItemVisibilityChecked(True);group.setExpanded(False)
    assets={};source_crs=QgsCoordinateReferenceSystem(context['crs'])
    if not source_crs.isValid():raise ValueError('GENERIC_NATIVE_UPSTREAM_SOURCE_CRS_INVALID')
    for role,rows in context['layers'].items():
        if not rows:continue
        features=[]
        for row in rows:
            feature=deepcopy(row);feature.setdefault('type','Feature');features.append(feature)
        # Deliberately bypass vector_file: no coordinate transform, fallback
        # CODE, null-geometry filtering, property conversion or observed edits.
        path=folder/('SOURCE_UPSTREAM_'+role+'.geojson')
        _dump(path,dict(type='FeatureCollection',crs=dict(type='name',properties=dict(name=context['crs'])),features=features))
        layer=QgsVectorLayer(str(path),'SOURCE_UPSTREAM_'+role+' · 原上联待核','ogr')
        if not layer.isValid()or layer.featureCount()!=len(rows):raise ValueError('GENERIC_NATIVE_UPSTREAM_BACKGROUND_UNREADABLE:'+role)
        layer.setCrs(source_crs)
        if layer.renderer()is not None:
            if layer.geometryType()==0:layer.renderer().setSymbol(QgsMarkerSymbol.createSimple(dict(name='diamond',color='140,100,145',size='2')))
            elif layer.geometryType()==1:layer.renderer().setSymbol(QgsLineSymbol.createSimple(dict(line_color='140,100,145',line_width='.45',line_style='dash')))
            elif layer.geometryType()==2:layer.renderer().setSymbol(QgsFillSymbol.createSimple(dict(color='0,0,0,0',outline_color='140,100,145',outline_style='dash')))
        layer.setCustomProperty('fiberweave/source_upstream_policy',context['policy'])
        layer.setCustomProperty('fiberweave/context_only',True)
        layer.setCustomProperty('fiberweave/source_context',True)
        layer.setCustomProperty('fiberweave/reference_only',True)
        layer.setCustomProperty('fiberweave/not_design',True)
        layer.setCustomProperty('fiberweave/excluded_from_design_estimate',True)
        layer.setCustomProperty('fiberweave/upstream_connectivity_verified',False)
        project.addMapLayer(layer,False);group.addLayer(layer).setItemVisibilityChecked(True)
        assets[role]=path.relative_to(root).as_posix()
    group.setItemVisibilityChecked(bool(visible))
    return dict(**deepcopy(loaded['metadata']),raw_artifact=original.relative_to(root).as_posix(),
        raw_artifact_sha256=loaded['artifact_sha256'],geojson_assets=assets,
        original_records_asset=original_records.relative_to(root).as_posix(),
        original_records_file_sha256=loaded['original_records_file_sha256'],
        display_group=group.name(),display_visible=group.itemVisibilityChecked(),
        source_crs=context['crs'],business_package_context_injected=False)


def _validate_source_context_candidate(package,account,loaded):
    from generic_upstream_contract import PLANNED_SCOPE
    planned=package.get('planned_upstream_contract')is not None
    if planned or account.get('estimate_scope')==PLANNED_SCOPE:
        from generic_upstream_package import validate_upstream_package
        from generic_source_context import context_sha256
        if not planned or account.get('estimate_scope')!=PLANNED_SCOPE:
            raise ValueError('GENERIC_NATIVE_PLANNED_UPSTREAM_SCOPE_MISMATCH')
        audit=validate_upstream_package(package)
        if audit.get('status')!='PASS':raise ValueError('GENERIC_NATIVE_PLANNED_UPSTREAM_NOT_VERIFIED')
        if account.get('planned_upstream_contract_sha256')!=context_sha256(package['planned_upstream_contract']):
            raise ValueError('GENERIC_NATIVE_PLANNED_UPSTREAM_CONTRACT_CHANGED')
    if loaded is None:return
    context=loaded['context'];metadata=loaded['metadata']
    if not context.get('excluded_from_design_estimate'):return
    for role,excluded in context['excluded_design_codes'].items():
        actual={row.get('properties',row).get('CODE')for row in package['layers'].get(role,[])}
        if actual&set(excluded):raise ValueError('GENERIC_NATIVE_UPSTREAM_EXCLUDED_IDS_LEAK_INTO_BUSINESS:'+role)
    if account.get('estimate_scope')!=(PLANNED_SCOPE if planned else metadata['design_scope']):
        raise ValueError('GENERIC_NATIVE_UPSTREAM_ESTIMATE_SCOPE_REQUIRED')
    if package.get('source_upstream_context')!=metadata or account.get('source_upstream_context')!=metadata:
        raise ValueError('GENERIC_NATIVE_UPSTREAM_SCOPE_METADATA_MISMATCH')


def _image(request, root):
    value = request.get('local_geotiff')
    if not value:
        return None
    from cad2gis.design.multisource_routing_job import _copy_immutable_asset
    source = Path(value).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in {'.tif', '.tiff'}:
        raise ValueError('GENERIC_NATIVE_LOCAL_GEOTIFF_REQUIRED')
    before = _sha(source)
    if source.is_relative_to(root):
        target = source
    else:
        target = root/'assets/imagery'/('source-'+before[:16]+source.suffix.lower())
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_immutable_asset(source, target)
    if _sha(source) != before or _sha(target) != before:
        raise ValueError('GENERIC_NATIVE_IMAGERY_BYTES_CHANGED')
    return target


def _append_context(project, request, root, data, facts, image):
    group = project.layerTreeRoot().addGroup('工程通行面与待核项：导入及复核数据')
    crs = data['crs']
    buildings = _rows(data, 'buildings')
    roads = _rows(data, 'roads')
    unknown = [*_rows(data, 'unknown_ground'), *_rows(data, 'unconfirmed_ground')]
    unknown += data.get('unknown_ground', [])
    obstacles = _rows(data, 'obstacles_static')
    scope = _union(_rows(data, 'design_scope'))
    occupied = _union([*buildings, *obstacles, *roads, *unknown])
    admitted = _rows(data, 'routing_surface_candidates')
    open_ground = (_union(admitted).intersection(scope) if admitted else scope).difference(occupied)
    specifications = [
        ('generic_buildings', buildings, '建筑占地面：导入边界', '235,176,46', True),
        ('generic_roads', roads, '道路面：导入或复核', '105,140,175', True),
        ('generic_open_ground', [_feature('OPEN_GROUND', open_ground)], '其他可通行地面：规划候选', '25,175,150', True),
        ('generic_unknown_ground', unknown, '未知地面：阻止通行', '220,70,90', True),
        ('generic_obstacles', obstacles, '其他避让障碍', '140,90,160', True),
        ('generic_design_scope', _rows(data, 'design_scope'), '工程规划范围', '40,100,160', False)]
    for key, rows, label, color, visible in specifications:
        if rows:
            add_vector(project, vector_file(root, key, rows, crs), label, group, color, visible=visible)
    manual = data.get('manual_revision', {})
    manual_group = project.layerTreeRoot().addGroup('人工通道修订：候选与禁用')
    for key, label, color in [('passage_add_candidates','人工新增候选通道','0,170,120'),
                               ('passage_blocks','人工禁用通道','220,50,55')]:
        rows = manual.get(key, _rows(data, key))
        if rows:
            add_vector(project, vector_file(root, 'generic_'+key, rows, crs), label, manual_group, color)
    fixed = []
    for role in ('SITE', 'IMB', 'BOITE'):
        for row in facts['layers'].get(role, []):
            props = row.get('properties', row)
            if role == 'BOITE' and props.get('TYPE') != 'PBO':
                continue
            fixed.append(dict(geometry=deepcopy(row['geometry']), properties=dict(CODE=props['CODE'], ROLE=role)))
    if fixed:
        layer = add_vector(project, vector_file(root, 'generic_fixed_assets', fixed, facts['crs']),
                           '原固定资产：坐标不变', group, '30,40,50', point=True)
        if layer is not None:
            style_fixed_asset_roles(layer)
    if image:
        image_group = project.layerTreeRoot().addGroup('本地参考影像：原件字节保留')
        layer = QgsRasterLayer(str(image), '本地 GeoTIFF 参考影像', 'gdal')
        if not layer.isValid():
            raise ValueError('GENERIC_NATIVE_INVALID_LOCAL_GEOTIFF')
        project.addMapLayer(layer, False); image_group.addLayer(layer)
    if request.get('online_basemaps'):
        from urllib.parse import urlencode
        online = project.layerTreeRoot().addGroup('在线全球底图：可选浏览，默认关闭')
        for label, url in [('Esri World Imagery','https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'),
                           ('OSM','https://tile.openstreetmap.org/{z}/{x}/{y}.png')]:
            layer = QgsRasterLayer(urlencode(dict(type='xyz',url=url,zmin=0,zmax=18), safe=':/'), label, 'wms')
            if not layer.isValid():
                raise ValueError('GENERIC_NATIVE_INVALID_ONLINE_BASEMAP:' + label)
            project.addMapLayer(layer, False); online.addLayer(layer).setItemVisibilityChecked(False)
        online.setItemVisibilityChecked(False)
    project.setCrs(QgsCoordinateReferenceSystem(request['metric_crs']))
    project.setFilePathStorage(Qgis.FilePathType.Relative)
    if scope.is_empty:
        raise ValueError('GENERIC_NATIVE_DESIGN_SCOPE_REQUIRED')
    to_metric = Transformer.from_crs(crs, request['metric_crs'], always_xy=True).transform
    bounds = transform(to_metric, scope).bounds
    extent = QgsRectangle(*bounds); extent.scale(1.03)
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, project.crs()))
    variables = project.customVariables()
    variables.update(generic_project_id=request['project_id'], publication_status='PROVISIONAL')
    project.setCustomVariables(variables)


def _write_project(project, path, title):
    project.setTitle(title)
    project.setFileName(str(path))
    if not project.write():
        raise ValueError('GENERIC_NATIVE_PROJECT_WRITE_FAILED:' + path.name)
    project.clear()


def _finite(value, label):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('GENERIC_NATIVE_INVALID_ACCOUNTING:' + label)
    return float(value)


def _candidate_metrics(package, account, currency, metric):
    declared_currency = account.get('currency', package.get('cost_policy', {}).get('currency'))
    if declared_currency and declared_currency != currency:
        raise ValueError('GENERIC_NATIVE_ACCOUNTING_CURRENCY_MISMATCH')
    total = account.get('total_cost', account.get('total_mad'))
    if total is None:
        components = account.get('cost_components', account.get('cost_components_mad'))
        if not isinstance(components, dict) or not components:
            raise ValueError('GENERIC_NATIVE_CURRENT_COST_ACCOUNTING_REQUIRED')
        total = sum(_finite(v, k) for k, v in components.items())
    project = Transformer.from_crs(package['crs'], metric, always_xy=True).transform
    geometries = {layer: [transform(project, shape(r['geometry'])) for r in package['layers'][layer] if r.get('geometry')]
                  for layer in ('CABLE', 'INFRASTRUCTURE')}
    cable = sum(g.length for g in geometries['CABLE'])
    union = unary_union(geometries['INFRASTRUCTURE']).length
    infra = sum(g.length for g in geometries['INFRASTRUCTURE'])
    pending = [dict(layer=layer, code=row['properties']['CODE'], field=field)
               for layer, schema in package['schema'].items() for row in package['layers'][layer]
               for field, meta in schema.items() if meta.get('required') and row['properties'].get(field) in (None, '')]
    wells=package.get('goal_well_review',{})
    planned=package.get('planned_upstream_contract')or{}
    groups=planned.get('parallel_groups',{})
    return dict(total_cost=_finite(total, 'total_cost'), currency=currency, cable_length_m=cable,
        estimate_scope=account.get('estimate_scope','FULL_NETWORK_STRICT'),
        upstream_planning=deepcopy(account.get('upstream_planning')),
        upstream_pm_link_count=len(groups),
        upstream_cable_count=sum(len(row['cable_codes'])for row in groups.values()),
        upstream_required_fibres=sum(planned.get('requirements',{}).values()),
        upstream_configured_fibres=sum(row['total_capacity']for row in groups.values()),
        zpm_count=len(package['layers'].get('ZPM',[])),znro_count=len(package['layers'].get('ZNRO',[])),
        infrastructure_length_m=infra, infrastructure_union_m=union,
        cable_field_m=sum(float(r['properties'].get('LONGUEUR') or 0) for r in package['layers']['CABLE']),
        infrastructure_field_m=sum(float(r['properties'].get('LONGUEUR') or 0) for r in package['layers']['INFRASTRUCTURE']),
        length_objective_m=_finite(account.get('length_objective_m', cable+union), 'length_objective_m'),
        length_objective_basis=account.get('length_objective_basis', 'SUM_EACH_CABLE_GEOMETRY_PLUS_UNION_ALL_INFRA_GEOMETRY'),
        ptech_count=len(package['layers']['PTECH']), pbo_count=sum(r['properties'].get('TYPE') == 'PBO' for r in package['layers']['BOITE']),
        imb_count=len(package['layers']['IMB']), demand_units=sum(r['properties']['NB_LOC_TOT'] for r in package['layers']['IMB']),
        pending_required_attribute_count=len(pending), pending_required_attributes=pending,
        null_geometry_counts={layer: sum(r.get('geometry') is None for r in rows) for layer, rows in package['layers'].items()},
        well_review_status=wells.get('status','NOT_RUN'),well_review_complete=wells.get('review_complete'),
        well_initial_pair_count=wells.get('initial_pair_count'),well_accepted_count=wells.get('accepted_count'),
        well_pending_pair_count=wells.get('pending_pair_count'),
        publication_status='PROVISIONAL', official_acceptance=False, field_verified=False)


def export_generic(request, *, require_results=True):
    """Export and reopen local native projects; return a verifier-compatible proof."""
    from cad2gis.design.design_metric_context import using_metric_crs
    from cad2gis.design.multisource_routing_job import verify_native_export
    for path in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/arial.ttf'):
        if Path(path).is_file(): QFontDatabase.addApplicationFont(path)
    root = Path(request['output_directory']).expanduser().resolve(); root.mkdir(parents=True, exist_ok=True)
    request = dict(request)
    request.setdefault('project_name', request['project_id'])
    prepared = _inside(request.get('prepared_directory', root/'prepared'), root)
    inputs = _inside(request.get('input_directory', root/'fixed-inputs'), root)
    solver = _inside(request.get('solver_directory', root/'solve'), root)
    with using_metric_crs(request['metric_crs']) as metric:
        request['metric_crs'] = metric
        data = _read(prepared/'design-surfaces.json')
        facts = _read(inputs/'original-records.json')
        upstream=_load_source_upstream_context(request,root,inputs,facts)
        image = _image(request, root)
        title = request['project_name']
        targets = []
        surface = QgsProject()
        _append_context(surface, request, root, data, facts, image)
        upstream_evidence=_append_source_upstream_context(surface,root,upstream,visible=not request.get('plan_nro_upstream',False))
        target = root/'通行网络与待核项.qgz'
        _write_project(surface, target, title+' · 通行网络与待核项'); targets.append(target)
        del surface
        candidates = {}
        if require_results:
            from scripts.qgis_eight_layer_design import _build
            for mode in ('COST', 'LENGTH'):
                source = _inside(solver/'delivery'/mode/'design-records.json', root)
                account_file = _inside(solver/'delivery'/mode/'accounting.json', root)
                if not source.is_file() or not account_file.is_file():
                    raise ValueError('GENERIC_NATIVE_MISSING_FULL_CANDIDATE:' + mode)
                package, account = _read(source), _read(account_file)
                if request.get('service_zone_policy')and package.get('service_zone_design',{}).get('policy')!=request['service_zone_policy']:
                    raise ValueError('GENERIC_NATIVE_SERVICE_ZONE_POLICY_MISMATCH')
                _validate_source_context_candidate(package,account,upstream)
                if sum(len(fields) for fields in package.get('schema', {}).values()) != 141:
                    raise ValueError('GENERIC_NATIVE_SCHEMA_141_REQUIRED:' + mode)
                staged = deepcopy(package); staged['project_crs'] = metric
                staging = root/'native'/('export-input-'+mode+'-'+uuid4().hex[:8]+'.json')
                _dump(staging, staged)
                folder = root/'native'/mode
                if folder.exists(): folder = folder.with_name(mode+'-'+uuid4().hex[:8])
                _build(staging, folder, None)
                project = QgsProject()
                if not project.read(str(folder/'PLAN_标准八层设计草案.qgz')):
                    raise ValueError('GENERIC_NATIVE_STANDARD_PROJECT_UNREADABLE:' + mode)
                _append_context(project, request, root, data, facts, image)
                _append_source_upstream_context(project,root,upstream,visible=not request.get('plan_nro_upstream',False))
                target = root/('候选_'+mode+'.qgz')
                _write_project(project, target, title+' · '+mode+' · 规划草案待复核')
                del project
                targets.append(target)
                candidates[mode] = _candidate_metrics(package, account, request.get('currency', 'MAD'), metric)
        source_layers = facts['layers']
        source_counts = {layer: len(rows) for layer, rows in source_layers.items()}
        source_summary = dict(counts=source_counts, pbo_count=sum(r.get('properties',r).get('TYPE') == 'PBO' for r in source_layers.get('BOITE', [])),
            imb_count=len(source_layers.get('IMB', [])), demand_units=sum(r.get('properties',r).get('NB_LOC_TOT',0) for r in source_layers.get('IMB', [])))
        currency = request.get('currency', 'MAD')
        planned=request.get('plan_nro_upstream',False)
        labels = [('光缆几何长度/m','cable_length_m'), ('基础设施几何长度/m','infrastructure_length_m'),
                  ('基础设施并集长度/m','infrastructure_union_m'), ('长度目标/m','length_objective_m'),
                  ('PTECH数量','ptech_count'), (('已知概算/'if planned else'成本/')+currency,'total_cost'), ('PBO数量','pbo_count'),
                  ('楼栋数量','imb_count'), ('服务需求/户','demand_units'), ('待补必填属性数','pending_required_attribute_count'),
                  ('8米内初始井对/对','well_initial_pair_count'),('通过并采用的井合并/次','well_accepted_count'),
                  ('待完成井对/对','well_pending_pair_count')]
        metrics = [[label, *[round(candidates[mode][key],3) if isinstance(candidates[mode][key],float) else candidates[mode][key]
                             for mode in ('COST','LENGTH')]] for label, key in labels] if candidates else []
        from generic_upstream_contract import PLANNED_SCOPE
        expected_scope=PLANNED_SCOPE if planned else(upstream['metadata']['design_scope']if upstream else'FULL_NETWORK_STRICT')
        if candidates and any(row['estimate_scope']!=expected_scope for row in candidates.values()):
            raise ValueError('GENERIC_NATIVE_REQUEST_DELIVERY_SCOPE_CHANGED')
        if candidates and planned:
            metrics.extend([[label,*[candidates[mode][key]for mode in ('COST','LENGTH')]]for label,key in (
                ('NRO—PM连接/组','upstream_pm_link_count'),('新增上联光缆/条','upstream_cable_count'),
                ('上联需求/芯','upstream_required_fibres'),('上联配置/芯','upstream_configured_fibres'))])
            metrics.append(['概算口径','新增上下游已知概算；NRO设备待核','新增上下游已知概算；NRO设备待核'])
        elif candidates and upstream and upstream['context'].get('excluded_from_design_estimate'):
            metrics.append(['概算口径','仅本次设计；既有上联待核不计','仅本次设计；既有上联待核不计'])
        if candidates and request.get('service_zone_policy')=='CONTIGUOUS_CLOSED_REGION':
            metrics.extend([[label,*[candidates[mode][key]for mode in ('COST','LENGTH')]]for label,key in (
                ('ZPM完整闭合分区/个','zpm_count'),('ZNRO完整闭合分区/个','znro_count'))])
        _dump(root/'multisource-result.json', dict(status='CURRENT_GENERIC_CANDIDATES_NATIVE_VERIFIED' if candidates else 'GENERIC_SURFACES_NATIVE_VERIFIED',
            project_id=request['project_id'], project_name=title, currency=currency, metric_crs=metric,
            metrics=metrics, candidates=candidates, source=source_summary, publication_status='PROVISIONAL',
            source_upstream_policy=request.get('source_upstream_policy','STRICT_VERIFIED'),
            source_upstream_context=deepcopy(upstream_evidence),
            source_upstream_context_status=upstream['context']['status']if upstream else(
                'NO_SOURCE_UPSTREAM_ASSETS'if request.get('source_upstream_policy')=='PRESERVE_PENDING_CONTEXT'else'STRICT_VERIFICATION_SCOPE'),
            plan_nro_upstream=planned,estimate_scope=expected_scope,
            service_zone_policy=request.get('service_zone_policy'),
            source_upstream_context_sha256=upstream['metadata']['context_sha256']if upstream else None,
            source_upstream_context_artifact_sha256=upstream['artifact_sha256']if upstream else None,
            official_acceptance=False, field_verified=False, research_assumptions_require_review=True))
        # A receipt describes only this export call, never stale prior candidates.
        _dump(root/'native-export-proof.json', dict(status='NATIVE_REOPEN_VERIFIED',files_sha256={},assets_sha256={}))
        gc.collect(); seal_export(root, targets)
        proof = _read(root/'native-export-proof.json')
        proof.update(project_id=request['project_id'], project_name=title, metric_crs=metric,
                     require_results=bool(require_results), publication_status='PROVISIONAL',
                     verified_layer_count=0, invalid_layers=0, currency=currency)
        for target in targets:
            project = QgsProject()
            if not project.read(str(target)):
                raise ValueError('GENERIC_NATIVE_REOPEN_FAILED:' + target.name)
            for layer in project.mapLayers().values():
                if not layer.isValid():
                    raise ValueError('GENERIC_NATIVE_INVALID_REOPENED_LAYER:' + layer.name())
                local = Path(layer.source().split('|')[0])
                if local.is_file(): _inside(local, root)
                proof['verified_layer_count'] += 1
            project.clear(); del project
        proof['assets_sha256']['multisource-result.json'] = _sha(root/'multisource-result.json')
        if upstream_evidence:
            raw=upstream_evidence['raw_artifact']
            proof['assets_sha256'][raw]=_sha(root/raw)
            records=upstream_evidence['original_records_asset']
            proof['assets_sha256'][records]=_sha(root/records)
            proof['source_upstream_context']=dict(**deepcopy(upstream_evidence),
                design_estimate_checked=bool(candidates),
                exclusion_basis='DOWNSTREAM_BUSINESS_IDS_AND_MATCHING_ACCOUNT_SCOPE'if candidates else'NO_DESIGN_ESTIMATE_EXPORTED')
        proof['source_upstream_policy']=request.get('source_upstream_policy','STRICT_VERIFIED')
        proof['verified_utc'] = datetime.now(timezone.utc).isoformat()
        _dump(root/'native-export-proof.json', proof)
        return verify_native_export(root, require_results=require_results)


if __name__ == '__main__':
    import argparse
    from qgis.core import QgsApplication
    parser = argparse.ArgumentParser(); parser.add_argument('request'); parser.add_argument('--surfaces-only', action='store_true')
    args = parser.parse_args()
    app = QgsApplication([], False); app.initQgis()
    try:
        result = export_generic(_read(args.request), require_results=not args.surfaces_only)
        print(json.dumps(dict(status=result['status'], native_export_verified=True, project_id=result['project_id'])), flush=True)
    finally:
        gc.collect(); app.exitQgis()
