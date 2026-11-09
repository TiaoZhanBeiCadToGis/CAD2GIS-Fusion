"""Scrollable workbench pages and state-preserving independent windows."""
from qgis.PyQt.QtCore import Qt,QRect,QSize
from qgis.PyQt.QtGui import QTransform
from qgis.PyQt.QtWidgets import (QAbstractScrollArea,QDialog,QFrame,QHBoxLayout,
    QLabel,QLayout,QPushButton,QScrollArea,QSizePolicy,QStyle,QTabBar,QTabWidget,
    QToolButton,QVBoxLayout,QWidget)


class FlowLayout(QLayout):
    """Let action rows wrap without shrinking or clipping their buttons."""
    def __init__(self,parent=None,spacing=8):
        super().__init__(parent);self._items=[];self.setContentsMargins(0,0,0,0);self.setSpacing(spacing)
    def addItem(self,item):self._items.append(item)
    def count(self):return len(self._items)
    def itemAt(self,index):return self._items[index] if 0<=index<len(self._items) else None
    def takeAt(self,index):return self._items.pop(index) if 0<=index<len(self._items) else None
    def expandingDirections(self):return Qt.Orientations(0)
    def hasHeightForWidth(self):return True
    def heightForWidth(self,width):return self._arrange(QRect(0,0,width,0),True)
    def setGeometry(self,rect):super().setGeometry(rect);self._arrange(rect,False)
    def sizeHint(self):return self.minimumSize()
    def minimumSize(self):
        size=QSize()
        for item in self._items:size=size.expandedTo(item.minimumSize())
        left,top,right,bottom=self.getContentsMargins();return size+QSize(left+right,top+bottom)
    def _arrange(self,rect,measure):
        left,top,right,bottom=self.getContentsMargins();available=rect.adjusted(left,top,-right,-bottom);x,y=available.x(),available.y();row_height=0
        for item in self._items:
            size=item.sizeHint();next_x=x+size.width()+self.spacing()
            if next_x-self.spacing()>available.right()+1 and row_height:
                x=available.x();y+=row_height+self.spacing();next_x=x+size.width()+self.spacing();row_height=0
            if not measure:item.setGeometry(QRect(x,y,size.width(),size.height()))
            x=next_x;row_height=max(row_height,size.height())
        return y+row_height-rect.y()+bottom


class PanelScrollArea(QScrollArea):
    def __init__(self,parent=None):
        super().__init__(parent);self.setWidgetResizable(True);self.setFrameShape(QFrame.NoFrame)
        self.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored);self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
    def sizeHint(self):return QSize(640,500)
    def minimumSizeHint(self):return QSize(160,140)


class _PanelWindow(QDialog):
    def __init__(self,title,parent,restore):
        super().__init__(parent,Qt.Window|Qt.WindowMinimizeButtonHint|Qt.WindowMaximizeButtonHint|Qt.WindowCloseButtonHint)
        self.setWindowTitle('FiberWeave · '+title);self.setAttribute(Qt.WA_DeleteOnClose);self.setMinimumSize(320,240);self.resize(960,760);self._restore=restore
        layout=QVBoxLayout(self);layout.setContentsMargins(8,8,8,8);row=QHBoxLayout();row.addWidget(QLabel(title),1)
        button=QPushButton('还原到工作台');button.clicked.connect(self.close);row.addWidget(button);layout.addLayout(row)
    def closeEvent(self,event):
        self._restore_panel()
        super().closeEvent(event)
    def done(self,result):
        self._restore_panel()
        super().done(result)
    def _restore_panel(self):
        restore=self._restore;self._restore=None
        if restore is not None:restore()


class _PageHost(QWidget):
    def __init__(self,panel,title,window_parent):
        super().__init__();self.panel=panel;self.title=title;self.window_parent=window_parent;self.dialog=None
        self.body=QVBoxLayout(self);self.body.setContentsMargins(0,0,0,0)
        self.scroll=PanelScrollArea(self);self.scroll.setWidget(panel);self.body.addWidget(self.scroll)
        self.placeholder=QWidget(self);layout=QVBoxLayout(self.placeholder);layout.addStretch()
        message=QLabel('此页已在独立窗口中打开。关闭独立窗口可还原原有面板。');message.setWordWrap(True);layout.addWidget(message)
        restore=QPushButton('还原到工作台');restore.clicked.connect(self.close_window);layout.addWidget(restore);layout.addStretch();self.body.addWidget(self.placeholder);self.placeholder.hide()
    def open_window(self):
        if self.dialog is not None:self.dialog.raise_();self.dialog.activateWindow();return self.dialog
        dialog=_PanelWindow(self.title,self.window_parent,self._restore);self.dialog=dialog
        self.body.removeWidget(self.scroll);dialog.layout().addWidget(self.scroll,1);self.placeholder.show();self.scroll.show();dialog.showMaximized();return dialog
    def close_window(self):
        if self.dialog is not None:self.dialog.close()
    def _restore(self):
        dialog=self.dialog
        if dialog is None:return
        self.dialog=None;dialog.layout().removeWidget(self.scroll);self.body.insertWidget(0,self.scroll,1);self.placeholder.hide();self.scroll.show()


