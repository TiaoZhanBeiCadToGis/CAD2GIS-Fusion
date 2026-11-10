"""Service outlines follow complete explicitly owned assets, with empty land left out."""
from copy import deepcopy

import pytest
from shapely.geometry import Point,LineString,Polygon,MultiPolygon,box,mapping,shape
from shapely.ops import unary_union

from test_design_metric_context import engine

CRS='EPSG:32748'


def fixture(engine,aliases=False):
    schema=engine('eight_layer_output').load_schema()
    layers={key:[]for key in schema}
    def row(layer,code,geometry,**values):
        props=dict.fromkeys(schema[layer]);props.update(CODE=code,**values)
        result=dict(properties=props,geometry=mapping(geometry));layers[layer].append(result);return result
    def point(x,y):return Point(500000+x,9000000+y)
    def line(*xy):return LineString([point(*p)for p in xy])
    boundary=box(500000,9000000,500100,9000100)
    rows=[];models={};relationships=[];paths={};links=[]
    for i,x in [(1,20),(2,80)]:
        source='IMB'+str(i);delivered='DELIVERED'+str(i)if aliases else source
        source_pbo='SOURCE_PBO'+str(i);pbo='PBO'+str(i)
        row('SITE','PM'+str(i),point(x,20),TYPE='PM')
        row('IMB',delivered,point(x,60),NB_LOC_TOT=i+5,REF_PM='PM'+str(i))
        row('BOITE',pbo,point(x,60),TYPE='PBO',REF_PM='PM'+str(i),CODE_PTC='PBOPT'+str(i))
        row('PTECH','PBOPT'+str(i),point(x,60),TYPE='IMMEUBLE')
        row('PTECH','ROOTPT'+str(i),point(x,20),TYPE='CHAMBRE')
        footprint=box(500000+x-10,9000050,500000+x+10,9000090)
        if i==1:
            hole=box(500018,9000068,500022,9000072)
            footprint=MultiPolygon([Polygon(footprint.exterior.coords,[hole.exterior.coords]),box(500035,9000070,500040,9000075)])
        rows.append(dict(properties=dict(CODE=source),geometry=mapping(footprint)))
        models[source]=dict(pm_code='PM'+str(i),units=i+5,source_pbo_codes=[source_pbo])
        relationships.append(dict(premise_code=delivered,pbo_code=pbo,source_pbo_code=source_pbo,allocated_units=i+5))
    row('PTECH','SA',point(20,40),TYPE='CHAMBRE');row('PTECH','SB',point(80,40),TYPE='CHAMBRE')
    for code,geometry,a,b in [('I1',line((20,20),(20,40)),'ROOTPT1','SA'),
        ('I2',line((80,20),(80,40)),'ROOTPT2','SB'),('SHARED',line((20,40),(80,40)),'SA','SB'),
        ('END1',line((80,40),(20,60)),'SB','PBOPT1'),('END2',line((20,40),(80,60)),'SA','PBOPT2')]:
        row('INFRASTRUCTURE',code,geometry,TYPE='SOUTERRAIN',ORIGINE=a,EXTREMITE=b)
    for i,geometry,carriers in [(1,line((20,20),(20,40),(80,40),(20,60)),['I1','SHARED','END1']),
        (2,line((80,20),(80,40),(20,40),(80,60)),['I2','SHARED','END2'])]:
        code='C'+str(i);row('CABLE',code,geometry,TYPE_CABLE='DISTRIBUTION',REF_PM='PM'+str(i),ORIGINE='PM'+str(i),EXTREMITE='PBO'+str(i),CODE_INFRA=carriers[0])
        paths[code]=carriers
        links.extend(dict(cable_code=code,infrastructure_code=carrier,order=j)for j,carrier in enumerate(carriers))
    row('SITE','SOURCE_NRO',point(150,150),TYPE='NRO')
    row('ZNRO','SOURCE_ZNRO',MultiPolygon([boundary,box(500140,9000140,500160,9000160)]),REF_NRO='SOURCE_NRO')
    package=dict(crs=CRS,layers=layers,relationships=dict(premise_pbo=relationships,cable_infrastructure=links),
        association_expectations=dict(cable_paths=paths),_input_buildings=models,
        design_scope=dict(kind='PROJECT_DISTRIBUTION',source_znro=deepcopy(layers['ZNRO']),boundary_geometry=mapping(boundary),boundary_crs=CRS),
        field_evidence=[],absence_reasons={})
    if aliases:package['source_imb_code_aliases']=dict(source_to_design={'IMB1':'DELIVERED1','IMB2':'DELIVERED2'},geometry_changed=False)
    options=dict(surface_crs=CRS,boundary_geometry=mapping(boundary),boundary_crs=CRS,source_refs=['FROZEN_SURVEY'],metric_crs=CRS)
    return package,rows,options


