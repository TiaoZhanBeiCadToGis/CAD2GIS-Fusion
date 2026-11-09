import importlib.util
import json
from pathlib import Path
import sys

import pytest
from shapely.geometry import box, mapping, LineString, Point

spec = importlib.util.spec_from_file_location('eja_solver', Path(__file__).with_name('eja_solver.py'))
eja = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eja)


@pytest.fixture(autouse=True)
def isolated_engine_imports():
    """Each portable-engine contract owns its package imports, like a worker.

    Surface-admission tests load the repository's smaller design package.
    Python keeps that package's search path despite engine() adding a frozen
    runtime to sys.path. Real solver workers start in separate interpreters.
    """
    saved={key:value for key,value in sys.modules.items()
           if key=='cad2gis' or key.startswith('cad2gis.')}
    paths=list(sys.path)
    for key in saved:sys.modules.pop(key)
    try:
        yield
    finally:
        for key in list(sys.modules):
            if key=='cad2gis' or key.startswith('cad2gis.'):sys.modules.pop(key)
        sys.modules.update(saved)
        sys.path[:]=paths


def test_new_junction_chord_cannot_spend_reprojection_guard_to_cut_a_facade(monkeypatch):
    monkeypatch.setattr(eja,'check_line',lambda line,road:True)
    policy=dict(public_allowed=box(-1,-1,11,0),allow_shared_boundary_entry=False)
    assert eja.public_proposal_allowed(LineString([(0,0),(10,0)]),policy,{})
    assert not eja.public_proposal_allowed(LineString([(0,.00045),(10,.00045)]),policy,{})


def test_cross_tree_screen_proxy_includes_unique_civil_length():
    short = eja.screen_objective({'mode': 'COST', 'screen_score': 400, 'candidate': 'short'}, 1)
    long = eja.screen_objective({'mode': 'COST', 'screen_score': 100, 'candidate': 'long'}, 2)
    assert short['screen_objective_proxy'] == 740
    assert long['screen_objective_proxy'] == 780
    assert short['screen_score'] == 400
    assert short['screen_objective_proxy'] < long['screen_objective_proxy']


def test_length_screen_proxy_is_price_free(monkeypatch):
    monkeypatch.setattr(eja, 'PRICES', {})
    row = eja.screen_objective({'mode': 'LENGTH', 'screen_score': 40, 'candidate': 'a'}, 5)
    assert row['screen_objective_proxy'] == 45
    assert row['screen_proxy_basis'] == 'OPTICAL_CABLE_M_PLUS_PHYSICAL_UNIQUE_M'


def test_quote_uses_catalogue_without_legacy_contingency():
    quote = eja.catalogue_quote({'status': 'PASS', 'cost_components': {'civil': 100, 'cable': 50},
                                'total_mad_with_10percent': 165})
    assert quote['total_mad'] == 150
    assert quote['contingency_fraction'] == 0
    assert quote['vat_added'] is False
    assert 'total_mad_with_10percent' not in quote


def test_final_fixed_pbo_aliases_preserve_every_source_coordinate():
    original = {'crs': 'EPSG:32629', 'layers': {'SITE': [], 'IMB': [],
        'BOITE': [{'CODE': 'source', 'TYPE': 'PBO', 'geometry': mapping(Point(10, 20))}]}}
    package = {'crs': 'EPSG:32629', 'layers': {'SITE': [], 'IMB': [],
        'BOITE': [{'properties': {'CODE': 'alias', 'TYPE': 'PBO'}, 'geometry': mapping(Point(10, 20))}]}}
    audit = eja.validate_final_fixed_positions(package, original, {})
    assert audit['pbo_source_to_delivery'] == {'source': 'alias'}
    package['layers']['BOITE'][0]['geometry'] = mapping(Point(10.01, 20))
    with pytest.raises(ValueError, match='SOURCE_PBO_POSITION_CHANGED'):
        eja.validate_final_fixed_positions(package, original, {})


def surface():
    return {'crs': 'EPSG:32629', 'layers': {
        'buildings': [{'properties': {'CODE': 'B'}, 'geometry': mapping(box(8, 2, 10, 4))}],
        'obstacles_static': [], 'roads': [{'geometry': mapping(box(0, 10, 20, 15))}],
        'design_scope': [{'geometry': mapping(box(0, 0, 20, 20))}],
        'routing_surface_candidates': [{'geometry': mapping(box(0, 0, 20, 20))}],
        'unconfirmed_ground': [{'geometry': mapping(box(4, 0, 6, 8))}]}}


def test_unknown_is_removed_from_candidate_geometry():
    record = eja.conservative_record(surface())
    free = eja.union_rows(record['layers']['routing_surface_candidates'])
    assert not free.covers(Point(5, 3))
    assert record['routing_policy']['building_boundary_tolerance_m'] == 0
    assert record['routing_policy']['ground_boundary_tolerance_m'] == 0
    assert len(record['layers']['unconfirmed_ground']) == 1


def test_multisource_admission_top_level_unknown_is_subtracted():
    source = surface()
    unknown = source['layers'].pop('unconfirmed_ground')
    source.update(schema='cad2gis.multisource_surface_admission.v1',
                  status='ADMITTED_RESEARCH', unknown_ground=unknown,
                  research_assumptions={'user_accepted': True})
    record = eja.conservative_record(source)
    assert not eja.union_rows(record['layers']['routing_surface_candidates']).covers(Point(5, 3))
    assert record['status'] == 'ADMITTED_RESEARCH'
    assert record['research_assumptions']['user_accepted'] is True


def test_front_stage_timing_missing_file_is_nonblocking(tmp_path):
    records = eja.front_stage_timings({'input_directory': str(tmp_path),
                                     'front_stage_timing': 'not-yet-written.json'})
    assert records[0]['status'] == 'UNAVAILABLE'


def test_front_stage_timing_mapping_preserves_measured_values():
    record = {'stage': 'surface_admission', 'elapsed_seconds': 1.234, 'started_utc': 'provided-utc'}
    records = eja.front_stage_timings({'front_stage_timings': {'timings': [record]}})
    assert records[0]['elapsed_seconds'] == 1.234
    assert records[0]['started_utc'] == 'provided-utc'


