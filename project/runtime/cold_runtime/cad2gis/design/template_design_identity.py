"""Allocate human-readable design codes from the reviewed source vocabulary.

Immutable solver IDs remain in the relationship/audit ledgers.  This pass is
explicitly for new design assets: membership in the source code inventory alone
never makes a generated object an existing asset.  Source assets require an
explicit source identity basis (SITE/IMB source-profile membership also counts).
No source files or external services are read here.
"""
from collections import Counter, defaultdict
from collections.abc import Mapping
from copy import deepcopy
import json
import re

from .eight_layer_output import LAYERS


_SERIAL = re.compile(r'^(.*)-(\d{3,4})$')
_SOURCE_BASES = frozenset({'SURVEY_SOURCE', 'SOURCE_REUSED', 'REUSED_SOURCE',
                           'SOURCE_FACT', 'SOURCE_IDENTITY'})
_AUDIT_KEYS = frozenset({'model_id', 'source_model_id', 'source_code', 'original_code',
                         'old_code', 'raw_value', 'source_refs', 'source_pins',
                         'identity_normalization', 'schema', 'layer', 'field'})
_REFERENCES = frozenset({'ORIGINE', 'EXTREMITE', 'CODE_INFRA', 'CABLE_AMONT',
                         'BPE_CODE', 'CODE_PTC', 'REF_PM', 'REF_SRO', 'REF_NRO'})


def remap_design_references(value, code_map):
    """Copy a package or external ledger, remapping exact business identities.

    Dictionary keys may themselves be CABLE codes (route expectation ledgers).
    Immutable model IDs and original source provenance are deliberately kept.
    Embedded prose/source-reference strings are never substring-replaced.
    """
    def visit(item, key=None):
        if key in _AUDIT_KEYS:
            return deepcopy(item)
        if isinstance(item, Mapping):
            if key == 'properties':
                return {name: visit(entry, name) if name in {'CODE', 'NOM', *_REFERENCES} or name.startswith('REF_')
                        else deepcopy(entry) for name, entry in item.items()}
            result = {}
            for name, entry in item.items():
                target = code_map.get(name, name) if isinstance(name, str) else name
                if target in result:
                    raise ValueError('DESIGN_IDENTITY_REFERENCE_KEY_COLLISION:' + str(target))
                if name == 'value' and 'field' in item and item['field'] not in {'CODE', 'NOM', *_REFERENCES} and not item['field'].startswith('REF_'):
                    result[target] = deepcopy(entry)
                else:
                    result[target] = visit(entry, name)
            return result
        if isinstance(item, list):
            return [visit(entry) for entry in item]
        if isinstance(item, tuple):
            return tuple(visit(entry) for entry in item)
        if isinstance(item, str):
            return code_map.get(item, item)
        return deepcopy(item)
    return visit(value)


def _inventory(profile, source_codes):
    records = defaultdict(dict)
    global_codes = set()

    def add(layer, code, props=None):
        if not isinstance(code, str) or not code.strip():
            raise ValueError('DESIGN_SOURCE_CODE_EMPTY')
        global_codes.add(code)
        if layer in LAYERS:
            current = records[layer].setdefault(code, {'CODE': code})
            current.update(props or {})
            current['CODE'] = code

    def ingest(mapping):
        for layer, values in mapping.items():
            if layer not in LAYERS:
                raise ValueError('DESIGN_SOURCE_CODE_LAYER:' + str(layer))
            if isinstance(values, Mapping):
                values = [dict(v, CODE=k) if isinstance(v, Mapping) else k for k, v in values.items()]
            if isinstance(values, str):
                values = [values]
            for row in values:
                if isinstance(row, str):
                    add(layer, row)
                elif isinstance(row, Mapping):
                    props = row.get('properties', row)
                    add(layer, props.get('CODE'), props)
                else:
                    raise ValueError('DESIGN_SOURCE_CODE_RECORD')

    ingest(profile.get('source_properties', {}))
    if isinstance(source_codes, Mapping):
        ingest(source_codes)
    elif source_codes is not None:
        for code in source_codes:
            add(None, code)
    return records, global_codes


