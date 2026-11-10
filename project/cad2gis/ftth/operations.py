"""Typed FTTH object and relation edits, independent of route optimisation."""
from uuid import uuid4
import json
from qgis.core import QgsGeometry,QgsPointXY
from .profile import DEVICES,RELATIONS

SINGLE={'CABLE_START','CABLE_END','CARRIER_START','CARRIER_END','BOX_SUPPORT','BOX_UPSTREAM','PM','NRO','ZONE_PM','ZONE_NRO'}
MODES=('UNDERGROUND','AERIAL','FACADE','INDOOR','UNKNOWN')

class Operations:
    def place_device(self,role,subtype,geometry,*,attrs=None,fixed=False):
        if role not in DEVICES or subtype not in DEVICES[role]:raise ValueError('请选择该类设备的有效模板。')
        values=dict(attrs or {})
        for name in ('CAPACITE','NB_LOC_TOT'):
            if name in values and values[name] is not None and (type(values[name]) is not int or values[name]<0 or (name=='CAPACITE' and values[name]==0)):raise ValueError('容量/需求须为有效整数，未知请留空。')
        if role in ('SITE','BOITE'):values.setdefault('TYPE','BPE' if subtype=='接头盒' else subtype)
        return self.add_object(role,geometry,values,state=dict(subtype=subtype,fixed=fixed,origin='MANUAL_DESIGN'))

    def related(self,uid):return [f for f in self.relations.getFeatures() if f['source']==uid or f['target']==uid]

    def bind(self,kind,source,target,*,position=0,data=None):
        if kind not in RELATIONS:raise ValueError('未知关系类型。')
        sr,sf=self.object(source);tr,tf=self.object(target);expected,targets,_=RELATIONS[kind]
        if (expected and sr!=expected) or tr not in targets or source==target:raise ValueError('关联对象类型不适用。')
        values=dict(data or {});values.setdefault('status','DESIGN_ASSIGNED')
        if kind in ('PM','ZONE_PM') and self.state(target).get('subtype') not in ('PM','FDT'):raise ValueError('目标站点不是已指定的PM/FDT。')
        if kind in ('NRO','ZONE_NRO') and self.state(target).get('subtype')!='NRO':raise ValueError('目标站点不是已指定的NRO。')
        if kind=='BUILDING_SERVICE' and values.get('units') is not None and (type(values['units']) is not int or values['units']<0):raise ValueError('分配户数须为非负整数或未知。')
        with self.command('建立关系 · '+kind):
            for rel in list(self.relations.getFeatures()):
                same=rel['source']==source and rel['kind']==kind
                if same and (kind in SINGLE or rel['target']==target or (kind=='CABLE_CARRIER' and int(rel['position'])==position)):
                    if not self._edit('_fw_rel').deleteFeature(rel.id()):raise RuntimeError('关系替换失败。')
                elif same and kind=='BUILDING_SERVICE' and values.get('is_entry'):
                    other=json.loads(str(rel['data']) or '{}');other['is_entry']=False;self._set_attrs('_fw_rel',rel.id(),{'data':json.dumps(other)})
            identity=str(uuid4());self._insert_row('_fw_rel',dict(uuid=identity,kind=kind,source=source,target=target,position=position,data=json.dumps(values,ensure_ascii=False)))
            self._sync_compatibility(source)
        return identity

    def _sync_compatibility(self,uid=None):
        relations=list(self.relations.getFeatures());sources={str(r['source']) for r in relations if uid is None or r['source']==uid or r['target']==uid}
        if uid:
            try:self.object(uid);sources.add(uid)
            except ValueError:pass
        for source in sources:
            try:role,feature=self.object(source)
            except ValueError:continue
            for kind,(_,_,field) in RELATIONS.items():
                if not field or self.layers[role].fields().indexFromName(field)<0:continue
                rows=[r for r in relations if r['source']==source and r['kind']==kind]
                if kind=='BUILDING_SERVICE':rows=[r for r in rows if json.loads(str(r['data']) or '{}').get('is_entry')]
                if len(rows)==1:
                    try:value=self.object(rows[0]['target'])[1]['CODE']
                    except ValueError:value=None
                else:value=None
                # Only managed references are rewritten; untouched inherited
                # source fields stay evidence until intake explicitly maps them.
                managed=self.state(source).get('managed_relations',[])
                if kind in managed or rows:
                    self._set_attrs(role,feature.id(),{field:value})
                    if kind not in managed:self._set_state(source,{'managed_relations':managed+[kind]})

    def rename(self,uid,code):
        role,f=self.object(uid);text=str(code).strip()
        if not text or any(str(g['CODE'])==text and str(g['fw_uuid'])!=uid for g in self.layers[role].getFeatures()):raise ValueError('编号为空或重复。')
        with self.command('修改业务编号'):self._set_attrs(role,f.id(),{'CODE':text});self._sync_compatibility(uid)

    def move(self,uid,geometry):
        role,f=self.object(uid)
        if self.state(uid).get('fixed'):raise ValueError('固定对象不能修改，请先在设计副本解除锁定并记录原因。')
        if geometry.type()!=f.geometry().type():raise ValueError('修改后的几何类型不符。')
        with self.command('调整位置/线路'):self._set_geometry(role,f.id(),geometry)

    def set_properties(self,uid,values,*,reason=''):
        role,f=self.object(uid);data=dict(values)
        if any(k=='fw_uuid' or k.lower()=='fid' or k.startswith('SOURCE_') or k=='HANDLE' for k in data):raise ValueError('不能修改身份或来源字段。')
        with self.command('修改业务属性'):
            if 'CODE' in data:self.rename(uid,data.pop('CODE'))
            if 'LONGUEUR' in data:
                if not reason.strip():raise ValueError('手工声明长度须填写依据。')
                self._set_state(uid,{'basis':'MANUAL_DECLARED','length_evidence':reason,'length_needs_review':False})
            if any(k in data and (type(data[k]) not in (int,float) or data[k]<0) for k in ('CAPACITE','NB_LOC_TOT','LONGUEUR') if data.get(k) is not None):raise ValueError('容量、需求和长度须为非负数。')
            self._set_attrs(role,f.id(),data)

    def use_geometry_length(self,uid):
        role,f=self.object(uid)
        if role not in ('CABLE','INFRASTRUCTURE'):raise ValueError('只有线路具有长度。')
        with self.command('采用当前几何长度'):
            self._set_state(uid,{'basis':'CURRENT_GEOMETRY','length_needs_review':False});self._set_attrs(role,f.id(),{'LONGUEUR':self.measure(f.geometry())})

    def unlock(self,uid,reason):
        if not reason.strip():raise ValueError('须明确填写解除设计锁定的原因。')
        with self.command('解除设计副本锁定'):self._set_state(uid,{'fixed':False,'unlock_reason':reason})

    def remove(self,uid,*,detach=False):
        role,f=self.object(uid);relations=self.related(uid)
        if self.state(uid).get('fixed'):raise ValueError('固定对象不能直接删除。')
        if relations and not detach:raise ValueError(f'该对象有{len(relations)}项关联，请先重接或明确解除关联。')
        with self.command('解除关联并删除' if detach else '删除对象'):
            sources=set()
            for rel in relations:
                sources.add(str(rel['source']))
                if not self._edit('_fw_rel').deleteFeature(rel.id()):raise RuntimeError('关系删除失败。')
            for state in list(self.states.getFeatures()):
                if state['object_uuid']==uid and not self._edit('_fw_state').deleteFeature(state.id()):raise RuntimeError('状态删除失败。')
            if not self._edit(role).deleteFeature(f.id()):raise RuntimeError('对象删除失败。')
            for source in sources:
                if source!=uid:self._sync_compatibility(source)
