"""Native imagery operations; pixel size is not a positional accuracy claim."""
from pathlib import Path
from urllib.parse import urlencode,parse_qs,parse_qsl
from qgis.PyQt.QtCore import Qt,QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QComboBox,QSlider,QLabel,QFileDialog,QMessageBox,QInputDialog
from qgis.core import QgsProject,QgsRasterLayer,QgsCoordinateTransform

# This workbench also ships inside the standalone engine. Keep its small XYZ
# adapter independent of the outer desktop plugin's Python package name.
ESRI_XYZ_URL='https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
ESRI_MAX_ZOOM=18

def is_canonical_esri_layer(layer):
    if layer.providerType()!='wms':return False
    parameters=parse_qs(layer.source())
    return parameters.get('type')==['xyz'] and parameters.get('url')==[ESRI_XYZ_URL]

def repair_esri_layer(layer):
    if not is_canonical_esri_layer(layer):return False
    parameters=parse_qsl(layer.source(),keep_blank_values=True)
    try:zoom=int(dict(parameters).get('zmax','0'))
    except ValueError:return False
    raw_url=next((part[4:] for part in layer.source().split('&') if part.startswith('url=')),'')
    if zoom<=ESRI_MAX_ZOOM and not raw_url.lower().startswith(('https%3a','http%3a')):return False
    opacity=layer.opacity()
    layer.setDataSource(urlencode([(key,str(min(zoom,ESRI_MAX_ZOOM)) if key=='zmax' else value) for key,value in parameters],safe=':/'),layer.name(),'wms')
    layer.setOpacity(opacity);layer.setCustomProperty('fiberweave/native_max_zoom',ESRI_MAX_ZOOM);layer.triggerRepaint()
    return True

