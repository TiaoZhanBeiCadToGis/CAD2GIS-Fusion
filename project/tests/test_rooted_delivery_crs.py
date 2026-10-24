"""Changing delivery CRS must not remove a millimetre-offset branch."""
from collections import Counter

import pytest
from pyproj import Geod, Transformer
from shapely.geometry import LineString, Point, box
from shapely.ops import transform

from cad2gis.config import AppConfig
from cad2gis.models import GISFeature
from cad2gis.pipeline import Pipeline, PipelineContext
from cad2gis.project_profile import ProjectProfile
from cad2gis.rooted_network_delivery import finalize_rooted_network_delivery, quarantine_unresolved_rooted_features


CODES = {'SITE': '4102011', 'BOITE': '4103011', 'CABLE': '4203011'}


def _run_delivery(epsg, offset, *, base_epsg=26192, include_spur=True, trunk_length=100):
    # The first coordinates are metres in Morocco; the second fixture uses
    # US survey feet in New York. Neither offset is an arbitrary CRS unit.
    x, y = (100_000, 400_000) if base_epsg == 26192 else (1_000_000, 200_000)
    definitions = [
        ('SITE', 'root', Point(x, y), {'TYPE': 'FDT', 'ROOT_PROMOTION_RULE_ID': 'FDT_IS_SITE'}),
        ('BOITE', 'trunk-end', Point(x + trunk_length, y), {'TYPE': 'PBO', 'ORIGINAL_ID': 'PB01'}),
        ('BOITE', 'branch', Point(x + trunk_length / 2, y + offset), {'TYPE': 'BPE', 'ORIGINAL_ID': 'BJ01'}),
        ('BOITE', 'leaf', Point(x + trunk_length / 2, y + 25), {'TYPE': 'PBO', 'ORIGINAL_ID': 'PB02'}),
        ('CABLE', 'trunk', LineString([(x, y), (x + trunk_length, y)]), {'CAPACITE': 24}),
        ('CABLE', 'spur', LineString([(x + trunk_length / 2, y + offset), (x + trunk_length / 2, y + 25)]), {'CAPACITE': 12}),
    ]
    if not include_spur:
        definitions = [row for row in definitions if row[1] not in {'leaf', 'spur'}]
    projector = Transformer.from_crs(base_epsg, epsg, always_xy=True) if epsg else None
    features = [GISFeature(handle=handle, feature_type=layer, standard_code=CODES[layer],
                           geometry=transform(projector.transform, geom) if projector else geom,
                           layer=layer, fixed_props=props, source_crs=epsg)
                for layer, handle, geom, props in definitions]
    original_geometries = {f.handle: f.geometry for f in features}
    config = AppConfig().load()
    config._raw['telecom_delivery'] = {'rooted_delivery': {
        'project_code': 'TEST', 'encasement_confirmation_source': 'REVIEWED_FIXTURE',
    }}
    ctx = PipelineContext(input_path='fixture.dxf', source_epsg=base_epsg, target_epsg=epsg)
    if epsg is None:
        ctx.source_epsg = None
    ctx.gis_features = features
    ctx.stats['fdt_site_mapping'] = {'status': 'PROMOTED'}
    Pipeline(config)._stage4b_project_field_fill(ctx, ProjectProfile(''), {})
    return ctx, original_geometries


@pytest.mark.parametrize('epsg', [26192, 4326, 3857])
def test_centimetre_contact_survives_delivery_crs_and_carrier_rebuild(epsg):
    ctx, originals = _run_delivery(epsg, 0.007)
    assert Counter(f.standard_code for f in ctx.gis_features) == {
        '4102011': 1, '4103011': 3, '4203011': 2, '4204011': 2,
    }
    assert not ctx.review_features
    spur = next(f for f in ctx.gis_features if f.handle == 'spur')
    assert spur.fixed_props['ORIGINE'] == 'BPE-TEST-01'
    assert spur.fixed_props['EXTREMITE'] == 'PBO-TEST-002'
    assert spur.fixed_props['TOPOLOGY_STATUS'] == 'ROOT_ORIENTED'
    # Recognition tolerance must not drag the source route to a nearby line.
    assert spur.geometry.equals(originals['spur'])


def test_contact_tolerance_respects_projected_feet():
    # 0.02 US survey feet is about 6.1 mm, below the 1 cm gate.
    ctx, _ = _run_delivery(2263, 0.02, base_epsg=2263)
    spur = next((f for f in ctx.gis_features if f.handle == 'spur'), None)
    assert spur is not None
    assert spur.fixed_props['TOPOLOGY_STATUS'] == 'ROOT_ORIENTED'


@pytest.mark.parametrize('epsg', [26192, 4326, 3857])
@pytest.mark.parametrize('offset, retained', [(0.0007, True), (0.0011, False), (0.003, False)])
def test_quarantine_uses_a_physical_millimetre_contact_gate(epsg, offset, retained):
    ctx, _ = _run_delivery(epsg, offset, include_spur=False)
    assert any(f.handle == 'branch' for f in ctx.gis_features) is retained
    assert any(f.handle == 'branch' for f in ctx.review_features) is not retained