def test_qgis_export_contract_rejects_non_141_schema():
    package = {'schema': {'SITE': {'CODE': {'dbf_name': 'CODE', 'type': 'Text',
        'width': 20, 'precision': 0, 'description': 'Code'}}}, 'layers': {'SITE': []}}
    with pytest.raises(ValueError, match='EIGHT_LAYER'):
        eja.validate_export_contract(package)


def hook_inputs(tmp_path):
    fixed, surface, dest = tmp_path/'fixed-inputs', tmp_path/'prepared', tmp_path/'solver-inputs'
    fixed.mkdir(); surface.mkdir()
    buildings = {'B1': {'owned_roof_indices': [0], 'units': 10,
                       'slots': [{'geometry': mapping(Point(1, 1)), 'source_pbo_codes': ['P1']}]},
                 'B2': {'owned_roof_indices': [1], 'units': 20,
                       'slots': [{'geometry': mapping(Point(5, 1)), 'source_pbo_codes': ['P2']}]}}
    for name in eja.FIXED_INPUTS:
        eja.dump(fixed/(name+'.json'), buildings if name == 'buildings' else {'source_fact': name})
    record = {'crs': 'EPSG:32629', 'layers': {'buildings': [
        {'properties': {'CODE': 'B2'}, 'geometry': mapping(box(4, 0, 6, 2))},
        {'properties': {'CODE': 'B1'}, 'geometry': mapping(box(0, 0, 2, 2))}]}}
    eja.dump(surface/'design-surfaces.json', record)
    return {'prepared_fixed_input_directory': str(fixed), 'surface_directory': str(surface),
            'input_directory': str(dest), 'output_directory': str(tmp_path/'solve')}, eja.read(fixed/'buildings.json')


def test_trusted_graph_hook_uses_surface_list_order_and_preserves_sources(tmp_path):
    request, original = hook_inputs(tmp_path)
    fixed, surface, dest = (Path(request[k]) for k in
                            ['prepared_fixed_input_directory', 'surface_directory', 'input_directory'])
    before = {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for folder in [fixed, surface] for p in folder.glob('*.json')}
    receipt = eja.prepare_graph_inputs(request)
    actual = eja.read(dest/'buildings.json')
    assert receipt['surface_building_code_order'] == ['B2', 'B1']
    assert actual['B1']['owned_roof_indices'] == [1] and actual['B2']['owned_roof_indices'] == [0]
    for code in actual:
        assert {k:v for k,v in actual[code].items() if k != 'owned_roof_indices'} == {
            k:v for k,v in original[code].items() if k != 'owned_roof_indices'}
    assert (dest/'design-surfaces.json').read_bytes() == (surface/'design-surfaces.json').read_bytes()
    assert before == {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for folder in [fixed, surface] for p in folder.glob('*.json')}
    target_time = (dest/'buildings.json').stat().st_mtime_ns
    assert eja.prepare_graph_inputs(request)['reused_frozen_inputs'] is True
    assert (dest/'buildings.json').stat().st_mtime_ns == target_time


@pytest.mark.parametrize('kind', ['same_fixed', 'inside_fixed', 'same_surface'])
def test_trusted_graph_hook_rejects_writing_prepared_sources(tmp_path, kind):
    request, _ = hook_inputs(tmp_path)
    request['input_directory'] = {'same_fixed': request['prepared_fixed_input_directory'],
        'inside_fixed': str(Path(request['prepared_fixed_input_directory'])/'nested'),
        'same_surface': request['surface_directory']}[kind]
    with pytest.raises(ValueError, match='INPUT_DIRECTORY_OVERLAPS_PREPARED'):
        eja.prepare_graph_inputs(request)


def test_trusted_graph_hook_rejects_code_mismatch_before_copy(tmp_path):
    request, _ = hook_inputs(tmp_path)
    path = Path(request['surface_directory'])/'design-surfaces.json'
    record = eja.read(path); record['layers']['buildings'][0]['properties']['CODE'] = 'UNRELATED'
    eja.dump(path, record)
    with pytest.raises(ValueError, match='SURFACE_FIXED_BUILDING_CODE_MISMATCH'):
        eja.prepare_graph_inputs(request)
    assert not Path(request['input_directory']).exists()


def test_trusted_graph_hook_does_not_overwrite_changed_frozen_inputs(tmp_path):
    request, _ = hook_inputs(tmp_path)
    eja.prepare_graph_inputs(request)
    path = Path(request['input_directory'])/'original-records.json'
    eja.dump(path, {'changed': True})
    with pytest.raises(ValueError, match='FROZEN_INPUT_CHANGED'):
        eja.prepare_graph_inputs(request)
    assert eja.read(path) == {'changed': True}


def test_research_aoi_does_not_replace_existing_pm_parent_scope():
    import networkx as nx
    seed = {'crs': 'EPSG:32629', 'service_zone_design': {'boundary_geometry': mapping(box(0, 0, 10, 10)),
        'boundary_crs': 'EPSG:32629', 'boundary_basis': 'SOURCE_IMB_AOI_CLIPPED_TO_SOURCE_NRO',
        'source_refs': ['SOURCE_IMB', 'SOURCE_ZNRO']}, 'design_scope': {'kind': 'PM_BOUNDARY',
        'parent_znro': {'properties': {'CODE': 'SOURCE_PARENT'}, 'geometry': mapping(box(-1, -1, 11, 11))}}}
    tree = nx.Graph(); tree.add_edge('root', 'entry:B', geometry=mapping(LineString([(1, 1), (9, 9)])))
    output, audit = eja.preserve_service_scope(seed, tree)
    assert output == seed
    assert audit['source_parent_changed'] is False and audit['outside_source_pm_scope_m'] == 0