def api(engine):return engine('owned_asset_service_zones')


@pytest.mark.parametrize('aliases',[False,True])
def test_whole_buildings_full_lines_and_only_named_cartographic_margin_are_preserved(engine,aliases):
    package,rows,options=fixture(engine,aliases);before=deepcopy(package)
    output,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
    assert package==before and len(output['layers']['ZPM'])==2
    assert audit['policy']=='OWNED_ASSET_FOOTPRINT' and audit['status']=='PASS'
    assert audit['route_permission_created']is False and audit['full_project_scope_covered']is False
    zones={row['properties']['REF_SRO']:shape(row['geometry'])for row in output['layers']['ZPM']}
    assert zones['PM1'].covers(shape(rows[0]['geometry']))
    assert not zones['PM1'].covers(Point(500020,9000070))
    assert not unary_union(list(zones.values())).covers(Point(500050,9000098))
    for layer in ('CABLE','INFRASTRUCTURE'):
        for row in package['layers'][layer]:
            for pm in next(a['pm_codes']for a in audit['owned_assets']if a['layer']==layer and a['code']==row['properties']['CODE']):
                assert zones[pm].covers(shape(row['geometry']))
    assert output['layers']['SITE']==before['layers']['SITE'] and output['layers']['ZNRO']==before['layers']['ZNRO']
    assert [r['properties']['NB_PRISES']for r in output['layers']['ZPM']]==[6,7]
    assert api(engine).validate_owned_asset_service_zones(output,rows,**options)['status']=='PASS'
    assert api(engine).validate_owned_asset_service_zones(output)['status']=='PASS'


def test_shared_carrier_and_supports_keep_both_explicit_owners_and_report_overlap(engine):
    package,rows,options=fixture(engine)
    output,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
    shared={(r['layer'],r['code']):r['pm_codes']for r in audit['shared_assets']}
    assert shared['INFRASTRUCTURE','SHARED']==['PM1','PM2']
    assert shared['PTECH','SA']==['PM1','PM2'] and shared['PTECH','SB']==['PM1','PM2']
    assert audit['overlaps'][0]['shared_asset_overlap_area_m2']>100
    assert audit['overlaps'][0]['cartographic_margin_overlap_area_m2']>=0
    assert audit['overlap_implies_duplicate_service_ownership']is False


@pytest.mark.parametrize('defect,expected',[('unknown_carrier','CARRIER_REFERENCE'),('missing_path','CARRIER_PATH_REQUIRED'),
    ('contradictory_links','CARRIER_RELATIONSHIP_CONFLICT'),('unknown_support','SUPPORT_REFERENCE'),
    ('wrong_owner','FROZEN_OWNERSHIP_CHANGED'),('missing_building','BUILDING_COVERAGE'),
    ('wrong_source_pbo','SOURCE_PBO_BINDING'),('unowned_infrastructure','INFRASTRUCTURE_OWNER_REQUIRED')])