def _prefix(layer, props, inventory):
    """Choose a unique evidenced source prefix; never infer an equipment fact."""
    role_field = {'SITE': 'TYPE', 'BOITE': 'TYPE', 'CABLE': 'TYPE_CABLE', 'PTECH': 'TYPE'}.get(layer)
    role = props.get(role_field) if role_field else None
    indoor_alias = (layer == 'CABLE' and role == 'VERTICALITE' and
                    props.get('MODE_POSE') == 'COLONNE MONTANTE' and
                    any(source.get('TYPE_CABLE') == 'DISTRIBUTION' and
                        source.get('MODE_POSE') == 'COLONNE MONTANTE'
                        for source in inventory.get('CABLE', {}).values()))
    if indoor_alias:
        role = 'DISTRIBUTION'
    # This is an authorized project naming rule, not an ownership inference:
    # the row must already state the confirmed owner, and the source must
    # demonstrate that owner's UNF infrastructure naming family.
    if layer == 'PTECH' and props.get('PROPRIETAIRE') == 'UNIFIBER' and any(
            code.startswith('UNF-INF-') for code in inventory.get('INFRASTRUCTURE', {})):
        suffix = {'CHAMBRE': 'CHA', 'IMMEUBLE': 'IMM', 'ANCRAGE FACADE': 'FAC'}.get(role)
        if suffix:
            return 'UNF-' + suffix, 'PROJECT_OWNER_TECHNICAL_POINT_PREFIX'
    candidates = []
    for source in inventory.get(layer, {}).values():
        match = _SERIAL.fullmatch(source['CODE'])
        if match is None:
            continue
        prefix = match[1]
        if role_field:
            source_role = source.get(role_field)
            if source_role is None and layer == 'BOITE' and prefix.startswith(str(role) + '-'):
                source_role = role
            if source_role != role:
                continue
        candidates.append((prefix, source))
    if layer == 'CABLE' and props.get('REF_PM'):
        direct = [(p, s) for p, s in candidates if s.get('REF_PM') == props['REF_PM']]
        if direct:
            candidates = direct
        else:
            # The reviewed grammar may abbreviate PM ...-0001 as ...-01.
            # Transfer it only when both PM identities share the source stem.
            target = _SERIAL.fullmatch(props['REF_PM'])
            derived = []
            for prefix, source in candidates:
                root = _SERIAL.fullmatch(str(source.get('REF_PM', '')))
                suffix = re.fullmatch(r'(.*)-(\d+)', prefix)
                if target and root and suffix and target[1] == root[1] and int(suffix[2]) == int(root[2]):
                    derived.append((suffix[1] + '-' + str(int(target[2])).zfill(len(suffix[2])), source))
            candidates = derived
    if layer == 'PTECH' and props.get('PROPRIETAIRE'):
        owned = [(p, s) for p, s in candidates if s.get('PROPRIETAIRE') == props['PROPRIETAIRE']]
        candidates = owned
    prefixes = {prefix for prefix, _ in candidates}
    if len(prefixes) == 1:
        return next(iter(prefixes)), ('SOURCE_INDOOR_DISTRIBUTION_NAMING_ALIAS' if indoor_alias else 'UNIQUE_SOURCE_ROLE_PREFIX')
    fallback = {'SITE': 'PM' if role == 'PM' else 'SIT', 'BOITE': role if role in {'PBO', 'BPE'} else 'BOX',
                'IMB': 'IMB', 'CABLE': 'CBL', 'INFRASTRUCTURE': 'INF', 'PTECH': 'PTC'}[layer]
    return fallback, 'SOURCE_PREFIX_UNRESOLVED_GENERIC_DESIGN_SERIAL'


def _stable_key(layer, row, model):
    if model and model.get('model_id') is not None:
        return ('MODEL', str(model['model_id']))
    # Geometry plus semantic role is stable when an upstream exporter did not
    # retain a model ID. Previous generated CODE/NOM never enters the ordering.
    p = row['properties']
    values = {key: value for key, value in p.items()
              if key not in {'CODE', 'NOM', 'COMMENT', *_REFERENCES}}
    return ('GEOMETRY_LOGIC', json.dumps(dict(layer=layer, geometry=row.get('geometry'), properties=values),
                                       sort_keys=True, ensure_ascii=True, separators=(',', ':')))


