from __future__ import annotations

import copy
import importlib
import json
import sqlite3

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point

from cad2gis.design.models import CandidateObject, CandidateRelation, Scenario, ScoreBreakdown


def fixture_scenario():
    common = dict(scenario_id='test-s', candidate_kind='DESIGN_CANDIDATE',
                  source_objects=['test-source'], generation_rule='test-only',
                  design_reason='synthetic writer test', input_version='test-v1',
                  rule_version='test-r1', confidence=0.5)
    return Scenario(
        scenario_id='test-s', mode='COMPLETION', spatial_status='RELATIVE_SPACE',
        input_version='test-v1', rule_version='test-r1', input_manifest_ref='test/manifest.json',
        profile='SYNTHETIC_TEST', candidate_objects=[
            CandidateObject(candidate_id='p', feature_type='BOITE', **common,
                            original_geometry=Point(1.12345678912345, 2),
                            proposed_geometry=Point(3.12345678912345, 4)),
            CandidateObject(candidate_id='l', feature_type='CABLE', **common,
                            proposed_geometry=LineString([(1, 2), (3, 4)])),
            CandidateObject(candidate_id='n', feature_type='BOITE', **common),
        ], candidate_relations=[CandidateRelation(candidate_id='r', relation_type='FEEDS',
                   source_object_id='p', target_object_id='l', **common)],
    )


@pytest.fixture
def api():
    return importlib.import_module('cad2gis.design.writers')


def test_package_roundtrip_preserves_precision_provenance_and_non_geometry_relations(api, tmp_path):
    scenario = fixture_scenario()
    before = scenario.to_record()
    evidence = {'test-s': {'p': [{'reference': 'test/source.json'}]}}
    scores = {'test-s': ScoreBreakdown(components={'coverage': None}, eligible=False)}
    alternatives = {'test-s': {'p': ['n']}}
    directory = tmp_path / 'new'
    api.write_candidate_package([scenario], directory, evidence=evidence,
                                scores=scores, alternatives=alternatives)
    package = api.load_candidate_package(directory)
    assert package.scenarios[0].to_record() == before == scenario.to_record()
    assert package.evidence == evidence
    assert package.scores['test-s'].to_record() == scores['test-s'].to_record()
    assert package.alternatives == alternatives
    assert package.sample_kind == 'SYNTHETIC_TEST' and package.output_crs is None
    assert package.manifest['publication_status'] == 'NOT_PUBLISHED'
    assert {p.name for p in directory.iterdir()} == {
        'proposed_design.gpkg', 'design_summary.json', 'run_manifest.json'}
    objects = gpd.read_file(directory / 'proposed_design.gpkg', layer='candidate_objects')
    assert objects.geometry.iloc[0].wkb_hex == scenario.candidate_objects[0].proposed_geometry.wkb_hex
    assert list(objects.candidate_id) == ['p', 'l', 'n']
    # GDAL may expose the standard undefined Cartesian SRS as LOCAL_CS;
    # it is neither geographic/projected nor an asserted real-world CRS.
    assert objects.crs is None or (not objects.crs.is_geographic and not objects.crs.is_projected)
    relations = gpd.read_file(directory / 'proposed_design.gpkg', layer='candidate_relations')
    assert relations.iloc[0].candidate_id == 'r' and 'geometry' not in relations.columns


@pytest.mark.parametrize('kind', ['REAL_CASE', 'RULE_DEMO', 'SYNTHETIC_TEST'])
def test_empty_package_is_explicit_not_a_fabricated_candidate(api, tmp_path, kind):
    directory = tmp_path / 'empty'
    api.write_candidate_package([], directory, sample_kind=kind)
    assert api.load_candidate_package(directory).scenarios == []
    assert len(gpd.read_file(directory / 'proposed_design.gpkg', layer='candidate_objects')) == 0


def test_explicit_geographical_crs_required_and_relative_not_falsely_georeferenced(api, tmp_path):
    relative = fixture_scenario()
    with pytest.raises(ValueError, match='RELATIVE_SPACE'):
        api.write_candidate_package([relative], tmp_path/'bad', output_crs='EPSG:4326')
    from cad2gis.design.models import SpatialStatus
    geo = copy.deepcopy(relative)
    geo.spatial_status = SpatialStatus.GEOREFERENCED
    with pytest.raises(ValueError, match='CRS'):
        api.write_candidate_package([geo], tmp_path/'bad')
    api.write_candidate_package([geo], tmp_path/'geo', output_crs='EPSG:4326')
    assert api.load_candidate_package(tmp_path/'geo').output_crs == 'EPSG:4326'
    frame = gpd.read_file(tmp_path/'geo'/'proposed_design.gpkg', layer='candidate_objects')
    assert frame.crs.to_epsg() == 4326