def test_unknown_or_contradictory_ownership_relationships_fail_without_spatial_guessing(engine,defect,expected):
    package,rows,options=fixture(engine)
    if defect=='unknown_carrier':package['association_expectations']['cable_paths']['C1'][0]='UNKNOWN'
    if defect=='missing_path':
        package['association_expectations']['cable_paths'].pop('C1');package['relationships']['cable_infrastructure']=[r for r in package['relationships']['cable_infrastructure']if r['cable_code']!='C1']
    if defect=='contradictory_links':package['relationships']['cable_infrastructure'][0]['infrastructure_code']='I2'
    if defect=='unknown_support':package['layers']['BOITE'][0]['properties']['CODE_PTC']='UNKNOWN'
    if defect=='wrong_owner':package['_input_buildings']['IMB1']['pm_code']='PM2'
    if defect=='missing_building':rows.pop()
    if defect=='wrong_source_pbo':package['relationships']['premise_pbo'][0]['source_pbo_code']='NOT_SOURCE'
    if defect=='unowned_infrastructure':
        extra=deepcopy(package['layers']['INFRASTRUCTURE'][0]);extra['properties']['CODE']='UNRELATED';package['layers']['INFRASTRUCTURE'].append(extra)
    with pytest.raises(ValueError,match=expected):api(engine).build_owned_asset_service_zones(package,rows,**options)


@pytest.mark.parametrize('defect,expected',[('drop_island','ENVELOPE_CHANGED'),('fill_hole','ENVELOPE_CHANGED'),
    ('add_land','ENVELOPE_CHANGED'),('demand','DEMAND_CONSERVATION'),('source_nro','SOURCE_ZNRO_CHANGED'),
    ('external_surface','FROZEN_INPUT_CHANGED')])
def test_validator_recomputes_full_asset_envelope_and_external_frozen_inputs(engine,defect,expected):
    package,rows,options=fixture(engine);output,_=api(engine).build_owned_asset_service_zones(package,rows,**options)
    zone=shape(output['layers']['ZPM'][0]['geometry'])
    if defect=='drop_island':
        island=box(500035,9000070,500040,9000075);output['layers']['ZPM'][0]['geometry']=mapping(zone.difference(island))
    if defect=='fill_hole':output['layers']['ZPM'][0]['geometry']=mapping(zone.union(box(500018,9000068,500022,9000072)))
    if defect=='add_land':output['layers']['ZPM'][0]['geometry']=mapping(zone.union(box(500045,9000095,500050,9000100)))
    if defect=='demand':output['layers']['ZPM'][0]['properties']['NB_PRISES']+=1
    if defect=='source_nro':output['layers']['ZNRO'][0]['properties']['REF_NRO']='WRONG'
    if defect=='external_surface':rows[0]['geometry']=mapping(box(500010,9000050,500030,9000090))
    with pytest.raises(ValueError,match=expected):api(engine).validate_owned_asset_service_zones(output,rows,**options)


def test_transport_background_is_excluded_and_boundary_holes_clip_only_margin(engine):
    package,rows,options=fixture(engine)
    outside=deepcopy(package['layers']['CABLE'][0]);outside['properties'].update(CODE='UPSTREAM',TYPE_CABLE='TRANSPORT',REF_PM=None)
    outside['geometry']=mapping(LineString([(500150,9000150),(500160,9000160)]));package['layers']['CABLE'].append(outside)
    hole=box(500001,9000001,500005,9000005);boundary=Polygon(shape(options['boundary_geometry']).exterior.coords,[hole.exterior.coords])
    options['boundary_geometry']=mapping(boundary);package['design_scope']['boundary_geometry']=mapping(boundary)
    output,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
    assert not any(a['code']=='UPSTREAM'for a in audit['owned_assets'])
    assert not any(shape(r['geometry']).intersects(hole)for r in output['layers']['ZPM'])


