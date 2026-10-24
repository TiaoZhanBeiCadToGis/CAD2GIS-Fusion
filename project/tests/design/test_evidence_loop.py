from copy import deepcopy
import ezdxf
import pytest
from shapely.geometry import Point,box,mapping,shape

from cad2gis.source_replay import write_bundle
from cad2gis.design.evidence_loop import explain_service_zone,boundary_proposal,review_service_zones
from cad2gis.design.live_network import apply_plan,fingerprint


@pytest.fixture
def source_conflict(tmp_path):
    doc=ezdxf.new();m=doc.modelspace()
    point=m.add_text('Premise').set_placement((11,5))
    area=m.add_lwpolyline([(9,3),(12,3),(12,7),(9,7),(9,3)])
    border=m.add_lwpolyline([(0,0),(10,0),(10,10),(0,10),(0,0)])
    source=tmp_path/'drawing.dxf';doc.saveas(source)
    bundle=tmp_path/'bundle';index=write_bundle(source,source,bundle,source_crs=32651)
    def row(role,code,geom,**props):
        return dict(id=role.lower(),role=role,code=code,geometry=mapping(geom),
            properties=dict(CODE=code,HANDLE=role,**props))
    snapshot=dict(crs='EPSG:32651',objects=[
        row('IMB','I',Point(11,5),BPE_CODE='B',SOURCE_HANDLE=point.dxf.handle,SERVICE_AREA_SOURCE_HANDLE=area.dxf.handle),
        row('BOITE','B',Point(9,5),REF_PM='ROOT'),row('SITE','ROOT',Point(5,5)),
        row('ZPM','ROOT',box(0,0,10,10),SOURCE_HANDLE=border.dxf.handle),
        row('ZNRO','NRO',box(0,0,10,10),SOURCE_HANDLE=border.dxf.handle)])
    return snapshot,bundle,index['source_sha256']


def test_boundary_scenario_changes_zones_only_and_keeps_source_conflict(source_conflict):
    snap,bundle,digest=source_conflict;before=deepcopy(snap)
    explanation=explain_service_zone(snap,'imb',bundle,digest)
    assert explanation['diagnosis']=='SOURCE_SERVICE_AREA_OUTSIDE_CLUSTER'
    assert explanation['service_area_closure']==dict(closed_flag=False,first_last_coincident=True,valid_polygon=True)
    plan=boundary_proposal(snap,'imb',bundle,digest)
    revised=apply_plan(snap,plan,[plan['candidates'][0]['id']])
    assert snap==before
    assert review_service_zones(snap)['status']=='FAIL'
    assert review_service_zones(revised)['status']=='PASS'
    changed=[r['role'] for r,old in zip(revised['objects'],snap['objects']) if r['geometry']!=old['geometry']]
    assert sorted(changed)==['ZNRO','ZPM']
    after=explain_service_zone(revised,'imb',bundle,digest)
    assert after['design_revisions'] and not after['engineering_approval']


def test_working_point_movement_is_not_misdiagnosed_as_source_conflict(source_conflict):
    snap,bundle,digest=source_conflict;snap['objects'][0]['geometry']=mapping(Point(13,5))
    assert explain_service_zone(snap,'imb',bundle,digest)['diagnosis']=='WORKING_GEOMETRY_DIFFERS_FROM_SOURCE'
    with pytest.raises(ValueError,match='proven source'):
        boundary_proposal(snap,'imb',bundle,digest)


def test_other_service_tree_overlap_blocks_boundary_expansion(source_conflict):
    snap,bundle,digest=source_conflict
    other=deepcopy(snap['objects'][3]);other.update(id='other',code='OTHER',geometry=mapping(box(11.5,0,20,10)));other['properties']['CODE']='OTHER'
    snap['objects'].append(other)
    with pytest.raises(ValueError,match='overlaps another PM'):
        boundary_proposal(snap,'imb',bundle,digest)


def test_source_binding_and_missing_parent_refuse_revision(source_conflict):
    snap,bundle,digest=source_conflict
    with pytest.raises(ValueError,match='different drawing'):
        explain_service_zone(snap,'imb',bundle,'a'*64)
    snap['objects']=[r for r in snap['objects'] if r['role']!='ZNRO']
    with pytest.raises(ValueError,match='unique source-bound ZNRO'):
        boundary_proposal(snap,'imb',bundle,digest)
