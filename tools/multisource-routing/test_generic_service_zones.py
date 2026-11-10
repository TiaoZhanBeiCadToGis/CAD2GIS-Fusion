"""Planned multi-PM distribution zones never fabricate source NRO facts."""
from copy import deepcopy

import pytest
from pyproj import Transformer
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box, mapping, shape
from shapely.ops import transform, unary_union

from test_design_metric_context import engine


def project(engine, count=1, geographic=False, source_nros=0):
    schema = engine('eight_layer_output').load_schema()
    def row(layer, code, geom, **values):
        props = dict.fromkeys(schema[layer]); props.update(CODE=code, **values)
        return dict(properties=props, geometry=mapping(geom))
    boundary = box(500000, 9000000, 500100, 9000100)
    layers = {layer: [] for layer in schema}
    relations = []
    for i, x in enumerate(([20] if count == 1 else [20, 80]), 1):
        pm, imb, pbo = f'PM{i}', f'IMB{i}', f'PBO{i}'
        base = 500000+x
        layers['SITE'].append(row('SITE', pm, Point(base, 9000050), TYPE='PM'))
        layers['IMB'].append(row('IMB', imb, Point(base+2, 9000050), NB_LOC_TOT=12))
        layers['BOITE'].append(row('BOITE', pbo, Point(base+1, 9000050), TYPE='PBO', REF_PM=pm))
        layers['CABLE'].append(row('CABLE', f'C{i}', LineString([(base, 9000050), (base+1, 9000050)]),
                                    ORIGINE=pm, EXTREMITE=pbo, REF_PM=pm, TYPE_CABLE='DISTRIBUTION'))
        relations.append(dict(premise_code=imb, pbo_code=pbo, allocated_units=12))
    for i in range(source_nros):
        layers['ZNRO'].append(row('ZNRO', f'SOURCE-NRO-ZONE{i}', boundary, REF_NRO=f'NRO{i}'))
    crs = 'EPSG:32748'
    if geographic:
        tf = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True).transform
        boundary = transform(tf, boundary)
        for rows in layers.values():
            for record in rows:
                record['geometry'] = mapping(transform(tf, shape(record['geometry'])))
        crs = 'EPSG:4326'
    return dict(crs=crs, layers=layers, relationships=dict(premise_pbo=relations),
                design_scope=dict(kind='PROJECT_DISTRIBUTION', source_znro=deepcopy(layers['ZNRO']),
                                  boundary_geometry=mapping(boundary), boundary_crs=crs, source_refs=['DECLARED-BOUNDARY']),
                absence_reasons={}, field_evidence=[]), boundary


def build(engine, package, boundary):
    with engine('design_metric_context').using_metric_crs('EPSG:32748'):
        return engine('design_service_zones').build_service_zones(package, boundary,
            boundary_crs=package['crs'], boundary_basis='USER_REVIEWED_PLANNING_SCOPE', source_refs=['DECLARED-BOUNDARY'])


@pytest.mark.parametrize('count,geographic', [(1, False), (2, False), (2, True)])
def test_project_distribution_no_nro_uses_formal_owners_and_covers_scope(engine, count, geographic):
    package, boundary = project(engine, count, geographic)
    before = deepcopy(package)
    output, audit = build(engine, package, boundary)
    assert package == before
    assert audit['status'] == 'PASS'
    assert audit['basis'] == 'GENERATED_PLANNED_SERVICE_ZONES_NOT_OBSERVED'
    assert len(output['layers']['ZPM']) == count
    assert output['layers']['ZNRO'] == []
    assert output['absence_reasons']['ZNRO']
    assert output['layers']['SITE'] == before['layers']['SITE']
    assert all(r['properties']['REF_NRO'] is None and r['properties']['REF_PLAQUE'] is None for r in output['layers']['ZPM'])
    assert sum(r['properties']['NB_PRISES'] for r in output['layers']['ZPM']) == count*12
    assert unary_union([shape(r['geometry']) for r in output['layers']['ZPM']]).symmetric_difference(boundary).area < 1e-6
    assert engine('design_service_zones').validate_service_zones(output)['status'] == 'PASS'


def test_multiple_source_nro_zones_preserved_and_only_pm_evidenced_references_copied(engine):
    package, boundary = project(engine, count=2, source_nros=2)
    package['layers']['SITE'][0]['properties'].update(REF_NRO='KNOWN-NRO', REF_PLAQUE='KNOWN-PLATE')
    source = deepcopy(package['layers']['ZNRO'])
    # Engine replay may clear delivery zones before rebuilding; scope retains source facts.
    package['layers']['ZNRO'] = []
    output, audit = build(engine, package, boundary)
    assert output['layers']['ZNRO'] == source
    zones = {r['properties']['CODE']: r['properties'] for r in output['layers']['ZPM']}
    assert zones['PM1']['REF_NRO'] == 'KNOWN-NRO'
    assert zones['PM1']['REF_PLAQUE'] == 'KNOWN-PLATE'
    assert zones['PM2']['REF_NRO'] is None
    output['layers']['ZNRO'][0]['properties']['REF_NRO'] = 'FABRICATED'
    with pytest.raises(ValueError, match='SOURCE_ZNRO_CHANGED'):
        engine('design_service_zones').validate_service_zones(output)


