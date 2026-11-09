"""A workspace-local GPKG edit group; never changes project transaction mode."""
from pathlib import Path
from uuid import uuid4
import json,os
from qgis.PyQt.QtCore import QVariant
from qgis.core import (QgsCoordinateReferenceSystem,QgsField,QgsVectorLayer,QgsVectorFileWriter,QgsVectorLayerEditBufferGroup,QgsMarkerSymbol,QgsLineSymbol,QgsFillSymbol)
from .profile import ORDER,GEOMETRY,NAMES,schema
from .commands import Commands
from .operations import Operations
from .routing import LinearDesign
from .intake import Intake
from .validation import Validation

ROLE_KEY='fiberweave/ftth_role'
TABLES={'_fw_rel':[('uuid','Text'),('kind','Text'),('source','Text'),('target','Text'),('position','Integer'),('data','Text')],
        '_fw_state':[('uuid','Text'),('object_uuid','Text'),('basis','Text'),('fixed','Integer'),('data','Text')],
        '_fw_operations':[('uuid','Text'),('label','Text'),('created','Text'),('data','Text')]}
TYPES={'Text':QVariant.String,'Integer':QVariant.LongLong,'Double':QVariant.Double}

def plain(value):
    return None if value is None or getattr(value,'isNull',lambda:False)() else value

def atomic_json(path,value):
    path=Path(path);tmp=path.with_name(path.name+'.'+uuid4().hex+'.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf8');os.replace(tmp,path)

