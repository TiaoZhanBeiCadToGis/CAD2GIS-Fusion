"""Fill empty address fields in a new GPKG copy; never alter input/geometry."""
from __future__ import annotations

import json
import sqlite3
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

from pyproj import CRS, Transformer
from shapely import from_wkb


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


@lru_cache(maxsize=64)
def decode_geometry(blob):
    if not blob or blob[:2] != b'GP':
        raise ValueError('Not a GeoPackage geometry')
    size = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get((blob[3] >> 1) & 7)
    if size is None:
        raise ValueError('Unsupported GeoPackage envelope')
    return from_wkb(blob[8 + size:])


def _register_geometry_functions(connection):
    connection.create_function('ST_IsEmpty', 1, lambda b: int(decode_geometry(b).is_empty) if b else 1)
    for name, index in (('ST_MinX', 0), ('ST_MinY', 1), ('ST_MaxX', 2), ('ST_MaxY', 3)):
        connection.create_function(name, 1, lambda b, i=index: decode_geometry(b).bounds[i] if b else None)


def _crs(connection, srs_id):
    if srs_id in (0, -1, None):
        return None
    tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'gpkg_spatial_ref_sys' in tables:
        row = connection.execute('SELECT definition FROM gpkg_spatial_ref_sys WHERE srs_id=?', (srs_id,)).fetchone()
        if row and row[0] and row[0] != 'undefined':
            try:
                return CRS.from_user_input(row[0])
            except ValueError:
                return None
    return CRS.from_epsg(4326) if srs_id == 4326 else None


def enrich_gpkg(source, client, *, output=None, write=False, country=None, limit=100):
    source = Path(source).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if write and (not output or not country or len(country) != 2):
        raise ValueError('Writing needs a new output path and two-letter expected country')
    if limit < 1:
        raise ValueError('limit must be positive')
    report = {'fields_written': 0, 'results': [], 'input': str(source), 'output': None, 'dry_run': not write}
    with ExitStack() as stack:
        src = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)
        stack.callback(src.close)
        src.row_factory = sqlite3.Row
        dst = None
        if write:
            output = Path(output).resolve()
            if output == source or output.exists():
                raise ValueError('Refusing to overwrite input or existing output')
            output.parent.mkdir(parents=True, exist_ok=True)
            output.open('xb').close()
            dst = sqlite3.connect(output)
            stack.callback(dst.close)
            src.backup(dst)
            _register_geometry_functions(dst)
            dst.execute('CREATE TABLE IF NOT EXISTS cad2gis_address_audit(layer TEXT, asset_fid INTEGER, result_json TEXT)')
            report['output'] = str(output)
        processed = 0
        for table, geometry_column, srs in src.execute('SELECT table_name,column_name,srs_id FROM gpkg_geometry_columns'):
            if table not in {'SITE', 'BOITE', 'PTECH', 'IMB'}:
                continue
            columns = list(src.execute(f'PRAGMA table_info({_quote(table)})'))
            names = {r['name'] for r in columns}
            targets = names & {'CODE_POSTAL', 'ADRESSSE', 'VILLE'}
            key = next((r['name'] for r in columns if r['pk']), None)
            if not targets or not key:
                continue
            crs = _crs(src, srs)
            transformer = Transformer.from_crs(crs, 4326, always_xy=True) if crs else None
            for row in src.execute(f'SELECT * FROM {_quote(table)}'):
                if processed >= limit:
                    break
                empty = {name for name in targets if row[name] is None or str(row[name]).strip() == ''}
                if not empty:
                    continue
                processed += 1
                item = {'layer': table, 'fid': row[key], 'status': 'UNKNOWN_CRS', 'fields': []}
                result = None
                if transformer:
                    try:
                        geom = decode_geometry(row[geometry_column])
                        if geom.geom_type != 'Point' or geom.is_empty:
                            raise ValueError('Address lookup requires a point')
                        lon, lat = transformer.transform(geom.x, geom.y)
                    except (ValueError, TypeError):
                        item['status'] = 'INVALID_GEOMETRY'
                    else:
                        result = client.lookup(lat, lon, expected_country=country, for_export=True)
                        item['status'] = result.status
                if result and result.status in {'OK', 'NO_POSTCODE'}:
                    if not result.export_allowed:
                        item['status'] = 'EXPORT_NOT_ALLOWED'
                    elif country and result.country_code != country.upper():
                        item['status'] = 'REVIEW_REQUIRED'
                    elif result.status in {'OK', 'NO_POSTCODE'}:
                        values = {'ADRESSSE': result.address, 'CODE_POSTAL': result.postcode, 'VILLE': result.city}
                        item['evidence'] = result.to_dict()
                        for name in sorted(empty):
                            value = values[name]
                            if value is None or not str(value).strip():
                                continue
                            # Preserve long source strings in audit instead of truncating a postcode.
                            if len(str(value)) > {'ADRESSSE': 100, 'VILLE': 50, 'CODE_POSTAL': 10}[name]:
                                continue
                            item['fields'].append(name)
                            if dst:
                                dst.execute(f'UPDATE {_quote(table)} SET {_quote(name)}=? WHERE {_quote(key)}=?', (value, row[key]))
                                report['fields_written'] += 1
                report['results'].append(item)
                if dst:
                    dst.execute('INSERT INTO cad2gis_address_audit VALUES(?,?,?)', (table, row[key], json.dumps(item, ensure_ascii=False)))
        if dst:
            dst.commit()
    return report
