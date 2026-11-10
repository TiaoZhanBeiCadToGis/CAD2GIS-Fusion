"""Infer served PBO/support addresses from their explicitly owned source IMBs.

A source street name is usable without a street number. A zero number and
unknown placeholders are omitted. These are relation-derived drawing facts,
not literal surveyed addresses or permission to change an existing address.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import math
import re
import unicodedata

from cad2gis.scene.models import fingerprint
from .design_field_convergence import _missing, _typed, validate_field_convergence
from .eight_layer_output import load_schema, validate_package


RULE = 'OWNED_SOURCE_IMB_BUILDING_ADDRESS'
COMPONENTS = ('NOM_VOIE', 'TYPE_VOIE', 'NUMERO_VOIE', 'COMPLEMENT_NUM')
STREET_PREFIX = re.compile(r'^(?:avenue|av\.?|rue|boulevard|bd\.?|route|chemin|impasse|place|allee|'
                           r'lotissement|residence|passage|quartier)(?:\s|$)', re.I)


def _words(value):
    return ' '.join(str(value).split())


def _preserved(package):
    data = deepcopy(package)
    for key in ('field_evidence', 'field_convergence', 'quality', 'building_address_derivation'):
        data.pop(key, None)
    for layer in ('BOITE', 'PTECH'):
        for row in data['layers'][layer]:
            row['properties'].pop('ADRESSSE', None)
    return fingerprint(data)


def _source_address(code, source, schema):
    if not source or source.get('CODE') not in (None, code):
        return None, [], 'MISSING_OR_MISMATCHED_SOURCE_IMB_IDENTITY'
    values, refs = {}, []
    for field in COMPONENTS:
        names = list(dict.fromkeys((field, schema['IMB'][field].get('dbf_name', field))))
        present = [(name, value) for name in names if name in source and not _missing(value := source[name])]
        normalized = []
        for name, value in present:
            if field == 'NUMERO_VOIE':
                try:
                    number = float(value)
                    if isinstance(value, bool) or not math.isfinite(number) or not number.is_integer() or number < 0:
                        return None, [], 'INVALID_SOURCE_ADDRESS_NUMBER'
                    value = int(number)
                except (ValueError, TypeError, OverflowError):
                    return None, [], 'INVALID_SOURCE_ADDRESS_NUMBER'
            else:
                value = _words(value)
            normalized.append((name, value))
        if len({value for _, value in normalized}) > 1:
            return None, [], 'CONFLICTING_SOURCE_ADDRESS_ALIASES'
        if normalized:
            name, values[field] = normalized[0]
            refs.append(f'SOURCE_FIELD:IMB:{code}:{name}')
    name = values.get('NOM_VOIE')
    if not name or not any(c.isalpha() for c in name):
        return None, [], 'MISSING_VALID_SOURCE_STREET_NAME'
    normalized_name = ''.join(c for c in unicodedata.normalize('NFKD', name) if not unicodedata.combining(c))
    street_type = values.get('TYPE_VOIE')
    prefix_matches_type = street_type and (name.casefold() == street_type.casefold()
        or name.casefold().startswith(street_type.casefold() + ' '))
    if street_type and not prefix_matches_type and not STREET_PREFIX.match(normalized_name):
        name = street_type + ' ' + name
    parts = []
    if values.get('NUMERO_VOIE', 0) > 0:
        parts.append(str(values['NUMERO_VOIE']))
    if values.get('COMPLEMENT_NUM'):
        parts.append(values['COMPLEMENT_NUM'])
    parts.append(name)
    return ' '.join(parts), [f'SOURCE_IMB:{code}', *refs], None


def derive_building_addresses(package, profile):
    """Fill missing PBO and agreeing hosted-support addresses in a copied package.

    Only ``profile.source_properties.IMB`` supplies address components. Formal
    premise_pbo relations supply ownership; no generated street defaults or
    nearest-building inference is accepted. Existing nonempty values are inert.
    """
    validate_field_convergence(package)
    out = deepcopy(package)
    schema = load_schema()
    preserved = _preserved(package)
    profile_digest = fingerprint(profile)
    audit = dict(version='1', filled=0, by_layer={}, migrated=[], conflicts=[], pending=[],
        source_profile_digest=profile_digest, source_evidence_is_not_new_survey=True,
        missing_required_before=validate_package(package)['missing_required_count'])
    index = {layer: {r['properties']['CODE']: r for r in rows} for layer, rows in out['layers'].items()}
    ledger = {(e['layer'], e['code'], e['field']): e for e in out['field_evidence']}
    owners = defaultdict(set)
    for rel in out['relationships']['premise_pbo']:
        owners[rel['pbo_code']].add(rel['premise_code'])
    source = profile.get('source_properties', {}).get('IMB', {})
    addresses = {code: _source_address(code, source.get(code), schema) for code in index['IMB']}

    def pending(layer, code, reason):
        audit['pending'].append(dict(layer=layer, code=code, field='ADRESSSE', reason=reason))

    def put(layer, code, address, refs):
        props = index[layer][code]['properties']
        current = props['ADRESSSE']
        if not _missing(current):
            if current != address:
                audit['conflicts'].append(dict(layer=layer, code=code, field='ADRESSSE',
                    current=current, proposed=address, reason='EXISTING_ADDRESS_CONFLICT'))
                return False
            return True
        try:
            address = _typed(address, schema[layer]['ADRESSSE'])
        except (ValueError, TypeError, OverflowError):
            pending(layer, code, 'DERIVED_ADDRESS_EXCEEDS_OFFICIAL_FIELD_WIDTH')
            return False
        event = dict(layer=layer, code=code, field='ADRESSSE', value=address,
            basis='RULE_INFERRED', rule_id=RULE,
            source_refs=sorted(set(refs + ['SOURCE_PROFILE:' + profile_digest])),
            confidence=.85, scope='OBJECT', review_status='DERIVED_SOURCE_DRAWING_ADDRESS_NOT_NEW_SURVEY')
        props['ADRESSSE'] = address
        ledger[layer, code, 'ADRESSSE'].clear()
        ledger[layer, code, 'ADRESSSE'].update(event)
        audit['filled'] += 1
        audit['by_layer'][layer] = audit['by_layer'].get(layer, 0) + 1
        audit['migrated'].append(deepcopy(event))
        return True

    agreed, valid = {}, {}
    for code, row in index['BOITE'].items():
        if row['properties']['TYPE'] != 'PBO':
            continue
        owned = owners[code]
        if not owned:
            pending('BOITE', code, 'NO_EXPLICIT_PREMISE_OWNER')
            continue
        candidates = [addresses.get(c, (None, [], 'UNKNOWN_FORMAL_IMB')) for c in sorted(owned)]
        if any(address is None for address, _, _ in candidates):
            pending('BOITE', code, 'MISSING_VALID_OWNED_SOURCE_ADDRESS')
            continue
        if len({address for address, _, _ in candidates}) != 1:
            pending('BOITE', code, 'CONFLICTING_OWNED_SOURCE_ADDRESSES')
            continue
        address = candidates[0][0]
        refs = [ref for _, references, _ in candidates for ref in references]
        refs += [f'RELATION:premise_pbo:{c}:{code}' for c in sorted(owned)]
        agreed[code] = (address, refs)
        valid[code] = put('BOITE', code, address, refs)

    hosted = defaultdict(list)
    for code, row in index['BOITE'].items():
        if row['properties'].get('CODE_PTC'):
            hosted[row['properties']['CODE_PTC']].append(code)
    for support, boxes in sorted(hosted.items()):
        pbos = [c for c in boxes if index['BOITE'][c]['properties']['TYPE'] == 'PBO']
        if not pbos:
            continue
        if support not in index['PTECH']:
            pending('PTECH', support, 'MISSING_FORMAL_PBO_SUPPORT')
            continue
        if len(pbos) != len(boxes):
            pending('PTECH', support, 'SUPPORT_ALSO_HOSTS_NON_PBO_EQUIPMENT')
            continue
        if any(c not in agreed or not valid.get(c) for c in pbos):
            pending('PTECH', support, 'UNRESOLVED_OR_CONFLICTING_HOSTED_PBO_ADDRESS')
            continue
        if len({agreed[c][0] for c in pbos}) != 1:
            pending('PTECH', support, 'CONFLICTING_HOSTED_PBO_ADDRESSES')
            continue
        address = agreed[pbos[0]][0]
        refs = [ref for c in sorted(pbos) for ref in agreed[c][1]]
        refs += [f'RELATION:BOITE.CODE_PTC:{c}:{support}' for c in sorted(pbos)]
        put('PTECH', support, address, refs)

    if _preserved(out) != preserved:
        raise ValueError('BUILDING_ADDRESS_CHANGED_PROTECTED_DESIGN')
    out['field_convergence']['by_rule'] = dict(sorted(Counter(e['rule_id'] for e in out['field_evidence'] if e['value'] is not None).items()))
    out['quality'] = validate_package(out)
    validate_field_convergence(out)
    audit.update(preservation_status='PASS', field_convergence_status='PASS',
        preserved_design_digest=preserved, missing_required_after=out['quality']['missing_required_count'])
    out['building_address_derivation'] = dict(version='1', source_profile_digest=profile_digest,
        preserved_design_digest=preserved, source_evidence_is_not_new_survey=True,
        derived_field_count=sum(e.get('rule_id') == RULE for e in out['field_evidence']))
    return out, audit