class _FullTitleTabBar(QTabBar):
    """Scroll full natural-width labels instead of squeezing them to ellipses."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setExpanding(False);self.setElideMode(Qt.ElideNone);self.setUsesScrollButtons(True)
        # Native scroller geometry must include padding/borders from the workbench
        # theme. Otherwise its two tool buttons extend beneath the corner action.
        self.setStyleSheet('''
            QTabBar::scroller { width: 72px; }
            QTabBar QToolButton { min-width: 0px; max-width: 34px;
                min-height: 0px; padding: 0px; border-radius: 4px; }
        ''')
    def minimumTabSizeHint(self,index):
        return self.tabSizeHint(index)


class AdaptiveTabs(QTabWidget):
    """Keep the original panel API while containing its minimum size in a scroll."""
    def __init__(self,parent=None,window_parent=None):
        super().__init__(parent);self._hosts={};self._window_parent=window_parent
        self.setTabBar(_FullTitleTabBar(self))
        self.setUsesScrollButtons(True);self.setElideMode(Qt.ElideNone)
        button=QToolButton(self);button.setText('独立窗口');button.setIcon(self.style().standardIcon(QStyle.SP_TitleBarMaxButton));button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        button.setToolTip('将当前页独立放大；关闭后还原，保留参数与运行中的任务。');button.setAccessibleName('独立放大当前页');button.clicked.connect(self.detach_current);self.setCornerWidget(button,Qt.TopRightCorner)
        self.currentChanged.connect(self._activate_detached)
    def resizeEvent(self,event):
        button=self.cornerWidget()
        if button is not None:
            # Preserve room for a complete selected title even in a narrow dock.
            # The same popout action remains available by icon and tooltip.
            style=Qt.ToolButtonIconOnly if self.width()<480 else Qt.ToolButtonTextBesideIcon
            if button.toolButtonStyle()!=style:button.setToolButtonStyle(style);button.updateGeometry()
        super().resizeEvent(event)
    def addTab(self,panel,*args):
        host=_PageHost(panel,str(args[-1]),self._window_parent);self._hosts[panel]=host;return super().addTab(host,*args)
    def widget(self,index):
        host=super().widget(index);return host.panel if isinstance(host,_PageHost) else host
    def currentWidget(self):return self.widget(self.currentIndex())
    def indexOf(self,panel):return super().indexOf(self._hosts.get(panel,panel))
    def setCurrentWidget(self,panel):
        super().setCurrentWidget(self._hosts.get(panel,panel));self._activate_detached(self.currentIndex())
    def detach_current(self):
        host=super().currentWidget()
        if isinstance(host,_PageHost):return host.open_window()
    def _activate_detached(self,index):
        host=super().widget(index)
        if isinstance(host,_PageHost) and host.dialog is not None:host.dialog.raise_();host.dialog.activateWindow()
    def restore_all(self):
        for host in self._hosts.values():host.close_window()


class SplitterPopout:
    """Move the existing graph view; never copy a scene or rebuild its worker."""
    def __init__(self,widget,button,window_parent,title):
        self.widget=widget;self.button=button;self.window_parent=window_parent;self.title=title;self.dialog=None;self.placeholder=None
        button.setText('独立放大图');button.setToolTip('仅放大拓扑图，保留选中对象和图布局。');button.clicked.connect(self.toggle)
    def toggle(self):
        if self.dialog is not None:self.dialog.close();return
        self.splitter=self.widget.parentWidget();self.index=self.splitter.indexOf(self.widget);self.sizes=self.splitter.sizes()
        self.placeholder=QWidget();layout=QVBoxLayout(self.placeholder);message=QLabel('拓扑图已独立打开。关闭图窗口或点击“还原拓扑图”可还原。');message.setWordWrap(True);layout.addWidget(message)
        dialog=_PanelWindow(self.title,self.window_parent,self.restore);self.dialog=dialog
        self.splitter.replaceWidget(self.index,self.placeholder);dialog.layout().addWidget(self.widget,1);self.widget.show();self.button.setText('还原拓扑图');dialog.showMaximized()
    def restore(self):
        dialog=self.dialog
        if dialog is None:return
        transform=QTransform(self.widget.transform());center=self.widget.mapToScene(self.widget.viewport().rect().center())
        self.dialog=None;dialog.layout().removeWidget(self.widget);self.splitter.replaceWidget(self.index,self.widget);self.splitter.setSizes(self.sizes)
        self.widget.setTransform(transform);self.widget.centerOn(center);self.widget.show()
        self.placeholder.deleteLater();self.placeholder=None;self.button.setText('独立放大图')
    def close(self):
        if self.dialog is not None:self.dialog.close()


def install_topology_popout(panel,window_parent):
    try:panel.expand_button.clicked.disconnect(panel._toggle_large_view)
    except (TypeError,RuntimeError):pass
    split=panel.graph.parentWidget();split.setChildrenCollapsible(False);split.setStretchFactor(0,4);split.setStretchFactor(1,1)
    return SplitterPopout(panel.graph,panel.expand_button,window_parent,'拓扑图')