def test_whole_asset_outside_research_boundary_blocks_instead_of_being_clipped_away(engine):
    package,rows,options=fixture(engine)
    rows[0]['geometry']=mapping(MultiPolygon([shape(rows[0]['geometry']).geoms[0],box(500110,9000070,500115,9000075)]))
    with pytest.raises(ValueError,match='ASSET_OUTSIDE_BOUNDARY'):
        api(engine).build_owned_asset_service_zones(package,rows,**options)


@pytest.mark.parametrize('primary',['SHARED','NOT_IN_PATH'])
def test_single_carrier_field_may_name_any_explicit_path_segment_but_not_an_unrelated_one(engine,primary):
    package,rows,options=fixture(engine);package['layers']['CABLE'][0]['properties']['CODE_INFRA']=primary
    if primary=='NOT_IN_PATH':
        with pytest.raises(ValueError,match='CARRIER_RELATIONSHIP_CONFLICT'):
            api(engine).build_owned_asset_service_zones(package,rows,**options)
    else:
        _,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
        assert audit['status']=='PASS'


def test_upstream_transport_box_with_a_reference_pm_is_not_an_owned_downstream_asset(engine):
    package,rows,options=fixture(engine)
    source=deepcopy(package['layers']['BOITE'][0]);source['properties'].update(CODE='UP_BOX',TYPE='BPE',TYPE_STRUCTURE='TRANSPORT')
    source['geometry']=mapping(Point(500150,9000150));package['layers']['BOITE'].append(source)
    _,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
    assert not any(row['code']=='UP_BOX'for row in audit['owned_assets'])


def test_unbound_extra_pbo_is_rejected_even_with_an_existing_pm_and_support(engine):
    package,rows,options=fixture(engine)
    extra=deepcopy(package['layers']['BOITE'][0]);extra['properties']['CODE']='EXTRA';package['layers']['BOITE'].append(extra)
    with pytest.raises(ValueError,match='SOURCE_PBO_BINDING'):
        api(engine).build_owned_asset_service_zones(package,rows,**options)


@pytest.mark.parametrize('outside_m',[1e-9,1e-4])
def test_only_crs_identity_roundoff_can_cross_the_research_boundary(engine,outside_m):
    package,rows,options=fixture(engine)
    rows[0]['geometry']=mapping(MultiPolygon([shape(rows[0]['geometry']).geoms[0],box(500035,9000090,500040,9000100+outside_m)]))
    if outside_m>1e-7:
        with pytest.raises(ValueError,match='ASSET_OUTSIDE_BOUNDARY'):
            api(engine).build_owned_asset_service_zones(package,rows,**options)
    else:
        _,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
        assert audit['status']=='PASS'


def test_real_source_building_thin_spur_survives_overlay_at_large_utm_coordinates(engine):
    # Frozen Plan BAT-0036 has a valid 3.49 m spur only nanometres wide.
    # Its tiny area must not be treated as permission to drop its distant tip.
    geometry=Polygon([(543997.862307304,3676154.4537116885),(544008.0738689229,3676168.5087204804),
        (544006.0209656616,3676165.683141547),(544022.6749754273,3676153.5832951902),
        (544014.5973881015,3676142.4654500335),(543997.9433783357,3676154.56529639)])
    schema=engine('eight_layer_output').load_schema();layers={layer:[]for layer in schema}
    def row(layer,code,geom,**values):
        p=dict.fromkeys(schema[layer]);p.update(CODE=code,**values);layers[layer].append(dict(properties=p,geometry=mapping(geom)))
    center=geometry.representative_point()
    row('SITE','PM',Point(544006.0209656616,3676165.683141547),TYPE='PM')
    row('IMB','IMB',center,NB_LOC_TOT=1,REF_PM='PM')
    row('BOITE','PBO',center,TYPE='PBO',REF_PM='PM',CODE_PTC='PT');row('PTECH','PT',center)
    boundary=box(543980,3676120,544040,3676190)
    package=dict(crs='EPSG:32629',layers=layers,relationships=dict(premise_pbo=[dict(premise_code='IMB',pbo_code='PBO',allocated_units=1)]),
        _input_buildings={'IMB':dict(pm_code='PM',units=1,source_pbo_codes=['PBO'])},
        design_scope=dict(kind='PROJECT_DISTRIBUTION',source_znro=[],boundary_geometry=mapping(boundary),boundary_crs='EPSG:32629'))
    output,audit=api(engine).build_owned_asset_service_zones(package,[dict(properties=dict(CODE='IMB'),geometry=mapping(geometry))],
        surface_crs='EPSG:32629',boundary_geometry=mapping(boundary),boundary_crs='EPSG:32629',source_refs=['FROZEN_BAT_0036'],metric_crs='EPSG:32629')
    assert audit['status']=='PASS'
    zone=shape(output['layers']['ZPM'][0]['geometry'])
    assert zone.distance(Point(544008.0738689229,3676168.5087204804))<=1e-7


