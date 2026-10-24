"""Main-thread QGIS capture/persistence boundary for the live planning core."""
from datetime import datetime
import json
import shutil
from pathlib import Path
from uuid import uuid4, uuid5, NAMESPACE_URL
from shapely.geometry import shape, mapping

from qgis.PyQt.QtCore import QVariant
from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsFeature, QgsField, QgsGeometry, QgsProject, QgsVectorFileWriter,
    QgsVectorLayer, QgsWkbTypes, QgsMarkerSymbol, QgsLineSymbol, QgsSingleSymbolRenderer,
    QgsRuleBasedRenderer)

from cad2gis.design.live_network import fingerprint, apply_plan
from .delivery import _plain
from .editing import (ORDER, ROLE_KEY, working_layers, read_working_delivery,
                      normalize_work_tree, configure_fields, _install_storage_constraints)


def _qgeometry(geojson):
    geometry=QgsGeometry()
    if geojson:
        geometry.fromWkb(shape(geojson).wkb)
    return geometry


def capture(project, road_layer=None):
    delivery = read_working_delivery(project)
    if not delivery:
        raise ValueError('请先创建工程工作层。')
    layers = working_layers(project)
    first = layers['SITE'] if layers['SITE'].featureCount() else layers['IMB']
    if first.featureCount()==0:
        raise ValueError('请先绘制 SITE 或 IMB。')
    first.updateExtents()
    center = QgsCoordinateTransform(first.crs(), QgsCoordinateReferenceSystem('EPSG:4326'), project).transform(first.extent().center())
    if not (-180 <= center.x() <= 180 and -80 <= center.y() <= 84):
        raise ValueError('工程范围不适合 UTM 米制计算，请检查 CRS。')
    zone=min(60,max(1,int((center.x()+180)//6)+1))
    metric=QgsCoordinateReferenceSystem(f'EPSG:{(32600 if center.y()>=0 else 32700)+zone}')
    result={'crs':metric.authid(),'source_crs':{r:l.crs().authid() or l.crs().toWkt() for r,l in layers.items()},
            'objects':[], 'workspace':delivery['workspace'], 'project':project.fileName(),
            'unsaved':any(l.isModified() for l in layers.values())}
    inputs=list(layers.items())
    if road_layer is not None:
        if road_layer in layers.values() or road_layer.geometryType()!=QgsWkbTypes.LineGeometry:
            raise ValueError('道路上下文请选择独立的线图层，工作层承载路径已自动读取。')
        inputs.append(('ROAD',road_layer))
        result['source_crs']['ROAD']=road_layer.crs().authid() or road_layer.crs().toWkt()
    for role,layer in inputs:
        if not layer.crs().isValid():
            raise ValueError(role+' CRS 无效。')
        transform=QgsCoordinateTransform(layer.crs(),metric,project)
        for feature in layer.getFeatures():
            props={f.name():_plain(feature[f.name()]) for f in layer.fields() if f.name().lower()!='fid'}
            identity=str(props.get('fw_uuid') or uuid5(NAMESPACE_URL,layer.source()+':'+str(feature.id())))
            if role!='ROAD' and not props.get('fw_uuid'):
                raise ValueError(role+' 对象缺少 UUID。请先保存有效的编辑。')
            raw=feature.geometry(); geometry=QgsGeometry(raw)
            if not geometry.isNull():
                geometry.transform(transform)
            result['objects'].append({'id':identity,'role':role,'code':str(props.get('CODE') or (f'ROAD-{feature.id()}' if role=='ROAD' else '')),
                'properties':props,'geometry':json.loads(geometry.asJson()) if not geometry.isNull() else None,
                'source_wkb':bytes(raw.asWkb()).hex()})
    result['fingerprint']=fingerprint(result)
    return result


def _write_layer(layer,path,project):
    options=QgsVectorFileWriter.SaveVectorOptions()
    options.driverName='GPKG'; options.layerName=layer.name()
    options.actionOnExistingFile=(QgsVectorFileWriter.CreateOrOverwriteLayer if path.exists()
                                  else QgsVectorFileWriter.CreateOrOverwriteFile)
    result=QgsVectorFileWriter.writeAsVectorFormatV3(layer,str(path),project.transformContext(),options)
    if result[0]!=QgsVectorFileWriter.NoError:
        raise RuntimeError(f'{layer.name()} 保存失败：{result[1]}')


def _run_directory(snapshot,prefix):
    parent=Path(snapshot['workspace'])/'analysis'
    directory=parent/(prefix+'-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    directory.mkdir(parents=True,exist_ok=False)
    return directory


def _json(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def analysis_group(project):
    return next((g for g in project.layerTreeRoot().children()
                 if g.customProperty('fiberweave/group','')=='analysis'),None)


def clear_analysis(project):
    group=analysis_group(project)
    if group:
        project.removeMapLayers([n.layerId() for n in group.findLayers()
                                 if n.layer() and n.layer().customProperty('fiberweave/result','')])
    return group


def publish(project,snapshot,result,kind):
    directory=_run_directory(snapshot,kind.lower())
    _json(directory/'input.json',snapshot); _json(directory/'result.json',result)
    gpkg=directory/'analysis.gpkg'
    if kind=='TOPOLOGY':
        specs=[('NETWORK_LINKS','LineString',result['edges']),('NETWORK_ISSUES','Point',result['issues'])]
    elif kind in ('TRACE','QUANTITIES','RELIABILITY','ASSURANCE'):
        items=result.get('map_features',[])
        specs=[(kind+'_LINES','MultiLineString',[c for c in items if c.get('geometry') and c['geometry']['type'] in ('LineString','MultiLineString')]),
               (kind+'_POINTS','Point',[dict(c,geometry=mapping(shape(c['geometry']).representative_point()))
                 for c in items if c.get('geometry') and c['geometry']['type'] not in ('LineString','MultiLineString')])]
    else:
        specs=[('CANDIDATE_ROUTES','LineString',[c for c in result['candidates'] if c.get('geometry') and c['geometry']['type']=='LineString']),
               ('CANDIDATE_POINTS','Point',[dict(c,geometry=mapping(shape(c['geometry']).representative_point()))
                 for c in result['candidates'] if c.get('geometry') and c['geometry']['type']!='LineString'])]
    prepared=[]
    for name,gtype,items in specs:
        memory=QgsVectorLayer(gtype+'?crs='+snapshot['crs'],name,'memory')
        provider=memory.dataProvider()
        provider.addAttributes([QgsField(n,QVariant.String) for n in ('ID','OBJECT_ID','KIND','DETAIL')])
        provider.addAttributes([QgsField('LENGTH_M',QVariant.Double),QgsField('INPUT_FP',QVariant.String),QgsField('RULE_VERSION',QVariant.String)])
        memory.updateFields(); features=[]
        for item in items:
            if not item.get('geometry'): continue
            f=QgsFeature(memory.fields()); geometry=_qgeometry(item['geometry'])
            if gtype=='MultiLineString': geometry.convertToMultiType()
            f.setGeometry(geometry)
            f.setAttributes([str(item['id']),str(item.get('object_id','')),str(item.get('kind','')),
                             str(item.get('detail') or item.get('evidence','')),item.get('length_m'),
                             snapshot['fingerprint'],result.get('rule_version','')])
            features.append(f)
        provider.addFeatures(features); memory.updateExtents()
        _write_layer(memory,gpkg,project)
        layer=QgsVectorLayer(f'{gpkg}|layername={name}',name,'ogr')
        if not layer.isValid(): raise RuntimeError(name+' 无法回读')
        layer.setCustomProperty('fiberweave/result',kind)
        layer.setCustomProperty('fiberweave/input_fingerprint',snapshot['fingerprint'])
        layer.setReadOnly(True)
        if gtype in ('LineString','MultiLineString'):
            symbol=QgsLineSymbol.createSimple({'line_color':'#006f9b' if kind=='TOPOLOGY' else '#e67e22','line_width':'0.65',
                                              'line_style':'dash' if kind!='TOPOLOGY' else 'solid'})
        else:
            symbol=QgsMarkerSymbol.createSimple({'name':'circle','color':'255,255,255,0',
                'outline_color':'#d78012','outline_width':'0.6','size':'3.5'})
        if kind in ('TRACE','RELIABILITY'):
            fallback_symbol=symbol.clone()
            renderer=QgsRuleBasedRenderer(symbol); base=renderer.rootRule(); base.removeChildAt(0)
            palette=[('PROTECTION_BYPASS','#159b72','dash'),('FAILED','#cf3d47','solid'),('LOST','#cf3d47','solid'),('AFFECTED','#cf3d47','solid'),('SERVICE','#9675b4','dash')]
            for match,color,style in palette:
                sym=(QgsLineSymbol.createSimple({'line_color':color,'line_width':'.95','line_style':style})
                     if gtype=='MultiLineString' else QgsMarkerSymbol.createSimple({'name':'circle','color':'255,255,255,0','outline_color':color,'outline_width':'.8','size':'4'}))
                rule=QgsRuleBasedRenderer.Rule(sym); rule.setFilterExpression(f'"KIND" LIKE \'%{match}%\''); rule.setLabel(match); base.appendChild(rule)
            rule=QgsRuleBasedRenderer.Rule(fallback_symbol); rule.setIsElse(True); rule.setLabel('NETWORK'); base.appendChild(rule)
            layer.setRenderer(renderer)
        elif name=='NETWORK_LINKS':
            renderer=QgsRuleBasedRenderer(symbol)
            base=renderer.rootRule(); base.removeChildAt(0)
            for kind_name,color,style in [('CABLE','#006f9b','solid'),('SERVICE','#9675b4','dash')]:
                rule=QgsRuleBasedRenderer.Rule(QgsLineSymbol.createSimple({'line_color':color,'line_width':'.55','line_style':style}))
                rule.setFilterExpression(f'"KIND" = \'{kind_name}\''); rule.setLabel(kind_name)
                base.appendChild(rule)
            layer.setRenderer(renderer)
        else:
            layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        prepared.append(layer)
    root=project.layerTreeRoot(); group=clear_analysis(project)
    if group is None:
        group=root.insertGroup(0,'Analysis'); group.setCustomProperty('fiberweave/group','analysis')
    for layer in prepared:
        project.addMapLayer(layer,False); group.addLayer(layer).setExpanded(False)
    group.setItemVisibilityChecked(True)
    group.setExpanded(False)
    if kind=='TOPOLOGY':
        for layer in working_layers(project).values():
            layer.setCustomProperty('fiberweave/topology_status','CURRENT')
            layer.setCustomProperty('fiberweave/topology_fingerprint',snapshot['fingerprint'])
    # Analysis is independently durable even if there are live unsaved edits.
    project.writeEntry('FiberWeave','last_analysis',str(directory/'result.json'))
    return directory


def fork_scenario(project,snapshot,plan,ids,road_layer=None):
    current=capture(project,road_layer)
    if current['fingerprint']!=snapshot['fingerprint']:
        raise ValueError('工作层或道路已变化，请重新分析。')
    # Do not end an active edit session or silently discard the user's buffer.
    if current['unsaved']:
        raise ValueError('当前工作层有未保存编辑；请先在图元编辑中保存，再生成场景。预览可直接读取编辑缓冲区。')
    scenario=apply_plan(current,plan,ids)
    layers=working_layers(project)
    metadata=json.loads((Path(current['workspace'])/'workspace.json').read_text(encoding='utf-8'))
    root_dir=Path(metadata.get('scenario_root',current['workspace']))
    directory=root_dir/'scenarios'/('v'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    directory.mkdir(parents=True,exist_ok=False); gpkg=directory/'engineering.gpkg'
    # Evidence must remain available after reopen, including when the original
    # CAD was manually bound outside the installed plugin's data directory.
    for name in ('source_evidence','calibration'):
        evidence=Path(current['workspace'])/name
        if evidence.is_dir():shutil.copytree(evidence,directory/name)
    prepared=[]
    metric=QgsCoordinateReferenceSystem(current['crs'])
    for role in ORDER:
        original=layers[role]
        memory=QgsVectorLayer(QgsWkbTypes.displayString(original.wkbType()),role,'memory')
        memory.setCrs(original.crs())
        provider=memory.dataProvider(); provider.addAttributes([f for f in original.fields() if f.name().lower()!='fid'])
        if role=='CABLE' and original.fields().indexFromName('fw_route_ids')<0:
            provider.addAttributes([QgsField('fw_route_ids',QVariant.String)])
        if original.fields().indexFromName('fw_revision_evidence')<0:
            provider.addAttributes([QgsField('fw_revision_evidence',QVariant.String)])
        memory.updateFields(); features=[]
        transform=QgsCoordinateTransform(metric,original.crs(),project)
        for row in scenario['objects']:
            if row['role']!=role: continue
            f=QgsFeature(memory.fields())
            if 'source_wkb' in row:
                geometry=QgsGeometry()
                if row['source_wkb']: geometry.fromWkb(bytes.fromhex(row['source_wkb']))
            else:
                geometry=_qgeometry(row['geometry']); geometry.transform(transform)
            if QgsWkbTypes.isMultiType(original.wkbType()) and not geometry.isMultipart(): geometry.convertToMultiType()
            f.setGeometry(geometry)
            for field in memory.fields():
                value=row['properties'].get(field.name())
                if value is not None: f[field.name()]=value
            f['fw_uuid']=row['id']; features.append(f)
        if features and not provider.addFeatures(features)[0]: raise RuntimeError(role+' 场景创建失败')
        memory.updateExtents(); _write_layer(memory,gpkg,project)
        layer=QgsVectorLayer(f'{gpkg}|layername={role}',role,'ogr')
        if not layer.isValid() or layer.featureCount()!=len(features): raise RuntimeError(role+' 场景回读失败')
        layer.setRenderer(original.renderer().clone())
        if original.labeling(): layer.setLabeling(original.labeling().clone())
        layer.setLabelsEnabled(original.labelsEnabled())
        layer.setCustomProperty(ROLE_KEY,role); layer.setCustomProperty('fiberweave/workspace',str(directory))
        layer.setCustomProperty('fiberweave/topology_status','NEEDS_REBUILD'); configure_fields(layer,role)
        prepared.append(layer)
    _install_storage_constraints(gpkg,prepared)
    metadata.update(workspace_id=str(uuid4()),scenario_root=str(root_dir),parent_project=project.fileName(),
                    parent_fingerprint=current['fingerprint'],scenario_kind=plan['kind'],
                    accepted_candidates=sorted(ids),rule_version=plan['rule_version'])
    _json(directory/'workspace.json',metadata); _json(directory/'plan.json',plan); _json(directory/'input.json',current)
    # Save parent before changing the layer tree. Every iteration remains reopenable.
    if not project.write(): raise RuntimeError('父版本工程保存失败，未切换场景。')
    root=project.layerTreeRoot()
    parent_groups={root.findLayer(l.id()).parent() for l in layers.values()}
    project.removeMapLayers([l.id() for l in layers.values()])
    for group in parent_groups:
        if group!=root and not group.children(): root.removeChildNode(group)
    analysis=clear_analysis(project)
    if analysis and not analysis.children() and analysis.parent():
        analysis.parent().removeChildNode(analysis)
    group=root.insertGroup(0,'Working'); group.setCustomProperty('fiberweave/group','working')
    for layer in prepared:
        project.addMapLayer(layer,False); group.addLayer(layer).setExpanded(False)
    normalize_work_tree(project)
    path=directory/'Engineering.qgz'
    if not project.write(str(path)): raise RuntimeError('场景数据已写入，但工程保存失败：'+str(path))
    return path
