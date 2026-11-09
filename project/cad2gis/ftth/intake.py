"""Copy mapped QGIS layers into a workspace, retaining source evidence."""
import json,hashlib
from uuid import UUID,uuid5,NAMESPACE_URL
from qgis.core import QgsVectorLayer,QgsGeometry,QgsCoordinateTransform
from .profile import RELATIONS
from .workspace_values import plain

class Intake:
    def import_layers(self,mapping,*,field_map=None,source_kind='QGIS',lock_points=True):
        if source_kind not in ('QGIS','CAD','CANDIDATE'):raise ValueError('未知来源类型。')
        field_map=field_map or {};prepared=[];seen=set();codes=set();existing={str(f['fw_uuid']) for l in self.layers.values() for f in l.getFeatures()};problems=[]
        for role,layer in mapping.items():
            if layer is None:continue
            if role not in self.layers or not isinstance(layer,QgsVectorLayer) or not layer.isValid() or not layer.crs().isValid():raise ValueError('图层角色、数据或坐标系无效：'+role)
            transform=QgsCoordinateTransform(layer.crs(),self.crs,self.project);lookup={n:field_map.get(role,{}).get(n,n) for n in self.schema[role]};source_key=hashlib.sha256(layer.source().encode()).hexdigest()
            for f in layer.getFeatures():
                raw={n:plain(f[n]) for n in layer.fields().names() if n.lower()!='fid'};attrs={n:raw[k] for n,k in lookup.items() if k in raw}
                geometry=QgsGeometry(f.geometry())
                if not geometry.isNull() and geometry.transform(transform)!=0:raise ValueError('坐标转换失败：'+role)
                digest=hashlib.sha256((json.dumps(raw,sort_keys=True,ensure_ascii=False,default=str)+bytes(f.geometry().asWkb()).hex()).encode()).hexdigest()
                original=attrs.get('CODE');code=str(original).strip() if original is not None and str(original).strip() else 'FW-'+role[:4]+'-'+digest[:8]
                if (role,code) in codes:raise ValueError('来源同层编号重复，须先映射唯一编号：'+role+'/'+code)
                codes.add((role,code));attrs['CODE']=code
                external=raw.get('fw_uuid')
                try:uid=str(UUID(str(external))) if external else str(uuid5(NAMESPACE_URL,source_key+':'+role+':'+str(original or digest)))
                except ValueError:uid=str(uuid5(NAMESPACE_URL,source_key+':'+role+':'+str(external)))
                if uid in seen:raise ValueError('来源UUID重复。')
                seen.add(uid)
                if uid in existing:
                    old_role,_=self.object(uid);old_state=self.state(uid)
                    if old_role!=role or old_state.get('source_key')!=source_key or old_state.get('source_digest')!=digest:raise ValueError('UUID与已有不同来源/内容对象冲突，请明确映射身份后重试：'+role+'/'+code)
                if uid not in existing and any(str(g['CODE'])==code for g in self.layers[role].getFeatures()):raise ValueError('工作区已有同名不同身份对象：'+code)
                meta=dict(origin=source_kind,source_name=layer.name(),source_key=source_key,source_digest=digest,source_attributes=raw,source_code=original,source_original_id=external,source_unsaved=layer.isModified(),fixed=bool(lock_points and role in ('SITE','BOITE','IMB')))
                if role in ('SITE','BOITE') and str(attrs.get('TYPE','')) in ('NRO','PM','FDT','PBO','BPE','BPI'):meta['subtype']=str(attrs['TYPE'])
                if role in ('CABLE','INFRASTRUCTURE'):meta['basis']='LEGACY_DECLARED_UNVERIFIED' if attrs.get('LONGUEUR') is not None else 'DERIVED_GEOMETRY'
                prepared.append(dict(role=role,uid=uid,geometry=geometry,attrs=attrs,meta=meta,existing=uid in existing))
        created=[];source_codes={}
        for row in prepared:source_codes.setdefault((row['role'],row['attrs']['CODE']),[]).append(row['uid'])
        with self.command('导入设计副本 · '+source_kind):
            for row in prepared:
                if row['existing']:continue
                uid=self.add_object(row['role'],row['geometry'],row['attrs'],state=row['meta'],identity=row['uid'],source_geometry=True);created.append(uid)
            for row in prepared:
                if row['existing']:continue
                for kind,(source_role,targets,field) in RELATIONS.items():
                    if not field or (source_role and source_role!=row['role']):continue
                    code=row['attrs'].get(field)
                    if code is None or not str(code).strip():continue
                    matches=[uid for role in targets for uid in source_codes.get((role,str(code)),[])]
                    if len(matches)!=1:
                        problems.append(dict(object_uuid=row['uid'],field=field,reason='引用缺失或有歧义，保留原声明'));continue
                    try:self.bind(kind,row['uid'],matches[0],data={'status':'SOURCE_DECLARED','is_entry':True} if kind=='BUILDING_SERVICE' else {'status':'SOURCE_DECLARED'})
                    except ValueError as error:problems.append(dict(object_uuid=row['uid'],field=field,reason=str(error)))
        self.metadata['source_kind']=source_kind
        if created:self.metadata['sources'].append(dict(kind=source_kind,objects=len(created),digests=sorted({r['meta']['source_digest'] for r in prepared})))
        return dict(created=len(created),skipped=len(prepared)-len(created),issues=problems)
