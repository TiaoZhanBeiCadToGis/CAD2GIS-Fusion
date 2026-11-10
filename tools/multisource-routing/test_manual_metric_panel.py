"""Native offscreen manual editor uses generic project identity and UTM48S."""
import argparse
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import types


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args(); out = args.output.resolve(); out.mkdir(parents=True,exist_ok=True)
    assert out.drive.lower() == 'c:'
    os.environ['QT_QPA_PLATFORM']='offscreen'; os.environ['QGIS_CUSTOM_CONFIG_PATH']=str(out/'isolated-profile')
    sys.stdout.reconfigure(encoding='utf8')
    here = Path(__file__).resolve().parent; root = here.parents[1]
    engine = Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine'
    sys.path[:0] = [str(here),str(engine/'cold_runtime'),str(engine/'vendor')]
    import scripts.build_qgis_project
    from qgis.core import QgsApplication,QgsProject,QgsCoordinateReferenceSystem
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtWidgets import QMainWindow,QComboBox
    from shapely.geometry import Point,box,mapping
    import cad2gis.design
    name = 'cad2gis.design.multisource_surface_contract'
    spec = importlib.util.spec_from_file_location(name,root/'project/cad2gis/design/multisource_surface_contract.py')
    contract = importlib.util.module_from_spec(spec); sys.modules[name]=contract; spec.loader.exec_module(contract)
    from generic_surface_admission import build_generic_admission
    parent = types.ModuleType('metric_manual_workbench'); parent.__path__=[str(engine/'qgis_plugin/cad2gis_design/workbench')]
    sys.modules[parent.__name__]=parent
    spec = importlib.util.spec_from_file_location(parent.__name__+'.manual_surface',here/'manual_surface_panel.py')
    panel_module = importlib.util.module_from_spec(spec); sys.modules[spec.name]=panel_module; spec.loader.exec_module(panel_module)
    app = QgsApplication([],False); app.initQgis()
    window = QMainWindow(); canvas = QgsMapCanvas(); window.setCentralWidget(canvas)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:32748'))
    class Iface:
        def mainWindow(self): return window
        def activeLayer(self): return None
        def setActiveLayer(self,layer): pass
    class Owner:
        def __init__(self):
            self.wb=types.SimpleNamespace(iface=Iface(),canvas=canvas)
            self.runtime=engine/'cold_runtime'; self.project_choice=QComboBox()
            self.project_choice.addItem('Registered generic project','registry:opaque:NOT_THE_PROJECT_ID')
            self.manual_editor=None
        def current_project_id(self): return 'southern-arbitrary-id'
        def worker_python(self): return sys.executable
        def set_manual_active(self,value): pass
    owner = Owner()
    def row(code,geom,**props): return dict(properties=dict(CODE=code,**props),geometry=mapping(geom))
    surface = dict(crs='EPSG:32748',three_class_review=dict(status='IMPORTED_REVIEWED_THREE_CLASS_INPUT'),
        routing_policy=dict(allow_shared_boundary_entry=False),layers=dict(
            buildings=[row('B',box(500008,9000010,500012,9000014))],roads=[],obstacles_static=[],unknown_ground=[],
            design_scope=[row('SCOPE',box(500000,9000000,500020,9000020))],
            routing_surface_candidates=[row('OPEN',box(500000,9000000,500020,9000020))]))
    data = dict(project_id='southern-arbitrary-id',metric_crs='EPSG:32748',blocking_issues=[],surfaces=surface,
        buildings={'B':dict(source_pbo_codes=['PBO'])},original=dict(crs='EPSG:32748',layers=dict(
            SITE=[row('PM',Point(500002,9000002),TYPE='PM')],IMB=[row('B',Point(500010,9000012),NB_LOC_TOT=4)],
            BOITE=[row('PBO',Point(500011,9000013),TYPE='PBO')],PTECH=[])))
    record, admission = build_generic_admission(data)
    prepared = out/'prepared'; prepared.mkdir(exist_ok=True)
    for name,value in [('design-surfaces.json',admission['design_surfaces']),('admission.json',admission)]:
        (prepared/name).write_text(json.dumps(value),'utf8')
    originals = {p.name:p.read_bytes() for p in prepared.iterdir() if p.is_file()}
    controller = panel_module.ManualSurfacePanel(owner,prepared,out/'revision',backend_script=here/'manual_surface_review.py')
    owner.manual_editor = controller
    def until(predicate,seconds=20):
        deadline=time.monotonic()+seconds
        while not predicate() and time.monotonic()<deadline: app.processEvents(); time.sleep(.01)
        assert predicate(),controller.status.text()+'\n'+controller._stdout
    try:
        controller.start(); until(lambda:controller.state in {'EDITING','ERROR'})
        assert controller.state == 'EDITING',controller.status.text()
        request = json.loads((out/'revision/export/request.json').read_text('utf8'))
        assert request['project_id'] == 'southern-arbitrary-id'
        assert request['metric_crs'] == 'EPSG:32748' and request['analysis_crs'] == 'EPSG:32748'
        assert 'southern-arbitrary-id' in controller.group.name()
        assert all(layer.crs().authid() == 'EPSG:32748' for layer in controller.layers.values())
        controller.validate(); until(lambda:controller.state in {'VALIDATED','EDITING','ERROR'})
        assert controller.state == 'VALIDATED',controller.status.text()+'\n'+controller._stdout
        request = json.loads((controller.revision_directory/'request.json').read_text('utf8'))
        assert request['project_id'] == 'southern-arbitrary-id' and request['analysis_crs'] == 'EPSG:32748'
        for name in ('surface-edits.geojson','passage-edits.geojson'):
            assert json.loads((controller.revision_directory/name).read_text('utf8'))['crs']['properties']['name'] == 'EPSG:32748'
        assert all((prepared/name).read_bytes() == contents for name,contents in originals.items())
        controller.discard()
        print(json.dumps(dict(status='PASS',analysis_crs='EPSG:32748',generic_project_id_preserved=True,
            actual_backend_validation=True,source_inputs_unchanged=True)),flush=True)
    finally:
        controller.discard(); window.close(); QgsProject.instance().clear(); app.exitQgis()


if __name__ == '__main__': main()
