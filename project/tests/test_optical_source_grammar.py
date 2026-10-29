import copy
import pytest
from shapely.geometry import Point, LineString, box
from shapely.ops import unary_union

from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.optical_source_grammar import bind_optical_source_grammar
from cad2gis.legend_swatch_layout import swatch_panel_regions
from cad2gis.source_walk_delivery import split_source_walks
from cad2gis.field_evidence import evidence_for


def test_explicit_36_core_layer_is_not_limited_to_a_standard_capacity_list():
    from cad2gis.drawing_semantics import parse_cable_specification
    spec=parse_cable_specification('FO 36 CORE LINE A - FDT 2')
    assert spec.capacity==36 and spec.tube_count is None


def primitive(handle, layer, geometry, text=None):
    return CADPrimitive(handle, 'TEXT' if text else 'INSERT' if geometry.geom_type == 'Point' else 'LWPOLYLINE',
                        layer, geometry, text_content=text)


@pytest.mark.parametrize('layer', ['FO 24 CORE', 'FO 36 CORE LINE Z - FDT 7', 'fo 288 core line D12 - FDT 22'])
def test_optical_selectors_do_not_need_homepass_or_country(layer):
    ps = [primitive('route',layer,LineString([(0,0),(20,10)])),
          primitive('root','FDT',Point(0,0)), primitive('pole','NEW POLE 7M',Point(20,10))]
    raw = {};trace=bind_optical_source_grammar(raw,ps)
    assert trace['status']=='BOUND_SOURCE_SELECTORS'
    assert raw['capabilities']['rooted_optical_network']['source_layers']==[layer]
    assert 'homepass_area_service' not in raw['capabilities']
    assert not raw.get('source_epsg')
    assert raw['telecom_delivery']['cable_delivery']['strategy']=='source_walk_device_contacts'


@pytest.mark.parametrize('layer', ['FO 24 CORE TEXT','FO 24 CORE DETAIL','FO 24','SLING WIRE','POWER 24 CORE'])
def test_unproven_layer_vocabulary_cannot_authorize_optical(layer):
    raw={};ps=[primitive('r',layer,LineString([(0,0),(20,0)])),primitive('s','FDT',Point(0,0)),primitive('p','NEW POLE',Point(20,0))]
    assert bind_optical_source_grammar(raw,ps)['status']=='INSUFFICIENT_EVIDENCE'
    assert not raw


def swatches(scale=1):
    ps=[];a=[]
    for i,n in enumerate([12,24,36,48,72,96]):
        ps.append(primitive(str(i),f'FO {n} CORE',LineString([(0,i*2*scale),(10*scale,i*2*scale)])))
        a.append(primitive('t'+str(i),'0',Point(12*scale,i*2*scale),f'{n} CORE'))
    a.append(primitive('title','0',Point(-5*scale,20*scale),'LEGEND'))
    return ps,a


@pytest.mark.parametrize('scale',[.01,1,1000])
def test_labelled_swatch_panel_is_scale_independent(scale):
    p,a=swatches(scale)
    result=swatch_panel_regions(p,a)
    assert len(result)==1 and result[0].symbol_count==6
    assert swatch_panel_regions(p,a[:-1])==[]


def test_swatch_panel_never_eats_a_physical_optical_path():
    p,a=swatches()
    p.append(primitive('road','FO 24 CORE LINE A - FDT 1',LineString([(1,1),(2,2),(15,3)])))
    assert swatch_panel_regions(p,a)==[]


def feature(handle,code,g,props=None):
    return GISFeature(handle,'test',code,geometry=g,fixed_props=props or {})


def test_pole_id_grammar_is_not_restricted_to_fat_numeric_prefixes():
    import json
    from cad2gis.network_postprocessor import normalize_telecom_identifiers
    pole=feature('P','4104011',Point(0,0),{'SOURCE_LAYER':'NEW POLE 7m'})
    pole.block_attrs_json=json.dumps({'symbol_bounds':[-1,-1,1,1]})
    annotation=primitive('T','POLE ID',Point(-7,0),'MR.KLDYA.P049')
    normalize_telecom_identifiers([pole],[annotation],'',identifier_settings={'typed_layer_source_labels':True,'source_pole_semantics':True,'generate_standard_codes':False})
    assert pole.fixed_props['CODE']=='MR.KLDYA.P049'
    assert pole.fixed_props['LABEL_SOURCE_HANDLE']=='T'


