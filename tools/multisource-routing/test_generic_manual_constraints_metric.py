import pytest
from pyproj import Transformer
from shapely.geometry import LineString,mapping
from shapely.ops import transform
from manual_graph_constraints import constraints_from_record,require_manual_package


def test_utm48s_manual_block_remains_a_hard_route_constraint():
    crossing=LineString([(500000,9200000),(500010,9200000)])
    block=LineString([(500005,9199998),(500005,9200002)])
    record=dict(crs='EPSG:32748',routing_policy=dict(allow_shared_boundary_entry=False),layers={},
        manual_revision=dict(revision_id='new',passage_blocks=[dict(geometry=mapping(block),properties=dict(CODE='B',action='BLOCK'))]))
    assert constraints_from_record(record)['blocks']
    wgs=Transformer.from_crs(32748,4326,always_xy=True).transform
    package=dict(crs='EPSG:4326',layers=dict(CABLE=[dict(geometry=mapping(transform(wgs,crossing)),properties=dict(CODE='C'))],INFRASTRUCTURE=[]))
    with pytest.raises(ValueError,match='MANUAL_BLOCK_INTERSECTION'):require_manual_package(package,record)


@pytest.mark.parametrize('crs',['EPSG:4326','EPSG:2263'])
def test_manual_passages_do_not_accept_degrees_or_feet(crs):
    record=dict(crs=crs,manual_revision=dict(passage_blocks=[dict(geometry=mapping(LineString([(1,0),(1,3)])),properties=dict(action='BLOCK'))]))
    with pytest.raises(ValueError,match='MANUAL_PASSAGE_METRIC_CRS_REQUIRED'):constraints_from_record(record)
