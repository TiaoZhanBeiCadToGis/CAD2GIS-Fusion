"""Execute inside QGIS: update only manual layer display, keeping all edits."""
from pathlib import Path
import importlib.util,json,hashlib
from qgis.core import QgsProject,QgsVectorLayer
from qgis.PyQt import sip


def main():
    installed=Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave')
    source=installed/'engine/qgis_plugin/cad2gis_design/workbench/manual_selection_style.py'
    spec=importlib.util.spec_from_file_location('fiberweave_live_manual_selection_style',source)
    style=importlib.util.module_from_spec(spec);spec.loader.exec_module(style)
    colors={'人工修订 · 建筑面':'#e6aa34','人工修订 · 道路面':'#718eae',
            '人工修订 · 空地面':'#37bba0','人工修订 · 补充通道线':'#198fea','人工修订 · 禁用通道线':'#e34c4c'}
    required={'CODE','review_class','action','owner_code','group_id','subtype','note'}
    project=QgsProject.instance()
    def matches(layer):
        return not sip.isdeleted(layer) and isinstance(layer,QgsVectorLayer) and layer.providerType()=='memory' and layer.name() in colors and required.issubset(set(layer.fields().names()))
    def fingerprint(layer):
        rows=[(f.id(),bytes(f.geometry().asWkb()).hex(),f.attributes()) for f in layer.getFeatures()]
        return dict(data=hashlib.sha256(json.dumps(rows,ensure_ascii=False,default=str).encode()).hexdigest(),
            selected=sorted(layer.selectedFeatureIds()),editable=layer.isEditable(),undo_index=layer.undoStack().index())
    layers=[l for l in project.mapLayers().values() if matches(l)]
    if not layers:raise ValueError('NO_ACTIVE_FIBERWEAVE_MANUAL_LAYERS_FOUND')
    before={l.id():fingerprint(l) for l in layers};selection_color=project.selectionColor()
    for layer in layers:style.apply_manual_edit_style(layer,colors[layer.name()])
    assert before=={l.id():fingerprint(l) for l in layers},'Display patch changed editable data'
    assert project.selectionColor()==selection_color
    def on_added(rows):
        for layer in rows:
            if matches(layer):style.apply_manual_edit_style(layer,colors[layer.name()])
    if not hasattr(project,'_fiberweave_outline_selection_added'):
        project._fiberweave_outline_selection_added=on_added;project.layersAdded.connect(on_added)
    from qgis.utils import iface
    iface.mapCanvas().refresh()
    report=dict(status='PASS',patched_layers=[l.name() for l in layers],
        geometry_attributes_selection_undo_preserved=True,project_selection_color_unchanged=True)
    target=Path('C:/Users/ssss/Documents/FiberWeave/三类地面与人工修订_20261107/选中样式修复')
    target.mkdir(parents=True,exist_ok=True);(target/'当前窗口修复结果.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
    print(json.dumps(report,ensure_ascii=False))


main()