def test_new_tree_outside_frozen_pm_scope_is_rejected_instead_of_expanding_it():
    import networkx as nx
    seed = {'crs': 'EPSG:32629', 'service_zone_design': {'boundary_geometry': mapping(box(0, 0, 10, 10)),
        'boundary_crs': 'EPSG:32629', 'boundary_basis': 'SOURCE_SCOPE', 'source_refs': ['SOURCE']},
        'design_scope': {'kind': 'PM_BOUNDARY', 'parent_znro': {'properties': {'CODE': 'PARENT'},
                       'geometry': mapping(box(-10, -10, 30, 30))}}}
    tree = nx.Graph(); tree.add_edge('root', 'entry:B', geometry=mapping(LineString([(1, 1), (20, 1)])))
    with pytest.raises(ValueError, match='NEW_TREE_OUTSIDE_FROZEN_PM_SCOPE'):
        eja.preserve_service_scope(seed, tree)


def test_engine_schema_exports_141_fields_with_one_pm_and_no_nro():
    engine = Path(__file__).resolve().parents[2] / '.worktrees/g0-contracts-20261014/project'
    if not engine.exists():
        pytest.skip('Read-only engine snapshot unavailable')
    eja.engine({'engine_root': str(engine)})
    schema = eja.module('eight_layer_output').load_schema()
    pm = dict.fromkeys(schema['SITE'])
    pm.update(CODE='IMMUTABLE-SOURCE-PM', TYPE='PM')
    package = {'publication_status': 'PROVISIONAL', 'schema': schema,
               'layers': {name: [] for name in eja.BUSINESS_LAYERS}}
    package['layers']['SITE'] = [{'properties': pm, 'geometry': mapping(Point(0, 0))}]
    proof = eja.validate_export_contract(package)
    assert proof['business_fields'] == 141
    assert proof['site'] == 1
    assert proof['fabricated_nro'] is False


def test_private_lead_cannot_jump_unknown():
    record = eja.conservative_record(surface())
    policy = {'public_allowed': eja.union_rows(record['layers']['routing_surface_candidates']),
              'buildings': {'B': box(8, 2, 10, 4)}, 'fixed_entry_endpoint_exceptions': []}
    assert not eja.private_ground_allowed(LineString([(2, 3), (9, 3)]), 'B', policy)
    assert eja.private_ground_allowed(LineString([(7, 3), (9, 3)]), 'B', policy)


def test_explicit_unknown_is_forbidden_even_inside_owned_building():
    policy = {'public_allowed': box(0, 0, 3, 4), 'buildings': {'B': box(3, 0, 6, 4)},
              'fixed_entry_endpoint_exceptions': [], '_unknown_ground': box(4, 0, 5, 4)}
    assert not eja.private_ground_allowed(LineString([(2, 2), (5.5, 2)]), 'B', policy)


def test_private_polyline_uses_owned_corner_without_opening_unknown(monkeypatch):
    from shapely.geometry import Polygon
    owner = Polygon([(2, 0), (6, 0), (6, 6), (4, 6), (4, 2), (2, 2)])
    target = Point(5, 5)
    policy = {'public_allowed': box(0, 0, 2, 6), 'buildings': {'B': owner},
              'other_buildings': [], 'scope': box(0, 0, 8, 8),
              '_unknown_ground': box(2, 2, 4, 6), 'fixed_entry_endpoint_exceptions': []}
    monkeypatch.setattr(eja, 'check_line', lambda line, road: True)
    assert not eja.private_ground_allowed(LineString([(1, 1), (5, 5)]), 'B', policy)
    rows = eja.private_polyline_options({'host': Point(1, 1)}, target, 'B', policy, {}, seconds=2)
    assert rows and rows[0]['node'] == 'host'
    line = eja.shape(rows[0]['geometry'])
    assert len(line.coords) >= 3 and line.intersection(policy['_unknown_ground']).length == 0
    assert Point(line.coords[-1]).equals(target)
    assert policy['public_allowed'].equals(box(0, 0, 2, 6))


def test_length_ranking_ignores_prices():
    a = {'candidate': 'A', 'accounting': {'total_mad': 1e9, 'length_objective_m': 10}}
    b = {'candidate': 'B', 'accounting': {'total_mad': 1, 'length_objective_m': 11}}
    assert eja.selection_key(a, 'LENGTH') < eja.selection_key(b, 'LENGTH')
    assert eja.selection_key(a, 'COST') > eja.selection_key(b, 'COST')


def test_visibility_proposals_are_bounded_and_cover_all_directions():
    import math
    points = [Point(radius*math.cos(angle), radius*math.sin(angle))
              for angle in [i*2*math.pi/32 for i in range(32)] for radius in range(1, 41)]
    selected = eja.visibility_subset(range(len(points)), points, Point(0, 0), 128)
    assert len(selected) <= 128
    assert all(any(i in selected for i in range(sector*40, (sector+1)*40)) for sector in range(32))


def test_zero_budget_is_rejected():
    with pytest.raises(ValueError, match='BUDGET'):
        eja.budget({'budgets': {'graph_seconds': 0}}, 'graph_seconds', 100)


def test_hard_timeout_kills_worker_and_records_stage(tmp_path, monkeypatch):
    class FakeProcess:
        killed = False
        def __init__(self, *args, **kwargs):
            pass
        def wait(self, timeout=None):
            if not self.killed:
                raise eja.subprocess.TimeoutExpired('synthetic worker', timeout)
            return -9
        def kill(self):
            self.killed = True
    monkeypatch.setattr(eja.subprocess, 'Popen', FakeProcess)
    monkeypatch.setattr(eja, 'stop_process_tree', lambda child: (child.kill(), child.wait()), raising=False)
    request = {'output_directory': str(tmp_path)}
    with pytest.raises(TimeoutError, match='COMPUTE_BUDGET_EXCEEDED'):
        eja.bounded_job(request, 'graph', {}, .01, 'synthetic-timeout')
    timing = eja.read(tmp_path / 'stage-timings.json')[0]
    assert timing['status'] == 'TIMEOUT'
    assert timing['elapsed_seconds'] >= 0
    assert timing['started_utc'] and timing['finished_utc']