@pytest.mark.parametrize('defect,expected', [('demand', 'ALLOCATION_CONSERVATION'),
    ('pm_reference', 'OWNERSHIP_PM_REFERENCE'), ('outside', 'OUTSIDE_BOUNDARY')])
def test_project_zones_fail_closed_on_invalid_formal_inputs(engine, defect, expected):
    package, boundary = project(engine, count=2)
    if defect == 'demand': package['relationships']['premise_pbo'][0]['allocated_units'] = 11
    if defect == 'pm_reference': package['layers']['BOITE'][0]['properties']['REF_PM'] = 'UNKNOWN'
    if defect == 'outside': package['layers']['BOITE'][0]['geometry'] = mapping(Point(499999, 9000050))
    with pytest.raises(ValueError, match=expected):
        build(engine, package, boundary)


def test_service_zone_validator_rejects_overlap_gap_and_fabricated_nro(engine):
    package, boundary = project(engine, count=2)
    output, _ = build(engine, package, boundary)
    for defect in ('overlap', 'gap', 'nro'):
        changed = deepcopy(output)
        if defect == 'overlap': changed['layers']['ZPM'][0]['geometry'] = mapping(boundary)
        if defect == 'gap': changed['layers']['ZPM'][0]['geometry'] = mapping(box(500000, 9000000, 500040, 9000100))
        if defect == 'nro': changed['layers']['ZPM'][0]['properties']['REF_NRO'] = 'INVENTED'
        with pytest.raises(ValueError, match={'overlap':'OVERLAP', 'gap':'COVERAGE', 'nro':'NETWORK_REFERENCE'}[defect]):
            engine('design_service_zones').validate_service_zones(changed)


def interleaved_project(engine):
    package, boundary = project(engine, count=2)
    for i, (x, y) in enumerate(((20, 20), (20, 80))):
        package['layers']['SITE'][i]['geometry'] = mapping(Point(500000+x, 9000000+y))
    for i, (x, y) in enumerate(((80, 80), (80, 20))):
        geom = mapping(Point(500000+x, 9000000+y))
        package['layers']['IMB'][i]['geometry'] = geom
        package['layers']['BOITE'][i]['geometry'] = deepcopy(geom)
    package['layers']['CABLE'] = []
    return package,boundary


@pytest.mark.parametrize('allow_multipart', [None,False,True])
def test_disconnected_formal_ownership_retains_one_multipart_record_per_pm(engine, allow_multipart):
    package,boundary=interleaved_project(engine);before=deepcopy(package)
    options={}if allow_multipart is None else dict(allow_multipart=allow_multipart)
    with engine('design_metric_context').using_metric_crs('EPSG:32748'):
        output,audit=engine('design_service_zones').build_service_zones(package,boundary,
            boundary_crs=package['crs'],boundary_basis='REVIEWED',source_refs=['BOUNDARY'],**options)
    zones={row['properties']['REF_SRO']:shape(row['geometry'])for row in output['layers']['ZPM']}
    assert package==before and len(zones)==2
    assert audit['status']=='PASS'
    assert all(zone.geom_type=='MultiPolygon' and len(zone.geoms)==2 for zone in zones.values())
    assert unary_union(list(zones.values())).equals(boundary)
    assert zones['PM1'].intersection(zones['PM2']).area==0
    assert sum(row['properties']['NB_PRISES']for row in output['layers']['ZPM'])==24
    assert engine('design_service_zones').validate_service_zones(output)['status']=='PASS'


def test_source_multipart_zone_preserves_every_part_hole_and_property_without_repair(engine):
    package, boundary = project(engine, source_nros=1)
    first=box(500000,9000000,500040,9000100)
    hole=box(500005,9000005,500010,9000010)
    geometry = mapping(MultiPolygon([Polygon(first.exterior.coords,[hole.exterior.coords]),box(500060,9000000,500100,9000100)]))
    package['layers']['ZNRO'][0]['geometry'] = geometry
    package['design_scope']['source_znro'][0]['geometry'] = deepcopy(geometry)
    before = deepcopy(package)
    output,audit=build(engine, package, boundary)
    assert package == before
    assert audit['status']=='PASS' and output['layers']['ZNRO']==before['layers']['ZNRO']
    output['layers']['ZNRO'][0]['geometry']=mapping(boundary)
    with pytest.raises(ValueError,match='SOURCE_ZNRO_CHANGED'):
        engine('design_service_zones').validate_service_zones(output)