@pytest.mark.parametrize('kind',['competing_pole','duplicate_code','placeholder','wrong_layer'])
def test_pole_label_needs_unique_typed_source_evidence(kind):
    import json
    from cad2gis.network_postprocessor import normalize_telecom_identifiers
    pole=feature('P','4104011',Point(0,0),{'SOURCE_LAYER':'NEW POLE 7m'})
    pole.block_attrs_json=json.dumps({'symbol_bounds':[-1,-1,1,1]})
    ps=[pole];annotations=[primitive('T','POLE ID',Point(-7,0),'MR.KLDYA.P049')]
    if kind=='competing_pole':
        other=feature('Q','4104011',Point(-2,0),{'SOURCE_LAYER':'NEW POLE 7m'});other.block_attrs_json=pole.block_attrs_json;ps.append(other)
    if kind=='duplicate_code':annotations.append(primitive('U','POLE ID',Point(100,0),'MR.KLDYA.P049'))
    if kind=='placeholder':annotations[0].text_content='MR.XXX.P049'
    if kind=='wrong_layer':annotations[0].layer='FAT'
    normalize_telecom_identifiers(ps,annotations,'',identifier_settings={'typed_layer_source_labels':True,'source_pole_semantics':True,'generate_standard_codes':False})
    assert not pole.fixed_props.get('CODE')


def test_split_retains_exact_walk_and_strict_device_endpoints():
    walk=LineString([(0,0),(5,2),(10,0),(15,2),(20,0)])
    fs=[feature('r','4203011',walk,{'CODE':'wrong-nearby-house','CAPACITE':36}),
        feature('s','4102011',Point(0,0)),feature('b','4103011',Point(10,0)),feature('e','4103011',Point(20,0))]
    report=split_source_walks(fs)
    routes=[f for f in fs if f.standard_code=='4203011']
    assert report['segments']==2
    assert unary_union([f.geometry for f in routes]).equals(walk)
    assert sum(f.geometry.length for f in routes)==pytest.approx(walk.length)
    assert [f.fixed_props['ORIGINE'] for f in routes]==['HANDLE:s','HANDLE:b']
    assert [f.fixed_props['EXTREMITE'] for f in routes]==['HANDLE:b','HANDLE:e']
    assert all('CODE' not in f.fixed_props and f.instance_id is None for f in routes)
    assert evidence_for(routes[0],'ORIGINE').evidence_level=='TOPOLOGY_STRICT'


def test_overlapping_returns_do_not_invent_a_branch_or_drop_source_geometry():
    walk=LineString([(0,0),(10,0),(0,0),(0,10)])
    fs=[feature('r','4203011',walk),feature('b','4103011',Point(5,0))]
    assert split_source_walks(fs)['ambiguous_routes']==1
    assert fs[0].geometry.equals_exact(walk,0)
    assert fs[0].handle=='r'


def test_interior_site_requires_unique_source_footprint_contact():
    fs=[feature('r','4203011',LineString([(0,0),(20,0)])),
        feature('s','4102011',Point(10,1),{'SOURCE_FOOTPRINT_WKT':box(9,-2,11,2).wkt})]
    ambiguous=copy.deepcopy(fs);ambiguous.append(feature('other','4203011',LineString([(0,1),(20,1)])))
    assert split_source_walks(ambiguous)['interior_sites_from_footprint']==0
    assert split_source_walks(fs)['interior_sites_from_footprint']==1
    site=next(f for f in fs if f.handle=='s')
    assert site.geometry.equals(Point(10,0))
    assert site.fixed_props['ORIGINAL_SITE_POINT_WKT']=='POINT (10 1)'


def test_logical_site_connection_keeps_entire_original_first_span():
    original=primitive('r','FO 24 CORE',LineString([(0,0),(100,0),(110,10)]))
    moved=feature('r','4203011',LineString([(2,3),(100,0),(110,10)]),{'ORIGINE':'HANDLE:s'})
    fs=[moved,feature('s','4102011',Point(2,3))]
    split_source_walks(fs,source_primitives=[original])
    route=next(f for f in fs if f.standard_code=='4203011')
    assert list(route.geometry.coords)[:3]==[(2,3),(0,0),(100,0)]
    assert route.geometry.covers(original.geometry)
    assert route.fixed_props['SOURCE_RAW_WKT']==original.geometry.wkt