def test_timeout_uses_owned_tree_termination(tmp_path, monkeypatch):
    stopped = []
    class FakeProcess:
        def __init__(self, *args, **kwargs):
            pass
        def wait(self, timeout=None):
            raise eja.subprocess.TimeoutExpired('synthetic launcher', timeout)
        def kill(self):
            pass
    monkeypatch.setattr(eja.subprocess, 'Popen', FakeProcess)
    monkeypatch.setattr(eja, 'stop_process_tree', lambda child: stopped.append(child), raising=False)
    with pytest.raises(TimeoutError):
        eja.bounded_job({'output_directory': str(tmp_path)}, 'graph', {}, .01, 'tree-timeout')
    assert len(stopped) == 1


def test_repeated_phase_keeps_previous_logs_and_results(tmp_path, monkeypatch):
    class FakeProcess:
        returncode = 0
        def __init__(self, command, **kwargs):
            eja.dump(command[-1], {'status': 'PASS', 'result': {'fresh': True}})
        def wait(self, timeout=None):
            return 0
    monkeypatch.setattr(eja.subprocess, 'Popen', FakeProcess)
    for _ in range(2):
        eja.bounded_job({'output_directory': str(tmp_path)}, 'graph', {}, 1, 'fresh-graph')
    assert len(list((tmp_path / '.jobs').glob('*.result.json'))) == 2
    assert len({r['identifier'] for r in eja.read(tmp_path / 'stage-timings.json')}) == 2


def test_unknown_is_not_silently_buffered_open():
    source = surface()
    source['routing_policy'] = {'building_boundary_tolerance_m': 1.5, 'ground_boundary_tolerance_m': 1.5}
    record = eja.conservative_record(source)
    assert record['routing_policy']['ground_boundary_tolerance_m'] == 0
    assert record['routing_policy']['construction_permission_confirmed'] is False


def test_planarized_source_pm_lead_is_preserved_but_not_expanded(monkeypatch):
    import networkx as nx
    graph = nx.Graph()
    graph.add_edge('root', 'split', geometry=mapping(LineString([(0, 0), (1, 0)])))
    graph.add_edge('split', 'public', geometry=mapping(LineString([(1, 0), (2, 0)])))
    for n, xy in [('root', (0, 0)), ('split', (1, 0)), ('public', (2, 0))]:
        graph.nodes[n]['geometry'] = mapping(Point(xy))
    policy = {'public_allowed': box(1.5, -1, 5, 1), 'buildings': {},
              '_fixed_pm_lead': LineString([(0, 0), (2, 0)])}
    monkeypatch.setattr(eja, 'check_line', lambda line, road: True)
    eja.audit_tree(graph, {}, policy, {})
    graph['root']['split']['geometry'] = mapping(LineString([(0, 0), (1, .1)]))
    with pytest.raises(ValueError, match='TREE_'):
        eja.audit_tree(graph, {}, policy, {})


def test_tree_audit_rejects_stale_edge_coordinates_after_node_move(monkeypatch):
    import networkx as nx
    graph = nx.Graph()
    graph.add_node('root', geometry=mapping(Point(0, 0)))
    graph.add_node('host', geometry=mapping(Point(2, 0)))
    graph.add_edge('root', 'host', geometry=mapping(LineString([(0, 0), (1, 0)])))
    policy = {'public_allowed': box(-1, -1, 5, 5), 'buildings': {},
              '_fixed_pm_lead': LineString([(0, 0), (1, 0)])}
    monkeypatch.setattr(eja, 'check_line', lambda line, road: True)
    with pytest.raises(ValueError, match='TREE_EDGE_ENDPOINT'):
        eja.audit_tree(graph, {}, policy, {})


def test_synthetic_fresh_graph_tree_and_partition(tmp_path):
    """Use declared source counts on tiny invented geometry, never a project solve."""
    from pyproj import Transformer
    engine = Path(__file__).resolve().parents[2] / '.worktrees/g0-contracts-20261014/project'
    if not engine.exists():
        pytest.skip('Read-only engine snapshot unavailable')
    inv = Transformer.from_crs(32629, 4326, always_xy=True).transform
    inp, out = tmp_path / 'input', tmp_path / 'output'
    inp.mkdir()
    # A graph-only fixture still declares the complete source inventory;
    # absent layer contents are explicit, rather than omitted source layers.
    layers = {name: [] for name in ('SITE','IMB','BOITE','PTECH','CABLE','INFRASTRUCTURE','ZPM','ZNRO')}
    layers['SITE'] = [{'CODE': 'PM', 'TYPE': 'PM', 'geometry': mapping(Point(inv(543000, 3676000)))}]
    buildings, roofs = {}, []
    serial = 0
    for i in range(47):
        code = 'B' + str(i)
        x, y = 543003 + i % 7 * 4, 3676003 + i // 7 * 4
        roof = box(x, y, x + 2, y + 2)
        demand = 22 if i == 46 else 17
        slots = []
        count = 1 if i == 46 else 2
        for j in range(count):
            serial += 1
            key = 'P' + str(serial)
            p = Point(x + .5 + j, y + 1)
            layers['BOITE'].append({'CODE': key, 'TYPE': 'PBO', 'geometry': mapping(Point(inv(p.x, p.y)))})
            slots.append({'source_pbo_codes': [key], 'capacity': 24 if count == 1 else 12,
                          'units': demand if count == 1 else 9 - j, 'geometry': mapping(p)})
        buildings[code] = dict(entry_node='entry:' + code, slots=slots, units=demand,
            source_pbo_codes=[s['source_pbo_codes'][0] for s in slots], pm_code='PM',
            ports=sum(s['capacity'] for s in slots), riser_geometries=[], owned_roof_indices=[i])
        layers['IMB'].append({'CODE': code, 'NB_LOC_TOT': demand, 'geometry': mapping(Point(inv(x + 1, y + 1)))})
        roofs.append({'properties': {'CODE': code}, 'geometry': mapping(roof)})
    record = {'crs': 'EPSG:32629', 'layers': {'buildings': roofs,
        'routing_surface_candidates': [{'geometry': mapping(box(542999, 3675999, 543033, 3676033))}],
        'design_scope': [{'geometry': mapping(box(542999, 3675999, 543033, 3676033))}],
        'roads': [{'geometry': mapping(box(542990, 3676040, 543040, 3676044))}],
        'unconfirmed_ground': [], 'obstacles_static': []}}
    eja.dump(inp / 'design-surfaces.json', record)
    eja.dump(inp / 'original-records.json', {'crs': 'EPSG:4326', 'layers': layers})
    eja.dump(inp / 'buildings.json', buildings)
    for name in eja.FIXED_INPUTS:
        if not (inp / (name + '.json')).exists():
            eja.dump(inp / (name + '.json'), {})
    request = dict(engine_root=str(engine), input_directory=str(inp), output_directory=str(out),
                   group_counts=[4, 5, 6], budgets={'group_seconds': .002})
    graph = eja.graph_job(request, {})
    assert graph['old_selected_routes_used'] is False
    assert graph['buildings'] == 47
    tree = eja.tree_job(request, {'mode': 'LENGTH', 'guide': 'SPT'})
    rows = eja.partition_job(request, {k: tree[k] for k in ['tree', 'guide', 'mode']})
    assert rows
    assert all(r['mode'] == 'LENGTH' for r in rows)


