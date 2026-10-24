"""Native real-drawing acceptance; approvals here are labelled test-driver actions."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from qgis.core import QgsApplication,QgsProject,QgsCoordinateReferenceSystem
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtGui import QFontDatabase,QImage,QPainter
from qgis.PyQt.QtSvg import QSvgRenderer
from qgis.PyQt.QtCore import Qt

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'project'))
if len(sys.argv)>2:
    sys.path.append(str(Path(sys.argv[2]).resolve()))  # Same ezdxf vendor as the installed plugin.


def run(output):
    from qgis_plugin.cad2gis_design.workbench.agent_bridge import AgentBridge
    from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
    from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy,working_layers
    from qgis_plugin.cad2gis_design.workbench.network import capture
    from qgis_plugin.cad2gis_design.workbench.evidence_dialog import EvidenceDialog
    from cad2gis.design.evidence_loop import review_service_zones
    output.mkdir(parents=True,exist_ok=False)
    source=ROOT/'project/data/output/final/Indonesia'
    protected={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in source.rglob('*') if p.is_file()}
    project=QgsProject.instance();canvas=QgsMapCanvas()
    manifest=json.loads((source/'conversion_manifest.json').read_text(encoding='utf-8'))
    assert project.read(str(source/manifest['artifacts']['qgis_project']))
    canvas.setDestinationCrs(project.crs())
    create_working_copy(project,read_delivery(project),output/'work')
    bridge=AgentBridge(SimpleNamespace(project=project,canvas=canvas))
    bridge.bind_source(ROOT/'project/data/cad_input'/manifest['source']['name'])
    snapshot=capture(project);target=next(r for r in snapshot['objects'] if r['role']=='IMB' and r['properties'].get('SOURCE_HANDLE')=='11187')
    def call(name,**args):
        result=bridge.execute(name,args)
        assert result.get('ok'),(name,result)
        return result
    initial=review_service_zones(snapshot)
    assert initial['status']=='FAIL' and len(initial['findings'])==1,initial
    plan=call('review_plan');items=list(plan['items']);offset=plan['next_offset']
    (output/'initial-plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'initial-assurance.json').write_text(json.dumps(bridge._review_state['assurance'],ensure_ascii=False,indent=2),encoding='utf-8')
    while offset is not None:
        page=call('review_plan',offset=offset);items+=page['items'];offset=page['next_offset']
    action=next(r for r in items if r['rule_id']=='TOP-004')
    located=call('locate_review_action',action_id=action['action_id'],input_fingerprint=snapshot['fingerprint'])
    assert located['selected_count']==2
    explanation=call('explain_review_issue',object_id=target['id'])
    assert explanation['diagnosis']=='SOURCE_SERVICE_AREA_OUTSIDE_CLUSTER',explanation
    assert explanation['source_point_offset_m']<.01 and 4<explanation['outside_source_boundary_m']<5
    evidence=call('source_evidence',object_id=target['id'])
    renderer=QSvgRenderer(evidence['svg_path']);assert renderer.isValid()
    picture=QImage(1400,980,QImage.Format_ARGB32);picture.fill(Qt.white);painter=QPainter(picture);renderer.render(painter);painter.end()
    assert picture.save(str(output/'source-replay.png'))
    cable=next(r for r in snapshot['objects'] if r['role']=='CABLE')
    lengths=call('length_evidence',object_id=cable['id']);assert not lengths['business_lengths_modified']
    assert call('calibration_status')['status']=='PENDING_CONTROL_POINTS'
    proposal=call('prepare_boundary_revision',object_id=target['id'],input_fingerprint=snapshot['fingerprint'])
    assert proposal['preview']['top004_before']=='FAIL' and proposal['preview']['top004_predicted']=='PASS'
    assert capture(project)['fingerprint']==snapshot['fingerprint']
    layer=working_layers(project)['IMB'];feature=next(f for f in layer.getFeatures() if str(f['fw_uuid'])==target['id'])
    layer.startEditing();changed=feature.geometry();changed.translate(.000001,0);layer.changeGeometry(feature.id(),changed)
    stale=bridge.approve(proposal['proposal_id']);assert not stale['ok'];layer.rollBack()
    proposal=call('prepare_boundary_revision',object_id=target['id'],input_fingerprint=snapshot['fingerprint'])
    dimensions_path=output/'work/source_evidence/dimensions.json';saved_dimensions=dimensions_path.read_bytes()
    dimensions_path.write_bytes(saved_dimensions+b'\n')
    stale_source=bridge.approve(proposal['proposal_id']);assert not stale_source['ok']
    dimensions_path.write_bytes(saved_dimensions)
    proposal=call('prepare_boundary_revision',object_id=target['id'],input_fingerprint=snapshot['fingerprint'])
    receipt=bridge.approve(proposal['proposal_id'])
    assert receipt['ok'] and receipt['status']=='APPLIED_AND_RECHECKED' and receipt['after_top004']=='PASS',receipt
    current=capture(project)
    assert next(r for r in current['objects'] if r['id']==target['id'])['geometry']==target['geometry']
    revised=[r for r in current['objects'] if r['properties'].get('fw_revision_evidence')]
    assert {r['role'] for r in revised}=={'ZPM','ZNRO'}
    assert not receipt['engineering_approval']
    # The source conflict remains visible even though this design scenario passes TOP-004.
    after_explanation=call('explain_review_issue',object_id=target['id'])
    assert after_explanation['diagnosis']=='NO_CURRENT_TOP004_FINDING'
    assert after_explanation['design_revisions']
    dialog=EvidenceDialog(bridge);dialog.show();QgsApplication.processEvents()
    dialog.show_result(evidence);QgsApplication.processEvents();dialog.grab().save(str(output/'evidence-panel.png'));dialog.close()
    undone=call('undo',undo_id=receipt['undo_id'])
    assert review_service_zones(capture(project))['status']=='FAIL'
    # Separately exercise calibration integration with labelled synthetic points.
    # These points are NOT source/survey evidence and are never put in deliveries.
    from shapely.geometry import shape
    assert project.read(str(source/manifest['artifacts']['qgis_project']))
    create_working_copy(project,read_delivery(project),output/'synthetic-calibration-only')
    original=capture(project);bounds=[shape(r['geometry']).bounds for r in original['objects']]
    x0=min(b[0] for b in bounds)-100;y0=min(b[1] for b in bounds)-100
    x1=max(b[2] for b in bounds)+100;y1=max(b[3] for b in bounds)+100
    coords=[(x0,y0),(x1,y0),(x1,y1),(x0,y1),((x0+x1)/2,(y0+y1)/2),(.25*x0+.75*x1,.25*y0+.75*y1)]
    controls=[dict(id='synthetic-'+str(i),source_x=x,source_y=y,target_x=x+2,target_y=y+3,
        role='control' if i<4 else 'check',evidence='SYNTHETIC_TEST_ONLY_NOT_SURVEY') for i,(x,y) in enumerate(coords)]
    calibration=bridge.register_control_points(controls,source_crs=original['crs'],target_crs=original['crs'],tolerance_m=.001,method='similarity')
    assert calibration['status']=='VALIDATED_AT_CHECK_POINTS'
    proposed=call('prepare_calibration',calibration_id=calibration['calibration_id'])
    assert capture(project)['fingerprint']==original['fingerprint']
    calibration_path=Path(calibration['report_path']);saved_calibration=calibration_path.read_bytes()
    altered=json.loads(saved_calibration);altered['tolerance_m']=1234
    calibration_path.write_text(json.dumps(altered),encoding='utf-8')
    assert not bridge.approve(proposed['proposal_id'])['ok']
    calibration_path.write_bytes(saved_calibration)
    proposed=call('prepare_calibration',calibration_id=calibration['calibration_id'])
    calibrated=bridge.approve(proposed['proposal_id']);assert calibrated['ok'],calibrated
    assert call('calibration_status')['status']=='APPLIED_DESIGN_REQUIRES_REVIEW'
    assert not bridge.execute('prepare_calibration',{'calibration_id':calibration['calibration_id']})['ok']
    now=capture(project)
    point_before=shape(next(r for r in original['objects'] if r['id']==target['id'])['geometry'])
    point_after=shape(next(r for r in now['objects'] if r['id']==target['id'])['geometry'])
    assert abs(point_after.x-point_before.x-2)<1e-5 and abs(point_after.y-point_before.y-3)<1e-5
    call('undo',undo_id=calibrated['undo_id'])
    assert capture(project)['fingerprint']==original['fingerprint']
    assert protected=={p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in protected}
    report=dict(status='PASS',source='real Indonesia DWG and formal delivery',model_used=False,
        approval_authority='SCRIPTED_ACCEPTANCE_ONLY_NOT_HUMAN_ENGINEERING_APPROVAL',
        explanation=explanation,evidence=evidence,lengths=lengths,located=located,
        before=initial,preview=proposal,receipt=receipt,undo=undone,stale_rejected=stale,stale_source_rejected=stale_source,
        calibration_test=dict(evidence='SYNTHETIC_TEST_ONLY_NOT_SURVEY',receipt=calibrated,report=calibration),
        protected_files=len(protected),checks=['same TOP-004 on current work','source point unchanged',
            'source FAT area/cluster conflict proven','native DXF rendering','separate dimension evidence',
            'no controls stays pending','stale proposal rejected','independent boundary scenario',
            'post-edit TOP-004 PASS with design-review status','undo restores failing parent',
            'synthetic calibration preview/apply/reopen evidence/undo','duplicate calibration refused',
            'source or calibration evidence changes reject approval','formal files unchanged'])
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    bridge.dispose();project.clear()
    return report


if __name__=='__main__':
    app=QgsApplication([],False);app.initQgis()
    for name in ('arial.ttf','msyh.ttc','segoeui.ttf'):QFontDatabase.addApplicationFont('C:/Windows/Fonts/'+name)
    result=run(Path(sys.argv[1]).resolve());print(json.dumps({k:result[k] for k in ('status','checks')},ensure_ascii=False))
