from copy import deepcopy
import pytest
from shapely.geometry import Point, LineString, MultiLineString, Polygon, mapping, shape
from cad2gis.agent.analysis import (shortest_path, infrastructure_connectivity,
    coverage, reuse_summary, service_relations)


def line(key, coords, direction='BOTH'):
    return {'id':key, 'geometry':mapping(LineString(coords)), 'direction':direction}


def row(key, role, geom, **props):
    return dict(id=key,code=key,role=role,geometry=mapping(geom),properties={'CODE':key,**props})


def test_shortest_route_nodes_crossing_and_projects_endpoints():
    roads=[line('h',[(0,0),(100,0)]),line('v',[(50,-50),(50,50)])]
    before=deepcopy(roads)
    result=shortest_path(roads,[10,2],[53,40],5)
    assert result['length_m']==pytest.approx(80)
    assert result['snap_start_m']==pytest.approx(2)
    assert result['snap_end_m']==pytest.approx(3)
    assert shape(result['geometry']).length==pytest.approx(80)
    assert list(shape(result['geometry']).coords)[0]==(10,0)
    assert roads==before


def test_shortest_route_respects_direction_and_disconnected_network():
    roads=[line('one',[(0,0),(100,0)],'FORWARD')]
    assert shortest_path(roads,[10,0],[90,0])['length_m']==80
    with pytest.raises(ValueError,match='NO_ROUTE'):
        shortest_path(roads,[90,0],[10,0])
    with pytest.raises(ValueError,match='NO_ROUTE'):
        shortest_path([line('a',[(0,0),(10,0)]),line('b',[(20,0),(30,0)])],[0,0],[30,0])


def test_self_crossing_polyline_nodes_every_occurrence_of_the_junction():
    roads=[line('self',[(0,0),(10,10),(0,10),(10,0)])]
    assert shortest_path(roads,[0,0],[10,0])['length_m']==pytest.approx(2**.5*10)


def test_real_gorontalo_osm_junction_keeps_identity_after_projection():
    # OpenStreetMap contributors, way 606905687 (ODbL-1.0). Real source
    # coordinates transformed to AEQD 122.91198315E, 0.6192627N.
    # Previously this continuous 5.665 m road returned NO_ROUTE: projecting
    # the rounded shared vertex back onto each segment changed its graph key.
    # https://www.openstreetmap.org/way/606905687
    points=[(506.46918211109016,-526.0685701975785),
            (508.07209244325475,-527.5170935110084),
            (510.3094887106802,-530.2151070343292)]
    result=shortest_path([line('606905687',points)],points[0],points[-1])
    assert result['length_m']==pytest.approx(LineString(points).length,abs=1e-8)


def test_route_rejects_far_snap_unknown_direction_and_3d_loss():
    with pytest.raises(ValueError,match='SNAP'):
        shortest_path([line('a',[(0,0),(10,0)])],[0,30],[10,0],5)
    with pytest.raises(ValueError,match='DIRECTION'):
        shortest_path([line('a',[(0,0),(10,0)],'maybe')],[0,0],[10,0])
    with pytest.raises(ValueError,match='DIMENSION'):
        shortest_path([line('a',[(0,0,1),(10,0,1)])],[0,0],[10,0])


def test_physical_network_includes_intermediate_ptech_but_never_crosses_at_no_node():
    nodes=[row('a','PTECH',Point(0,0)),row('b','PTECH',Point(10,0)),
           row('c','PTECH',Point(20,0)),row('d','PTECH',Point(100,0))]
    edges=[row('r','INFRASTRUCTURE',LineString([(0,0),(20,0)]),ORIGINE='a',EXTREMITE='c')]
    result=infrastructure_connectivity(nodes,edges)
    assert result['isolated_node_ids']==['d']
    assert result['component_count']==2
    assert result['segment_count']==2
    assert result['connected_node_count']==3


def test_physical_network_ref_geometry_mismatch_and_duplicate_codes_fail():
    nodes=[row('a','PTECH',Point(0,0)),row('b','PTECH',Point(10,0))]
    edges=[row('r','INFRASTRUCTURE',LineString([(0,0),(10,0)]),ORIGINE='BOITE-1',EXTREMITE='b')]
    result=infrastructure_connectivity(nodes,edges)
    assert any(i['kind']=='UNRESOLVED_ENDPOINT' for i in result['issues'])
    nodes[1]['code']='a'
    with pytest.raises(ValueError,match='DUPLICATE'):
        infrastructure_connectivity(nodes,edges)


def demand_scene():
    return [row('s','SITE',Point(0,0)),row('b','BOITE',Point(10,0),CAPACITE=1,REF_PM='z'),
        row('c','CABLE',LineString([(0,0),(10,0)]),ORIGINE='s',EXTREMITE='b'),
        row('p1','IMB',Point(11,0),BPE_CODE='b',NB_LOGEMENT=1,HUMAN_VERIFICATION_STATUS='NOT_VERIFIED'),
        row('p2','IMB',Point(12,0),BPE_CODE='b',NB_LOGEMENT=1,HUMAN_VERIFICATION_STATUS='NOT_VERIFIED'),
        row('z','ZPM',Polygon([(-1,-1),(11.5,-1),(11.5,1),(-1,1)]))]