class Workspace(Commands,Operations,LinearDesign,Intake,Validation):
    @classmethod
    def create(cls,directory,project,crs,*,name='FTTH设计工程'):
        directory=Path(directory).resolve();ref=QgsCoordinateReferenceSystem(crs)
        if not ref.isValid():raise ValueError('请明确选择有效坐标系，不能按图形位置猜测。')
        if directory.exists():raise FileExistsError('工程目录已存在，请选新目录或打开已有工程。')
        directory.mkdir(parents=True,exist_ok=False);gpkg=directory/'engineering.gpkg';definition=schema()
        for role in [*ORDER,*TABLES]:
            fields=([QgsField(k,TYPES[v['type']],'',v['width'],v['precision'],v['description']) for k,v in definition[role].items()]+[QgsField('fw_uuid',QVariant.String,len=36)] if role in ORDER else [QgsField(k,TYPES[t]) for k,t in TABLES[role]])
            layer=QgsVectorLayer(GEOMETRY.get(role,'None')+'?crs='+ref.authid(),role,'memory')
            if not layer.dataProvider().addAttributes(fields):raise RuntimeError('字段创建失败：'+role)
            layer.updateFields();options=QgsVectorFileWriter.SaveVectorOptions();options.driverName='GPKG';options.layerName=role
            options.actionOnExistingFile=QgsVectorFileWriter.CreateOrOverwriteLayer if gpkg.exists() else QgsVectorFileWriter.CreateOrOverwriteFile
            result=QgsVectorFileWriter.writeAsVectorFormatV3(layer,str(gpkg),project.transformContext(),options)
            if result[0]!=QgsVectorFileWriter.NoError:raise RuntimeError('工程创建未完成：'+str(result))
        atomic_json(directory/'workspace.json',dict(format='fiberweave.ftth.workspace',version=1,uuid=str(uuid4()),name=name,crs=ref.authid(),source_kind='BLANK',sources=[]))
        return cls.open(directory,project)

    @classmethod
    def open(cls,directory,project):
        return cls(directory,project)

    def __init__(self,directory,project):
        self.directory=Path(directory).resolve();self.project=project;self.metadata=json.loads((self.directory/'workspace.json').read_text('utf8'))
        if self.metadata.get('format')!='fiberweave.ftth.workspace' or self.metadata.get('version')!=1:raise ValueError('不是受支持的FTTH工作区。')
        self.crs=QgsCoordinateReferenceSystem(self.metadata['crs']);self.schema=schema();self.layers={};self.tables={};self.closed=False
        self.group=QgsVectorLayerEditBufferGroup();self._owned=[]
        existing={}
        for layer in project.mapLayers().values():
            if layer.customProperty('fiberweave/ftth_workspace','')!=str(self.directory):continue
            role=layer.customProperty(ROLE_KEY,'')
            if role in existing:raise ValueError('当前QGIS存在同一工作层的重复加载，请先关闭重复副本。')
            if layer.isEditable():raise ValueError('该工作区已有编辑会话，请先关闭原FTTH工作区。')
            existing[role]=layer
        first=next(iter(existing.values()),None);node=project.layerTreeRoot().findLayer(first.id()) if first else None
        tree=node.parent() if node else project.layerTreeRoot().insertGroup(0,'FTTH设计 · '+self.metadata['name']);self.tree=tree
        try:
            for role in [*ORDER,*TABLES]:
                layer=existing.get(role) or QgsVectorLayer(str(self.directory/'engineering.gpkg')+'|layername='+role,NAMES.get(role,role),'ogr')
                if not layer.isValid():raise ValueError('缺失工作层：'+role)
                layer.setCustomProperty(ROLE_KEY,role);layer.setCustomProperty('fiberweave/ftth_workspace',str(self.directory))
                if role in ORDER:
                    if set(self.schema[role])-set(layer.fields().names()):raise ValueError('字段不完整：'+role)
                    self.layers[role]=layer;self._style(layer,role)
                else:self.tables[role]=layer
                if role not in existing:
                    display=('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO',*TABLES)
                    project.addMapLayer(layer,False);node=tree.insertLayer(display.index(role),layer);node.setExpanded(False);node.setItemVisibilityChecked(role in ORDER)
                self._owned.append(layer.id());self.group.addLayer(layer)
            self.relations=self.tables['_fw_rel'];self.states=self.tables['_fw_state'];self.journal=self.tables['_fw_operations']
            if not self.group.startEditing():raise RuntimeError('无法开启工作区编辑，请检查写入权限。')
            self.all_layers={**self.layers,**self.tables};self._init_commands()
        except Exception:
            self.group.rollBack();self.group.clear();project.removeMapLayers(self._owned);raise

    @staticmethod
    def _style(layer,role):
        colors=dict(SITE='#9a4fc0',BOITE='#00a9b7',PTECH='#ec9c27',IMB='#33465a',CABLE='#158fd0',INFRASTRUCTURE='#6b8b69',ZPM='#638cc3',ZNRO='#b285bd')
        color=colors[role]
        if GEOMETRY[role]=='Point':symbol=QgsMarkerSymbol.createSimple(dict(name='square' if role=='IMB' else 'diamond' if role=='SITE' else 'circle',color=color,size='3'))
        elif GEOMETRY[role]=='LineString':symbol=QgsLineSymbol.createSimple(dict(line_color=color,line_width='.65' if role=='CABLE' else '1.2'))
        else:symbol=QgsFillSymbol.createSimple(dict(color='0,0,0,0',outline_color=color,outline_width='.5'))
        layer.renderer().setSymbol(symbol)

    def save(self):
        from .persistence import install_buffers
        self.preflight_save()
        install_buffers(self)
        self._syncing=True
        try:
            success,errors=self.group.rollBack(True)
            if not success:raise RuntimeError('数据库已保存，编辑缓存重载失败：'+'；'.join(errors))
            for layer in self.all_layers.values():layer.dataProvider().reloadData()
            if not self.group.startEditing():raise RuntimeError('数据库已保存，无法重新开启编辑。')
        finally:self._syncing=False
        self.history=[];self.cursor=0;self._pending.clear()
        self._reindex()
        atomic_json(self.directory/'workspace.json',self.metadata)
        if not self.project.write(str(self.directory/'project.qgz')):raise RuntimeError('数据库已保存，工程视图写入失败，请另存QGIS工程。')
        return self.directory/'project.qgz'

    def close(self,*,discard=False):
        if self.closed:return
        if self.group.modifiedLayers() and not discard:raise ValueError('尚有未保存修改，请保存或明确放弃。')
        self._syncing=True
        for signal,fn in getattr(self,'_connections',[]):
            try:signal.disconnect(fn)
            except (TypeError,RuntimeError):pass
        self._connections=[]
        self.group.rollBack();self.group.clear()
        for layer in self.all_layers.values():layer.setDataSource('','closed','ogr')
        self.project.removeMapLayers(self._owned);self.all_layers.clear()
        if self.tree.parent() and not self.tree.children():self.tree.parent().removeChildNode(self.tree)
        self.layers.clear();self.tables.clear();self.relations=self.states=self.journal=None;self.closed=True
