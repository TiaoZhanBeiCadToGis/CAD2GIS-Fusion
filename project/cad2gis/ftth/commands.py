"""Coordinate domain operations through QGIS's own edit commands/undo stacks."""
from contextlib import contextmanager
from datetime import datetime,timezone
from uuid import uuid4,UUID
import json
from qgis.PyQt.QtCore import QObject,pyqtSignal
from qgis.core import QgsFeature,QgsGeometry,QgsDistanceArea,Qgis,QgsPointXY

class Events(QObject):
    changed=pyqtSignal()
    error=pyqtSignal(str)

class Commands:
    def _init_commands(self):
        self.events=Events();self.history=[];self.cursor=0;self._active=None;self._syncing=False;self._signal_guard=False;self._pending={};self._connections=[]
        self._reindex()
        for role,layer in self.all_layers.items():
            def connect(signal,fn):signal.connect(fn);self._connections.append((signal,fn))
            connect(layer.editCommandStarted,lambda *_,r=role:self._native_start(r))
            connect(layer.editCommandEnded,lambda *_,r=role:self._native_end(r))
            connect(layer.editCommandDestroyed,lambda *_,r=role:self._native_destroy(r))
            connect(layer.undoStack().indexChanged,lambda index,r=role:self._index_changed(r,index))
            if role in self.layers:
                connect(layer.featureAdded,lambda fid,r=role:self._added_signal(r,fid))
                connect(layer.featureDeleted,lambda fid,r=role:self._signal(r,fid,'delete'))
                connect(layer.geometryChanged,lambda fid,g,r=role:self._geometry_signal(r,fid))
                connect(layer.attributeValueChanged,lambda fid,field,value,r=role:self._attribute_signal(r,fid,field))

    def _indices(self):return {r:l.undoStack().index() for r,l in self.all_layers.items()}

    def _edit(self,role):
        if self._active is None:raise RuntimeError('工程修改必须位于一个可撤销操作中。')
        layer=self.all_layers[role]
        if not layer.isEditable():raise RuntimeError('工作区编辑已被外部工具关闭，请重新打开工作区。')
        if role not in self._active['roles']:
            self._active['roles'].add(role);self._signal_guard=True
            try:layer.beginEditCommand(self._active['label'])
            finally:self._signal_guard=False
        return layer

    @contextmanager
    def command(self,label):
        if self._active is not None:
            yield;return
        self._active=dict(label=label,before=self._indices(),roles=set(),native=None)
        try:
            yield
            self._finish()
        except Exception:
            self._abort();raise

    def _finish(self):
        ctx=self._active
        if not ctx:return
        if ctx.get('error'):raise ValueError(ctx['error'])
        if ctx['roles']:
            self._insert_row('_fw_operations',dict(uuid=str(uuid4()),label=ctx['label'],created=datetime.now(timezone.utc).isoformat(),data=json.dumps(dict(roles=sorted(ctx['roles'])),ensure_ascii=False)))
        self._syncing=True
        try:
            for r in list(ctx['roles']):
                if r!=ctx['native']:self.all_layers[r].endEditCommand()
            after=self._indices()
            if after!=ctx['before']:
                self.history=self.history[:self.cursor]+[dict(label=ctx['label'],before=ctx['before'],after=after)];self.cursor=len(self.history)
        finally:self._active=None;self._syncing=False;self._pending.clear()
        self.events.changed.emit()

    def _abort(self):
        ctx=self._active
        if not ctx:return
        self._syncing=True
        try:
            for r in reversed(list(ctx['roles'])):
                if r!=ctx['native']:self.all_layers[r].destroyEditCommand()
            if ctx['native']:
                layer=self.all_layers[ctx['native']]
                if layer.isEditCommandActive():layer.destroyEditCommand()
                layer.undoStack().setIndex(ctx['before'][ctx['native']])
        finally:self._active=None;self._syncing=False;self._pending.clear()
        self.events.changed.emit()

    def undo(self):
        if not self.cursor:return
        self._syncing=True
        try:
            for r,index in self.history[self.cursor-1]['before'].items():self.all_layers[r].undoStack().setIndex(index)
            self.cursor-=1
        finally:self._syncing=False;self._pending.clear()
        self.events.changed.emit()

    def redo(self):
        if self.cursor>=len(self.history):return
        self._syncing=True
        try:
            for r,index in self.history[self.cursor]['after'].items():self.all_layers[r].undoStack().setIndex(index)
            self.cursor+=1
        finally:self._syncing=False;self._pending.clear()
        self.events.changed.emit()

    def _native_start(self,role):
        if self._active is not None or self._syncing or self._signal_guard:return
        self._active=dict(label='QGIS原生编辑 · '+role,before=self._indices(),roles={role},native=role)

    def _native_end(self,role):
        if self._syncing or self._signal_guard:return
        if self._active and self._active['native']==role:
            try:self._finish()
            except Exception as e:self._abort();self.events.error.emit(str(e))

    def _native_destroy(self,role):
        if not self._syncing and self._active and self._active['native']==role:self._abort()

    def _index_changed(self,role,index):
        if self._syncing or self._active is not None:return
        if self.cursor and self.history[self.cursor-1]['after'].get(role)>index:
            self.undo();return
        if self.cursor<len(self.history) and self.history[self.cursor]['after'].get(role)==index:
            self.redo();return
        if self._pending:
            before=self._indices();before[role]=max(0,index-1)
            self._active=dict(label='QGIS编辑 · '+role,before=before,roles={role},native=role)
            try:
                for r,fid,kind in list(self._pending.values()):self._sync_feature(r,fid,kind)
                self._finish()
            except Exception as e:self._abort();self.events.error.emit(str(e))

    def _geometry_signal(self,role,fid):self._signal(role,fid,'geometry')
    def _attribute_signal(self,role,fid,field):
        if self.layers[role].fields().at(field).name()=='CODE':self._signal(role,fid,'code')
        elif self.layers[role].fields().at(field).name()=='fw_uuid':self._signal(role,fid,'identity')
        elif self.layers[role].fields().at(field).name()=='LONGUEUR' and not getattr(self,'_internal_attributes',False):self._signal(role,fid,'length')

    def _reindex(self):self._fid_uid={(r,f.id()):str(f['fw_uuid']) for r,l in self.layers.items() for f in l.getFeatures()}

    def _added_signal(self,role,fid):
        f=self.layers[role].getFeature(fid)
        if f.isValid():self._fid_uid[(role,fid)]=str(f['fw_uuid'])

    def _signal(self,role,fid,kind):
        if self._syncing or self._signal_guard:return
        if self._active is None:self._pending[(role,fid,kind)]=(role,fid,kind);return
        try:self._sync_feature(role,fid,kind)
        except Exception as e:
            # Python exceptions must never escape a Qt signal callback.
            # The enclosing native/domain edit command is rolled back at end.
            self._active['error']=str(e)

    def measure(self,geometry):
        distance=QgsDistanceArea();distance.setSourceCrs(self.crs,self.project.transformContext());distance.setEllipsoid('WGS84' if self.crs.isGeographic() else self.project.ellipsoid())
        return distance.convertLengthMeasurement(distance.measureLength(geometry),Qgis.DistanceUnit.Meters)

    def _sync_feature(self,role,fid,kind):
        if kind=='identity':raise ValueError('不能改变工程对象UUID；业务编号请修改CODE。')
        if kind=='delete':
            uid=self._fid_uid.get((role,fid))
            if uid and (self.state(uid).get('fixed') or self.related(uid)):raise ValueError('固定或被引用对象须通过专用删除操作处理。')
            for state in list(self.states.getFeatures()):
                if state['object_uuid']==uid:self._edit('_fw_state').deleteFeature(state.id())
            return
        feature=self.layers[role].getFeature(fid)
        if not feature.isValid():return
        uid=str(feature['fw_uuid'])
        if kind=='length':self._set_state(uid,dict(basis='UNVERIFIED_NATIVE_DECLARATION',length_needs_review=True))
        if kind=='geometry':
            if self.state(uid).get('fixed'):raise ValueError('固定点不能直接修改，请在设计副本明确解除锁定。')
            if role in ('CABLE','INFRASTRUCTURE'):
                state=self.state(uid);length=self.measure(feature.geometry())
                if state.get('basis') in ('CURRENT_GEOMETRY','DERIVED_GEOMETRY') and self.layers[role].fields().indexFromName('LONGUEUR')>=0:self._set_attrs(role,fid,{'LONGUEUR':length})
                else:self._set_state(uid,dict(geometry_length_m=length,length_needs_review=True))
            elif role in ('SITE','BOITE','PTECH','IMB'):
                point=feature.geometry().asPoint()
                for rel in list(self.relations.getFeatures()):
                    if rel['target']!=uid:continue
                    if rel['kind'] in ('CABLE_START','CABLE_END','CARRIER_START','CARRIER_END'):
                        r,line=self.object(rel['source']);points=line.geometry().asPolyline()
                        if not points:raise ValueError('关联线路不是可编辑的单段线。')
                        points[0 if str(rel['kind']).endswith('START') else -1]=QgsPointXY(point)
                        self._set_geometry(r,line.id(),QgsGeometry.fromPolylineXY(points))
        if kind=='code' and hasattr(self,'_sync_compatibility'):self._sync_compatibility(uid)

    def _set_attrs(self,role,fid,values):
        layer=self._edit(role)
        previous=getattr(self,'_internal_attributes',False);self._internal_attributes=True
        try:
            for name,value in values.items():
                index=layer.fields().indexFromName(name)
                if index<0:raise ValueError('不存在字段：'+role+'.'+name)
                if not layer.changeAttributeValue(fid,index,value):raise RuntimeError('属性修改失败：'+name)
        finally:self._internal_attributes=previous

    def _set_geometry(self,role,fid,geometry):
        if geometry.isNull() or geometry.isEmpty() or not geometry.isGeosValid():raise ValueError('几何为空或无效。')
        if not self._edit(role).changeGeometry(fid,geometry):raise RuntimeError('几何修改失败。')

    def _insert_row(self,role,attrs,geometry=None):
        layer=self._edit(role);feature=QgsFeature(layer.fields())
        if geometry is not None:feature.setGeometry(geometry)
        for key,value in attrs.items():
            if layer.fields().indexFromName(key)<0:raise ValueError('不存在字段：'+key)
            feature[key]=value
        if not layer.addFeature(feature):raise RuntimeError('新增对象失败：'+role)
        return feature.id()

    def object(self,uid):
        for role,layer in self.layers.items():
            for feature in layer.getFeatures():
                if str(feature['fw_uuid'])==str(uid):return role,feature
        raise ValueError('对象不存在：'+str(uid))

    def state(self,uid):
        for f in self.states.getFeatures():
            if f['object_uuid']==uid:
                return dict(json.loads(str(f['data']) or '{}'),basis=str(f['basis']),fixed=bool(f['fixed']))
        return {}

    def _set_state(self,uid,values):
        for f in self.states.getFeatures():
            if f['object_uuid']==uid:
                data=json.loads(str(f['data']) or '{}');data.update({k:v for k,v in values.items() if k not in ('basis','fixed')})
                self._set_attrs('_fw_state',f.id(),dict(data=json.dumps(data,ensure_ascii=False),**{k:values[k] for k in ('basis','fixed') if k in values}));return
        raise ValueError('对象缺少工作状态：'+uid)

    def add_object(self,role,geometry,attrs=None,*,state=None,identity=None,source_geometry=False):
        from .profile import GEOMETRY
        if role not in self.layers:raise ValueError('未知图层角色。')
        geometry=QgsGeometry(geometry)
        if not source_geometry and (geometry.isEmpty() or not geometry.isGeosValid()):raise ValueError('对象几何为空或无效。')
        if not geometry.isNull() and geometry.type()!=self.layers[role].geometryType():raise ValueError('对象几何类型不符。')
        if GEOMETRY[role]=='MultiPolygon' and not geometry.isNull() and not geometry.isMultipart():geometry.convertToMultiType()
        values=dict(attrs or {});uid=str(UUID(identity)) if identity else str(uuid4());used={str(f['CODE']) for f in self.layers[role].getFeatures()};number=1
        if any(str(f['fw_uuid'])==uid for layer in self.layers.values() for f in layer.getFeatures()):raise ValueError('对象UUID重复。')
        while f'FW-{role[:4]}-{number:04d}' in used:number+=1
        values.setdefault('CODE',f'FW-{role[:4]}-{number:04d}')
        if not values['CODE'] or values['CODE'] in used:raise ValueError('编号为空或重复。')
        values['fw_uuid']=uid;meta=dict(state or {});basis=meta.pop('basis','CURRENT_GEOMETRY' if role in ('CABLE','INFRASTRUCTURE') else 'MANUAL');fixed=bool(meta.pop('fixed',False))
        if role in ('CABLE','INFRASTRUCTURE') and basis in ('CURRENT_GEOMETRY','DERIVED_GEOMETRY') and not geometry.isEmpty():values['LONGUEUR']=self.measure(geometry)
        with self.command('新增 · '+role):
            self._insert_row(role,values,geometry);self._insert_row('_fw_state',dict(uuid=str(uuid4()),object_uuid=uid,basis=basis,fixed=int(fixed),data=json.dumps(meta,ensure_ascii=False)))
        return uid