def test_typed_device_label_does_not_use_a_nearby_pole_id():
    from cad2gis.network_postprocessor import normalize_telecom_identifiers
    fs=[feature('root','4103011',Point(0,0),{'TYPE':'FDT'}),
        feature('fat','4103011',Point(50,0),{'TYPE':'FAT'})]
    labels=[primitive('a','FDT',Point(1,1),'ABCD.007'),
            primitive('b','FAT',Point(51,1),'ABCD.007.Z02'),
            primitive('p','POLE ID',Point(50,0),'P001')]
    normalize_telecom_identifiers(fs,labels,'',identifier_settings={
        'typed_layer_source_labels':True,'generate_standard_codes':False,
        'source_asset_pattern':r'\b[A-Z][A-Z0-9]{1,15}(?:[-.]\d+)+(?:[.][A-Z]\d+)?\b'})
    assert [f.fixed_props['CODE'] for f in fs]==['ABCD.007','ABCD.007.Z02']


def test_unnamed_device_preserves_prior_topology_attachment_without_bending_source():
    original=primitive('r','FO 24 CORE',LineString([(0,0),(100,0)]))
    moved=feature('r','4203011',LineString([(0,-2),(100,0)]))
    fs=[moved,feature('closure','4103011',Point(0,-2))]
    split_source_walks(fs,source_primitives=[original])
    route=next(f for f in fs if f.standard_code=='4203011')
    assert list(route.geometry.coords)==[(0,-2),(0,0),(100,0)]
    assert route.fixed_props['ORIGINE']=='HANDLE:closure'
    assert 'CODE' not in fs[-1].fixed_props
    assert 'PRESERVE_PRIOR_TOPOLOGY_ATTACHMENT' in route.fixed_props['SOURCE_ENDPOINT_CONNECTORS_JSON']


def test_ambiguous_unnamed_devices_cannot_authorize_a_connector():
    original=primitive('r','FO 24 CORE',LineString([(0,0),(100,0)]))
    fs=[feature('r','4203011',LineString([(0,-2),(100,0)])),
        feature('a','4103011',Point(0,-2)),feature('b','4103011',Point(0,-2))]
    split_source_walks(fs,source_primitives=[original])
    route=next(f for f in fs if f.standard_code=='4203011')
    assert route.geometry.equals_exact(original.geometry,0)
    assert 'ORIGINE' not in route.fixed_props


def test_reviewed_source_does_not_inherit_unreviewed_walk_or_identity_defaults():
    raw={'reviewed_drawing_match':{'match':'exact_source_sha256'},
         'telecom_delivery':{'cable_delivery':{'strategy':'multi_root_downstream_code'}}}
    before=copy.deepcopy(raw)
    ps=[primitive('r','FO 24 CORE',LineString([(0,0),(20,0)])),primitive('s','FDT',Point(0,0)),primitive('p','NEW POLE',Point(20,0))]
    assert bind_optical_source_grammar(raw,ps)['status']=='REVIEWED_SOURCE_RULES_PRESERVED'
    assert raw==before


def test_vendor_title_namespace_does_not_hide_confirmed_physical_symbol():
    from cad2gis.config import AppConfig
    from cad2gis.rule_engine import RuleEngine
    cfg=AppConfig().load()
    ps=[primitive('r','FO 24 CORE',LineString([(0,0),(20,0)])),primitive('s','FDT',Point(0,0)),primitive('p','NEW POLE',Point(20,0)),
        primitive('closure','FIBER OPTIC CLOSURE',Point(20,0))]
    bind_optical_source_grammar(cfg._raw,ps)
    symbol=ps[-1];symbol.block_name='Title Block vendor$Anonymous17';symbol.block_attrs={'drawing_profile':'generic'}
    engine=RuleEngine(cfg)
    assert engine.match(symbol).target_code=='4103011'
    symbol.block_attrs['layout_role']='LEGEND'
    assert engine.match(symbol).match_type=='ignored_layout'
