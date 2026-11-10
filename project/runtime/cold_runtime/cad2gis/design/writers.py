"""Versioned, non-publishing candidate packages; source facts are never written.

The GeoPackage is an interoperable preview, the JSON holds full domain records,
and the manifest binds both. Relative coordinates use GPKG's undefined Cartesian
SRS (-1), not a fabricated geographic CRS. This is not a publication service.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import struct
from tempfile import TemporaryDirectory

from pyproj import CRS
from shapely import get_coordinates, to_wkb

from .models import Scenario, ScoreBreakdown, SpatialStatus
from .qgis_adapter import DesignQgisAdapter

SCHEMA_VERSION = '1.0'
SAMPLE_KINDS = frozenset({'REAL_CASE', 'SYNTHETIC_TEST', 'RULE_DEMO'})
PAYLOAD_FILES = frozenset({'proposed_design.gpkg', 'design_summary.json'})


@dataclass
class CandidatePackage:
    scenarios: list[Scenario]
    evidence: dict
    scores: dict[str, ScoreBreakdown]
    alternatives: dict
    sample_kind: str
    output_crs: str | None
    manifest: dict


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def _read_json(path: Path) -> dict:
    def reject_constant(value):
        raise ValueError(f'Nonfinite JSON constant: {value}')

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'Duplicate JSON key: {key}')
            result[key] = value
        return result

    value = json.loads(path.read_text(encoding='utf-8'), parse_constant=reject_constant,
                       object_pairs_hook=unique_keys)
    if not isinstance(value, dict):
        raise ValueError(f'JSON object required: {path.name}')
    return value


def _fingerprint(path: Path) -> dict:
    data = path.read_bytes()
    return {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}


def _versions(scenarios):
    provenance_fields = (
        'source_gpkg_sha256', 'inventory_business_digest', 'profile_digest',
        'gap_decision_digest', 'gap_decision_revision',
    )
    result = []
    for scenario in scenarios:
        record = scenario.to_record()
        version = {key: record[key] for key in
                   ('scenario_id', 'input_version', 'rule_version',
                    'input_manifest_ref', 'profile')}
        version['source_bindings'] = {
            key: record['metadata'][key]
            for key in provenance_fields
            if key in record['metadata']
        }
        result.append(version)
    return result


def _validate(scenarios, sample_kind, output_crs, evidence, scores, alternatives):
    if sample_kind not in SAMPLE_KINDS:
        raise ValueError('Unknown sample_kind')
    if not isinstance(scenarios, (list, tuple)) or not all(isinstance(s, Scenario) for s in scenarios):
        raise TypeError('scenarios must be a sequence of Scenario values')
    # Public dataclasses are mutable. Their serializers call list(...), which
    # would silently turn a malformed string/mapping into false source IDs.
    for scenario in scenarios:
        for candidate in [*scenario.candidate_objects, *scenario.candidate_relations]:
            if (not isinstance(candidate.source_objects, (list, tuple))
                    or not candidate.source_objects
                    or any(not isinstance(ref, str) or not ref.strip() for ref in candidate.source_objects)):
                raise ValueError('source_objects must be a nonempty sequence of source identifiers')
    copied = [Scenario.from_record(s.to_record()) for s in scenarios]
    spatial = {s.spatial_status for s in copied}
    if SpatialStatus.RELATIVE_SPACE in spatial:
        if output_crs is not None or len(spatial) != 1:
            raise ValueError('RELATIVE_SPACE cannot mix with a geographic CRS or other spatial states')
    geometries = [g for s in copied for c in s.candidate_objects
                  for g in (c.original_geometry, c.proposed_geometry) if g is not None]
    _validate_coordinates(geometries)
    if geometries and spatial != {SpatialStatus.RELATIVE_SPACE} and output_crs is None:
        raise ValueError('An explicit output CRS is required for geographic geometry export')
    if output_crs is not None:
        if not isinstance(output_crs, str) or not output_crs.strip():
            raise ValueError('output_crs must be an explicit CRS string')
        CRS.from_user_input(output_crs)  # validate, do not infer or reproject
    for scenario in copied:
        if scenario.schema_version != SCHEMA_VERSION:
            raise ValueError('Unknown scenario schema_version')
        for candidate in [*scenario.candidate_objects, *scenario.candidate_relations]:
            if (candidate.input_version, candidate.rule_version) != (scenario.input_version, scenario.rule_version):
                raise ValueError('Candidate/scenario version mismatch')
    evidence = json.loads(_json(evidence if evidence is not None else {}))
    alternatives = json.loads(_json(alternatives if alternatives is not None else {}))
    scores = {key: ScoreBreakdown.from_record(value.to_record()) for key, value in (scores or {}).items()}
    if not isinstance(evidence, dict) or not isinstance(alternatives, dict):
        raise ValueError('evidence and alternatives must be mappings')
    for candidates in evidence.values():
        if not isinstance(candidates, dict):
            raise ValueError('evidence must be bound to scenario/candidate')
        for records in candidates.values():
            if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
                raise ValueError('evidence must contain lists of record objects')
    DesignQgisAdapter(copied, evidence=evidence, scores=scores, alternatives=alternatives)
    return copied, evidence, scores, alternatives


def _validate_coordinates(geometries):
    # Collections/rings can have different dimensions. Scan each actual
    # coordinate sequence, not NaN placeholders introduced for absent axes.
    pending = list(geometries)
    while pending:
        geometry = pending.pop()
        if geometry.is_empty:
            continue
        if geometry.geom_type.startswith('Multi') or geometry.geom_type == 'GeometryCollection':
            pending.extend(geometry.geoms)
        elif geometry.geom_type == 'Polygon':
            pending.extend([geometry.exterior, *geometry.interiors])
        else:
            options = {'include_z': geometry.has_z}
            if getattr(geometry, 'has_m', False):
                options['include_m'] = True
            if any(not math.isfinite(value) for coordinate in get_coordinates(geometry, **options)
                   for value in coordinate):
                raise ValueError('Candidate geometry contains nonfinite coordinates')


def _srs(output_crs):
    if output_crs is None:
        return -1, 'Undefined Cartesian', 'NONE', -1, 'undefined'
    crs = CRS.from_user_input(output_crs)
    epsg = crs.to_epsg()
    return epsg or 100000, crs.name, 'EPSG' if epsg else 'NONE', epsg or 100000, crs.to_wkt('WKT1_GDAL')


def _geometry_blob(candidate, srs_id):
    geometry = candidate.proposed_geometry
    if geometry is None:
        geometry = candidate.original_geometry
    if geometry is None:
        return None
    body = to_wkb(geometry, flavor='iso', byte_order=1)
    return b'GP' + bytes((0, 17 if geometry.is_empty else 1)) + struct.pack('<i', srs_id) + body


def _reference_rows(output_crs):
    srs_id, name, organization, code, definition = _srs(output_crs)
    rows = [(-1, 'Undefined Cartesian', 'NONE', -1, 'undefined'),
            (0, 'Undefined Geographic', 'NONE', 0, 'undefined'),
            (4326, 'WGS 84', 'EPSG', 4326, CRS.from_epsg(4326).to_wkt('WKT1_GDAL'))]
    if srs_id not in (-1, 0, 4326):
        rows.append((srs_id, name, organization, code, definition))
    return sorted(rows)


def _rows(scenarios, relations=False, srs_id=-1):
    for scenario in scenarios:
        candidates = scenario.candidate_relations if relations else scenario.candidate_objects
        for candidate in candidates:
            record = candidate.to_record()
            common = (candidate.scenario_id, candidate.candidate_id, candidate.candidate_kind.value,
                      candidate.design_status.value, _json(record['source_objects']),
                      candidate.generation_rule, _json(record['constraint_results']), _json(record))
            yield common if relations else (*common, _geometry_blob(candidate, srs_id))


def _write_gpkg(path, scenarios, output_crs):
    srs_id = _srs(output_crs)[0]
    # Connection.__exit__ commits/rolls back, but does not close the handle.
    # Explicit close must precede atomic directory rename on Windows/PyQGIS.
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript('''
            PRAGMA application_id=1196444487;
            PRAGMA user_version=10300;
            CREATE TABLE gpkg_spatial_ref_sys (
                srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY,
                organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL,
                definition TEXT NOT NULL, description TEXT);
            CREATE TABLE gpkg_contents (
                table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE,
                description TEXT DEFAULT '', last_change DATETIME NOT NULL,
                min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER);
            CREATE TABLE gpkg_geometry_columns (
                table_name TEXT NOT NULL, column_name TEXT NOT NULL, geometry_type_name TEXT NOT NULL,
                srs_id INTEGER NOT NULL, z TINYINT NOT NULL, m TINYINT NOT NULL,
                PRIMARY KEY (table_name, column_name));
        ''')
        conn.executemany('INSERT INTO gpkg_spatial_ref_sys(srs_id,srs_name,organization,organization_coordsys_id,definition) VALUES (?,?,?,?,?)', _reference_rows(output_crs))
        now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
        for table, relations in [('candidate_objects', False), ('candidate_relations', True)]:
            geometry_column = '' if relations else ', geom GEOMETRY'
            conn.execute(f'''CREATE TABLE {table} (
                fid INTEGER PRIMARY KEY, scenario_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
                kind TEXT NOT NULL, status TEXT NOT NULL, source_objects TEXT NOT NULL,
                generation_rule TEXT NOT NULL, constraint_result TEXT NOT NULL,
                record_json TEXT NOT NULL {geometry_column}, UNIQUE(scenario_id, candidate_id))''')
            conn.execute('INSERT INTO gpkg_contents(table_name,data_type,identifier,last_change,srs_id) VALUES (?,?,?,?,?)',
                         (table, 'attributes' if relations else 'features', table, now, None if relations else srs_id))
            if not relations:
                conn.execute('INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)',
                             (table, 'geom', 'GEOMETRY', srs_id, 2, 2))
            placeholders = ','.join('?' for _ in range(8 if relations else 9))
            conn.executemany(f'INSERT INTO {table} VALUES (NULL,{placeholders})',
                             _rows(scenarios, relations, srs_id))


def write_candidate_package(scenarios, output_dir, *, sample_kind='SYNTHETIC_TEST',
                            output_crs=None, evidence=None, scores=None, alternatives=None):
    """Write to a new directory atomically; existing targets are never replaced."""
    destination = Path(output_dir).absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f'Candidate output already exists: {destination}')
    scenarios, evidence, scores, alternatives = _validate(
        scenarios, sample_kind, output_crs, evidence, scores, alternatives)
    summary = {'schema_version': SCHEMA_VERSION, 'sample_kind': sample_kind, 'output_crs': output_crs,
               'scenarios': [s.to_record() for s in scenarios], 'evidence': evidence,
               'scores': {k: v.to_record() for k, v in scores.items()}, 'alternatives': alternatives}
    summary_text = _json(summary)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Keep the TemporaryDirectory container until after rename for automatic
    # failure cleanup; the successfully moved package no longer lives inside it.
    with TemporaryDirectory(prefix='.candidate-', dir=destination.parent) as temporary:
        package_dir = Path(temporary) / 'package'
        package_dir.mkdir()
        _write_gpkg(package_dir/'proposed_design.gpkg', scenarios, output_crs)
        (package_dir/'design_summary.json').write_text(summary_text, encoding='utf-8')
        manifest = {'schema_version': SCHEMA_VERSION, 'sample_kind': sample_kind,
                    'output_crs': output_crs, 'publication_status': 'NOT_PUBLISHED',
                    'created_at': datetime.now(timezone.utc).isoformat(),
                    'scenarios': _versions(scenarios),
                    'files': {name: _fingerprint(package_dir/name) for name in sorted(PAYLOAD_FILES)}}
        (package_dir/'run_manifest.json').write_text(_json(manifest), encoding='utf-8')
        load_candidate_package(package_dir)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f'Candidate output already exists: {destination}')
        package_dir.rename(destination)
    return manifest


def _safe_file(directory, name):
    path = directory / name
    if path.is_symlink() or not path.is_file() or path.resolve().parent != directory:
        raise ValueError(f'Missing or unsafe candidate package file: {name}')
    return path


def _verify_gpkg(path, scenarios, output_crs):
    srs_id = _srs(output_crs)[0]
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
            conn.execute('PRAGMA query_only=ON')
            conn.execute('PRAGMA trusted_schema=OFF')
            if conn.execute('PRAGMA application_id').fetchone()[0] != 1196444487:
                raise ValueError('GPKG application ID mismatch')
            references = conn.execute('SELECT srs_id,srs_name,organization,organization_coordsys_id,definition FROM gpkg_spatial_ref_sys ORDER BY srs_id').fetchall()
            if references != _reference_rows(output_crs):
                raise ValueError('GPKG spatial reference definition mismatch')
            contents = conn.execute('SELECT table_name,data_type,identifier,srs_id FROM gpkg_contents ORDER BY table_name').fetchall()
            if contents != [('candidate_objects', 'features', 'candidate_objects', srs_id),
                            ('candidate_relations', 'attributes', 'candidate_relations', None)]:
                raise ValueError('GPKG content metadata mismatch')
            if conn.execute('SELECT table_name,column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns').fetchall() != [('candidate_objects', 'geom', 'GEOMETRY', srs_id, 2, 2)]:
                raise ValueError('GPKG geometry/CRS metadata mismatch')
            for table, relations in [('candidate_objects', False), ('candidate_relations', True)]:
                columns = 'scenario_id,candidate_id,kind,status,source_objects,generation_rule,constraint_result,record_json'
                if not relations:
                    columns += ',geom'
                actual = conn.execute(f'SELECT {columns} FROM {table} ORDER BY fid').fetchall()
                if actual != list(_rows(scenarios, relations, srs_id)):
                    raise ValueError('GPKG candidate rows disagree with JSON summary')
    except sqlite3.Error as exc:
        raise ValueError('Invalid candidate GPKG') from exc


def load_candidate_package(output_dir):
    """Validate paths, hashes, versions and both representations before use."""
    directory = Path(output_dir).absolute()
    if directory.is_symlink():
        raise ValueError('Candidate package directory must not be a symlink')
    directory = directory.resolve(strict=True)
    manifest = _read_json(_safe_file(directory, 'run_manifest.json'))
    if manifest.get('schema_version') != SCHEMA_VERSION or manifest.get('publication_status') != 'NOT_PUBLISHED':
        raise ValueError('Unknown schema_version or unsupported publication_status')
    files = manifest.get('files')
    if not isinstance(files, dict) or set(files) != PAYLOAD_FILES:
        raise ValueError('Manifest must name exactly the fixed safe payload files')
    for name, fingerprint in files.items():
        if _fingerprint(_safe_file(directory, name)) != fingerprint:
            raise ValueError(f'Candidate file hash/size mismatch: {name}')
    summary = _read_json(directory/'design_summary.json')
    if set(summary) != {'schema_version', 'sample_kind', 'output_crs', 'scenarios', 'evidence', 'scores', 'alternatives'}:
        raise ValueError('Unknown candidate summary structure')
    for key in ('schema_version', 'sample_kind', 'output_crs'):
        if summary[key] != manifest.get(key):
            raise ValueError(f'Manifest/summary mismatch: {key}')
    scenarios, evidence, scores, alternatives = _validate(
        [Scenario.from_record(s) for s in summary['scenarios']], summary['sample_kind'], summary['output_crs'],
        summary['evidence'], {k: ScoreBreakdown.from_record(v) for k, v in summary['scores'].items()}, summary['alternatives'])
    if [scenario.to_record() for scenario in scenarios] != summary['scenarios']:
        raise ValueError('Candidate records require a lossless model roundtrip')
    if manifest.get('scenarios') != _versions(scenarios):
        raise ValueError('Manifest/summary scenario versions mismatch')
    _verify_gpkg(directory/'proposed_design.gpkg', scenarios, summary['output_crs'])
    return CandidatePackage(scenarios, evidence, scores, alternatives,
                            summary['sample_kind'], summary['output_crs'], manifest)