def test_private_entry_rejects_longitudinal_road_travel():
    engine = Path(__file__).resolve().parents[2] / '.worktrees/g0-contracts-20261014/project'
    if not engine.exists():
        pytest.skip('Read-only engine snapshot unavailable')
    eja.engine({'engine_root': str(engine)})
    reviewed = eja.module('reviewed_surface_routing')
    record = surface()
    record['layers']['buildings'][0]['geometry'] = mapping(box(18, 11, 20, 13))
    record['layers']['design_scope'][0]['geometry'] = mapping(box(-1, 0, 25, 25))
    record['layers']['routing_surface_candidates'][0]['geometry'] = mapping(box(-1, 0, 25, 25))
    record['layers']['unconfirmed_ground'] = []
    record['layers']['roads'] = [{'geometry': mapping(box(5, 10, 15, 15))}]
    policy = reviewed.admit_surfaces(eja.conservative_record(record), tolerance_m=0)
    road = reviewed.road_policy(policy['roads'], verge_m=1.)
    assert reviewed.entry_line(Point(1, 12), Point(19, 12), 'B', policy) is not None
    assert eja.private_line(Point(1, 12), Point(19, 12), 'B', policy, road) is None


def test_order_budget_skips_reverse_duplicate_and_includes_geometric_order():
    orders = [['a', 'b', 'c', 'd'], ['d', 'c', 'b', 'a'], ['a', 'c', 'b', 'd']]
    assert eja.diverse_partition_orders(orders, 2) == [(0, orders[0]), (2, orders[2])]


def portable_engine():
    root = Path(__file__).resolve().parents[2]
    engine = root / '.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
    if not engine.exists():
        pytest.skip('Portable runtime unavailable')
    eja.engine({'engine_root': str(engine)})
    return engine


def test_support_price_probe_reuses_actual_roof_road_and_site_rules():
    portable_engine()
    schema = eja.module('eight_layer_output').load_schema()
    seed = {'crs': 'EPSG:32629', 'schema': schema, 'layers': {k: [] for k in schema}}
    def row(layer, point, **values):
        props = dict.fromkeys(schema[layer]); props.update(values)
        return {'geometry': mapping(point), 'properties': props}
    seed['layers']['SITE'] = [row('SITE', Point(0, 0), CODE='PM', TYPE='PM')]
    seed['layers']['IMB'] = [row('IMB', Point(5, 5), CODE='B')]
    raw = {'metric_crs': 'EPSG:32629', 'access_evidence': {'__surface__': {
        'roofs': [mapping(box(4, 4, 6, 6))], 'pavement': mapping(box(6, 3, 7, 4))}}}
    points = {'inside': Point(5, 5), 'facade': Point(6.5, 5), 'far': Point(9, 5),
              'road': Point(6.5, 3.5), 'site': Point(0, 0)}
    prices, audit = eja.support_price_catalog(points, seed, {'crs': 'EPSG:32629', 'layers': {}}, {}, raw)
    assert prices == {'inside': 150., 'facade': 100., 'far': 6000., 'road': 6000., 'site': 6000.}
    assert audit['classifier'] == 'construction_support_choices.propose_building_supports'
    assert seed['layers']['PTECH'] == []


def test_real_physical_refinement_shortens_tree_without_reading_length_prices():
    portable_engine()
    import networkx as nx
    graph = nx.Graph()
    positions = {'root': (0, 0), 'anchor': (1, 0), 'hub': (4, 4),
                 'entry:A': (8, 0), 'entry:B': (8, 2)}
    for n, xy in positions.items(): graph.add_node(n, geometry=mapping(Point(xy)))
    for a, b in [('root', 'anchor'), ('anchor', 'hub'), ('hub', 'entry:A'), ('hub', 'entry:B')]:
        line = LineString([positions[a], positions[b]])
        graph.add_edge(a, b, geometry=mapping(line), length_m=line.length)
    public = graph.copy(); public.add_node('proposal', geometry=mapping(Point(4, 1)))
    policy = {'public_allowed': box(-2, -2, 12, 12), 'buildings': {},
              '_fixed_pm_lead': LineString([(0, 0), (1, 0)]), '_unknown_ground': box(30, 30, 31, 31)}
    road = eja.module('reviewed_surface_routing').road_policy(box(20, 20, 22, 22), verge_m=1.)
    def forbidden_price(point): raise AssertionError('LENGTH read prices')
    revised, audit = eja.refine_physical_tree(graph, public,
        {'entry:A': {'units': 6, 'ports': 12}, 'entry:B': {'units': 6, 'ports': 12}},
        {}, policy, road, 'LENGTH', forbidden_price,
        {'budgets': {'feedback_seconds': .1, 'junction_seconds': .5}})
    assert sum(d['length_m'] for _, _, d in revised.edges(data=True)) < 13
    assert audit['junction']['moves']
    assert graph.nodes['hub']['geometry'] == mapping(Point(4, 4))
    assert revised['root']['anchor'] == graph['root']['anchor']
    locked, audit = eja.refine_physical_tree(graph, public,
        {'entry:A': {'units': 6, 'ports': 12}, 'entry:B': {'units': 6, 'ports': 12}},
        {}, policy, road, 'LENGTH', forbidden_price,
        {'refine_feedback': False, 'junction_locked_nodes': ['hub'], 'budgets': {'junction_seconds': .5}})
    assert locked.nodes['hub']['geometry'] == mapping(Point(4, 4))
    assert not audit['junction']['moves']


