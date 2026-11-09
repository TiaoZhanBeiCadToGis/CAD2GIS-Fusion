"""Freeze gate and independent reconstruction of cold-start engineering drafts."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import time

from shapely.geometry import Point, shape
from shapely.ops import unary_union

from cad2gis.scene.models import fingerprint
from .mode_inputs import validate_design_input
from .echo.facility_optical import check_facility
from .survey_catalog import build_survey_catalog


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_generated_run(run_dir, design_input, rules, prices, result, audit):
    dest = Path(run_dir); dest.mkdir(parents=True, exist_ok=True)
    value = validate_design_input(design_input)
    for name, record in [('input.json', value.to_record()), ('rules.json', rules), ('prices.json', prices),
                         ('result.json', result.to_record()), ('read-audit.json', audit)]:
        dump(dest/name, record)
    if result.catalog is not None:
        dump(dest/'catalog.json', result.catalog.to_record())
    if result.solution is None or result.check.get('status') != 'PASS' or audit['denied']:
        return None  # failed drafts remain inspectable, never eligible for evaluation
    names = ['input.json', 'rules.json', 'prices.json', 'result.json', 'read-audit.json', 'catalog.json']
    record = dict(version=1, input_digest=value.input_digest,
                  catalog_digest=result.catalog.catalog_digest,
                  status='GENERATED_RESEARCH_DRAFT_FROZEN_BEFORE_REFERENCE_READ',
                  pins={name: sha(dest/name) for name in names})
    record['freeze_digest'] = fingerprint(record)
    dump(dest/'freeze.json', record)
    return record


def check_freeze(run_dir):
    dest = Path(run_dir)
    if not (dest/'freeze.json').is_file():
        raise ValueError('INDEPENDENT_RUN_UNFROZEN')
    if (dest/'supervisor.json').is_file():
        supervisor = read(dest/'supervisor.json')
        if supervisor['hard_timeout'] or supervisor['worker_exitcode'] != 0:
            raise ValueError('INDEPENDENT_SUPERVISOR_FAILED')
    record = read(dest/'freeze.json'); digest = record.pop('freeze_digest')
    if fingerprint(record) != digest:
        raise ValueError('INDEPENDENT_FREEZE_CHANGED')
    required = {'input.json', 'rules.json', 'prices.json', 'result.json', 'read-audit.json', 'catalog.json'}
    if set(record['pins']) != required:
        raise ValueError('INDEPENDENT_FREEZE_PIN_SET')
    for name, expected in record['pins'].items():
        if not (dest/name).is_file() or sha(dest/name) != expected:
            raise ValueError('INDEPENDENT_RUN_CHANGED:' + name)
    record['freeze_digest'] = digest
    return record


def verify_generated_run(run_dir, design_input):
    started = time.monotonic(); dest = Path(run_dir); frozen = check_freeze(dest)
    value = validate_design_input(design_input)
    if value.to_record() != read(dest/'input.json') or value.input_digest != frozen['input_digest']:
        raise ValueError('INDEPENDENT_INPUT_BINDING')
    result = read(dest/'result.json'); catalog = read(dest/'catalog.json'); p = catalog['problem']
    record = dict(catalog); digest = record.pop('catalog_digest')
    if fingerprint(record) != digest or digest != frozen['catalog_digest'] or result['catalog_digest'] != digest:
        raise ValueError('INDEPENDENT_CATALOG_DIGEST')
    audit = read(dest/'read-audit.json')
    if audit['denied']:
        raise ValueError('INDEPENDENT_GENERATION_IO_DENIED')
    if set(result['outcomes']) != {r['id'] for r in value.premises}:
        raise ValueError('INDEPENDENT_FULL_DEMAND_DENOMINATOR')
    rules, prices = read(dest/'rules.json'), read(dest/'prices.json')
    from .rooted_optical import backbone_search_options
    options=backbone_search_options(rules);variant=result.get('settings',{}).get('backbone_variant',0)
    if (type(variant) is not int or not 0<=variant<options['variants']
        or variant!=p.get('rooted_backbone',{}).get('variant',0)
        or ('backbone_search' in rules and 'backbone_variant' not in result.get('settings',{}))):
        raise ValueError('INDEPENDENT_BACKBONE_VARIANT_BINDING')
    rebuilt = build_survey_catalog(value, rules, prices,backbone_variant=variant)
    if rebuilt.unresolved:
        raise ValueError('INDEPENDENT_REBUILT_UNRESOLVED')
    # Current-run seed/search may add optical path choices only. Rebuild every
    # physical edge, device site, indoor atom and initial layout from facts.
    for key in ['points', 'geometries', 'demand_index', 'access_evidence', 'indoor_plans', 'initial_assignments', 'metric_crs', 'pending', 'unresolved']:
        if fingerprint(catalog[key]) != fingerprint(rebuilt.to_record()[key]):
            raise ValueError('INDEPENDENT_CATALOG_REBUILD:' + key)
    for key in set(p)-{'arcs'}:
        if fingerprint(p[key]) != fingerprint(rebuilt.problem[key]):
            raise ValueError('INDEPENDENT_PRICE_OR_CATALOG_REBUILD:' + key)
    expected = {a['arc_id']: a for a in rebuilt.problem['arcs']}
    actual = {a['arc_id']: a for a in p['arcs']}
    if any(actual.get(k) != v for k, v in expected.items()):
        raise ValueError('INDEPENDENT_ARC_CATALOG_REPLACED')
    check = check_facility(p, result['solution'])
    if check['status'] != 'PASS' or check != result['check']:
        raise ValueError('INDEPENDENT_BUDGET_OR_TOPOLOGY:' + str(check))
    quantities = Counter()
    for demand in p['demands'].values():
        quantities[demand['building']] += demand['units']
    positive = {r['id']: r['units'] for r in value.premises if r['units']}
    if dict(quantities) != positive or sum(quantities.values()) != value.total_units:
        raise ValueError('INDEPENDENT_FULL_DEMAND_CONSERVATION')
    for row in value.premises:
        outcome = result['outcomes'][row['id']]
        expected_status = 'ZERO_DEMAND' if row['status'] == 'ZERO_DEMAND' else 'ROOTED_CANDIDATE'
        if outcome != dict(code=row['code'], units=row['units'], status=expected_status):
            raise ValueError('INDEPENDENT_OUTCOME_BINDING')
    points = {k: shape(g) for k, g in catalog['points'].items()}
    geoms = {k: shape(g) for k, g in catalog['geometries'].items()}
    for c in p['carriers']:
        g = geoms[c['carrier_id']]
        if (g.geom_type != 'LineString' or not math.isclose(g.length, c['length_m'], abs_tol=1e-6) or
                Point(g.coords[0]).distance(points[c['from_node']]) > 1e-6 or
                Point(g.coords[-1]).distance(points[c['to_node']]) > 1e-6):
            raise ValueError('INDEPENDENT_CARRIER_GEOMETRY')
    selected = check['budget']['selected_carriers']
    union_m = unary_union([geoms[k] for k in selected]).length
    if not math.isclose(union_m, check['budget']['civil_m'], abs_tol=.01):
        raise ValueError('INDEPENDENT_SHARED_CIVIL_DOUBLE_COUNT')
    # Revalidate the stored indoor plans against source-bound rules separately.
    from .echo.indoor_models import IndoorBuildingPlan, IndoorRules
    from .echo.indoor_verify import verify_indoor
    indoor_rules = IndoorRules.model_validate(rules['indoor'])
    for plan in catalog['indoor_plans'].values():
        errors = verify_indoor(IndoorBuildingPlan.model_validate(plan), indoor_rules)
        if errors:
            raise ValueError('INDEPENDENT_INDOOR:' + str(errors))
    surface_report = {}
    if value.version == '2':
        from .surface_corridors import audit_surface_solution
        surface_report = {'surface': audit_surface_solution(catalog, check)}
    if p.get('engineering'):
        from .rooted_optical import rooted_solution_audit
        from .engineering_quote import engineering_quote
        surface_report['engineering_quote']=engineering_quote(p,result['solution'])
        if p['engineering']['rooted_backbone']:surface_report['rooted_optical']=rooted_solution_audit(p,result['solution'])
    return dict(status='PASS', freeze_digest=frozen['freeze_digest'], input_digest=value.input_digest,
                catalog_rebuilt_from_inputs=True, coverage_buildings=len(positive), all_buildings=len(value.premises),
                units=sum(quantities.values()), all_units=value.total_units,
                selected_pbo=len(result['solution']['pbos']), selected_bpe=len(result['solution']['devices']),
                budget=check['budget'], independent_geometry_union_m=union_m,
                elapsed_s=time.monotonic()-started, construction_grade=False,
                cost_scope='CONDITIONAL_OUTDOOR_CIVIL_CABLE_BPE_PBO_PIT_PROXY; ROOT_PM_NRO_LABOR_INDOOR_PORTS_PERMITS_EXCLUDED',
                **surface_report)