@pytest.mark.parametrize('mutation', ['duplicate_scenario', 'duplicate_candidate', 'version',
                         'schema', 'kind', 'nan', 'geometry_nonfinite', 'evidence', 'alternatives', 'mixed_crs'])
def test_writer_rejects_invalid_inputs_without_creating_success_directory(api, tmp_path, mutation):
    scenario = fixture_scenario()
    scenarios = [scenario]
    kwargs = {}
    if mutation == 'duplicate_scenario':
        scenarios.append(scenario)
    elif mutation == 'duplicate_candidate':
        scenario.candidate_objects.append(scenario.candidate_objects[0])
    elif mutation == 'version':
        scenario.candidate_objects[0].input_version = 'different'
    elif mutation == 'schema':
        scenario.schema_version = '999'
    elif mutation == 'kind':
        kwargs['sample_kind'] = 'REALISH'
    elif mutation == 'nan':
        kwargs['evidence'] = {'test-s': {'p': [{'x': float('nan')}]}}
    elif mutation == 'geometry_nonfinite':
        scenario.candidate_objects[0].proposed_geometry = Point(float('inf'), 2)
    elif mutation == 'evidence':
        kwargs['evidence'] = {'test-s': {'unknown': []}}
    elif mutation == 'alternatives':
        kwargs['alternatives'] = {'test-s': {'p': ['unknown']}}
    elif mutation == 'mixed_crs':
        from cad2gis.design.models import SpatialStatus
        other = Scenario.from_record(scenario.to_record())
        other.scenario_id = 'geo'
        other.candidate_objects = []
        other.candidate_relations = []
        other.spatial_status = SpatialStatus.GEOREFERENCED
        scenarios.append(other)
    with pytest.raises((ValueError, TypeError)):
        api.write_candidate_package(scenarios, tmp_path/'out', **kwargs)
    assert not (tmp_path/'out').exists()


def test_existing_destination_and_failed_write_leave_fact_files_unchanged(api, tmp_path, monkeypatch):
    facts = tmp_path/'facts'
    facts.mkdir()
    source = facts/'source.txt'
    source.write_text('read only evidence')
    with pytest.raises(FileExistsError):
        api.write_candidate_package([fixture_scenario()], facts)
    assert source.read_text() == 'read only evidence'
    def fail(*args, **kwargs):
        raise OSError('disk test failure')
    monkeypatch.setattr(api, '_write_gpkg', fail)
    with pytest.raises(OSError, match='disk test failure'):
        api.write_candidate_package([fixture_scenario()], tmp_path/'new')
    assert {p.name for p in tmp_path.iterdir()} == {'facts'}


@pytest.mark.parametrize('mutation', ['hash', 'missing', 'path', 'schema', 'manifest_version', 'publication'])
def test_loader_rejects_tampering_and_unsafe_manifests(api, tmp_path, mutation):
    directory = tmp_path/'out'
    api.write_candidate_package([fixture_scenario()], directory)
    path = directory/'run_manifest.json'
    manifest = json.loads(path.read_text())
    if mutation == 'hash':
        (directory/'design_summary.json').write_text('{}')
    elif mutation == 'missing':
        (directory/'proposed_design.gpkg').unlink()
    elif mutation == 'path':
        manifest['files']['../outside.json'] = manifest['files'].pop('design_summary.json')
    elif mutation == 'schema':
        manifest['schema_version'] = 'future'
    elif mutation == 'manifest_version':
        manifest['scenarios'][0]['input_version'] = 'forged'
    elif mutation == 'publication':
        manifest['publication_status'] = 'PUBLISHED'
    path.write_text(json.dumps(manifest))
    with pytest.raises((ValueError, OSError)):
        api.load_candidate_package(directory)