def test_screen_dedupe_keeps_cost_price_context_but_ignores_prices_in_length(tmp_path):
    tree = {'nodes': {'root': {'geometry': mapping(Point(0, 0)), 'support_cost_mad': 6000.}},
            'edges': [{'geometry': mapping(LineString([(0, 0), (1, 0)]))}]}
    plan = tmp_path/'plan.json'; eja.dump(plan, {'groups': [{'targets': ['entry:A']}]})
    rows = []
    for i, price in enumerate([6000., 100., 100.]):
        tree['nodes']['root']['support_cost_mad'] = price
        path = tmp_path/('tree' + str(i) + '.json'); eja.dump(path, tree)
        rows.append({'candidate': str(i), 'mode': 'COST', 'tree': str(path), 'plan': str(plan)})
    assert [r['candidate'] for r in eja.unique_screen_rows(rows)] == ['0', '1']
    assert len(eja.unique_screen_rows([dict(r, mode='LENGTH') for r in rows])) == 1


def test_refine_job_emits_feasible_archive_and_keeps_source_tree(tmp_path, monkeypatch):
    portable_engine()
    import networkx as nx
    graph = nx.Graph()
    positions = {'root': (0, 0), 'anchor': (1, 0), 'hub': (4, 4),
                 'entry:A': (8, 0), 'entry:B': (8, 2)}
    for n, xy in positions.items(): graph.add_node(n, geometry=mapping(Point(xy)))
    for a, b in [('root', 'anchor'), ('anchor', 'hub'), ('hub', 'entry:A'), ('hub', 'entry:B')]:
        line = LineString([positions[a], positions[b]])
        graph.add_edge(a, b, geometry=mapping(line), length_m=line.length)
    public = graph.copy(); public.add_node('proposal', geometry=mapping(Point(4, 1)))
    tree_path = tmp_path/'source-tree.json'; plan_path = tmp_path/'source-plan.json'
    eja.dump(tree_path, eja.serial(graph)); before = tree_path.read_bytes()
    eja.dump(plan_path, {'groups': [{'targets': ['entry:A', 'entry:B'], 'tree_nodes': list(graph)}]})
    eja.dump(tmp_path/'graph/public-graph.json', eja.serial(public))
    policy = {'public_allowed': box(-2, -2, 12, 12), 'buildings': {},
              '_fixed_pm_lead': LineString([(0, 0), (1, 0)]), '_unknown_ground': box(30, 30, 31, 31)}
    road = eja.module('reviewed_surface_routing').road_policy(box(20, 20, 22, 22), verge_m=1.)
    buildings = {n: {'entry_node': 'entry:' + n, 'units': 6, 'ports': 12} for n in ['A', 'B']}
    # Full source-count contracts are an independently covered input boundary;
    # keep every physical and optical optimization call real here.
    monkeypatch.setattr(eja, 'verify_pins', lambda request: {})
    monkeypatch.setattr(eja, 'context', lambda request: (tmp_path, {}, buildings, {}, policy, road))
    request = {'output_directory': str(tmp_path), 'refine_feedback': False,
               'budgets': {'junction_seconds': .5, 'exchange_seconds': .1, 'group_seconds': .01}}
    result = eja.refine_job(request, {'selected': {'candidate': 'seed', 'mode': 'LENGTH',
        'guide': 'MST_NEAR', 'tree': str(tree_path), 'plan': str(plan_path)}})
    assert tree_path.read_bytes() == before
    assert result['rows']
    audit = eja.read(result['audit'])
    assert audit['junction']['moves'] and audit['exchange']['group_solves'] >= 1
    for row in result['rows']:
        plan = eja.read(row['plan'])
        assert sorted(n for g in plan['groups'] for n in g['targets']) == ['entry:A', 'entry:B']
        assert all(g['ports'] <= 288 for g in plan['groups'])
    with pytest.raises(ValueError, match='REFINEMENT_BUDGET'):
        eja.refine_job(dict(request, exchange_proposals_per_pass=0), {'label': 'invalid-budget',
            'selected': {'candidate': 'seed', 'mode': 'LENGTH', 'guide': 'MST_NEAR',
                         'tree': str(tree_path), 'plan': str(plan_path)}})


def test_shared_support_screen_proxy_counts_one_physical_hub_across_feeders():
    portable_engine()
    import networkx as nx
    graph = nx.Graph()
    graph.add_node('root', support_cost_mad=6000.)
    graph.add_node('hub', support_cost_mad=100.)
    graph.add_edges_from([('root', 'hub', {'length_m': 1.}),
                         ('hub', 'a', {'length_m': 1.}), ('hub', 'b', {'length_m': 1.})])
    plan = {'groups': [{'targets': ['a'], 'topology': {'devices': {'hub': 144},
        'links': [{'length_m': 2., 'capacity': 12}]}},
        {'targets': ['b'], 'topology': {'devices': {'hub': 144},
        'links': [{'length_m': 3., 'capacity': 12}]}}]}
    assert eja.shared_plan_screen_score(plan, graph, 'COST') == 7510.
    graph.nodes['hub']['support_cost_mad'] = 'MUST_NOT_READ_PRICE'
    assert eja.shared_plan_screen_score(plan, graph, 'LENGTH') == 5.