@pytest.mark.parametrize('epsg', [26192, 4326, None])
def test_unproven_or_more_distant_branch_stays_in_review(epsg):
    ctx, _ = _run_delivery(epsg, 0.03 if epsg else 0.007)
    assert not any(f.handle == 'spur' for f in ctx.gis_features)
    assert any(f.handle == 'spur' for f in ctx.review_features)


@pytest.mark.parametrize('epsg', [26192, 4326, 3857])
@pytest.mark.parametrize('offset, retained', [(0.0095, True), (0.0105, False)])
def test_centimetre_gate_agrees_on_both_sides_of_threshold(epsg, offset, retained):
    ctx, _ = _run_delivery(epsg, offset)
    assert any(f.handle == 'spur' for f in ctx.gis_features) is retained
    assert any(f.handle == 'spur' for f in ctx.review_features) is not retained


@pytest.mark.parametrize('latitude', [30, 70])
@pytest.mark.parametrize('azimuth', [0, 90])
@pytest.mark.parametrize('offset, connected', [(0.009, True), (0.011, False)])
def test_metric_endpoint_gate_at_dateline_and_high_latitude(latitude, azimuth, offset, connected):
    geod = Geod(ellps='WGS84')
    origin = (179.99999999, latitude)
    start = geod.fwd(*origin, azimuth, offset)[:2]
    end = geod.fwd(*origin, azimuth, 10)[:2]
    definitions = [
        ('SITE', 'root', Point(origin), {'TYPE': 'FDT'}),
        ('BOITE', 'end', Point(end), {'TYPE': 'PBO', 'ORIGINAL_ID': 'PB01'}),
        ('CABLE', 'cable', LineString([start, end]), {'CAPACITE': 24}),
    ]
    features = [GISFeature(handle=handle, feature_type=layer, standard_code=CODES[layer],
                           geometry=geometry, layer=layer, fixed_props=props, source_crs=4326)
                for layer, handle, geometry, props in definitions]
    source_line = features[-1].geometry
    report = finalize_rooted_network_delivery(features, 'TEST', geometry_epsg=4326)
    assert report['oriented_cables'] == int(connected)
    assert features[-1].geometry.equals(source_line)


@pytest.mark.parametrize('length', [2000, 10000])
@pytest.mark.parametrize('offset, retained', [(0, True), (0.0007, True), (0.0011, False)])
@pytest.mark.parametrize('epsg', [26192, 4326, 3857])
def test_long_source_segments_keep_millimetre_contacts(epsg, length, offset, retained):
    ctx, _ = _run_delivery(epsg, offset, include_spur=False, trunk_length=length)
    assert any(f.handle == 'branch' for f in ctx.gis_features) is retained


def test_high_latitude_straight_parallel_keeps_its_source_midpoint():
    features = [
        GISFeature(handle='mid', feature_type='BOITE', standard_code=CODES['BOITE'],
                   geometry=Point(0.005, 70), layer='BOITE', fixed_props={}),
        GISFeature(handle='line', feature_type='CABLE', standard_code=CODES['CABLE'],
                   geometry=LineString([(0, 70), (0.01, 70)]), layer='CABLE',
                   fixed_props={'CODE': 'line', 'ORIGINE': 'a', 'EXTREMITE': 'b', 'TOPOLOGY_STATUS': 'ROOT_ORIENTED'}),
    ]
    review = []
    quarantine_unresolved_rooted_features(features, review, geometry_epsg=4326)
    assert not review


def test_preserved_raw_footprint_is_not_interpreted_as_delivery_coordinates():
    projector = Transformer.from_crs(26192, 4326, always_xy=True)
    a, b = Point(100000, 400000), Point(100010, 400000)
    definitions = [
        ('SITE', 'root', a, {'TYPE': 'FDT', 'SOURCE_FOOTPRINT_WKT': box(99999, 399999, 100001, 400001).wkt}),
        ('BOITE', 'end', b, {'TYPE': 'PBO', 'ORIGINAL_ID': 'PB01'}),
        ('CABLE', 'line', LineString([a, b]), {'CAPACITE': 24}),
    ]
    features = [GISFeature(handle=handle, feature_type=layer, standard_code=CODES[layer],
                           geometry=transform(projector.transform, geometry), layer=layer, fixed_props=props)
                for layer, handle, geometry, props in definitions]
    report = finalize_rooted_network_delivery(features, 'TEST', geometry_epsg=4326, measurement_epsg=26192)
    assert report['oriented_cables'] == 1
    assert features[0].fixed_props['SOURCE_FOOTPRINT_WKT'] == definitions[0][3]['SOURCE_FOOTPRINT_WKT']
