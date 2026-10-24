"""Native acceptance of unresolved source codes and evidence-scoped review."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'project'))


def run(output):
    from qgis.core import QgsProject
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QImage,QPainter
    from qgis.PyQt.QtSvg import QSvgRenderer
    from cad2gis.design.live_assurance import assess_design
    from qgis_plugin.cad2gis_design.workbench.agent_bridge import AgentBridge
    from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
    from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy
    from qgis_plugin.cad2gis_design.workbench.network import capture
    output.mkdir(parents=True,exist_ok=False)
    source=ROOT/'project/data/output/final/Indonesia'
    manifest=json.loads((source/'conversion_manifest.json').read_text(encoding='utf-8'))
    original=ROOT/'project/data/cad_input'/manifest['source']['name']
    def hashes():
        return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in [*source.rglob('*'),original] if p.is_file()}
    before=hashes();project=QgsProject.instance();canvas=QgsMapCanvas()
    assert project.read(str(source/manifest['artifacts']['qgis_project']))
    canvas.setDestinationCrs(project.crs());create_working_copy(project,read_delivery(project),output/'work')
    bridge=AgentBridge(SimpleNamespace(project=project,canvas=canvas));bridge.bind_source(original)
    def call(name,**args):
        result=bridge.execute(name,args)
        assert result.get('ok'),(name,result)
        return result
    try:
        snapshot=capture(project)
        target=next(r for r in snapshot['objects'] if r['role']=='IMB' and r['properties'].get('SOURCE_HANDLE')=='11187')
        proposal=call('prepare_boundary_revision',object_id=target['id'],input_fingerprint=snapshot['fingerprint'])
        receipt=bridge.approve(proposal['proposal_id'])
        assert receipt['ok'] and receipt['after_top004']=='PASS'
        snapshot=capture(project);plan=call('review_plan')
        assert not any(r['status']=='FAIL' and not r['finding_count'] for r in plan['items'])
        group=next(r for r in plan['items'] if r['rule_id']=='FW-A-TOPOLOGY' and r['status']=='FAIL')
        assert group['finding_count']==3 and len(group['evidence_summary'])==3
        located=call('locate_review_action',action_id=group['action_id'],input_fingerprint=snapshot['fingerprint'])
        assert located['selected_count']==3
        codes=[]
        for row in snapshot['objects']:
            if row['role']!='IMB' or row['code'].strip():continue
            explanation=call('explain_review_issue',object_id=row['id'],rule_id='MISSING_BUSINESS_CODE')
            assert explanation['diagnosis']=='NAMED_PREMISE_WITHOUT_BUSINESS_CODE'
            assert explanation['source_label_matches'] and explanation['source_anchor_delta_m']<.0001
            assert explanation['existing_numeric_homepass_examples']
            replay=call('source_evidence',object_id=row['id'])
            renderer=QSvgRenderer(replay['svg_path']);assert renderer.isValid()
            image=QImage(1040,720,QImage.Format_ARGB32);image.fill(Qt.white)
            painter=QPainter(image);renderer.render(painter);painter.end()
            assert image.save(str(output/(explanation['source_handle']+'.png')))
            codes.append(dict(explanation=explanation,replay=replay))
        gaps=[call('explain_review_issue',rule_id=rule) for rule in
              ('FW-A-CAD_FIDELITY','FW-A-OPTICAL_BUDGET','FW-A-COMMON_RISK','FW-A-POWER_CLEARANCE')]
        assert all(g['status']=='UNASSESSED' and len(g['missing_evidence'])>=3 for g in gaps)
        assert gaps[1]['available_evidence']['splicing_layouts']==['SPLICING FDT']
        assert gaps[0]['available_evidence']['objects_with_all_declared_handles_resolved']==971
        recovered=[]
        for row in snapshot['objects']:
            if row['role']=='INFRASTRUCTURE' and row['properties'].get('SOURCE_CABLE_HANDLE') in ('13542','13549'):
                evidence=call('source_evidence',object_id=row['id'],render=False)
                assert row['properties']['SOURCE_CABLE_HANDLE'] in evidence['source_handles']
                assert evidence['occurrence_count']>0
                recovered.append(evidence)
        assert len(recovered)==2
        assert gaps[1]['available_evidence']['text_leads']['occurrence_count']>0
        assert gaps[3]['available_evidence']['text_leads']['occurrence_count']>0
        calibration=call('calibration_status');assert calibration['status']=='PENDING_CONTROL_POINTS'
        repeated=call('review_plan');assert repeated['plan_sha256']==plan['plan_sha256']
        assert capture(project)['fingerprint']==snapshot['fingerprint']
        # Integrity failures must remove source-backed diagnoses, not leave cached assertions.
        from qgis_plugin.cad2gis_design.workbench.editing import read_working_delivery
        delivery=read_working_delivery(project);index_path=Path(delivery['workspace'])/'source_evidence/source_index.json'
        original_index=index_path.read_bytes();index_path.write_bytes(original_index+b' ')
        # Whitespace is harmless; change a field without updating its digest instead.
        payload=json.loads(original_index);payload['records'][0]['layer']='TAMPERED'
        index_path.write_text(json.dumps(payload),encoding='utf-8')
        invalid=bridge.execute('explain_review_issue',{'rule_id':'FW-A-CAD_FIDELITY'})
        assert not invalid['ok']
        unbound=call('review_plan');assert unbound['binding']['source_evidence_status']=='UNAVAILABLE'
        assert not any(r.get('evidence_summary') for r in unbound['items'])
        index_path.write_bytes(original_index)
        restored=call('review_plan');assert restored['plan_sha256']==plan['plan_sha256']
        assurance=assess_design(snapshot)
        assert assurance['summary']['blockers']==3 and assurance['summary']['rules_unassessed']==4
        assert assurance['summary']['rules_fail']==1 and assurance['summary']['rules_unverifiable']==2
        assert hashes()==before
        report=dict(status='PASS',approval_authority='SCRIPTED_ACCEPTANCE_ONLY_NOT_ENGINEERING_APPROVAL',
            receipt=receipt,summary=assurance['summary'],plan=plan,code_reviews=codes,gaps=gaps,
            calibration=calibration,recovered_carrier_sources=recovered,
            source_tamper_rejected=True,source_files_unchanged=True)
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        (output/'snapshot.json').write_text(json.dumps(snapshot,ensure_ascii=False),encoding='utf-8')
        print(json.dumps(dict(status='PASS',summary=assurance['summary']),ensure_ascii=False),flush=True)
    finally:
        bridge.dispose();project.clear()


if __name__=='__main__':
    sys.path.append(str(Path(sys.argv[2]).resolve()))
    from qgis.core import QgsApplication
    app=QgsApplication([],False);app.initQgis();run(Path(sys.argv[1]).resolve())