def test_segmented_screen_append_preserves_other_guides_without_duplicate_names(tmp_path, monkeypatch):
    monkeypatch.setattr(eja, 'engine', lambda request: tmp_path)
    monkeypatch.setattr(eja, 'verify_pins', lambda request: {})
    def worker(request, name, payload, seconds, identifier):
        if name == 'tree':
            return dict(tree=payload['guide'] + '.json', guide=payload['guide'], mode=payload['mode'])
        return [dict(candidate=payload['guide'] + '-groups4', mode=payload['mode'],
                     guide=payload['guide'], screen_objective_proxy=1., tree=payload['tree'])]
    monkeypatch.setattr(eja, 'bounded_job', worker)
    request = dict(engine_root=str(tmp_path/'engine'), output_directory=str(tmp_path/'out'),
                   screen_append=True, partition_orders=1)
    for guide in ['MST_NEAR', 'LENGTH_SHARE', 'MST_NEAR']:
        eja.run(dict(request, guides={'COST': [guide]}), 'screen', 'COST')
    rows = eja.read(tmp_path/'out/screens/COST/ledger.json')
    assert {row['candidate'] for row in rows} == {'MST_NEAR-groups4', 'LENGTH_SHARE-groups4'}
    assert len(rows) == 2


def test_segmented_screen_failure_keeps_incumbent_but_does_not_claim_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(eja, 'engine', lambda request: tmp_path)
    monkeypatch.setattr(eja, 'verify_pins', lambda request: {})
    path = tmp_path/'out/screens/COST/ledger.json'
    old = [dict(candidate='incumbent', mode='COST', screen_objective_proxy=2.)]
    eja.dump(path, old)
    def timeout(*args, **kwargs): raise TimeoutError('COMPUTE_BUDGET_EXCEEDED:guide')
    monkeypatch.setattr(eja, 'bounded_job', timeout)
    with pytest.raises(ValueError, match='NO_NEW_FEASIBLE_SCREEN_PLANS'):
        eja.run(dict(engine_root=str(tmp_path/'engine'), output_directory=str(tmp_path/'out'),
                     screen_append=True, guides={'COST': ['SPT']}), 'screen', 'COST')
    assert eja.read(path) == old


def test_root_host_mst_variant_chooses_host_before_safe_private_attachment():
    portable_engine()
    import networkx as nx
    graph = nx.Graph()
    for name, xy in [('root', (0, 0)), ('b', (1, 0)), ('a', (10, 0))]:
        graph.add_node(name, geometry=mapping(Point(xy)))
    for a, b in [('root', 'b'), ('b', 'a')]:
        line = LineString([eja.shape(graph.nodes[a]['geometry']), eja.shape(graph.nodes[b]['geometry'])])
        graph.add_edge(a, b, length_m=line.length, geometry=mapping(line))
    options = {'B': [dict(node='a', geometry=mapping(LineString([(10, 0), (10, 1)])), length_m=1.),
                     dict(node='b', geometry=mapping(LineString([(1, 0), (10, 1)])), length_m=82**.5)]}
    near = eja.build_physical_tree(graph, options, 'LENGTH', 'MST_NEAR')
    rooted = eja.build_physical_tree(graph, options, 'LENGTH', 'MST_ROOT')
    assert set(near['entry:B']) == {'a'}
    assert set(rooted['entry:B']) == {'b'}
    assert rooted.degree('entry:B') == 1


def test_rebuild_public_backbone_shortens_detour_without_changing_private_leaves():
    portable_engine()
    import networkx as nx
    public = nx.Graph()
    positions = {'root': (0, 0), 'b': (0, 4), 'c': (4, 4), 'a': (4, 0)}
    for n, xy in positions.items(): public.add_node(n, geometry=mapping(Point(xy)))
    for a, b in [('root', 'b'), ('b', 'c'), ('c', 'a'), ('root', 'a')]:
        line = LineString([positions[a], positions[b]])
        public.add_edge(a, b, geometry=mapping(line), length_m=line.length)
    selected = public.copy(); selected.remove_edge('root', 'a')
    for n, host in [('entry:A', 'a'), ('entry:C', 'c')]:
        xy = positions[host]; end = (xy[0] + .5, xy[1]); line = LineString([xy, end])
        selected.add_node(n, geometry=mapping(Point(end)))
        selected.add_edge(host, n, geometry=mapping(line), length_m=line.length, private_building=n)
    rebuilt = eja.rebuild_public_backbone(public, selected)
    assert sum(d['length_m'] for _, _, d in rebuilt.edges(data=True)) == 9.
    assert selected['a']['entry:A'] == rebuilt['a']['entry:A']
    assert selected['c']['entry:C'] == rebuilt['c']['entry:C']
    assert all(rebuilt.degree(n) == 1 for n in ['entry:A', 'entry:C'])


def test_feedback_geometric_weight_controls_root_distance_tradeoff_without_prices():
    portable_engine()
    import networkx as nx
    graph = nx.Graph(); positions = {'root': (0, 0), 'a': (0, 1), 'p': (0, 10),
        'h': (10, 10), 'entry:H': (10, 9), 'entry:P': (0, 11)}
    for n, xy in positions.items(): graph.add_node(n, geometry=mapping(Point(xy)))
    for a, b in [('root', 'a'), ('a', 'p'), ('p', 'h'), ('h', 'entry:H'), ('p', 'entry:P')]:
        line = LineString([positions[a], positions[b]])
        graph.add_edge(a, b, geometry=mapping(line), length_m=line.length)
    public = graph.copy(); line = LineString([positions['a'], positions['h']])
    public.add_edge('a', 'h', geometry=mapping(line), length_m=line.length)
    targets = {'entry:H': {'units': 100, 'ports': 120}, 'entry:P': {'units': 1, 'ports': 12}}
    policy = {'public_allowed': box(-2, -2, 12, 14), 'buildings': {},
              '_fixed_pm_lead': LineString([(0, 0), (0, 1)]), '_unknown_ground': box(30, 30, 31, 31)}
    road = eja.module('reviewed_surface_routing').road_policy(box(20, 20, 22, 22), verge_m=1.)
    def price(point): raise AssertionError('Geometry-only feedback read prices')
    low, _ = eja.refine_physical_tree(graph, public, targets, {}, policy, road, 'LENGTH', price,
        {'refine_junctions': False, 'feedback_distance_weight': .001, 'budgets': {'feedback_seconds': .2}})
    high, _ = eja.refine_physical_tree(graph, public, targets, {}, policy, road, 'LENGTH', price,
        {'refine_junctions': False, 'feedback_distance_weight': .02, 'budgets': {'feedback_seconds': .2}})
    assert not low.has_edge('a', 'h')
    assert high.has_edge('a', 'h')
    assert high['root']['a'] == graph['root']['a']


