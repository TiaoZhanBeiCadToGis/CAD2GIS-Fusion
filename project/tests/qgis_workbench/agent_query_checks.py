"""Native query scope, complete extent, paging and working-copy evidence tests."""
import json, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsFeature,QgsGeometry
from qgis.gui import QgsMapCanvas
from qgis_plugin.cad2gis_design.workbench.agent_bridge import AgentBridge

def run():
    project=QgsProject.instance();canvas=QgsMapCanvas();bridge=AgentBridge(SimpleNamespace(project=project,canvas=canvas))
    def make(working, shift):
        layer=QgsVectorLayer('Point?crs=EPSG:4326&field=CODE:string&field=fw_uuid:string','IMB','memory')
        if working:layer.setCustomProperty('fiberweave/edit_role','IMB')
        rows=[]
        for i in range(10):
            f=QgsFeature(layer.fields());f.setAttributes(['Home-'+str(i),'uid-'+str(i)])
            f.setGeometry(QgsGeometry.fromWkt('POINT (%s %s)'%(120+i*.001+shift,1+i*.001)));rows.append(f)
        layer.dataProvider().addFeatures(rows);layer.updateExtents();project.addMapLayer(layer);return layer
    source=make(False,0);working=make(True,.1)
    result=bridge.execute('query_features',{'limit':2})
    assert result['ok'] and result['count']==10 and len(result['features'])==2 and result['next_offset']==2,result
    assert abs(result['bounds_wgs84']['east']-120.109)<1e-9
    assert list(result['layers'])==[working.id()]
    source.selectAll()
    result=bridge.execute('query_features',{'value':'Home-9','select':True})
    assert result['count']==1 and working.selectedFeatureCount()==1 and not source.selectedFeatureCount(),result
    assert result['features'][0]['object_id']=='uid-9'
    noise=bridge.execute('query_features',{'value':'uid-9','match':'contains'})
    assert noise['count']==0,noise
    identity=bridge.execute('query_features',{'field':'fw_uuid','value':'uid-9','select':True})
    assert identity['count']==1 and identity['selected_count']==1,identity
    missing=bridge.execute('query_features',{'field':'CODE','value':'absent','select':True})
    assert missing['count']==0 and missing['bounds_wgs84'] is None and working.selectedFeatureCount()==1
    assert not bridge.execute('query_features',{'field':'missing'})['ok']
    assert not bridge.execute('query_features',{'limit':100})['ok']
    assert not bridge.execute('query_features',{'match':'eval'})['ok']
    objects,_=bridge._objects()
    assert len(objects)==10 and all(r['identity_status']=='current_working_copy' for r in objects)
    assert all(r['id'].startswith('uid-') for r in objects)
    assert bridge.execute('layer_summary',{})['layers'][0]['layer_id']==working.id()
    direct=bridge.execute('query_features',{'layer_id':source.id(),'limit':1})
    assert abs(direct['bounds_wgs84']['west']-120)<1e-9
    bridge.dispose();project.clear()
    return {'status':'PASS','checks':['full-extent-not-page-sample','working-scope-no-duplicates','stable-working-identities',
        'query-map-selection','zero-match-preserves-selection','invalid-query-refused','explicit-source-query','current-working-analysis',
        'business-search-excludes-uuid-fragments','explicit-uuid-lookup']}

if __name__=='__main__':
    app=QgsApplication([],False);app.initQgis()
    print(json.dumps(run()))
