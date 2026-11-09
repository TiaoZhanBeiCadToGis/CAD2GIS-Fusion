"""Engineer-selected carrier chains; does not change automatic route solvers."""
from qgis.core import QgsGeometry,QgsPointXY,QgsDistanceArea,Qgis
import json,math
from .operations import MODES

class LinearDesign:
    def _near(self,a,b):
        d=QgsDistanceArea();d.setSourceCrs(self.crs,self.project.transformContext());d.setEllipsoid('WGS84' if self.crs.isGeographic() else self.project.ellipsoid())
        return d.convertLengthMeasurement(d.measureLine(a,b),Qgis.DistanceUnit.Meters)<.01

    def draw_carrier(self,geometry,*,start=None,end=None,mode='UNKNOWN',attrs=None):
        if mode not in MODES:raise ValueError('未知敷设方式。')
        points=geometry.asPolyline()
        if len(points)<2:raise ValueError('承载须为连续单段线。')
        for uid,point in ((start,points[0]),(end,points[-1])):
            if uid:
                role,f=self.object(uid)
                if role!='PTECH' or not self._near(point,f.geometry().asPoint()):raise ValueError('设施端点须对应所选技术点。')
        with self.command('绘制承载设施'):
            uid=self.add_object('INFRASTRUCTURE',geometry,attrs,state=dict(mode=mode,length_kind='PLANAR_INDOOR_REFERENCE' if mode=='INDOOR' else 'PLANAR_DESIGN'))
            if start:self.bind('CARRIER_START',uid,start)
            if end:self.bind('CARRIER_END',uid,end)
        return uid

    def draw_cable(self,start,end,carriers,*,capacity=None,mode='UNKNOWN',attrs=None):
        sr,sf=self.object(start);tr,tf=self.object(end)
        if sr not in ('SITE','BOITE') or tr not in ('SITE','BOITE','IMB') or start==end:raise ValueError('光缆两端类型不合法；建筑是终端，不能跨栋中转。')
        if capacity is not None and (type(capacity) is not int or capacity<=0):raise ValueError('芯数须为正整数，未知请留空。')
        if mode not in MODES:raise ValueError('未知敷设方式。')
        remaining=list(dict.fromkeys(carriers));point=sf.geometry().asPoint();points=[QgsPointXY(point)];ordered=[]
        if not remaining:raise ValueError('请选择连续的承载设施；自由绘线仅作为待补承载草稿。')
        while remaining:
            choices=[]
            for uid in remaining:
                role,f=self.object(uid)
                if role!='INFRASTRUCTURE':raise ValueError('所选路径包含非承载对象。')
                pts=f.geometry().asPolyline()
                if len(pts)<2:raise ValueError('承载线不是可用的连续单段线。')
                if self._near(point,pts[0]):choices.append((uid,False,pts))
                elif self._near(point,pts[-1]):choices.append((uid,True,list(reversed(pts))))
            if len(choices)!=1:raise ValueError('承载路径断开或有分支歧义，请只选唯一连续路径并补齐接入段。')
            uid,reverse,pts=choices[0];carrier_mode=self.state(uid).get('mode','UNKNOWN')
            if mode!='UNKNOWN' and carrier_mode not in ('UNKNOWN',mode):raise ValueError('光缆与承载敷设方式不兼容。')
            points.extend(pts[1:]);point=pts[-1];ordered.append((uid,reverse));remaining.remove(uid)
        if not self._near(point,tf.geometry().asPoint()):raise ValueError('承载路径未到达所选终端，请补齐入楼/接入设施段。')
        points[-1]=QgsPointXY(tf.geometry().asPoint());values=dict(attrs or {});values['CAPACITE']=capacity
        with self.command('沿承载布设光缆'):
            uid=self.add_object('CABLE',QgsGeometry.fromPolylineXY(points),values,state=dict(mode=mode,length_kind='PLANAR_INDOOR_REFERENCE' if mode=='INDOOR' else 'PLANAR_DESIGN'))
            self.bind('CABLE_START',uid,start);self.bind('CABLE_END',uid,end)
            for i,(carrier,reverse) in enumerate(ordered):self.bind('CABLE_CARRIER',uid,carrier,position=i,data={'reverse':reverse})
            if tr=='BOITE' and not any(r['kind']=='BOX_UPSTREAM' for r in self.related(end)):self.bind('BOX_UPSTREAM',end,uid)
        return uid

    def draw_zone(self,role,geometry,root,*,attrs=None):
        if role not in ('ZPM','ZNRO'):raise ValueError('服务区类型不合法。')
        with self.command('绘制服务区'):
            uid=self.add_object(role,geometry,attrs);self.bind('ZONE_PM' if role=='ZPM' else 'ZONE_NRO',uid,root)
        return uid

    def split_carrier(self,uid,point,*,junction=None):
        role,f=self.object(uid);state=self.state(uid)
        if role!='INFRASTRUCTURE' or state.get('fixed') or state.get('basis')!='CURRENT_GEOMETRY':raise ValueError('只能分段未锁定的设计承载；声明长度须先明确分配口径。')
        g=f.geometry();pt=point.asPoint();position=g.lineLocatePoint(point)
        nearest=g.nearestPoint(point).asPoint()
        if not self._near(pt,nearest) or position<=1e-7 or position>=g.length()-1e-7:raise ValueError('请选择设施内部的分段位置。')
        coords=g.asPolyline();left=[coords[0]];right=[];distance=0.
        for a,b in zip(coords,coords[1:]):
            length=math.hypot(b.x()-a.x(),b.y()-a.y())
            if right:right.append(b)
            elif distance+length>=position:
                ratio=(position-distance)/length;cut=QgsPointXY(a.x()+(b.x()-a.x())*ratio,a.y()+(b.y()-a.y())*ratio);left.append(cut);right=[cut,b]
            else:left.append(b)
            distance+=length
        if junction:
            jr,jf=self.object(junction)
            if jr!='PTECH' or not self._near(left[-1],jf.geometry().asPoint()):raise ValueError('分段技术点不在切点。')
        uses={}
        for r in self.relations.getFeatures():
            if r['kind']=='CABLE_CARRIER' and r['target']==uid:uses[str(r['source'])]=[]
        for source in uses:uses[source]=sorted([r for r in self.related(source) if r['kind']=='CABLE_CARRIER'],key=lambda r:int(r['position']))
        old_end=next((str(r['target']) for r in self.related(uid) if r['kind']=='CARRIER_END'),None)
        with self.command('分段承载并更新光缆使用顺序'):
            values={n:f[n] for n in self.schema[role] if n not in ('CODE','LONGUEUR')}
            second=self.add_object(role,QgsGeometry.fromPolylineXY(right),values,state=dict(mode=state.get('mode','UNKNOWN'),parent_uuid=uid))
            for r in list(self.related(uid)):
                if r['source']==uid and r['kind']=='CARRIER_END':self._edit('_fw_rel').deleteFeature(r.id())
            self._set_geometry(role,f.id(),QgsGeometry.fromPolylineXY(left));self._sync_compatibility(uid)
            if old_end:self.bind('CARRIER_END',second,old_end)
            if junction:self.bind('CARRIER_END',uid,junction);self.bind('CARRIER_START',second,junction)
            for source,relations in uses.items():
                replacements=[]
                for r in relations:
                    data=json.loads(str(r['data']) or '{}')
                    targets=([second,uid] if data.get('reverse') else [uid,second]) if r['target']==uid else [str(r['target'])]
                    replacements.extend((target,data) for target in targets);self._edit('_fw_rel').deleteFeature(r.id())
                for i,(target,data) in enumerate(replacements):self.bind('CABLE_CARRIER',source,target,position=i,data=data)
        return second
