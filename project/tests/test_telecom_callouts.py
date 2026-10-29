import json
import ezdxf
import pytest
from shapely.geometry import LineString, Point
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.telecom_callouts import enrich_telecom_callouts


def scene():
    ps = [CADPrimitive('symbol', 'INSERT', 'FIBER OPTIC CLOSURE', Point(10, 0),
                       block_attrs={'symbol_bounds': [9,-1,11,1]}),
          CADPrimitive('frame', 'LWPOLYLINE', 'FDT-Info', LineString([(0,20),(30,20),(30,10),(0,10)])),
          CADPrimitive('leader', 'LINE', 'FDT-Info', LineString([(10,1),(10,10)])),
          CADPrimitive('table', 'INSERT', 'TEXT INFO', Point(0,32), block_attrs={
              'symbol_bounds': [0,22,30,32], 'att_ID':'Slack Cable 24C.A-01',
              'att_PLACE':'EXT.P001','att_SLACK':'20','att_IDENTITY2':'TO FDT ABC.011 & ABC.012',
              'att_COORDINAT':'5.4, 95.3'})]
    a = [CADPrimitive('name','TEXT','a',Point(10,3),text_content='IJY - ABC - 48C'),
         CADPrimitive('splice','MTEXT','a',Point(1,15),text_content='Splice Configuration :\nT1:01/24c ~ Splitter 1'),
         CADPrimitive('ids','MTEXT','a',Point(1,19),text_content='FDT ID ABC.011 & ABC.012'),
         CADPrimitive('distance','TEXT','a',Point(1,17),text_content='Distance from Closure: 1433 m')]
    f = GISFeature('symbol','BOITE','4103011',geometry=Point(10,0),fixed_props={'TYPE':'BPE'})
    return [f], ps, a


def test_frame_leader_recovers_fields_without_creating_assets_or_moving_geometry():
    fs, ps, a = scene(); original = fs[0].geometry.wkb
    stats = enrich_telecom_callouts(fs, ps, a); p = fs[0].fixed_props
    assert len(fs)==1 and fs[0].geometry.wkb==original
    assert p['CODE']=='IJY-ABC-48C' and p['CAPACITE']==48
    assert p['SOURCE_DEVICE_LABEL']=='IJY - ABC - 48C'
    assert p['SLACK_M']==20 and p['CALLOUT_DISTANCE_M']==1433
    assert 'LONGUEUR' not in p
    assert json.loads(p['DESTINATION_IDS_JSON'])==['ABC.011','ABC.012']
    assert 'T1:01/24c' in p['SPLICE_CONFIGURATION']
    assert stats['frames'][0]['leader']=='leader'
    evidence=json.loads(p['FIELD_EVIDENCE_JSON'])
    assert all(e['evidence_level']=='SOURCE_STRICT' and e['source_refs'] for e in evidence)


@pytest.mark.parametrize('case',['wrong_leader','two_closures','wrong_table_ids','distant_table'])
def test_ambiguous_or_detached_callouts_do_not_leak_attributes(case):
    fs,ps,a=scene()
    if case=='wrong_leader': ps[2].geometry=LineString([(15,1),(10,10)])
    if case=='two_closures':
        fs.append(GISFeature('second','BOITE','4103011',geometry=Point(10,1),fixed_props={'TYPE':'BPE'}))
    if case=='wrong_table_ids':ps[3].block_attrs['att_IDENTITY2']='ABC.999'
    if case=='distant_table':ps[3].block_attrs['symbol_bounds']=[0,40,30,50]
    enrich_telecom_callouts(fs,ps,a)
    assert 'SLACK_M' not in fs[0].fixed_props
    if case in ('wrong_leader','two_closures'):
        assert 'SPLICE_CONFIGURATION' not in fs[0].fixed_props


def test_existing_business_value_is_preserved():
    fs,ps,a=scene();fs[0].fixed_props['CODE']='CONFIRMED'
    enrich_telecom_callouts(fs,ps,a)
    assert fs[0].fixed_props['CODE']=='CONFIRMED'


def test_type_only_label_and_repeated_name_are_not_unique_business_codes():
    fs,ps,a=scene();a[0].text_content='Closure 48C'
    enrich_telecom_callouts(fs,ps,a)
    assert not fs[0].fixed_props.get('CODE') and fs[0].fixed_props['CAPACITE']==48
    fs,ps,a=scene()
    a.append(CADPrimitive('duplicate','TEXT','a',Point(1000,1000),text_content=a[0].text_content))
    enrich_telecom_callouts(fs,ps,a)
    assert not fs[0].fixed_props.get('CODE')


def test_normalizer_retains_proven_closure_name_and_exact_endpoint_contact():
    from cad2gis.network_postprocessor import normalize_telecom_identifiers
    from cad2gis.source_walk_delivery import split_source_walks
    fs, ps, a = scene()
    wire=CADPrimitive('wire','LWPOLYLINE','FO 24 CORE',LineString([(10,1),(60,1)]))
    ps.append(wire)
    fs.append(GISFeature('wire','CABLE','4203011',geometry=wire.geometry,layer=wire.layer,
                         fixed_props={'CAPACITE':24,'CAPACITY_SOURCE':'EXPLICIT_LAYER_OR_OBJECT_TEXT'}))
    enrich_telecom_callouts(fs,ps,a)
    normalize_telecom_identifiers(fs,a,region_code='')
    assert fs[0].fixed_props['CODE']=='IJY-ABC-48C'
    from cad2gis.project_profile import _existing_code
    assert _existing_code(fs[0])=='IJY-ABC-48C'
    assert fs[0].geometry.equals(Point(10,1))
    assert fs[0].fixed_props['SOURCE_DEVICE_POINT_WKT']=='POINT (10 0)'
    split_source_walks(fs,source_primitives=ps)
    cable=next(f for f in fs if f.standard_code=='4203011')
    assert cable.fixed_props['ORIGINE']=='IJY-ABC-48C'
    assert cable.geometry.equals(wire.geometry)


def test_duplicate_source_attribute_tags_survive_parser(tmp_path):
    from cad2gis.input_parser import parse_cad
    doc=ezdxf.new();block=doc.blocks.new('FDT-Info');block.add_line((0,0),(1,1))
    insert=doc.modelspace().add_blockref('FDT-Info',(0,0))
    insert.add_attrib('FAT_SEQUENCE','ABC.011');insert.add_attrib('FAT_SEQUENCE','BNA.100.0402')
    path=tmp_path/'duplicates.dxf';doc.saveas(path)
    ps,_=parse_cad(str(path))
    owner=next(p for p in ps if p.entity_type=='INSERT')
    rows=owner.block_attrs['attribute_occurrences']
    assert [r['value'] for r in rows]==['ABC.011','BNA.100.0402']
    assert len({r['handle'] for r in rows})==2
