"""One workbench entry for the plugin-owned, persistent FTTH editor."""
from qgis.PyQt.QtWidgets import QWidget,QVBoxLayout,QLabel,QPushButton

class FtthEntry(QWidget):
    def __init__(self,open_editor,parent=None):
        super().__init__(parent)
        layout=QVBoxLayout(self)
        title=QLabel('FTTH工程绘制');title.setStyleSheet('font-size:18px;font-weight:600')
        layout.addWidget(title)
        note=QLabel('从空白工程、CAD转换成果或算法候选开始。设备、承载设施、光缆和服务关系在同一个工程工作区内编辑。')
        note.setWordWrap(True);layout.addWidget(note)
        for text,operation in [('打开FTTH工程绘制','show'),('新建FTTH工程','new'),('打开已有FTTH工程','open'),('导入当前工程副本','import')]:
            button=QPushButton(text)
            button.clicked.connect(lambda _checked=False,op=operation:open_editor(op))
            layout.addWidget(button)
        detail=QLabel('专用绘制 · 关系配置 · 属性编辑 · 原生捕捉 · 联动调整 · 校验保存 · 撤销重做\n编辑器支持独立大窗；菜单、工具栏和此页共用同一个编辑器，不重复创建工作区。')
        detail.setWordWrap(True);layout.addWidget(detail);layout.addStretch()