def test_price_free_merge_rebalance_can_reduce_feeder_count_and_retains_fixed_tree():
    import networkx as nx
    graph = nx.Graph()
    graph.add_edge('root', 'hub', length_m=1.)
    graph.add_edge('hub', 'a', length_m=2.)
    graph.add_edge('hub', 'b', length_m=2.)
    for n in graph: graph.nodes[n]['support_cost_mad'] = 'PRICE_MUST_NOT_BE_READ'
    targets = {'a': {'units': 6, 'ports': 12}, 'b': {'units': 6, 'ports': 12}}
    groups = [{'targets': ['a']}, {'targets': ['b']}]
    result = eja.merge_rebalance_candidates(graph, 'root', targets, groups, seconds=.1)
    assert result['archive'][0]['groups'] == [['a', 'b']]
    assert result['archive'][0]['cable_proxy_m'] == 5.
    assert groups == [{'targets': ['a']}, {'targets': ['b']}]
    assert len(graph.edges) == 3


def test_merge_rebalance_moves_capacity_to_third_group_before_merging_overload():
    import networkx as nx
    graph = nx.Graph()
    graph.add_weighted_edges_from([('root', 'hub', 1), ('hub', 'left', 10), ('hub', 'right', 10),
        ('left', 'a', 1), ('left', 'd', 1), ('right', 'b', 1), ('right', 'c', 1)], weight='length_m')
    targets = {n: {'units': 1, 'ports': 192 if n == 'c' else 96} for n in ['a', 'b', 'c', 'd']}
    result = eja.merge_rebalance_candidates(graph, 'root', targets,
        [{'targets': ['a', 'b']}, {'targets': ['c']}, {'targets': ['d']}], seconds=.2)
    best = result['archive'][0]
    assert best['groups'] == [['a', 'd'], ['b', 'c']]
    assert best['cable_proxy_m'] == 26.
    assert all(sum(targets[n]['ports'] for n in group) <= 288 for group in best['groups'])


def test_eja_default_shared_entry_false_and_no_solve_option_override():
    from shared_entry_policy import validate_frozen_shared_entry_option
    record=dict(crs='EPSG:32629',layers=dict(buildings=[],routing_surface_candidates=[dict(geometry=mapping(box(0,0,10,10)))],obstacles_static=[]))
    normalized=eja.conservative_record(record)
    assert normalized['routing_policy']['allow_shared_boundary_entry'] is False
    record['project_id']='Plan'  # a copied label cannot change this EJA solver's default
    assert eja.conservative_record(record)['routing_policy']['allow_shared_boundary_entry'] is False
    with pytest.raises(ValueError,match='FROZEN'):
        validate_frozen_shared_entry_option(dict(allow_shared_boundary_entry=True),normalized,project_id='EJA02')


def test_eja_public_audit_rejects_disabled_shared_wall_without_restricting_private_hook(monkeypatch):
    import networkx as nx
    from types import SimpleNamespace
    from manual_graph_constraints import bind_manual_policy
    record=dict(routing_policy=dict(allow_shared_boundary_entry=False),layers=dict(buildings=[dict(geometry=mapping(box(0,0,2,4)),properties={'CODE':'A'}),dict(geometry=mapping(box(2,0,4,4)),properties={'CODE':'B'})]))
    policy=dict(buildings={'A':box(0,0,2,4),'B':box(2,0,4,4)},public_allowed=box(-1,-1,5,5),_fixed_pm_lead=LineString())
    bind_manual_policy(policy,record)
    g=nx.Graph();g.add_node('a',geometry=mapping(Point(2,0)));g.add_node('b',geometry=mapping(Point(2,4)));g.add_edge('a','b',geometry=mapping(LineString([(2,0),(2,4)])))
    monkeypatch.setattr(eja,'check_line',lambda *args:True)
    with pytest.raises(ValueError,match='TREE_SURFACE_CONSTRAINT'):eja.audit_tree(g,{},policy,{})
    g['a']['b']['private_building']='A'
    monkeypatch.setattr(eja,'private_ground_allowed',lambda *args:True)
    eja.audit_tree(g,{'A':{'slots':[dict(geometry=mapping(Point(2,4)))]}},policy,{})
def test_courtyard_candidates_survive_bounded_replay_shortlist():
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    import eja_solver as solver
    rows = [dict(candidate='free'+str(i), guide='MST_NEAR') for i in range(6)]
    rows += [dict(candidate='one', guide='COURTYARD_NEAR'), dict(candidate='shared', guide='COURTYARD_SHARED')]
    # This helper only allocates replay slots; deduplication is done before it.
    selected = solver.replay_family_shortlist(rows, 4)
    assert [r['candidate'] for r in selected] == ['free0','free1','free2','free3','one','shared']


def test_single_entry_isolated_unused_nodes_do_not_break_shared_backbone():
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    import eja_solver as solver
    import networkx as nx
    public=nx.Graph()
    public.add_edge('root','inside',length_m=3)
    public.add_node('irrelevant_isolated')
    selected=public.subgraph(['root','inside']).copy()
    selected.add_edge('inside','entry:B',private_building='B',length_m=1)
    result=solver.rebuild_public_backbone(public,selected)
    assert nx.is_tree(result) and set(result)=={'root','inside','entry:B'}
