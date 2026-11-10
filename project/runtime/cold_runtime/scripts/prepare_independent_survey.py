"""Trusted source assembly only: IMB + explicitly assumed NRO + raw public OSM.

No BOITE, CABLE, ZPM or previous intelligent-design files are opened here.
Source paths remain in a separate audit file, never in generation input.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET

WORK = Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))

from cad2gis.design.mode_inputs import IMB_FIELDS, prepare_design_input
from cad2gis.scene.models import EngineeringPackage, fingerprint


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def identity(case, kind, native):
    return uuid5(NAMESPACE_URL, 'cad2gis:survey:' + case + ':' + kind + ':' + str(native))


def osm_context(path, case):
    """Preserve OSM node identities: road crossings alone are not junctions."""
    raw = Path(path).read_bytes()
    if len(raw) > 32 * 1024 * 1024 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('PUBLIC_OSM_UNSAFE_OR_TOO_LARGE')
    tree = ET.fromstring(raw)
    nodes = {x.attrib['id']: [float(x.attrib['lon']), float(x.attrib['lat'])] for x in tree.findall('node')}
    result = []
    for way in tree.findall('way'):
        tags = {x.attrib['k']: x.attrib['v'] for x in way.findall('tag')}
        role = 'roads' if 'highway' in tags else 'buildings' if 'building' in tags else None
        if role is None:
            continue
        refs = [x.attrib['ref'] for x in way.findall('nd')]
        if not refs or any(x not in nodes for x in refs):
            raise ValueError('PUBLIC_OSM_MISSING_NODE')
        coords = [nodes[x] for x in refs]
        if role == 'buildings' and (len(coords) < 4 or coords[0] != coords[-1]):
            continue  # open building ways are not obstacle polygons
        geo = dict(type='LineString', coordinates=coords) if role == 'roads' else dict(type='Polygon', coordinates=[coords])
        props = {k: v for k, v in tags.items() if k in {'highway', 'access', 'foot', 'bridge', 'tunnel', 'layer', 'building'}}
        if role == 'roads':
            props['osm_node_ids'] = refs
        props['source_digest'] = hashlib.sha256(raw).hexdigest()
        result.append(dict(fw_uuid=identity(case, 'osm-way', way.attrib['id']), source_uuid=identity(case, 'osm', 'source'),
                           native_id='way/' + way.attrib['id'], role=role, stage='RAW', geometry=geo,
                           crs='EPSG:4326', properties=props))
    return result


def assemble(case, shape_dir, osm_path):
    import geopandas as gpd
    from shapely.geometry import mapping
    import pandas as pd

    shape_dir = Path(shape_dir)
    imb = gpd.read_file(shape_dir / 'IMB.shp').to_crs(4326)
    sites = gpd.read_file(shape_dir / 'SITE.shp').to_crs(4326)
    nros = sites[sites['TYPE'].astype(str).str.upper() == 'NRO']
    if len(nros) > 1:
        raise ValueError('AMBIGUOUS_RESEARCH_ROOT:' + case)
    manifest = dict(scene_uuid=identity(case, 'scene', 'input'), project_uuid=identity(case, 'project', 'input'),
                    versions=dict(ruleset='survey-input-v1', producer='independent-source-assembler',
                                  source_profile='SANITIZED_TEMPLATE_SURVEY_RESEARCH'),
                    sample_kind='REAL', project_crs='EPSG:4326', crs_confirmed=True,
                    sources=[dict(source_uuid=identity(case, 'osm', 'source'),
                                  identity=dict(provider='OpenStreetMap', dataset_id=sha(osm_path), native_id='public-extract'),
                                  sha256=sha(osm_path), license='ODbL-1.0', captured_at=datetime.now(timezone.utc).isoformat(),
                                  source_crs='EPSG:4326', project_crs='EPSG:4326')])
    objects = []
    for _, row in imb.iterrows():
        props = {}
        for field in IMB_FIELDS & set(row.index):
            val = row[field]
            if pd.isna(val):
                val = None
            elif hasattr(val, 'item'):
                val = val.item()
            props[field] = val
        objects.append(dict(fw_uuid=identity(case, 'IMB', row['CODE']), object_type='IMB', state='FACT', code=str(row['CODE']),
                            geometry=mapping(row.geometry) if row.geometry is not None else None, properties=props))
    authority = {}
    if len(nros):
        root = nros.iloc[0]; root_id = identity(case, 'known-research-NRO', root['CODE'])
        objects.append(dict(fw_uuid=root_id, object_type='SITE', state='FACT', code=str(root['CODE']),
                            geometry=mapping(root.geometry), properties={}))
    pins = {str(p.resolve()): sha(p) for name in ['IMB', 'SITE'] for p in shape_dir.glob(name + '.*') if p.is_file()}
    pins[str(Path(osm_path).resolve())] = sha(osm_path)
    if len(nros):
        # Raw file hashes belong to the external audit. Hash only the admitted
        # root record here; changing a hidden planned PM must not change input.
        root_digest = fingerprint(dict(code=str(root['CODE']), geometry=mapping(root.geometry),
                                       authority='EXPLICIT_RESEARCH_ASSUMED_NRO'))
        authority[str(root_id)] = dict(role='KNOWN_SITE', basis='RESEARCH_ASSUMED_KNOWN_SITE', source_digest=root_digest)
    package = EngineeringPackage.model_validate(dict(manifest=manifest, objects=objects, context=osm_context(osm_path, case),
        design_input_authority=authority))
    prepared = prepare_design_input(package, mode='FROM_SURVEY')
    inventory = dict(case=case, count=len(prepared.premises), total_units=prepared.total_units,
                     statuses={s: sum(x['status'] == s for x in prepared.premises) for s in sorted({x['status'] for x in prepared.premises})},
                     source_pins=pins, input_digest=prepared.input_digest,
                     root_policy='UNIQUE_NRO_ASSUMED_KNOWN_FOR_RESEARCH; FINAL_PM_RECORDS_EXCLUDED' if len(nros) else 'NO_KNOWN_NRO; ROOT_INPUT_REQUIRED; FINAL_PM_NOT_PROMOTED',
                     source_kind='SANITIZED_TEMPLATE_SURVEY_RESEARCH_NOT_INDEPENDENT_FIELD_ACQUISITION',
                     premises=[{k: x[k] for k in ['id', 'code', 'units', 'status']} for x in prepared.premises],
                     prohibited_layers_not_opened=['BOITE', 'CABLE', 'PTECH', 'INFRASTRUCTURE', 'ZPM', 'ZNRO'])
    return prepared, inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--templates', type=Path, required=True)
    parser.add_argument('--public-root', type=Path, required=True)
    parser.add_argument('--osm-eja02', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(); args.output.mkdir(parents=True, exist_ok=False)
    totals = []
    for case, folder in [('PLAN', 'Plan_de_récolement'), ('EJA02', 'EJA02-MRJ02'), ('HCA02', 'HCA02'), ('HCA03', 'HCA03')]:
        osm = args.osm_eja02 if case == 'EJA02' else args.public_root / ('PLAN' if case == 'PLAN' else 'HCA') / 'map.osm'
        prepared, inventory = assemble(case, args.templates / folder / 'Shape', osm)
        dest = args.output / case; dest.mkdir()
        dump(dest / 'input.json', prepared.to_record()); dump(dest / 'source-audit.json', inventory)
        totals.append({k: inventory[k] for k in ['case', 'count', 'total_units', 'statuses', 'input_digest']})
        print(totals[-1], flush=True)
    dump(args.output / 'inventory.json', totals)


if __name__ == '__main__':
    main()