@pytest.mark.parametrize('sql', [
    "UPDATE candidate_objects SET candidate_id='forged' WHERE candidate_id='p'",
    "UPDATE gpkg_spatial_ref_sys SET definition='forged' WHERE srs_id=-1",
    "UPDATE gpkg_contents SET data_type='features' WHERE table_name='candidate_relations'",
])
def test_gpkg_and_summary_must_agree_even_with_rehashed_content(api, tmp_path, sql):
    directory = tmp_path/'out'
    api.write_candidate_package([fixture_scenario()], directory)
    with sqlite3.connect(directory/'proposed_design.gpkg') as conn:
        conn.execute(sql)
    import hashlib
    manifest_file = directory/'run_manifest.json'
    manifest = json.loads(manifest_file.read_text())
    data = (directory/'proposed_design.gpkg').read_bytes()
    manifest['files']['proposed_design.gpkg'] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
    manifest_file.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='GPKG'):
        api.load_candidate_package(directory)


def test_loader_rejects_link_escape(api, tmp_path):
    directory = tmp_path/'out'
    api.write_candidate_package([fixture_scenario()], directory)
    summary = directory/'design_summary.json'
    outside = tmp_path/'outside.json'
    summary.rename(outside)
    try:
        summary.symlink_to(outside)
    except OSError:
        pytest.skip('OS does not grant symlink creation permission')
    with pytest.raises(ValueError, match='unsafe'):
        api.load_candidate_package(directory)


@pytest.mark.parametrize('text', ['POINT M (1 2 Infinity)', 'POINT M (1 2 NaN)',
                                  'POINT ZM (1 2 3 Infinity)'])
def test_writer_rejects_nonfinite_measure_coordinates(api, tmp_path, text):
    from shapely import from_wkt
    scenario = fixture_scenario()
    scenario.candidate_objects[0].proposed_geometry = from_wkt(text)
    with pytest.raises(ValueError, match='nonfinite'):
        api.write_candidate_package([scenario], tmp_path/'out')

    # Rehashed JSON is still untrusted input; loading uses the same dimension gate.
    import hashlib
    api.write_candidate_package([fixture_scenario()], tmp_path/'out')
    summary_file = tmp_path/'out'/'design_summary.json'
    summary = json.loads(summary_file.read_text())
    summary['scenarios'][0]['candidate_objects'][0]['proposed_geometry_wkb'] = from_wkt(text).wkb_hex
    summary_file.write_text(json.dumps(summary))
    manifest_file = tmp_path/'out'/'run_manifest.json'
    manifest = json.loads(manifest_file.read_text())
    data = summary_file.read_bytes()
    manifest['files']['design_summary.json'] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
    manifest_file.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='nonfinite'):
        api.load_candidate_package(tmp_path/'out')


@pytest.mark.parametrize(('text', 'iso_type'), [('POINT Z (1 2 3)', 1001),
                                              ('POINT M (1 2 3)', 2001),
                                              ('POINT ZM (1 2 3 4)', 3001)])
def test_gpkg_uses_iso_wkb_preserving_dimensional_geometry(api, tmp_path, text, iso_type):
    import struct
    from shapely import from_wkt, from_wkb
    scenario = fixture_scenario()
    geometry = from_wkt(text)
    scenario.candidate_objects[0].proposed_geometry = geometry
    api.write_candidate_package([scenario], tmp_path/'out')
    with sqlite3.connect(tmp_path/'out'/'proposed_design.gpkg') as conn:
        blob = conn.execute("SELECT geom FROM candidate_objects WHERE candidate_id='p'").fetchone()[0]
    # Independently inspect the body type code after the 8-byte GPKG header.
    assert blob[:3] == b'GP\0'
    assert struct.unpack('<I', blob[9:13])[0] == iso_type
    assert from_wkb(blob[8:]).wkb_hex == geometry.wkb_hex
    assert api.load_candidate_package(tmp_path/'out').scenarios[0].to_record() == scenario.to_record()
    if iso_type == 1001:
        frame = gpd.read_file(tmp_path/'out'/'proposed_design.gpkg', layer='candidate_objects')
        assert frame.geometry.iloc[0].wkb_hex == geometry.wkb_hex


