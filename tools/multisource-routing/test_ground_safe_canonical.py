"""Numerical noding must retain lawful roof-boundary bends, never move sources."""
from copy import deepcopy

import pytest
from shapely.geometry import LineString,Point,Polygon,box,mapping,shape

from test_design_metric_context import engine


def real_bend():
    exact=(543830.663706033,3676178.2022960032)
    rounded=(543830.6636999998,3676178.2022999995)
    end=(543833.4076109553,3676175.598427458)
    dx,dy=end[0]-exact[0],end[1]-exact[1]
    roof=Polygon([exact,end,(end[0]+dy*4,end[1]-dx*4),(exact[0]+dy*4,exact[1]-dx*4)])
    return LineString([rounded,exact,end]),roof,rounded,exact,end


def new_interior(after,before,roof):
    return after.intersection(roof.buffer(-1e-7,join_style=2)).difference(before.buffer(1e-7)).length


def test_actual_7micrometre_anchor_keeps_exact_long_boundary_bend(engine):
    geometry=engine('full_service_geometry');before,roof,q,a,b=real_bend()
    legacy=geometry.canonical_line_union([before],anchor_points=[q,b])
    assert new_interior(legacy,before,roof)>3.
    safe=geometry.canonical_line_union([before],anchor_points=[q,b],building_roofs=[roof])
    assert new_interior(safe,before,roof)==0
    assert safe.hausdorff_distance(before)<1e-7
    assert Point(a).distance(safe)<1e-7


def package_for_line(line):
    start,end=Point(line.coords[0]),Point(line.coords[-1])
    def row(code,geometry,**props):return dict(properties=dict(CODE=code,**props),geometry=mapping(geometry))
    return dict(crs='EPSG:32629',layers=dict(
        SITE=[row('PM',start)],BOITE=[row('PBO',end,CODE_PTC='UNF-CHA-0002')],
        PTECH=[row('UNF-CHA-0001',start,TYPE='CHAMBRE'),row('UNF-CHA-0002',end,TYPE='CHAMBRE')],
        CABLE=[row('CABLE',line,ORIGINE='PM',EXTREMITE='PBO',TYPE_CABLE='DISTRIBUTION',LONGUEUR=line.length)],
        INFRASTRUCTURE=[row('UNF-INF-0001',line,ORIGINE='UNF-CHA-0001',EXTREMITE='UNF-CHA-0002',TYPE='SOUTERRAIN',LONGUEUR=line.length)]),
        association_expectations=dict(cable_paths={'CABLE':['UNF-INF-0001']}))


def test_node_underground_keeps_bend_as_carrier_vertex_without_fake_ptech(engine):
    engine('design_metric_context').set_metric_crs('EPSG:32629')
    geometry=engine('full_service_geometry');before,roof,q,a,b=real_bend();package=package_for_line(before)
    fixed=deepcopy({key:package['layers'][key]for key in ('SITE','BOITE','PTECH')})
    audit=geometry.node_underground(package,building_roofs=[roof])
    after=shape(package['layers']['CABLE'][0]['geometry'])
    assert new_interior(after,before,roof)==0
    assert Point(a).distance(after)<1e-7
    assert all(package['layers'][key]==rows for key,rows in fixed.items())
    assert not audit['new_physical_junctions']
    assert len(package['layers']['INFRASTRUCTURE'])==1
    assert shape(package['layers']['INFRASTRUCTURE'][0]['geometry']).equals(after)


def test_private_owned_indoor_portion_may_remain_but_cannot_gain_new_interior(engine):
    geometry=engine('full_service_geometry')
    before=LineString([(0,0),(0.00002,1),(0,2)])
    roof=box(-1,-1,1,3)
    after=geometry.canonical_line_union([before],anchor_points=[(0,1)],building_roofs=[roof])
    assert new_interior(after,before,roof)==0