def test_coverage_keeps_four_dimensions_and_unknown_capacity_units():
    scene=demand_scene()
    result=coverage(scene)
    assert result['premises']==2
    assert result['assigned']==2
    assert result['spatially_covered']==1
    assert result['logically_reachable']==2
    assert result['capacity_status']=='UNKNOWN'
    assert result['unverified_assignments']==2
    assert result['delivery_ready'] is False
    capacity=coverage(scene,'premises')
    assert capacity['capacity_status']=='OVERLOADED'
    assert capacity['capacity_by_boite'][0]['demand']==2


def test_qgis_single_part_multi_lines_preserve_physical_and_logical_connectivity():
    scene=demand_scene()
    scene[2]['geometry']=mapping(MultiLineString([[(0,0),(10,0)]]))
    result=coverage(scene)
    assert result['logically_reachable']==2
    assert not result['logical_network_issues']
    nodes=[row('a','PTECH',Point(0,0)),row('b','PTECH',Point(10,0))]
    edges=[row('r','INFRASTRUCTURE',MultiLineString([[(0,0),(10,0)]]),ORIGINE='a',EXTREMITE='b')]
    result=infrastructure_connectivity(nodes,edges)
    assert result['connected_node_count']==2
    assert result['component_count']==1
    assert not result['issues']


def test_disjoint_multi_parts_never_become_a_continuous_cable_or_carrier():
    geometry=MultiLineString([[(0,0),(3,0)],[(7,0),(10,0)]])
    scene=demand_scene()
    scene[2]['geometry']=mapping(geometry)
    result=coverage(scene)
    assert result['logically_reachable']==0
    assert result['logical_network_issues'][0]['kind']=='UNSUPPORTED_CABLE_MULTIPART'
    nodes=[row('a','PTECH',Point(0,0)),row('b','PTECH',Point(10,0))]
    edges=[row('r','INFRASTRUCTURE',geometry,ORIGINE='a',EXTREMITE='b')]
    result=infrastructure_connectivity(nodes,edges)
    assert result['connected_node_count']==0
    assert result['issues'][0]['kind']=='MULTIPART_INFRA'


def test_capacity_unknown_demand_and_null_business_codes_do_not_become_one_household():
    scene=demand_scene()
    scene[3]['code']=''
    scene[3]['properties']['NB_LOGEMENT']=None
    result=coverage(scene,'premises')
    assert result['capacity_status']=='UNKNOWN'
    assert result['missing_business_code_ids']==['p1']


def test_services_are_labeled_logical_and_reject_ambiguous_box():
    scene=demand_scene()
    assert service_relations(scene)['relation_count']==2
    assert service_relations(scene)['kind']=='LOGICAL_SERVICE_RELATION_NOT_CONSTRUCTION_ROUTE'
    dup=deepcopy(scene[1]);dup['id']='boxduplicate';scene.append(dup)
    result=service_relations(scene)
    assert result['relation_count']==0
    assert len(result['unresolved'])==2


def test_reuse_requires_explicit_reuse_not_merely_existing_and_deduplicates_overlap():
    scene=[row('r1','INFRASTRUCTURE',LineString([(0,0),(10,0)]),STATUT='REUSED'),
           row('r2','INFRASTRUCTURE',LineString([(5,0),(15,0)]),STATUT='REUSED'),
           row('r3','INFRASTRUCTURE',LineString([(30,0),(40,0)]),STATUT='EN PROJET'),
           row('n','PTECH',Point(0,0),STATUT='EXISTANT'),
           row('u','PTECH',Point(4,4))]
    result=reuse_summary(scene)
    assert result['reused_assets']==2
    assert result['existing_without_reuse_decision']==1
    assert result['unknown_assets']==1
    assert result['reused_length_m_by_role']['INFRASTRUCTURE']==15
    assert result['reuse_rate_among_decided_assets']==pytest.approx(2/3)


@pytest.mark.parametrize('value',[float('nan'),-1,10001])
def test_bad_tolerance_is_rejected(value):
    with pytest.raises(ValueError):
        infrastructure_connectivity([],[],value)


def test_no_nodes_is_unknown_not_vacuous_pass():
    result=infrastructure_connectivity([],[])
    assert result['status']=='UNVERIFIABLE'


def test_near_endpoint_interior_support_is_not_an_isolated_node():
    nodes=[row('a','PTECH',Point(0,0)),row('b','PTECH',Point(.2,0)),row('c','PTECH',Point(10,0))]
    edges=[row('r','INFRASTRUCTURE',LineString([(0,0),(10,0)]),ORIGINE='a',EXTREMITE='c')]
    result=infrastructure_connectivity(nodes,edges)
    assert result['isolated_node_ids']==[]
    assert result['segment_count']==2


def test_reuse_rejects_duplicate_asset_identity_and_non_line_cable():
    asset=row('a','CABLE',LineString([(0,0),(10,0)]),STATUT='REUSED')
    with pytest.raises(ValueError,match='DUPLICATE'):
        reuse_summary([asset,deepcopy(asset)])
    asset['geometry']=mapping(Polygon([(0,0),(5,0),(5,5),(0,5)]))
    with pytest.raises(ValueError,match='LINE'):
        reuse_summary([asset])


def test_geometric_contact_does_not_hide_missing_endpoint_references():
    nodes=[row('a','PTECH',Point(0,0)),row('b','PTECH',Point(10,0))]
    edges=[row('r','INFRASTRUCTURE',LineString([(0,0),(10,0)]))]
    result=infrastructure_connectivity(nodes,edges)
    assert result['connected_node_count']==2
    assert result['status']=='ISSUES'
    assert len([i for i in result['issues'] if i['kind']=='MISSING_ENDPOINT_REFERENCE'])==2