def test_valid_mixed_dimensional_collection_retains_absent_dimension_semantics(api, tmp_path):
    from shapely.geometry import GeometryCollection
    scenario = fixture_scenario()
    scenario.candidate_objects[0].proposed_geometry = GeometryCollection([Point(1, 2), Point(3, 4, 5)])
    api.write_candidate_package([scenario], tmp_path/'out')
    assert api.load_candidate_package(tmp_path/'out').scenarios[0].to_record() == scenario.to_record()


def test_empty_geometry_is_preserved_with_gpkg_empty_flag(api, tmp_path):
    scenario = fixture_scenario()
    scenario.candidate_objects[0].proposed_geometry = Point()
    api.write_candidate_package([scenario], tmp_path/'out')
    assert api.load_candidate_package(tmp_path/'out').scenarios[0].candidate_objects[0].proposed_geometry.is_empty
    with sqlite3.connect(tmp_path/'out'/'proposed_design.gpkg') as conn:
        blob = conn.execute("SELECT geom FROM candidate_objects WHERE candidate_id='p'").fetchone()[0]
    assert blob[3] & 16


@pytest.mark.parametrize('relation', [False, True])
@pytest.mark.parametrize('references', ['test-source', {'test-source': 'evidence'}])
def test_writer_does_not_coerce_mutated_source_reference_containers(api, tmp_path, relation, references):
    scenario = fixture_scenario()
    candidate = (scenario.candidate_relations if relation else scenario.candidate_objects)[0]
    candidate.source_objects = references
    with pytest.raises((ValueError, TypeError), match='source_objects'):
        api.write_candidate_package([scenario], tmp_path/'out')
    assert candidate.source_objects == references


def test_loader_does_not_normalize_malformed_source_references(api, tmp_path):
    import hashlib
    api.write_candidate_package([fixture_scenario()], tmp_path/'out')
    summary_file = tmp_path/'out'/'design_summary.json'
    summary = json.loads(summary_file.read_text())
    summary['scenarios'][0]['candidate_objects'][0]['source_objects'] = 'test-source'
    summary_file.write_text(json.dumps(summary))
    # Make the GPKG agree with the silently coerced model too: coherence alone
    # must not turn a malformed source string into legitimate character IDs.
    coerced = dict(summary['scenarios'][0]['candidate_objects'][0])
    coerced['source_objects'] = list('test-source')
    with sqlite3.connect(tmp_path/'out'/'proposed_design.gpkg') as conn:
        conn.execute('UPDATE candidate_objects SET source_objects=?,record_json=? WHERE candidate_id=?',
                     (json.dumps(coerced['source_objects'], ensure_ascii=False, sort_keys=True),
                      json.dumps(coerced, ensure_ascii=False, sort_keys=True), 'p'))
    manifest_file = tmp_path/'out'/'run_manifest.json'
    manifest = json.loads(manifest_file.read_text())
    data = summary_file.read_bytes()
    manifest['files']['design_summary.json'] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
    gpkg_data = (tmp_path/'out'/'proposed_design.gpkg').read_bytes()
    manifest['files']['proposed_design.gpkg'] = {'sha256': hashlib.sha256(gpkg_data).hexdigest(), 'size': len(gpkg_data)}
    manifest_file.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='lossless'):
        api.load_candidate_package(tmp_path/'out')


@pytest.mark.parametrize('operation', ['write', 'write_failure', 'read', 'read_failure'])
def test_gpkg_connections_close_explicitly_without_garbage_collection(api, tmp_path, monkeypatch, operation):
    path = tmp_path / 'lifecycle.gpkg'
    scenarios = [fixture_scenario()]
    if operation.startswith('read'):
        api._write_gpkg(path, scenarios, None)
    connections = []
    connect = sqlite3.connect

    def tracked_connect(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connections.append(connection)  # Retain references: GC must not release handles for us.
        return connection

    monkeypatch.setattr(api.sqlite3, 'connect', tracked_connect)
    if operation.endswith('failure'):
        def fail(*args, **kwargs):
            raise ValueError('injected row failure')
        monkeypatch.setattr(api, '_rows', fail)
    try:
        action = api._write_gpkg if operation.startswith('write') else api._verify_gpkg
        if operation.endswith('failure'):
            with pytest.raises(ValueError, match='injected row failure'):
                action(path, scenarios, None)
        else:
            action(path, scenarios, None)
        assert len(connections) == 1
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            connections[0].execute('SELECT 1')
    finally:
        for connection in connections:
            connection.close()
