"""Keep native geometry tools, route workspace persistence through verified save.

QGIS 3.44 does not expose setAllowCommit to Python. Guard native save/rollback
actions for owned layers rather than claiming those actions use our transaction.
Other active layers keep their own save/toggle actions. External Python/provider
writes are outside the supported edit session.
"""
class SaveGuard:
    def __init__(self,iface,workspace):
        self.iface=iface;self.workspace=workspace;self.entries=[];self.busy=False;self.connections=[]
        active=('actionSaveActiveLayerEdits','actionToggleEditing','actionCancelEdits','actionRollbackEdits')
        all_layers=('actionSaveAllEdits','actionCancelAllEdits','actionRollbackAllEdits','actionSaveEdits')
        for name in active+all_layers:
            getter=getattr(iface,name,None)
            if getter:
                action=getter();entry=dict(action=action,global_action=name in all_layers,blocked=False,enabled=action.isEnabled(),tooltip=action.toolTip());self.entries.append(entry)
                callback=lambda e=entry:self.update()
                action.changed.connect(callback);self.connections.append((action.changed,callback))
        signal=getattr(iface,'currentLayerChanged',None)
        if signal is not None:signal.connect(self.update);self.connections.append((signal,self.update))
        workspace.events.changed.connect(self.update);self.connections.append((workspace.events.changed,self.update));self.update()

    def update(self,*_):
        if self.busy:return
        self.busy=True
        try:
            active=getattr(self.iface,'activeLayer',lambda:None)();own=active in self.workspace.all_layers.values();dirty=bool(self.workspace.group.modifiedLayers())
            for entry in self.entries:
                action=entry['action'];block=(dirty if entry['global_action'] else own)
                if block:
                    if not entry['blocked']:entry['enabled']=action.isEnabled();entry['tooltip']=action.toolTip()
                    entry['blocked']=True;action.setEnabled(False);action.setToolTip('FTTH工作区请使用“校验并保存”或“关闭工程”，以保证跨层关系一致。')
                elif entry['blocked']:entry['blocked']=False;action.setToolTip(entry['tooltip']);action.setEnabled(entry['enabled'])
        finally:self.busy=False

    def dispose(self):
        for signal,fn in self.connections:
            try:signal.disconnect(fn)
            except (TypeError,RuntimeError):pass
        self.connections=[];self.busy=True
        for entry in self.entries:
            if entry['blocked']:entry['action'].setToolTip(entry['tooltip']);entry['action'].setEnabled(entry['enabled'])