class ImageryPanel(QWidget):
    def __init__(self,wb):
        super().__init__(wb);self.wb=wb;self.project=QgsProject.instance();self._signals=[]
        layout=QVBoxLayout(self);title=QLabel('影像导入与对照');title.setStyleSheet('font-size:18px;font-weight:600');layout.addWidget(title)
        note=QLabel('可导入正射影像、切换在线底图并与线路叠加核查。影像切换只改变底图，不会自动修改已确认的建筑面、道路面或设计约束。');note.setWordWrap(True);layout.addWidget(note)
        for text,callback in [('导入本地配准影像',self.add_local),('添加Esri影像对照（18级可放大显示）',self.add_esri),('添加自定义XYZ影像',self.add_xyz),('连接WMS / WMTS影像',self.add_wmts)]:
            button=QPushButton(text);button.clicked.connect(callback);layout.addWidget(button)
        self.layers=QComboBox();layout.addWidget(self.layers);self.layers.currentIndexChanged.connect(self.describe)
        row=QHBoxLayout();self.visible=QPushButton('显示 / 隐藏');self.zoom=QPushButton('定位影像范围');self.bottom=QPushButton('放至底图位置');row.addWidget(self.visible);row.addWidget(self.zoom);row.addWidget(self.bottom);layout.addLayout(row)
        self.visible.clicked.connect(self.toggle);self.zoom.clicked.connect(self.zoom_to);self.bottom.clicked.connect(self.move_bottom)
        layout.addWidget(QLabel('不透明度'));self.opacity=QSlider(Qt.Horizontal);self.opacity.setRange(0,100);self.opacity.setValue(100);self.opacity.valueChanged.connect(self.change_opacity);layout.addWidget(self.opacity)
        self.info=QLabel('尚未选择影像');self.info.setWordWrap(True);self.info.setTextInteractionFlags(Qt.TextSelectableByMouse);layout.addWidget(self.info)
        self.record=QPushButton('记录来源、日期与精度依据');self.record.clicked.connect(self.record_metadata);layout.addWidget(self.record)
        note=QLabel('像元大小说明栅格的采样间隔，不等于定位精度。在线影像的实际分辨率与拍摄日期需查看该位置的来源资料。');note.setWordWrap(True);layout.addWidget(note)
        self.source=QPushButton('查看Esri影像元数据说明');self.source.clicked.connect(lambda:QDesktopServices.openUrl(QUrl('https://www.esri.com/arcgis-blog/products/imagery/imagery/learning-more-about-the-world-imagery-basemap')));layout.addWidget(self.source);layout.addStretch()
        for signal in [self.project.layersAdded,self.project.layersRemoved]:signal.connect(self.refresh);self._signals.append(signal)
        self.refresh()
    def current(self):return self.project.mapLayer(self.layers.currentData())
    def refresh(self,*_):
        selected=self.layers.currentData();self.layers.blockSignals(True);self.layers.clear()
        for layer in self.project.mapLayers().values():
            if isinstance(layer,QgsRasterLayer):self.layers.addItem(layer.name(),layer.id())
        index=self.layers.findData(selected)
        if index>=0:self.layers.setCurrentIndex(index)
        self.layers.blockSignals(False);self.describe()
    def insert(self,layer,source):
        if not layer.isValid():raise ValueError('影像无法加载，请检查文件、网络或服务地址。')
        layer.setCustomProperty('fiberweave/imagery_source',source);self.project.addMapLayer(layer);self.refresh();self.layers.setCurrentIndex(self.layers.findData(layer.id()));self.move_bottom();self.wb.canvas.refresh()
    def add_local(self):
        path,_=QFileDialog.getOpenFileName(self,'导入地理参考影像','','栅格影像 (*.tif *.tiff *.vrt *.jp2 *.img *.ecw *.png *.jpg *.jpeg);;所有文件 (*)')
        if not path:return
        try:
            layer=QgsRasterLayer(path,Path(path).stem,'gdal')
            if not layer.isValid():raise ValueError('不能读取此栅格文件。')
            if not layer.crs().isValid():raise ValueError('这幅影像没有可识别的坐标参考。请先用地理配准器配置控制点和输出CRS，再导入配准成果。')
            self.insert(layer,'本地地理参考影像；来源和精度待记录')
        except Exception as e:QMessageBox.warning(self,'影像导入',str(e))
    def add_esri(self):
        try:
            for layer in self.project.mapLayers().values():
                if is_canonical_esri_layer(layer):
                    repair_esri_layer(layer);self.refresh();self.layers.setCurrentIndex(self.layers.findData(layer.id()))
                    node=self.project.layerTreeRoot().findLayer(layer.id())
                    if node:node.setItemVisibilityChecked(True)
                    self.wb.canvas.refresh();return
            self.insert(QgsRasterLayer(urlencode({'type':'xyz','url':ESRI_XYZ_URL,'zmin':0,'zmax':ESRI_MAX_ZOOM},safe=':/'),'Esri World Imagery · 对照底图','wms'),'Esri World Imagery；18级可放大显示，放大不增加原生影像细节；所在地来源日期与精度待核查')
        except Exception as e:QMessageBox.warning(self,'在线影像',str(e))
    def add_xyz(self):
        name,ok=QInputDialog.getText(self,'自定义XYZ影像','图层名称')
        if not ok or not name.strip():return
        url,ok=QInputDialog.getText(self,'自定义XYZ影像','XYZ URL，包含 {z}、{x}、{y}')
        if not ok:return
        if not url.startswith(('https://','http://')) or not all('{'+p+'}' in url for p in ['z','x','y']):QMessageBox.warning(self,'服务地址','请输入包含三个瓦片占位符的HTTP或HTTPS地址。');return
        try:self.insert(QgsRasterLayer(urlencode({'type':'xyz','url':url,'zmin':0,'zmax':23}),name.strip(),'wms'),'用户配置的XYZ影像；来源和精度待记录')
        except Exception as e:QMessageBox.warning(self,'在线影像',str(e))
    def add_wmts(self):
        action=getattr(self.wb.iface,'actionAddWmsLayer',lambda:None)()
        if action:action.trigger()
        else:QMessageBox.information(self,'WMS / WMTS','请从QGIS的数据源管理器打开WMS/WMTS连接。')
    def describe(self,*_):
        layer=self.current()
        if not layer:self.info.setText('当前工程没有可选择的栅格影像。');return
        self.opacity.blockSignals(True);self.opacity.setValue(round(layer.opacity()*100));self.opacity.blockSignals(False)
        unit='图层坐标单位';pixel=f'{layer.rasterUnitsPerPixelX():.6g} × {layer.rasterUnitsPerPixelY():.6g} {unit}/像元' if layer.providerType()=='gdal' else '在线多级瓦片；需查询当前位置的影像元数据'
        if is_canonical_esri_layer(layer):pixel+='；18级可放大显示，放大不增加原生影像细节'
        self.info.setText(f"图层：{layer.name()}\n坐标参考：{layer.crs().authid() or layer.crs().description()}\n采样间隔：{pixel}\n来源：{layer.customProperty('fiberweave/imagery_source','未记录')}\n拍摄日期：{layer.customProperty('fiberweave/imagery_date','待核查')}\n精度依据：{layer.customProperty('fiberweave/imagery_accuracy','待核查')}")
    def toggle(self):
        layer=self.current();node=self.project.layerTreeRoot().findLayer(layer.id()) if layer else None
        if node:node.setItemVisibilityChecked(not node.itemVisibilityChecked());self.wb.canvas.refresh()
    def change_opacity(self,value):
        layer=self.current()
        if layer:layer.setOpacity(value/100);layer.triggerRepaint();self.wb.canvas.refresh()
    def zoom_to(self):
        layer=self.current()
        if not layer:return
        extent=QgsCoordinateTransform(layer.crs(),self.wb.canvas.mapSettings().destinationCrs(),self.project).transformBoundingBox(layer.extent());self.wb.canvas.setExtent(extent);self.wb.canvas.refresh()
    def move_bottom(self):
        layer=self.current();root=self.project.layerTreeRoot();node=root.findLayer(layer.id()) if layer else None
        if node:
            clone=node.clone();root.addChildNode(clone);node.parent().removeChildNode(node);self.wb.canvas.refresh()
    def record_metadata(self):
        layer=self.current()
        if not layer:return
        for key,label in [('source','来源机构或产品'),('date','拍摄日期，不清楚可留空'),('accuracy','精度依据或控制点核验结果，不清楚可留空')]:
            value,ok=QInputDialog.getText(self,'影像来源记录',label,text=str(layer.customProperty('fiberweave/imagery_'+key,'')))
            if not ok:return
            layer.setCustomProperty('fiberweave/imagery_'+key,value.strip() or '待核查')
        self.describe()
    def dispose(self):
        for signal in self._signals:
            try:signal.disconnect(self.refresh)
            except (TypeError,RuntimeError):pass
        self._signals=[]