@pytest.mark.parametrize('x',[69.5,70.5])
def test_cartographic_margin_stops_at_foreign_building_but_never_hides_a_real_asset_crossing(engine,x):
    package,rows,options=fixture(engine)
    point=Point(500000+x,9000080)
    support=deepcopy(package['layers']['PTECH'][0]);support['properties']['CODE']='NEAR_PT';support['geometry']=mapping(point)
    package['layers']['PTECH'].append(support)
    optical=deepcopy(package['layers']['BOITE'][0]);optical['properties'].update(CODE='NEAR_BPE',TYPE='BPE',CODE_PTC='NEAR_PT')
    optical['geometry']=mapping(point);package['layers']['BOITE'].append(optical)
    if x>70:
        with pytest.raises(ValueError,match='ASSET_COVERAGE'):
            api(engine).build_owned_asset_service_zones(package,rows,**options)
    else:
        output,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
        zone=shape(next(r for r in output['layers']['ZPM']if r['properties']['REF_SRO']=='PM1')['geometry'])
        assert zone.intersection(shape(rows[1]['geometry'])).area<1e-8
        assert zone.covers(point)
        assert audit['foreign_building_margin_clipped']is True
        assert audit['foreign_building_margin_clipped_area_m2']['PM1']>0


def test_building_outer_margin_is_display_only_and_keeps_original_courtyard_hole(engine):
    package,rows,options=fixture(engine);before=deepcopy(rows)
    output,audit=api(engine).build_owned_asset_service_zones(package,rows,**options)
    zone=shape(next(row for row in output['layers']['ZPM']if row['properties']['REF_SRO']=='PM1')['geometry'])
    assert zone.covers(Point(500009.5,9000085))
    assert not zone.covers(Point(500020,9000070))
    assert rows==before and audit['building_source_geometry_modified']is False
    assert audit['construction_boundary_created']is False


def test_scope_coverage_report_is_measured_even_when_assets_happen_to_cover_all_land(engine):
    from test_generic_service_zones import project
    package,boundary=project(engine);package['layers']['CABLE']=[]
    schema=engine('eight_layer_output').load_schema();props=dict.fromkeys(schema['PTECH']);props['CODE']='SUPPORT'
    package['layers']['PTECH']=[dict(properties=props,geometry=deepcopy(package['layers']['BOITE'][0]['geometry']))]
    package['layers']['BOITE'][0]['properties']['CODE_PTC']='SUPPORT'
    package['_input_buildings']={'IMB1':dict(pm_code='PM1',units=12,source_pbo_codes=['PBO1'])}
    _,audit=api(engine).build_owned_asset_service_zones(package,[dict(properties=dict(CODE='IMB1'),geometry=mapping(boundary))],
        surface_crs=package['crs'],boundary_geometry=mapping(boundary),boundary_crs=package['crs'],source_refs=['SCOPE'],metric_crs=package['crs'])
    assert audit['full_project_scope_covered']is True
    assert audit['unassigned_area_m2']==0
