"""Current-snapshot engineering QA; a draft review gate, never construction approval.

The checks below are explicit software rules, not industry-standard coverage.
No QGIS, I/O, inferred demand, geometry repair or mutation of the supplied data.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import math
import re

from shapely.geometry import shape
from shapely.ops import linemerge

from .live_network import build_network, fingerprint, _unnamed_source_premise
from .live_operations import _households
from .live_quantities import calculate_quantities, _status


RULE_VERSION = 'FW-LIVE-ASSURANCE-2'
_GEOMETRIES = {
    **{r: ('Point',) for r in ('SITE', 'BOITE', 'PTECH', 'IMB')},
    **{r: ('LineString', 'MultiLineString') for r in ('CABLE', 'INFRASTRUCTURE', 'ROAD')},
    **{r: ('Polygon', 'MultiPolygon') for r in ('ZPM', 'ZNRO')},
}
_RULES = (
    ('INPUT', 'Snapshot contract and options', 'BLOCKER', 'Current detached snapshot', 'JSON-compatible object records; endpoint tolerance in [0, 10] metres'),
    ('IDENTITY', 'Object identities and role codes', 'BLOCKER', 'Every object', 'Unique nonempty UUID/id and unique (role, code); declared CODE/fw_uuid must agree'),
    ('CRS', 'Metric coordinate reference', 'BLOCKER', 'Snapshot CRS', 'WGS84 UTM metre CRS required by the shared network and quantity engines'),
    ('GEOMETRY', 'Role geometry integrity', 'BLOCKER', 'Every full geometry', 'Expected point/line/polygon type; finite coordinates, valid nonempty geometry and nonzero extent'),
    ('ROOT', 'SITE root exists', 'BLOCKER', 'Current network', 'At least one valid SITE location is required'),
    ('TOPOLOGY', 'Evidenced network topology', 'BLOCKER', 'CABLE, SITE, BOITE, IMB', 'References must agree with geometry; crossings alone do not create optical connections'),
    ('DEMAND', 'Premise demand declarations', 'REVIEW', 'Every IMB', 'NB_LOC_TOT is an explicit nonnegative integer; missing is unknown'),
    ('CAPACITY', 'Capacity and fibre declarations', 'REVIEW', 'CABLE and BOITE', 'Nonnegative integer declarations; aliases must agree; used + available must equal capacity when all are declared'),
    ('PROVENANCE', 'Origin and planned-asset distinction', 'REVIEW', 'Every business object', 'CAD origin, manual/planned origin and asset lifecycle are separate evidence'),
    ('INVENTORY', 'Full-geometry stock inventory', 'REVIEW', 'ALL physical objects', 'Shared quantity engine, no prices or allowances; complete geometry once per UUID; its connectivity metrics use a fixed 0.5 m endpoint tolerance'),
)
_UNASSESSED = (
    ('POWER_CLEARANCE', 'Power-crossing and vertical clearances', 'Crossings and parallel power corridors',
     'No verified power-network class, elevation/clearance survey or applicable project requirements are supplied.',
     'Obtain power-network and vertical survey evidence and review against the applicable project requirements.'),
    ('OPTICAL_BUDGET', 'Optical budget and splice allocation', 'End-to-end optical paths',
     'Graph reachability supplies no verified attenuation, split ratios, equipment budget or fibre-by-fibre splice allocation.',
     'Provide optical equipment, losses and termination/splice schedules for engineering review.'),
    ('COMMON_RISK', 'Common-risk independence and usable capacity', 'Primary and protection paths',
     'Separate graph paths or declared counts do not prove physical risk independence, free ports or usable spare fibres.',
     'Verify shared ducts, crossings, structures, SRLG membership and available fibre/port assignments.'),
    ('CAD_FIDELITY', 'Original CAD-to-GIS fidelity', 'Original CAD and working GIS',
     'This current-state snapshot is not the original CAD; source_wkb records current captured geometry, not conversion fidelity.',
     'Compare the original drawing and provenance records with the GIS conversion before accepting fidelity.'),
)


def _text(value):
    return '' if value is None else str(value).strip()


def _safe(value):
    """Keep malformed-input findings serializable, including NaN coordinates."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else {'invalid_number': str(value)}
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    return {'unsupported_type': type(value).__name__, 'value': str(value)}


