"""Project metres must follow the worker context while source coordinates stay fixed."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import importlib
from pathlib import Path
import sys
from threading import Barrier

import pytest
from pyproj import Transformer
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform

HERE = Path(__file__).parent
ENGINE = Path.home() / 'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/cold_runtime'


@pytest.fixture
def engine():
    """Load real frozen dependencies and local overrides in an isolated module scope."""
    saved = {k: v for k, v in sys.modules.items() if k == 'cad2gis' or k.startswith('cad2gis.')}
    paths = list(sys.path)
    for key in saved:
        sys.modules.pop(key)
    sys.path.insert(0, str(ENGINE))
    try:
        design = importlib.import_module('cad2gis.design')
        design.__path__.insert(0, str(HERE / 'engine_overrides'))
        yield lambda name: importlib.import_module('cad2gis.design.' + name)
    finally:
        for key in list(sys.modules):
            if key == 'cad2gis' or key.startswith('cad2gis.'):
                sys.modules.pop(key)
        sys.modules.update(saved)
        sys.path[:] = paths


def test_context_preserves_legacy_default_and_nested_exception_restores(engine):
    context = engine('design_metric_context')
    assert context.metric_crs() == 'EPSG:32629'
    with context.using_metric_crs(32748):
        assert context.metric_crs() == 'EPSG:32748'
        with pytest.raises(RuntimeError):
            with context.using_metric_crs('EPSG:32648'):
                assert context.metric_crs() == 'EPSG:32648'
                raise RuntimeError('leave inner worker')
        assert context.metric_crs() == 'EPSG:32748'
    assert context.metric_crs() == 'EPSG:32629'


@pytest.mark.parametrize('value', ['EPSG:4326', 'EPSG:2263', 'not-a-crs', None])
def test_invalid_metric_context_rejected_without_changing_worker(engine, value):
    context = engine('design_metric_context')
    with context.using_metric_crs('EPSG:32748'):
        with pytest.raises(ValueError, match='METRIC_CRS'):
            context.set_metric_crs(value)
        assert context.metric_crs() == 'EPSG:32748'


def test_async_workers_keep_separate_metric_contexts(engine):
    context = engine('design_metric_context')

    async def worker(value):
        context.set_metric_crs(value)
        await asyncio.sleep(0)
        return context.metric_crs()

    async def run():
        return await asyncio.gather(worker('EPSG:32748'), worker('EPSG:32629'))

    assert asyncio.run(run()) == ['EPSG:32748', 'EPSG:32629']
    assert context.metric_crs() == 'EPSG:32629'


def test_thread_workers_keep_explicit_project_contexts_separate(engine):
    context = engine('design_metric_context')
    barrier = Barrier(2)

    def worker(value):
        context.set_metric_crs(value)
        barrier.wait(timeout=5.)
        return context.metric_crs()

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(worker, crs) for crs in ('EPSG:32748', 'EPSG:32629')]
        assert [job.result(timeout=10.) for job in jobs] == ['EPSG:32748', 'EPSG:32629']
    assert context.metric_crs() == 'EPSG:32629'


def row(code, geometry, **properties):
    return dict(properties=dict(CODE=code, **properties), geometry=mapping(geometry))


def underground_package(crs='EPSG:32748'):
    a, b = (500000., 9000000.), (500100., 9000000.)
    return dict(crs=crs, layers=dict(
        PTECH=[row('UNF-CHA-0001', Point(a)), row('UNF-CHA-0002', Point(b))],
        SITE=[row('PM', Point(a))], BOITE=[row('PBO', Point(b), CODE_PTC='UNF-CHA-0002')],
        CABLE=[row('CABLE', LineString([a, b]), MODE_POSE='SOUTERRAIN', ORIGINE='PM', EXTREMITE='PBO')],
        INFRASTRUCTURE=[row('UNF-INF-0001', LineString([a, b]), TYPE='SOUTERRAIN',
                            ORIGINE='UNF-CHA-0001', EXTREMITE='UNF-CHA-0002')]),
        association_expectations=dict(cable_paths={'CABLE': ['UNF-INF-0001']}))


@pytest.mark.parametrize('crs', ['EPSG:32748', 'EPSG:32629'])
def test_underground_lengths_are_project_metres_and_preserve_fixed_positions(engine, crs):
    context = engine('design_metric_context')
    geometry = engine('full_service_geometry')
    package = underground_package(crs)
    fixed = deepcopy({k: package['layers'][k] for k in ('PTECH', 'SITE', 'BOITE')})
    with context.using_metric_crs(crs):
        audit = geometry.stabilize_underground(package)
    assert audit['physical_union_error_m'] <= .001
    assert package['layers']['CABLE'][0]['properties']['LONGUEUR'] == pytest.approx(100., abs=1e-6)
    assert sum(r['properties']['LONGUEUR'] for r in package['layers']['INFRASTRUCTURE']) == pytest.approx(100., abs=1e-6)
    assert {k: package['layers'][k] for k in fixed} == fixed


def test_geographic_source_keeps_its_crs_and_fixed_coordinates(engine):
    context = engine('design_metric_context')
    geometry = engine('full_service_geometry')
    package = underground_package()
    to_source = Transformer.from_crs('EPSG:32748', 'EPSG:4326', always_xy=True).transform
    for rows in package['layers'].values():
        for record in rows:
            record['geometry'] = mapping(transform(to_source, shape(record['geometry'])))
    package['crs'] = 'EPSG:4326'
    fixed = deepcopy({k: package['layers'][k] for k in ('PTECH', 'SITE', 'BOITE')})
    with context.using_metric_crs('EPSG:32748'):
        geometry.stabilize_underground(package)
    assert package['crs'] == 'EPSG:4326'
    assert package['layers']['CABLE'][0]['properties']['LONGUEUR'] == pytest.approx(100., abs=1e-6)
    assert {k: package['layers'][k] for k in fixed} == fixed


def test_fixed_indoor_source_endpoint_tolerance_uses_project_metres(engine):
    context = engine('design_metric_context')
    indoor = engine('fixed_indoor_survey')
    # A surveyed 0.8 mm endpoint difference is within the existing 1 mm rule.
    source = dict(crs='EPSG:32748', layers=dict(
        IMB=[dict(CODE='IMB', geometry=mapping(Point(500100., 9000000.)))],
        BOITE=[dict(CODE='PBO', TYPE='PBO', CODE_PTC='PT', geometry=mapping(Point(500000., 9000000.)))],
        CABLE=[], INFRASTRUCTURE=[dict(CODE='INF', TYPE='IMMEUBLE', ORIGINE='PT', EXTREMITE='IMB',
            geometry=mapping(LineString([(500000.0008, 9000000.), (500100., 9000000.)])))]))
    before = deepcopy(source)
    with context.using_metric_crs('EPSG:32748'):
        derived, audit = indoor.derive_source_terminal_inputs(source, {'PBO': 'IMB'})
    assert source == before
    assert audit['derived_terminal_cables'] == 1
    assert audit['new_route_geometry_designed'] is False
    assert derived['layers']['CABLE'][0]['geometry'] == source['layers']['INFRASTRUCTURE'][0]['geometry']


def test_well_review_distance_keeps_five_and_eight_metre_policy_in_utm48s(engine):
    context = engine('design_metric_context')
    review = engine('goal_well_review')
    package = dict(crs='EPSG:32748', layers=dict(PTECH=[
        row('A', Point(500000., 9000000.), TYPE='CHAMBRE'),
        row('B', Point(500007., 9000000.), TYPE='CHAMBRE')], INFRASTRUCTURE=[]),
        relationships=dict(model_codes=[dict(layer='PTECH', code=c, model_id=c) for c in ('A', 'B')]),
        physical_design=dict(cost={}))
    with context.using_metric_crs('EPSG:32748'):
        physical = review._physical(package, {'civil_unique_m': 0.})
        pairs = review._pairs(package, physical)
    assert physical['metric_crs'] == 'EPSG:32748'
    assert len(pairs) == 1
    assert pairs[0]['distance_m'] == pytest.approx(7., abs=1e-6)
    assert pairs[0]['priority'] is False
