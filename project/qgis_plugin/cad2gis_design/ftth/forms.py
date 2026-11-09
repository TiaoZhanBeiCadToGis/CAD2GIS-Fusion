from qgis.PyQt.QtWidgets import QDialog,QVBoxLayout,QTableWidget,QComboBox,QDialogButtonBox,QLabel,QCheckBox,QPushButton,QFormLayout,QScrollArea,QWidget
from qgis.core import QgsVectorLayer
from cad2gis.ftth.profile import ORDER,NAMES

class ImportLayersDialog(QDialog):
    def __init__(self,project,schema,parent=None):
        super().__init__(parent);self.setWindowTitle('导入FTTH设计副本 · 原图不修改');self.resize(740,520);self.project=project;self.schema=schema;self.field_maps={};self.selectors={}
        layout=QVBoxLayout(self);label=QLabel('选择各角色的来源图层。可只导入部分图层；空缺仍保持为空。字段映射不猜测端点关系。');label.setWordWrap(True);layout.addWidget(label)
        self.kind=QComboBox();self.kind.addItem('CAD转换成果','CAD');self.kind.addItem('算法候选图纸','CANDIDATE');self.kind.addItem('当前QGIS数据','QGIS');layout.addWidget(self.kind)
        self.table=QTableWidget(8,3);self.table.setHorizontalHeaderLabels(['工程角色','源图层','字段']);self.table.horizontalHeader().setStretchLastSection(True);self.table.setColumnWidth(1,350);layout.addWidget(self.table)
        from qgis.PyQt.QtWidgets import QTableWidgetItem
        layers=[l for l in project.mapLayers().values() if isinstance(l,QgsVectorLayer) and not l.customProperty('fiberweave/ftth_role','')]
        for row,role in enumerate(ORDER):
            self.table.setItem(row,0,QTableWidgetItem(NAMES[role]+' · '+role));choice=QComboBox();choice.addItem('不导入',None)
            for layer in layers:choice.addItem(layer.name(),layer.id())
            exact=[l for l in layers if l.name().upper()==role or ('layername='+role) in l.source() or l.customProperty('fiberweave/edit_role','')==role]
            if len(exact)==1:choice.setCurrentIndex(choice.findData(exact[0].id()))
            self.selectors[role]=choice;self.table.setCellWidget(row,1,choice);button=QPushButton('字段映射…');button.clicked.connect(lambda _=False,r=role:self.map_fields(r));self.table.setCellWidget(row,2,button)
        self.lock=QCheckBox('锁定导入的站点、箱盒和建筑点位（可在设计副本记录理由后解锁）');self.lock.setChecked(True);layout.addWidget(self.lock)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)

    def map_fields(self,role):
        layer=self.project.mapLayer(self.selectors[role].currentData())
        if not layer:return
        dialog=QDialog(self);dialog.setWindowTitle('字段映射 · '+NAMES[role]);dialog.resize(540,650);outer=QVBoxLayout(dialog);scroll=QScrollArea();scroll.setWidgetResizable(True);body=QWidget();form=QFormLayout(body);widgets={}
        for name,field in self.schema[role].items():
            combo=QComboBox();combo.addItem('未提供',None)
            for source in layer.fields().names():combo.addItem(source,source)
            selected=self.field_maps.get(role,{}).get(name,name);combo.setCurrentIndex(max(0,combo.findData(selected)));form.addRow(field['description']+' · '+name,combo);widgets[name]=combo
        scroll.setWidget(body);outer.addWidget(scroll);buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel);buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);outer.addWidget(buttons)
        if dialog.exec_()==QDialog.Accepted:self.field_maps[role]={name:widget.currentData() for name,widget in widgets.items()}

    def mapping(self):return {role:self.project.mapLayer(combo.currentData()) for role,combo in self.selectors.items() if combo.currentData()}