def _canonical(value):
    return json.dumps(_safe(value), sort_keys=True, ensure_ascii=False, allow_nan=False)


def _fingerprint(snapshot):
    try:
        return fingerprint(snapshot)
    except (KeyError, TypeError, ValueError, AttributeError):
        content = {k: snapshot.get(k) for k in ('crs', 'source_crs', 'objects')} if isinstance(snapshot, dict) else snapshot
        if isinstance(content, dict) and isinstance(content.get('objects'), list):
            content['objects'] = sorted(content['objects'], key=_canonical)
        return hashlib.sha256(_canonical(content).encode('utf-8')).hexdigest()


def _finite_coordinates(value):
    if isinstance(value, (tuple, list)):
        return all(_finite_coordinates(item) for item in value)
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def _displayable_geometry(geometry):
    """An evidence geometry is not necessarily safe to publish as a map feature."""
    try:
        if not isinstance(geometry, dict) or not _finite_coordinates(geometry.get('coordinates')):
            return False
        geom = shape(geometry)
        return (not geom.is_empty and geom.is_valid
                and all(math.isfinite(v) for v in geom.bounds)
                and math.isfinite(geom.length) and math.isfinite(geom.area))
    except Exception:  # Bad GeoJSON can raise Shapely-, GEOS- or Python-level errors.
        return False