def normalize_design_identities(package, *, source_profile=None, source_codes=None):
    """Return ``(deepcopied_package, audit)`` with collision-free four-digit IDs.

    ``source_codes`` is either a global iterable of reserved codes or a mapping
    of official layer names to codes, property rows, or code->properties maps.
    Full source property rows enable role/PM-prefix inference. Source-profile
    SITE/IMB facts are preserved; other assets need a ``model_codes`` row with
    ``preserve_source_identity=True`` or a source ``identity_basis`` and must
    match the provided source inventory. ZPM/ZNRO identities are semantic zone
    references and are remapped alongside their SITE/NRO rather than numbered.
    """
    profile = source_profile or {}
    inventory, reserved = _inventory(profile, source_codes)
    if 'field_convergence' in package:
        from .design_field_convergence import validate_field_convergence
        validate_field_convergence(package)
    out = deepcopy(package)
    schema = out['schema']
    if set(out['layers']) != set(LAYERS):
        raise ValueError('DESIGN_IDENTITY_EIGHT_LAYERS')
    model_rows = out.get('relationships', {}).get('model_codes', [])
    models = {}
    for model in model_rows:
        key = model['layer'], model['code']
        if key in models:
            raise ValueError('DESIGN_IDENTITY_DUPLICATE_MODEL_BINDING:' + model['code'])
        models[key] = model
    entries = []
    seen = set()
    for layer in LAYERS:
        for row in out['layers'][layer]:
            p = row['properties']
            if list(p) != list(schema[layer]):
                raise ValueError('DESIGN_IDENTITY_CANONICAL_FIELDS:' + layer)
            old = p['CODE']
            if not isinstance(old, str) or not old.strip():
                raise ValueError('DESIGN_IDENTITY_CODE_EMPTY')
            if (layer, old) in seen:
                raise ValueError('DESIGN_IDENTITY_DUPLICATE_CODE:' + layer + ':' + old)
            seen.add((layer, old))
            if layer in {'ZPM', 'ZNRO'}:
                continue
            model = models.get((layer, old), {})
            explicit = model.get('preserve_source_identity') is True or model.get('identity_basis') in _SOURCE_BASES
            source_member = old in inventory.get(layer, {}) or (not isinstance(source_codes, Mapping) and old in reserved)
            profile_member = old in profile.get('source_properties', {}).get(layer, {})
            preserve = explicit or (not model and layer in {'SITE', 'IMB'} and (source_member or profile_member))
            if explicit and not source_member and (reserved or layer not in {'SITE', 'IMB'}):
                raise ValueError('DESIGN_SOURCE_IDENTITY_NOT_IN_INVENTORY:' + layer + ':' + old)
            # Survey SITE/IMB without a supplied inventory still carry their
            # existing adapter source binding; generated PMs are not preserved.
            entries.append(dict(layer=layer, row=row, old=old, model=model, preserve=preserve,
                                key=_stable_key(layer, row, model)))
    old_layers = defaultdict(set)
    for entry in entries:
        old_layers[entry['old']].add(entry['layer'])
    if any(len(layers) > 1 for layers in old_layers.values()):
        raise ValueError('DESIGN_IDENTITY_DUPLICATE_CROSS_LAYER_CODE')

    used = set(reserved)
    preserved = {e['old'] for e in entries if e['preserve']}
    # Zones can share an existing SITE identity. Other fixed zone codes remain
    # reserved so that a generated asset cannot accidentally take one.
    used.update(preserved)
    used.update(r['properties']['CODE'] for layer in ('ZPM', 'ZNRO') for r in out['layers'][layer]
                if r['properties']['CODE'] not in old_layers)
    numeric_used = defaultdict(set)
    for code in used:
        match = _SERIAL.fullmatch(code)
        if match:
            numeric_used[match[1]].add(int(match[2]))
    code_map = {}
    audit_records = []
    order = {layer: i for i, layer in enumerate(LAYERS)}
    seen_keys = set()
    for entry in sorted(entries, key=lambda e: (order[e['layer']], e['key'])):
        layer, old, p = entry['layer'], entry['old'], entry['row']['properties']
        key = layer, entry['key']
        if key in seen_keys:
            raise ValueError('DESIGN_IDENTITY_AMBIGUOUS_STABLE_KEY:' + layer)
        seen_keys.add(key)
        if entry['preserve']:
            new, rule, prefix = old, 'PRESERVED_SOURCE_IDENTITY', None
        else:
            logical = {**p, 'REF_PM': code_map.get(p.get('REF_PM'), p.get('REF_PM'))}
            prefix, rule = _prefix(layer, logical, inventory)
            if len((prefix + '-0001').encode('utf-8')) > min(20, schema[layer]['CODE']['width']):
                raise ValueError('DESIGN_IDENTITY_PREFIX_WIDTH:' + prefix)
            serial = 1
            while serial in numeric_used[prefix] or f'{prefix}-{serial:04d}' in used:
                serial += 1
            if serial > 9999:
                raise ValueError('DESIGN_IDENTITY_SERIAL_EXHAUSTED:' + prefix)
            new = f'{prefix}-{serial:04d}'
            used.add(new)
            numeric_used[prefix].add(serial)
        code_map[old] = new
        business_role = p.get('TYPE_CABLE') if layer == 'CABLE' else p.get('TYPE')
        naming_role = 'DISTRIBUTION' if rule == 'SOURCE_INDOOR_DISTRIBUTION_NAMING_ALIAS' else business_role
        audit_records.append(dict(layer=layer, model_id=entry['model'].get('model_id'), old_code=old,
                                  code=new, prefix=prefix,
                                  rule_id='PRESERVED_SOURCE_IDENTITY' if entry['preserve'] else 'COMPETITION_PROJECT_NAMING_V1',
                                  prefix_basis=rule, business_role=business_role, naming_role=naming_role,
                                  identity_basis='PRESERVED_SOURCE' if entry['preserve'] else 'GENERATED_DESIGN',
                                  source_refs=[f'SOURCE_OBJECT:{layer}:{old}'] if entry['preserve'] else
                                  [f'SOURCE_PREFIX:{layer}:{prefix}'] if rule in {'UNIQUE_SOURCE_ROLE_PREFIX', 'SOURCE_INDOOR_DISTRIBUTION_NAMING_ALIAS'} else
                                  ['SOURCE_PREFIX:INFRASTRUCTURE:UNF-INF', 'CONFIRMED_OWNER:UNIFIBER'] if rule == 'PROJECT_OWNER_TECHNICAL_POINT_PREFIX' else [],
                                  confidence=1.0, review_status='SOURCE_PRESERVED' if entry['preserve'] else 'UNCONFIRMED_DESIGN'))

    out = remap_design_references(out, code_map)
    by_code = {(r['layer'], r['code']): r for r in audit_records}
    for model in out.get('relationships', {}).get('model_codes', []):
        record = by_code.get((model['layer'], model['code']))
        if record and record['identity_basis'] == 'GENERATED_DESIGN':
            model['identity_basis'] = 'TEMPLATE_DESIGN_SERIAL'
    for evidence in out.get('field_evidence', []):
        record = by_code.get((evidence.get('layer'), evidence.get('code')))
        if record and record['identity_basis'] == 'GENERATED_DESIGN' and evidence.get('field') in {'CODE', 'NOM'}:
            evidence.update(basis='GENERATED_DESIGN', rule_id='COMPETITION_PROJECT_NAMING_V1',
                            source_refs=record['source_refs'], confidence=1.0, review_status='UNCONFIRMED_DESIGN')
    for layer in LAYERS:
        for row in out['layers'][layer]:
            for field, value in row['properties'].items():
                if isinstance(value, str) and field in {'CODE', 'NOM', *_REFERENCES}:
                    limit = schema[layer][field]['width']
                    if len(value.encode('utf-8')) > limit or (field == 'CODE' and len(value) > 20):
                        raise ValueError('DESIGN_IDENTITY_FIELD_WIDTH:' + layer + '.' + field)
    audit = dict(version='1', code_map=code_map, records=audit_records,
                 source_reserved_count=len(reserved), source_codes_reused_only_with_explicit_identity=True,
                 serial_digits=4, original_model_ids_retained=True)
    # Audit is outside the 141 official fields. Retain the first pass so that a
    # repeat normalization does not overwrite the original hash/model mapping.
    out.setdefault('identity_normalization', deepcopy(audit))
    if 'field_convergence' in out:
        from .design_field_convergence import _protected, validate_field_convergence
        out['field_convergence']['geometry_topology_quantity_digest'] = _protected(out)
        out['field_convergence']['by_rule'] = dict(sorted(Counter(
            e['rule_id'] for e in out['field_evidence'] if e['value'] is not None).items()))
        validate_field_convergence(out)
    if 'quality' in out:
        from .eight_layer_output import validate_package
        out['quality'] = validate_package(out)
    return out, audit