@pytest.mark.parametrize('count',[1,2])
def test_explicit_multipart_boundary_preserves_uninhabited_island_and_holes(engine,count):
    package,boundary=project(engine,count)
    hole=box(500060,9000060,500070,9000070)
    main=Polygon(boundary.exterior.coords,[hole.exterior.coords])
    island=box(499950,9000020,499960,9000030)
    boundary=MultiPolygon([main,island])
    package['design_scope']['boundary_geometry']=mapping(boundary)
    output,audit=build(engine,package,boundary)
    zones=[shape(row['geometry'])for row in output['layers']['ZPM']]
    assert audit['status']=='PASS' and len(zones)==count
    assert unary_union(zones).equals(boundary)
    assert any(zone.covers(island)for zone in zones)
    assert not any(zone.intersects(hole.representative_point())for zone in zones)
    assert zones[0].geom_type=='MultiPolygon'
    if count==2:assert zones[1].geom_type=='Polygon'


@pytest.mark.parametrize('defect,expected',[('overlap','INTERIOR_OVERLAP'),('gap','SCOPE_COVERAGE'),
    ('ownership','WRONG_PM_MEMBERSHIP'),('demand','DEMAND_CONSERVATION'),('invalid','INVALID_GEOMETRY'),
    ('declared_boundary','EXPLICIT_BOUNDARY_CHANGED')])
def test_multipart_validator_rejects_modified_coverage_ownership_demand_and_invalid_geometry(engine,defect,expected):
    package,boundary=interleaved_project(engine)
    output,_=build(engine,package,boundary)
    rows=output['layers']['ZPM']
    if defect=='overlap':rows[0]['geometry']=mapping(boundary)
    if defect=='gap':
        zone=shape(rows[0]['geometry']);rows[0]['geometry']=mapping(zone.geoms[0])
    if defect=='ownership':rows[0]['geometry'],rows[1]['geometry']=rows[1]['geometry'],rows[0]['geometry']
    if defect=='demand':rows[0]['properties']['NB_PRISES']+=1
    if defect=='invalid':rows[0]['geometry']=mapping(MultiPolygon([boundary,box(500010,9000010,500020,9000020)]))
    if defect=='declared_boundary':output['service_zone_design']['boundary_geometry']=mapping(box(500000,9000000,500099,9000100))
    with pytest.raises(ValueError,match=expected):engine('design_service_zones').validate_service_zones(output)


def test_multipart_validator_rejects_filling_a_planning_hole(engine):
    package,boundary=project(engine)
    hole=box(500060,9000060,500080,9000080)
    holed=Polygon(boundary.exterior.coords,[hole.exterior.coords])
    island=box(499950,9000020,499960,9000030)
    selected=MultiPolygon([holed,island]);package['design_scope']['boundary_geometry']=mapping(selected)
    output,_=build(engine,package,selected)
    output['layers']['ZPM'][0]['geometry']=mapping(MultiPolygon([boundary,island]))
    with pytest.raises(ValueError,match='SCOPE_COVERAGE'):engine('design_service_zones').validate_service_zones(output)


def test_voronoi_cell_touching_another_island_does_not_emit_nonarea_geometry(engine):
    package,boundary=project(engine,count=2)
    island=box(500051,9000120,500060,9000130)
    boundary=MultiPolygon([boundary,island]);package['design_scope']['boundary_geometry']=mapping(boundary)
    output,audit=build(engine,package,boundary)
    zones=[shape(row['geometry'])for row in output['layers']['ZPM']]
    assert audit['status']=='PASS'
    assert all(zone.geom_type in {'Polygon','MultiPolygon'}for zone in zones)
    assert unary_union(zones).equals(boundary)


@pytest.mark.parametrize('target',['boundary','source'])
def test_invalid_overlapping_multipart_input_is_rejected_without_repair(engine,target):
    package,boundary=project(engine,source_nros=1)
    invalid=MultiPolygon([boundary,box(500010,9000010,500020,9000020)])
    if target=='boundary':
        boundary=invalid;package['design_scope']['boundary_geometry']=mapping(invalid)
    else:
        package['layers']['ZNRO'][0]['geometry']=mapping(invalid)
        package['design_scope']['source_znro']=deepcopy(package['layers']['ZNRO'])
    before=deepcopy(package)
    with pytest.raises(ValueError,match='VALID_POLYGON_REQUIRED|INVALID_GEOMETRY'):
        build(engine,package,boundary)
    assert package==before


def test_current_imported_zone_change_is_not_silently_overwritten(engine):
    package, boundary = project(engine, source_nros=1)
    package['layers']['ZNRO'][0]['properties']['REF_NRO'] = 'MODIFIED'
    with pytest.raises(ValueError, match='SOURCE_ZNRO_CHANGED'):
        build(engine, package, boundary)


def test_planning_boundary_hole_is_preserved(engine):
    package, boundary = project(engine)
    hole = box(500060, 9000060, 500080, 9000080)
    boundary = Polygon(boundary.exterior.coords, [hole.exterior.coords])
    package['design_scope']['boundary_geometry'] = mapping(boundary)
    output, _ = build(engine, package, boundary)
    zone = shape(output['layers']['ZPM'][0]['geometry'])
    assert zone.equals(boundary)
    assert not zone.covers(Point(500070, 9000070))


def test_legacy_default_still_requires_original_nro_contract(engine):
    package, boundary = project(engine)
    package.pop('design_scope')
    with pytest.raises(ValueError, match='ZONE_SITE_ROOTS_REQUIRED'):
        build(engine, package, boundary)