def test_near_tenth_millimetre_shortcut_is_not_a_permitted_numeric_snap(engine):
    geometry=engine('full_service_geometry')
    before=LineString([(0,.00009),(0,0),(5,0)]);roof=box(-1,0,6,5)
    legacy=geometry.canonical_line_union([before],anchor_points=[(0,.00009),(5,0)])
    assert new_interior(legacy,before,roof)>4.
    safe=geometry.canonical_line_union([before],anchor_points=[(0,.00009),(5,0)],building_roofs=[roof])
    assert new_interior(safe,before,roof)==0


def test_preexisting_invalid_transit_is_not_reclassified_as_legal(engine):
    geometry=engine('full_service_geometry');before,roof,q,a,b=real_bend()
    invalid=LineString([q,b])
    same=geometry.canonical_line_union([invalid],anchor_points=[q,b],building_roofs=[roof])
    assert same.equals_exact(invalid,0)
    assert same.intersection(roof.buffer(-1e-7,join_style=2)).length>3.


def test_identity_allowance_cannot_accumulate_across_roof_boundary(engine):
    geometry=engine('full_service_geometry');roof=box(-1,0,6,5)
    before=LineString([(0,.00000005),(5,.00000005)])
    anchors=[(0,.00000014),(5,.00000014)]
    legacy=geometry.canonical_line_union([before],anchor_points=anchors)
    assert before.intersection(roof.buffer(-1e-7,join_style=2)).is_empty
    assert not legacy.intersection(roof.buffer(-1e-7,join_style=2)).is_empty
    after=geometry.canonical_line_union([before],anchor_points=anchors,building_roofs=[roof])
    assert after.intersection(roof.buffer(-1e-7,join_style=2)).is_empty


def test_default_quote_canonicalization_remains_legacy_even_with_empty_roofs(engine):
    geometry=engine('full_service_geometry');before,roof,q,a,b=real_bend()
    legacy=geometry.canonical_line_union([before],anchor_points=[q,b])
    assert Point(a).distance(legacy)>1e-7
    assert geometry.canonical_line_union([before],anchor_points=[q,b],building_roofs=[]).equals_exact(legacy,0)
    assert geometry.canonical_line_union([before],anchor_points=[q,b],building_roofs=[box(0,0,1,1)]).equals_exact(legacy,0)


def test_roof_iterators_are_retained_for_every_stabilization_pass(engine):
    engine('design_metric_context').set_metric_crs('EPSG:32629')
    geometry=engine('full_service_geometry');before,roof,q,a,b=real_bend();package=package_for_line(before)
    geometry.stabilize_underground(package,building_roofs=iter([roof]))
    after=shape(package['layers']['CABLE'][0]['geometry'])
    assert new_interior(after,before,roof)==0


def test_safe_noding_never_uses_rounded_lookup_as_geometry_identity(engine):
    engine('design_metric_context').set_metric_crs('EPSG:32629')
    before=LineString([(-.000003,.000002),(0,0),(2,-2)])
    roof=Polygon([(0,0),(2,-2),(0,-4),(-2,-2)])
    package=package_for_line(before)
    engine('full_service_geometry').node_underground(package,building_roofs=[roof])
    assert new_interior(shape(package['layers']['CABLE'][0]['geometry']),before,roof)==0
    assert len(package['layers']['PTECH'])==2


def test_default_canonical_function_body_is_ast_identical_to_frozen_quote(engine):
    import ast
    from pathlib import Path
    from test_design_metric_context import ENGINE
    geometry=engine('full_service_geometry')
    old=next(node for node in ast.parse((ENGINE/'cad2gis/design/full_service_geometry.py').read_text(encoding='utf8')).body
        if isinstance(node,ast.FunctionDef)and node.name=='canonical_line_union')
    new=next(node for node in ast.parse(Path(geometry.__file__).read_text(encoding='utf8')).body
        if isinstance(node,ast.FunctionDef)and node.name=='canonical_line_union')
    for function in(old,new):
        for index in reversed(range(len(function.args.kwonlyargs))):
            if function.args.kwonlyargs[index].arg=='building_roofs':
                function.args.kwonlyargs.pop(index);function.args.kw_defaults.pop(index)
        function.body=[node for node in function.body if not(isinstance(node,ast.If)and isinstance(node.test,ast.Name)and node.test.id=='building_roofs')]
    assert ast.dump(new)==ast.dump(old)
