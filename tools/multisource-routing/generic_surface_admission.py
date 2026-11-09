"""Map frozen imported project surfaces into the real research admission API."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf8')


def _builder():
    here = Path(__file__).resolve()
    for root in (here.parents[1], here.parents[2]/'project'):
        if (root/'cad2gis/design/multisource_surface_contract.py').is_file():
            if str(root) not in sys.path: sys.path.insert(0, str(root))
            break
    from cad2gis.design.multisource_surface_contract import build_surface_admission
    return build_surface_admission


def build_generic_admission(project_data, *, source_path=None):
    """Return ``(record, admission)`` without changing source geometry or facts.

    ``source_path`` binds the actual frozen project-input.json file bytes. When
    absent, the record carries one explicitly named canonical inline payload;
    its digest is never described as an on-disk file or an imagery measurement.
    The returned status comes from build_surface_admission, including all real
    ownership, unknown-ground and geometry checks; this helper never promotes it.
    """
    if project_data.get('blocking_issues'):
        raise ValueError('GENERIC_INPUT_BLOCKED:' + ';'.join(map(str, project_data['blocking_issues'])))
    surface = project_data['surfaces']
    declaration = surface.get('three_class_review', {}).get('status')
    if declaration != 'IMPORTED_REVIEWED_THREE_CLASS_INPUT':
        raise ValueError('GENERIC_IMPORTED_SURFACE_REVIEW_DECLARATION_REQUIRED')
    inline_sources = {}
    if source_path is not None:
        path = Path(source_path).expanduser().resolve()
        content = path.read_bytes()
        if _canonical(json.loads(content.decode('utf-8-sig'))) != _canonical(project_data):
            raise ValueError('GENERIC_ADMISSION_SOURCE_PAYLOAD_MISMATCH')
        ref = dict(path=str(path), provider='IMPORTED_VECTOR_PROJECT_INPUT',
                   sha256=hashlib.sha256(content).hexdigest(), hash_scope='FILE_BYTES')
    else:
        digest = hashlib.sha256(_canonical(project_data)).hexdigest()
        identity = 'inline:project-input:' + digest
        inline_sources[identity] = deepcopy(project_data)
        ref = dict(path=identity, provider='IMPORTED_VECTOR_PROJECT_INPUT', sha256=digest,
                   hash_scope='CANONICAL_JSON_PAYLOAD', inline_payload_key=identity)
    metric = project_data['metric_crs']
    record = dict(crs=surface['crs'], metric_crs=metric, analysis_crs=metric,
        project_id=project_data['project_id'], source_refs=[deepcopy(ref)],
        imported_surface_review_declaration=declaration,
        routing_policy=deepcopy(surface.get('routing_policy', {})), layers={})
    if inline_sources: record['inline_sources'] = inline_sources
    source_layers = surface['layers']
    models = project_data.get('buildings', {})

    def mapped(name, layer, role, *, envelope=False, owned=False):
        output = []
        rows = source_layers.get(name, [])
        if isinstance(rows, dict): rows = rows.get('features', [])
        for index, source in enumerate(rows):
            row = deepcopy(source)
            props = row.setdefault('properties', {})
            if props.get('geometry_role') is not None:
                props['imported_geometry_role'] = props['geometry_role']
            if props.get('geometry_crs') is not None:
                props['imported_geometry_crs'] = deepcopy(props['geometry_crs'])
            # The importer already projected these feature coordinates. This is
            # a derived admission view; raw observations remain in project_data.
            props.update(geometry_role=role, geometry_crs=surface['crs'],
                import_admission_basis='USER_DECLARED_IMPORTED_DESIGN_DATA_NOT_NEW_SURVEY')
            props.setdefault('CODE', name.upper()+':'+str(index+1))
            props.setdefault('review_status', 'ACCEPTED_RESEARCH')
            props.setdefault('ground_reference_status', 'INTERPRETED_NOT_SURVEYED')
            refs = deepcopy(props.get('source_refs', []))
            if ref not in refs: refs.append(deepcopy(ref))
            props['source_refs'] = refs
            if envelope:
                props.setdefault('authorization', 'USER_ACCEPTED_RESEARCH_ASSUMPTION')
                props.setdefault('ground_uncertainty', 'Imported planning boundary; positional accuracy and field ground-wall survey are not asserted.')
                props.setdefault('reason', 'Imported reviewed building/obstacle boundary retained as a research avoidance envelope.')
            if owned:
                code = str(props['CODE'])
                props['source_pbo_codes'] = deepcopy(models.get(code, {}).get('source_pbo_codes', []))
            output.append(row)
        record['layers'][layer] = output

    mapped('design_scope', 'design_scope', 'DESIGN_SCOPE')
    mapped('buildings', 'building_ownership_envelopes', 'CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE', envelope=True, owned=True)
    mapped('obstacles_static', 'building_ground_research', 'CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE', envelope=True)
    mapped('roads', 'roads_ground_research', 'ROAD_AREA')
    mapped('routing_surface_candidates', 'routing_surface_candidates', 'RESEARCH_ROUTING_SURFACE')
    mapped('unknown_ground', 'unknown_ground', 'UNKNOWN_GROUND')
    original = project_data['original']
    assets = []
    for layer in ('SITE', 'IMB', 'BOITE', 'PTECH'):
        for source in original['layers'].get(layer, []):
            assets.append(dict(type='Feature', layer=layer, crs=original['crs'],
                properties=deepcopy(source.get('properties', source)), geometry=deepcopy(source['geometry'])))
    admission = _builder()(record, project_id=project_data['project_id'], fixed_assets=assets,
        accepted_research_assumptions=True, metric_crs=metric)
    admission['routing_policy'] = deepcopy(record['routing_policy'])
    prepared = deepcopy(surface)
    prepared.update(crs=admission['crs'], metric_crs=metric, analysis_crs=metric,
                    surface_admission_status=admission['status'])
    prepared['layers'].update(deepcopy(admission['layers']))
    prepared['layers']['unknown_ground'] = deepcopy(admission['unknown_ground'])
    prepared['routing_policy'] = deepcopy(record['routing_policy'])
    admission['design_surfaces'] = prepared
    return record, admission