def assess_design(snapshot, options=None):
    """Return deterministic findings and draft-release eligibility for a snapshot.

    Options: ``tolerance_m`` (default 0.5, range 0..10). Inventory always uses
    ALL scope without a price catalogue. ``release_allowed`` means structurally
    reviewable draft only; saving, stale-state and publication checks belong to
    the persistence boundary. Missing evidence remains REVIEW/UNASSESSED, while
    contradictory or malformed declarations and broken topology are blockers.
    Nested quantity connectivity metrics retain their engine's fixed 0.5 m
    endpoint tolerance, explicitly reported in ``basis`` when options differ.
    """
    result = dict(kind='ASSURANCE', fingerprint=_fingerprint(snapshot), rule_version=RULE_VERSION,
                  options={}, status='BLOCKED', release_allowed=False, summary={}, checks=[],
                  findings=[], network_summary=None, quantities=None, unassessed=[],
                  approval='NOT_ASSESSED', deliverable_class='DRAFT_REVIEW_ONLY')
    findings = result['findings']
    finding_ids = set()
    skipped = set()
    check_meta = {r[0]: r for r in _RULES}

    def finding(rule, issue, row=None, detail='', recommendation='', severity='BLOCKER'):
        row = row if isinstance(row, dict) else {}
        raw_geometry = row.get('geometry')
        # Invalid coordinates are retained in the fingerprint and detail, not
        # emitted as a GeoJSON feature that a renderer could mistake for valid.
        geometry = deepcopy(raw_geometry) if isinstance(raw_geometry, dict) and _finite_coordinates(raw_geometry.get('coordinates')) else None
        record = dict(rule_id='FW-A-' + rule, severity=severity, object_id=_text(row.get('id')),
                      code=_text(row.get('code')), issue_code=issue, detail=detail,
                      recommendation=recommendation, geometry=geometry)
        seed = _canonical([record, raw_geometry])
        record['id'] = 'FW-A-' + issue + ':' + hashlib.sha256(seed.encode('utf-8')).hexdigest()[:20]
        if record['id'] not in finding_ids:
            finding_ids.add(record['id'])
            findings.append(record)

    if options is not None and not isinstance(options, dict):
        finding('INPUT', 'INVALID_OPTIONS', detail='Options must be an object.', recommendation='Supply a mapping with tolerance_m.')
        opts = {}
    else:
        opts = deepcopy(options or {})
    tolerance = opts.get('tolerance_m', .5)
    try:
        valid_tolerance = not isinstance(tolerance, bool) and math.isfinite(float(tolerance)) and 0 <= float(tolerance) <= 10
    except (TypeError, ValueError, OverflowError):
        valid_tolerance = False
    if not valid_tolerance:
        finding('INPUT', 'INVALID_TOLERANCE', detail='tolerance_m must be a finite number between 0 and 10.', recommendation='Set an explicit metre tolerance in the allowed range.')
        tolerance = .5
    result['options'] = {'tolerance_m': float(tolerance)}
    result['basis'] = dict(network_tolerance_m=float(tolerance), quantity_network_tolerance_m=.5,
                          inventory_scope='ALL', price_catalogue_supplied=False)
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('objects'), list):
        finding('INPUT', 'INVALID_SNAPSHOT', detail='Snapshot must contain an objects list.', recommendation='Capture the current working layers again.')
        current = {'objects': [], 'crs': None}
    else:
        current = snapshot
    crs = current.get('crs')
    if not isinstance(crs, str) or not re.fullmatch(r'EPSG:32[67](?:0[1-9]|[1-5][0-9]|60)', crs):
        finding('CRS', 'METRIC_UTM_CRS_REQUIRED', detail='A WGS84 UTM metric snapshot CRS is required.', recommendation='Confirm source CRS and capture through the metric transform boundary.')
    source_crs = current.get('source_crs')
    if source_crs is not None and (not isinstance(source_crs, dict) or any(not isinstance(v, str) or not v.strip() for v in source_crs.values())):
        finding('CRS', 'INVALID_SOURCE_CRS', detail='Declared source_crs must map roles to nonempty CRS definitions.', recommendation='Repair the working-layer CRS declarations.')
    rows, valid_geometry = [], set()
    identities, codes = defaultdict(list), defaultdict(list)
    provenance, lifecycle = Counter(), Counter()
    for raw in sorted(current['objects'], key=_canonical):
        if not isinstance(raw, dict):
            finding('INPUT', 'INVALID_OBJECT', detail='Each object must be a mapping: ' + _canonical(raw), recommendation='Capture valid object records from working layers.')
            continue
        rows.append(raw)
        role, identity, code = raw.get('role'), raw.get('id'), raw.get('code')
        if not isinstance(role, str) or role not in _GEOMETRIES:
            finding('INPUT', 'UNSUPPORTED_ROLE', raw, 'Unknown semantic role: ' + _text(role), 'Use one of the eight business roles or ROAD context.')
        unnumbered_source = (isinstance(raw.get('properties'), dict) and _unnamed_source_premise(raw)
                             and not _text(raw['properties'].get('CODE')))
        if (not isinstance(identity, str) or not identity.strip() or not isinstance(code, str)
                or (not code.strip() and not unnumbered_source)):
            finding('IDENTITY', 'MISSING_ID_OR_CODE', raw, 'ID and code must be nonempty strings.', 'Assign a stable UUID and a role-specific code.')
        else:
            identities[identity].append(raw)
            if code.strip():
                codes[(_text(role), code)].append(raw)
            else:
                finding('PROVENANCE', 'SOURCE_PREMISE_CODE_UNCONFIRMED', raw,
                        'Source premise has a stable UUID/HANDLE but no confirmed business code.',
                        'Obtain the business identifier; retain the source premise without inventing a code.', 'REVIEW')
        props = raw.get('properties')
        if not isinstance(props, dict):
            finding('INPUT', 'INVALID_PROPERTIES', raw, 'properties must be a mapping.', 'Capture complete property records.')
            props = {}
        for field, expected in (('CODE', code), ('fw_uuid', identity)):
            if props.get(field) not in (None, '') and props[field] != expected:
                finding('IDENTITY', 'IDENTITY_PROPERTY_MISMATCH', raw, field + ' disagrees with the object identity.', 'Resolve the conflicting identity before publication.')
        g = None
        try:
            geojson = raw.get('geometry')
            if not isinstance(geojson, dict) or not _finite_coordinates(geojson.get('coordinates')):
                raise ValueError('Missing geometry or nonfinite/invalid coordinate values')
            g = shape(geojson)
            if g.is_empty or not g.is_valid or not all(math.isfinite(v) for v in g.bounds):
                raise ValueError('Geometry is empty, invalid or has nonfinite extent')
            if g.geom_type not in _GEOMETRIES.get(_text(role), ()):
                raise ValueError('Geometry type ' + g.geom_type + ' is incompatible with role ' + _text(role))
            if role in ('CABLE', 'INFRASTRUCTURE', 'ROAD'):
                if not math.isfinite(g.length) or g.length <= 0 or (g.geom_type == 'MultiLineString' and any(part.length <= 0 for part in g.geoms)):
                    raise ValueError('Every line requires finite positive full-geometry length')
                if role == 'CABLE' and g.geom_type == 'MultiLineString' and linemerge(g).geom_type != 'LineString':
                    raise ValueError('A cable requires one continuous path; disconnected multipart geometry is not joined')
            if role in ('ZPM', 'ZNRO') and (not math.isfinite(g.area) or g.area <= 0):
                raise ValueError('Zone requires finite positive polygon area')
            if isinstance(identity, str):
                valid_geometry.add(identity)
        except Exception as exc:  # Shapely versions expose different malformed-GeoJSON exceptions.
            finding('GEOMETRY', 'INVALID_ROLE_GEOMETRY', raw, str(exc), 'Correct the complete geometry in its working layer; do not substitute endpoint chords.')
        if role == 'IMB':
            value = props.get('NB_LOC_TOT')
            if _households(value) is None:
                missing = value is None or value == ''
                finding('DEMAND', 'UNKNOWN_DEMAND' if missing else 'INVALID_DEMAND', raw,
                        'NB_LOC_TOT is unknown.' if missing else 'NB_LOC_TOT must be a finite nonnegative integer; booleans and fractions are invalid.',
                        'Provide surveyed demand; zero is valid only when explicitly declared.', 'REVIEW' if missing else 'BLOCKER')
        if role in ('CABLE', 'BOITE'):
            values = {}
            fields = ('CAPACITE', 'NB_FIBRE_UTIL', 'NB_FIBRES_UTILISEES', 'NB_FIBRE_DISP', 'NB_FIBRES_DISPONIBLES') if role == 'CABLE' else ('CAPACITE',)
            for field in fields:
                value = props.get(field)
                values[field] = _households(value)
                if value is not None and value != '' and values[field] is None:
                    finding('CAPACITY', 'INVALID_CAPACITY_COUNT', raw, field + ' must be a finite nonnegative integer.', 'Correct the declared count; do not coerce invalid values to zero.')
            if values['CAPACITE'] is None and props.get('CAPACITE') in (None, ''):
                finding('CAPACITY', 'UNKNOWN_CAPACITY', raw, 'CAPACITE is unknown.', 'Supply the equipment or cable specification.', 'REVIEW')
            if role == 'CABLE':
                pairs = (('used', 'NB_FIBRE_UTIL', 'NB_FIBRES_UTILISEES'), ('available', 'NB_FIBRE_DISP', 'NB_FIBRES_DISPONIBLES'))
                resolved = {}
                for name, canonical, alias in pairs:
                    known = [values[f] for f in (canonical, alias) if values[f] is not None]
                    if len(set(known)) > 1:
                        finding('CAPACITY', 'CONFLICTING_FIBRE_DECLARATIONS', raw, canonical + ' conflicts with ' + alias + '.', 'Reconcile both declarations from the source schedule.')
                        resolved[name] = None
                    else:
                        resolved[name] = known[0] if known else None
                    if not known:
                        finding('CAPACITY', 'UNKNOWN_' + name.upper() + '_FIBRES', raw, 'Declared ' + name + ' fibres are unknown.', 'Supply the verified fibre allocation; no household-to-fibre conversion is assumed.', 'REVIEW')
                capacity = values['CAPACITE']
                for name, count in resolved.items():
                    if capacity is not None and count is not None and count > capacity:
                        finding('CAPACITY', 'FIBRES_OVER_CAPACITY', raw, f'Declared {name} fibres ({count}) exceed CAPACITE ({capacity}).', 'Reconcile capacity and fibre allocation.')
                if capacity is not None and all(v is not None for v in resolved.values()) and sum(resolved.values()) != capacity:
                    finding('CAPACITY', 'FIBRE_BALANCE_MISMATCH', raw, 'Declared used + available fibres do not equal CAPACITE.', 'Reconcile all three declared counts; do not infer a corrected spare count.')
        origin = _text(props.get('fw_origin')).upper()
        if role != 'ROAD':
            provenance[origin or 'UNKNOWN'] += 1
            lifecycle[_status({'properties': props})] += 1
            if origin not in ('CAD', 'MANUAL', 'PLANNED'):
                finding('PROVENANCE', 'UNKNOWN_ORIGIN', raw, 'Object origin is not explicitly CAD, MANUAL or PLANNED.', 'Retain source provenance or explicitly identify a new manual/planned object.', 'REVIEW')
            elif origin == 'CAD' and (not _text(props.get('HANDLE')) or not _text(props.get('SOURCE_LAYER'))):
                finding('PROVENANCE', 'INCOMPLETE_CAD_PROVENANCE', raw, 'CAD origin lacks HANDLE or SOURCE_LAYER; captured geometry is not original-source evidence.', 'Recover the original entity reference and source layer.', 'REVIEW')
            elif origin in ('MANUAL', 'PLANNED'):
                finding('PROVENANCE', 'DESIGN_ASSET_REQUIRES_REVIEW', raw, origin + ' object is a design addition; it is not surveyed CAD evidence.', 'Review geometry, specification and design authorization before construction use.', 'REVIEW')
            if _text(props.get('fw_revision_evidence')):
                finding('PROVENANCE', 'DESIGN_REVISION_REQUIRES_REVIEW', raw,
                        'Current geometry is an approved draft scenario; original CAD provenance is retained separately.',
                        'Review the recorded source conflict and design revision before engineering acceptance.', 'REVIEW')
    for group in identities.values():
        if len(group) > 1:
            for row in group:
                finding('IDENTITY', 'DUPLICATE_ID', row, 'Object ID occurs more than once.', 'Assign distinct stable identities or resolve duplicate assets.')
    for group in codes.values():
        if len(group) > 1:
            for row in group:
                finding('IDENTITY', 'DUPLICATE_ROLE_CODE', row, 'Role and code pair occurs more than once.', 'Resolve ambiguous business codes within the role.')
    if not any(row.get('role') == 'SITE' and row.get('id') in valid_geometry for row in rows if isinstance(row.get('id'), str)):
        finding('ROOT', 'NO_SITE_ROOT', detail='No valid SITE root exists in the snapshot.', recommendation='Create or repair the SITE location and its network relations.')
    unsafe_rules = {'FW-A-' + r for r in ('INPUT', 'IDENTITY', 'CRS', 'GEOMETRY')}
    safe = not any(f['severity'] == 'BLOCKER' and f['rule_id'] in unsafe_rules for f in findings)
    ordered = dict(current, objects=sorted(rows, key=lambda r: (_text(r.get('role')), _text(r.get('id')))))
    if safe:
        try:
            network = build_network(ordered, result['options'])
            result['network_summary'] = deepcopy(network['summary'])
            by_id = {r['id']: r for r in rows}
            review_issues = {'MISSING_CARRIER_REFERENCE', 'MISSING_ROUTE_CONTEXT', 'ZPM_UNCOVERED', 'ISOLATED_DEVICE'}
            for issue in network['issues']:
                if issue['kind'] == 'NO_SITE_ROOT':
                    continue
                finding('TOPOLOGY', issue['kind'], by_id.get(issue['object_id']), issue['detail'],
                        'Review the referenced objects and full geometry; add only evidenced network relations.',
                        'REVIEW' if issue['kind'] in review_issues else 'BLOCKER')
        except Exception as exc:
            finding('INPUT', 'NETWORK_ASSESSMENT_FAILED', detail=type(exc).__name__ + ': ' + str(exc), recommendation='Correct malformed snapshot fields and run assessment again.')
            safe = False
    if safe:
        try:
            result['quantities'] = calculate_quantities(ordered, {'scope': 'ALL'})
            for issue in result['quantities']['unresolved']:
                if issue['reason'] in {'MISSING_PRICE', 'MISSING_CURRENCY', 'UNKNOWN_HOUSEHOLDS', 'UNKNOWN_CAPACITY', 'INVALID_FIBRE_UTILISATION', 'DECLARED_FIBRE_OVER_CAPACITY', 'CONFLICTING_FIBRE_UTILISATION_DECLARATIONS'}:
                    continue  # Inventory has no price requirement; counts are checked above.
                finding('INVENTORY', issue['reason'], by_id.get(issue['object_id']), issue.get('detail') or issue['reason'],
                        'Complete the physical inventory evidence before treating this draft as a construction schedule.', 'REVIEW')
        except Exception as exc:
            finding('INPUT', 'QUANTITY_ASSESSMENT_FAILED', detail=type(exc).__name__ + ': ' + str(exc), recommendation='Correct malformed snapshot fields and calculate inventory again.')
    if result['network_summary'] is None:
        skipped.add('TOPOLOGY')
    if result['quantities'] is None:
        skipped.add('INVENTORY')
    findings.sort(key=lambda f: (f['severity'] != 'BLOCKER', f['rule_id'], f['object_id'], f['issue_code'], f['id']))
    for name, title, severity, scope, basis in _RULES:
        matched = [f for f in findings if f['rule_id'] == 'FW-A-' + name]
        status = ('FAIL' if any(f['severity'] == 'BLOCKER' for f in matched) else
                  'UNASSESSED' if name in skipped else 'UNVERIFIABLE' if matched else 'PASS')
        result['checks'].append(dict(id='FW-A-' + name, title=title, status=status,
            severity='BLOCKER' if any(f['severity'] == 'BLOCKER' for f in matched) else severity,
            scope=scope, basis=basis, findings=len(matched)))
    for name, title, scope, basis, recommendation in _UNASSESSED:
        from .review_evidence import GAP_REQUIREMENTS
        required = GAP_REQUIREMENTS['FW-A-' + name]
        check = dict(id='FW-A-' + name, title=title, status='UNASSESSED', severity='REVIEW', scope=scope, basis=basis,
                     required_evidence=list(required), missing_evidence=list(required))
        result['checks'].append(check)
        result['unassessed'].append(dict(check, recommendation=recommendation))
    for name in sorted(skipped):
        _, title, severity, scope, basis = check_meta[name]
        result['unassessed'].append(dict(id='FW-A-' + name, title=title, status='UNASSESSED', severity=severity,
            scope=scope, basis='Unsafe or malformed inputs prevented evaluation. ' + basis,
            recommendation='Repair blockers and rerun this assessment.'))
    try:
        from .evidence_loop import augment_assurance
        augment_assurance(ordered, result)
    except Exception as exc:
        # A malformed zone must not hide the other checks or pretend TOP-004 passed.
        result['checks'].append(dict(id='TOP-004', title='服务对象位于证据关联的服务区域',
            status='UNASSESSED', severity='REVIEW', findings=0, basis='Malformed zone inputs prevented evaluation.'))
        result['unassessed'].append(dict(id='TOP-004', status='UNASSESSED',
            recommendation='Repair zone inputs and rerun TOP-004: '+type(exc).__name__))
    blockers = sum(f['severity'] == 'BLOCKER' for f in findings)
    result['release_allowed'] = blockers == 0
    result['status'] = 'BLOCKED' if blockers else 'REVIEW_REQUIRED'
    result['summary'] = dict(objects=len(rows), blockers=blockers,
        review_findings=len(findings) - blockers, findings=len(findings),
        rules_total=len(result['checks']), rules_pass=sum(c['status'] == 'PASS' for c in result['checks']),
        rules_fail=sum(c['status'] == 'FAIL' for c in result['checks']),
        rules_unverifiable=sum(c['status'] == 'UNVERIFIABLE' for c in result['checks']),
        rules_unassessed=sum(c['status'] == 'UNASSESSED' for c in result['checks']),
        origins=dict(sorted(provenance.items())), asset_status=dict(sorted(lifecycle.items())),
        planned_objects=lifecycle['PLANNED'], approval='NOT_ASSESSED',
        deliverable_class='DRAFT_REVIEW_ONLY',
        rule_statistics_basis='Implemented software checks only; not industry-standard coverage.',
        release_basis='Draft review publication only; no construction approval. Save and stale-state gates are enforced by the publication boundary.')
    result['rows'] = deepcopy(findings)
    result['map_features'] = deepcopy([f for f in findings if _displayable_geometry(f['geometry'])])
    return result
