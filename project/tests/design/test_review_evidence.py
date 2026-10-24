from copy import deepcopy

import pytest
from shapely.geometry import Point, mapping

from cad2gis.agent.review_plan import plan_from_assurance
from cad2gis.design.live_assurance import assess_design
from cad2gis.design.review_evidence import evidence_dossiers, explain_missing_code, enrich_assurance


def inputs():
    props = dict(HANDLE='IMB-HOMEPASS-AA', SOURCE_HANDLE='AA', SOURCE_LAYER='Home Number',
        SOURCE_PREMISE_LABEL='SDN 10 SCHOOL', fw_origin='CAD', CODE=None, CODE_CANDIDATE='IMB-CAND-X', BPE_CODE='B')
    snapshot = dict(crs='EPSG:32651', objects=[dict(id='school', role='IMB', code='',
        geometry=mapping(Point(500000, 10000)), properties=props)])
    anchor = dict(handle='AA', occurrence_id='Model/AA', layout='Model', insert_chain=[],
        type='TEXT', layer='Home Number', geometry=mapping(Point(500000, 10000)), text='SDN 10 SCHOOL')
    index = dict(source_crs='EPSG:32651', source_sha256='a'*64, index_sha256='b'*64, dxf_sha256='c'*64,
        layout_counts={'Model':2,'SPLICING FDT':2}, unresolved=[], records=[anchor,
            dict(anchor,handle='BB',occurrence_id='Model/BB',text='10'),
            dict(anchor,handle='CC',occurrence_id='SPLICING FDT/CC',layout='SPLICING FDT',text='1:8 SPLIT RATIO'),
            dict(anchor,handle='CC',occurrence_id='Other/CC',layout='Other',text='1:8 SPLIT RATIO')])
    return snapshot,index


def test_school_digits_and_technical_candidate_never_become_code():
    snapshot,index=inputs();before=deepcopy(snapshot)
    result=explain_missing_code(snapshot,'school',index)
    assert result['diagnosis']=='NAMED_PREMISE_WITHOUT_BUSINESS_CODE'
    assert result['status']=='BLOCKED_PENDING_EVIDENCE'
    assert result['source_label_matches'] and result['source_anchor_delta_m']==0
    assert result['numeric_name_tokens']==['10']
    assert result['existing_numeric_homepass_examples'][0]['handle']=='BB'
    assert result['candidate_code']=='IMB-CAND-X' and not result['automatic_apply']
    assert len(result['missing_evidence'])==2 and snapshot==before


@pytest.mark.parametrize('change,expected', [('moved','WORKING_PREMISE_MOVED'),('label','SOURCE_IDENTITY_CONFLICT'),
    ('ambiguous','SOURCE_IDENTITY_CONFLICT'),('numeric','NUMERIC_SOURCE_CODE_UNRESOLVED')])
def test_conflicts_are_not_explained_as_merely_missing_identifiers(change,expected):
    snapshot,index=inputs()
    if change=='moved':snapshot['objects'][0]['geometry']=mapping(Point(500010,10000))
    if change=='label':index['records'][0]['text']='DIFFERENT'
    if change=='ambiguous':index['records'].append(deepcopy(index['records'][0]))
    if change=='numeric':
        index['records'][0]['text']='10';snapshot['objects'][0]['properties']['SOURCE_PREMISE_LABEL']='10'
    assert explain_missing_code(snapshot,'school',index)['diagnosis']==expected


def test_source_hints_do_not_pass_four_unassessed_scopes_or_count_repeated_legend_as_assets():
    snapshot,index=inputs();dossiers=evidence_dossiers(snapshot,index)
    assert len(dossiers)==4 and all(r['status']=='UNASSESSED' for r in dossiers.values())
    assert all(len(r['missing_evidence'])>=3 for r in dossiers.values())
    leads=dossiers['FW-A-OPTICAL_BUDGET']['available_evidence']['text_leads']
    assert leads['unique_source_texts']==1 and leads['occurrence_count']==2
    assert leads['authority']=='SOURCE_TEXT_LEAD_ONLY_NOT_ASSET_ASSIGNMENT'
    assert dossiers['FW-A-CAD_FIDELITY']['available_evidence']['objects_with_all_declared_handles_resolved']==1
    index['records'].append(dict(index['records'][0],handle='EE',text='Power @1490 nm'))
    assert evidence_dossiers(snapshot,index)['FW-A-POWER_CLEARANCE']['available_evidence']['text_leads']['occurrence_count']==0
    snapshot['objects'][0]['properties']['SERVICE_AREA_SOURCE_HANDLE']='FF'
    assert evidence_dossiers(snapshot,index)['FW-A-CAD_FIDELITY']['available_evidence']['objects_with_all_declared_handles_resolved']==0


def test_explicit_single_source_cable_handle_restores_derived_carrier_lookup():
    from cad2gis.source_replay import source_handles
    assert source_handles({'HANDLE':'INF-13542','SOURCE_CABLE_HANDLE':'13542'})==['13542']
    assert source_handles({'HANDLE':'INF-13542'})==[]
    snapshot,index=inputs()
    snapshot['objects'][0]['properties']={'HANDLE':'INF-AA','SOURCE_CABLE_HANDLE':'AA'}
    assert evidence_dossiers(snapshot,index)['FW-A-CAD_FIDELITY']['available_evidence']['objects_with_all_declared_handles_resolved']==1


def test_review_only_findings_are_not_zero_finding_failures_in_agent_plan():
    snapshot,index=inputs()
    assurance=assess_design(snapshot)
    enriched=enrich_assurance(assurance,snapshot,index)
    assert assurance['summary']==enriched['summary']
    assert assurance['unassessed']!=enriched['unassessed']
    plan=plan_from_assurance(enriched)
    assert not any(r['status']=='FAIL' and r['finding_count']==0 for r in plan['items'])
    assert any(r['rule_id']=='FW-A-PROVENANCE' and r['status']=='UNVERIFIABLE' for r in plan['items'])
    gap=next(r for r in plan['items'] if r['rule_id']=='FW-A-OPTICAL_BUDGET')
    assert gap['available_evidence']['text_leads']['unique_source_texts']==1
    assert plan['binding']['source_index_sha256']==index['index_sha256']
    assert enriched['summary']['rules_unverifiable']>=1


def test_real_blockers_remain_blockers_and_plan_has_per_object_explanations():
    # Add a valid root so the network engine actually evaluates missing CODE.
    snapshot,index=inputs()
    snapshot['objects'].append(dict(id='S',role='SITE',code='S',geometry=mapping(Point(500000,10000)),
        properties={'CODE':'S','HANDLE':'DD','SOURCE_LAYER':'root','fw_origin':'CAD'}))
    assurance=enrich_assurance(assess_design(snapshot),snapshot,index)
    findings=[f for f in assurance['findings'] if f['issue_code']=='MISSING_BUSINESS_CODE']
    assert len(findings)==1 and findings[0]['severity']=='BLOCKER'
    plan=plan_from_assurance(assurance)
    group=next(r for r in plan['items'] if r['rule_id']=='FW-A-TOPOLOGY' and r['status']=='FAIL')
    assert group['evidence_summary'][0]['object_id']=='school'
    assert group['issue_counts']['MISSING_BUSINESS_CODE']==1
    assert plan['status']=='BLOCKED' and not assurance['release_allowed']
