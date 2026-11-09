"""Edit-readiness checks and evidence snapshots, not a second route solver."""
import json
import math
from uuid import UUID
from pathlib import Path
from qgis.core import QgsWkbTypes,QgsGeometry
from .workspace_values import plain

class Validation:
    def preflight_save(self):
        from .profile import RELATIONS
        ids={};states={}
        for f in self.states.getFeatures():states.setdefault(str(f['object_uuid']),[]).append(f)
        for role,layer in self.layers.items():
            codes=set()
            for f in layer.getFeatures():
                uid=str(f['fw_uuid']);code=plain(f['CODE'])
                try:UUID(uid)
                except ValueError:raise ValueError('对象身份无效，请撤销原生新增并使用专用绘制工具。')
                if uid in ids or len(states.get(uid,[]))!=1:raise ValueError('对象身份重复或缺少设计状态。')
                if code is None or not str(code).strip() or code in codes:raise ValueError('编号为空或重复：'+role+' / '+str(code))
                ids[uid]=role;codes.add(code)
                state=self.state(uid)
                if state.get('basis')=='UNVERIFIED_NATIVE_DECLARATION':raise ValueError('原生表格修改了长度，请用属性依据或采用几何长度明确长度来源。')
                for name in ('CAPACITE','NB_LOC_TOT','LONGUEUR'):
                    if layer.fields().indexFromName(name)<0:continue
                    v=plain(f[name])
                    if v is None:continue
                    if not isinstance(v,(int,float)) or not math.isfinite(v) or v<0 or (name!='LONGUEUR' and (v!=int(v) or (name=='CAPACITE' and v==0))):raise ValueError('容量、需求或长度数值无效：'+str(code)+' / '+name)
        for r in self.relations.getFeatures():
            kind=str(r['kind']);source=str(r['source']);target=str(r['target'])
            if kind not in RELATIONS or source not in ids or target not in ids:raise ValueError('存在悬空或未知关系，不能保存。')
            expected,targets,_=RELATIONS[kind]
            if (expected and ids[source]!=expected) or ids[target] not in targets:raise ValueError('关系对象类型不适用。')

    def checks(self):
        issues=[];objects={str(f['fw_uuid']):(r,f) for r,l in self.layers.items() for f in l.getFeatures()};rels=list(self.relations.getFeatures())
        def issue(uid,code,message,severity='WARNING'):issues.append(dict(object_uuid=uid,code=code,message=message,severity=severity))
        for rel in rels:
            if rel['source'] not in objects or rel['target'] not in objects:issue(str(rel['source']),'DANGLING_RELATION','关系指向不存在的对象。','ERROR')
        for uid,(role,f) in objects.items():
            g=f.geometry();state=self.state(uid);links=[r for r in rels if r['source']==uid]
            if g.isNull() or g.isEmpty() or not g.isGeosValid():issue(uid,'INVALID_GEOMETRY','源几何为空或无效，须复核。','ERROR');continue
            if state.get('length_needs_review'):issue(uid,'DECLARED_LENGTH_REVIEW','几何已变更，原声明长度尚未确认。')
            if state.get('length_kind')=='PLANAR_INDOOR_REFERENCE':issue(uid,'INDOOR_PLAN_LENGTH_ONLY','楼内平面图长不代表实测立管长度。')
            if role in ('CABLE','INFRASTRUCTURE'):
                prefix='CABLE' if role=='CABLE' else 'CARRIER'
                for side,index in (('START',0),('END',-1)):
                    link=next((r for r in links if r['kind']==prefix+'_'+side),None)
                    if not link:issue(uid,'CABLE_ENDPOINT_MISSING' if role=='CABLE' else 'CARRIER_ENDPOINT_UNSPECIFIED','尚未指定'+side+'端点。');continue
                    if link['target'] in objects:
                        target=objects[link['target']][1].geometry();pts=g.asPolyline()
                        if not target.isNull() and pts and not self._near(pts[index],target.asPoint()):issue(uid,'ENDPOINT_POSITION_MISMATCH','端点引用与线端坐标不符。','ERROR')
                if role=='CABLE':
                    uses=[r for r in links if r['kind']=='CABLE_CARRIER' and r['target'] in objects]
                    if not uses:issue(uid,'CARRIER_MISSING','光缆承载尚未补齐。')
                    else:
                        surfaces=[objects[r['target']][1].geometry() for r in uses]
                        tolerance=.01 if not self.crs.isGeographic() else 1e-7
                        surface=QgsGeometry.unaryUnion([x.buffer(tolerance,2) for x in surfaces if not x.isNull()])
                        if surface.isNull() or not surface.contains(g):issue(uid,'CABLE_CARRIER_GEOMETRY_MISMATCH','光缆未被所关联承载完整覆盖，请检查修改后的路径。','ERROR')
                    if plain(f['CAPACITE']) is None:issue(uid,'CAPACITY_UNKNOWN','光缆芯数未知。')
            if role=='BOITE':
                for r in links:
                    if r['kind']=='BOX_SUPPORT' and r['target'] in objects:
                        target=objects[r['target']][1].geometry()
                        if target.isNull() or not self._near(g.asPoint(),target.asPoint()):issue(uid,'BOX_SUPPORT_POSITION_MISMATCH','箱盒与安装技术点位置不一致。','ERROR')
            if role=='IMB':
                services=[r for r in links if r['kind']=='BUILDING_SERVICE'];demand=plain(f['NB_LOC_TOT']);allocated=sum(json.loads(str(r['data']) or '{}').get('units') or 0 for r in services)
                if not services:issue(uid,'BUILDING_UNSERVED','建筑尚未指定服务箱盒。')
                elif demand is not None and allocated<float(demand):issue(uid,'DEMAND_NOT_FULLY_ASSIGNED','建筑需求尚未完整分配。')
            if role=='BOITE':
                cap=plain(f['CAPACITE']);used=sum(json.loads(str(r['data']) or '{}').get('units') or 0 for r in rels if r['target']==uid and r['kind']=='BUILDING_SERVICE')
                if cap is not None and used>float(cap):issue(uid,'BOX_CAPACITY_EXCEEDED','箱盒分配需求超过容量。','ERROR')
        def targets(uid,kind):return [str(r['target']) for r in rels if r['source']==uid and r['kind']==kind and str(r['target']) in objects]
        zones={r:{uid:f for uid,(role,f) in objects.items() if role==r and not f.geometry().isEmpty() and f.geometry().isGeosValid()} for r in ('ZPM','ZNRO')}
        for level,rows in zones.items():
            rows=list(rows.items())
            for i,(uid,f) in enumerate(rows):
                for other,g in rows[i+1:]:
                    if f.geometry().intersection(g.geometry()).area()>1e-12:issue(uid,'ZONE_GEOMETRY_OVERLAP',level+'与同级服务区存在面积重叠：'+str(g['CODE'])+'；保留原面待复核。','ERROR')
        for uid,(role,f) in objects.items():
            assignments=targets(uid,'AREA');by_level={level:[z for z in assignments if objects[z][0]==level] for level in zones}
            for level,assigned in by_level.items():
                if len(assigned)>1:issue(uid,'MULTIPLE_AREA_ASSIGNMENTS','对象被同时归入多个'+level+'，须确认正式归属。','ERROR')
                if role in ('IMB','ZPM') and not f.geometry().isEmpty():
                    for z in assigned:
                        if z not in zones[level]:continue
                        zone=zones[level][z].geometry();covered=zone.intersects(f.geometry()) if role=='IMB' else f.geometry().difference(zone).isEmpty()
                        if not covered:issue(uid,'AREA_OUTSIDE_ASSIGNED_ZONE','对象不在所归属'+level+'范围内。','ERROR')
            if role=='IMB' and zones['ZPM'] and not f.geometry().isEmpty():
                containing=[z for z,zf in zones['ZPM'].items() if zf.geometry().intersects(f.geometry())]
                if not containing:issue(uid,'ZONE_COVERAGE_MISSING','建筑不被现有PM服务区覆盖。','ERROR')
                elif len(containing)>1:issue(uid,'ZONE_SPATIAL_OVERLAP','建筑位于多个PM服务区重叠范围，不能据此自动确定归属。')
                if not by_level['ZPM']:issue(uid,'AREA_OWNERSHIP_UNSPECIFIED','建筑尚未明确PM服务区归属。')
            if role=='ZPM':
                roots=targets(uid,'ZONE_PM');parents=by_level['ZNRO']
                for pm in roots:
                    upstream=targets(pm,'NRO')
                    for parent in parents:
                        nro=targets(parent,'ZONE_NRO')
                        if upstream and nro and set(upstream)!=set(nro):issue(uid,'ZONE_HIERARCHY_CONFLICT','ZPM根站点的NRO归属与上级ZNRO根站点冲突。','ERROR')
                if zones['ZNRO'] and not parents:issue(uid,'ZONE_PARENT_UNSPECIFIED','已有NRO服务区，但本ZPM未明确上级区域。')
            for z in assignments:
                zone_kind='ZONE_PM' if objects[z][0]=='ZPM' else 'ZONE_NRO';kind='PM' if zone_kind=='ZONE_PM' else 'NRO'
                direct=targets(uid,kind);root=targets(z,zone_kind)
                if direct and root and set(direct)!=set(root):issue(uid,'NETWORK_AREA_CONFLICT','对象网络归属与服务区根站点冲突。','ERROR')
        return issues

    def snapshot(self):
        return dict(format='fiberweave.ftth.snapshot.v1',crs=self.crs.authid(),objects=[dict(id=str(f['fw_uuid']),role=role,code=str(f['CODE']),properties={n:plain(f[n]) for n in self.schema[role]},geometry=json.loads(f.geometry().asJson()) if not f.geometry().isNull() else None,state=self.state(str(f['fw_uuid']))) for role,layer in self.layers.items() for f in layer.getFeatures()],relations=[{n:plain(f[n]) for n in ('uuid','kind','source','target','position','data')} for f in self.relations.getFeatures()],issues=self.checks())

    def export_package(self,directory,*,strict=False):
        if strict:self.preflight_save()
        snapshot=self.snapshot();blocking=[r for r in snapshot['issues'] if r['severity']=='ERROR']
        if strict:
            blocking.extend(r for r in snapshot['issues'] if r['code']=='DECLARED_LENGTH_REVIEW')
            for row in snapshot['objects']:
                for name,field in self.schema[row['role']].items():
                    if field.get('required') and (row['properties'].get(name) is None or row['properties'].get(name)==''):blocking.append(dict(object_uuid=row['id'],code='REQUIRED_FIELD',field=name))
                if row['role']=='CABLE':
                    uses=[r for r in snapshot['relations'] if r['source']==row['id'] and r['kind']=='CABLE_CARRIER']
                    if len(uses)>1:blocking.append(dict(object_uuid=row['id'],code='MULTIPLE_CARRIERS_REQUIRE_RELATION_TABLE'))
            if blocking:raise ValueError(f'正式八层交付仍有{len(blocking)}项阻断/表达限制，请先处理；可导出完整研究工作包。')
        directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=False)
        layers={role:[] for role in self.layers}
        for row in snapshot['objects']:layers[row['role']].append(dict(type='Feature',geometry=row['geometry'],properties=row['properties']))
        def write(name,value):(directory/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),'utf8')
        write('eight-layers.json',dict(schema=self.schema,crs=snapshot['crs'],layers=layers,publication_status='READY_FOR_PROFILE_REVIEW' if strict else 'PROVISIONAL_NOT_FORMAL_DELIVERY'))
        write('relations.json',dict(objects=[dict(uuid=r['id'],role=r['role'],CODE=r['code'],state=r['state']) for r in snapshot['objects']],relations=snapshot['relations']))
        write('design-checks.json',snapshot['issues']);write('engineering-snapshot.json',snapshot)
        return directory
