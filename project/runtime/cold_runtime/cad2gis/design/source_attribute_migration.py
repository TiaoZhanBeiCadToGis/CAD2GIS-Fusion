"""Migrate drawing attributes without reusing source geometry or allocation.

An observed product is evidence for a proposed selection, never proof that a
new asset was installed or surveyed. Object facts require explicit identity;
catalogue selections require a unique bundle at the exact planned capacity.
"""
from collections import Counter, defaultdict
from copy import deepcopy

from cad2gis.scene.models import fingerprint
from .design_field_convergence import (
    _domains, _flag, _missing, _typed, validate_field_convergence,
)
from .eight_layer_output import load_schema, validate_package


BOX_PRODUCT = ('FABRIQUANT', 'REF_BPE', 'NB_CASSETTES_MAX')
CABLE_PRODUCT = ('FABRIQUANT', 'REF_PRODUIT', 'TYPE_FIBRE', 'MODULO', 'DIAMETRE')
ADDRESS = ('ADRESSSE', 'VILLE', 'COMMUNE', 'CODE_POSTAL', 'PROPRIETAIRE', 'GESTIONNAIRE')
SAFE = {
    'BOITE': frozenset(BOX_PRODUCT + ADDRESS),
    'CABLE': frozenset(CABLE_PRODUCT),
    'PTECH': frozenset(ADDRESS + ('NATURE', 'HAUTEUR_APPUI', 'TYPE_APPUI', 'EFFORT_APPUI')),
    'SITE': frozenset(ADDRESS + ('FABRIQUANT', 'REF_PRODUIT', 'MODE_POSE')),
}
PREFIX = 'SOURCE_ATTRIBUTE_MIGRATION_'


def _preserved(package):
    """Seal every package input except explicit migration outputs/eligible fields."""
    data = deepcopy(package)
    for key in ('field_evidence', 'field_convergence', 'quality', 'source_attribute_migration'):
        data.pop(key, None)
    for layer, rows in data['layers'].items():
        for row in rows:
            for field in SAFE.get(layer, ()):
                row['properties'].pop(field, None)
    return fingerprint(data)


def _sources(original, schema, domains, issues):
    """Use schema-owned DBF aliases; conflicting spellings invalidate a field."""
    result = defaultdict(list)
    for layer, rows in original.get('layers', {}).items():
        if layer not in schema:
            continue
        for record in rows:
            raw = record.get('properties', record)
            values, fields = {}, {}
            for field, spec in schema[layer].items():
                aliases = list(dict.fromkeys((field, spec.get('dbf_name', field))))
                observed = [(name, raw[name]) for name in aliases if name in raw and not _missing(raw[name])]
                converted = []
                for name, value in observed:
                    try:
                        value = _typed(_flag(layer, field, value, domains), spec)
                        allowed = domains.get((layer, field))
                        if allowed and str(value) not in allowed:
                            raise ValueError('SOURCE_VALUE_DOMAIN')
                        # Zero diameter/height/effort are common source sentinels.
                        if field in {'DIAMETRE', 'HAUTEUR_APPUI', 'EFFORT_APPUI', 'MODULO', 'NB_CASSETTES_MAX'} and value <= 0:
                            raise ValueError('SOURCE_NONPOSITIVE_HARDWARE_VALUE')
                        converted.append((name, value))
                    except (TypeError, ValueError, OverflowError):
                        issues.append(dict(layer=layer, code=raw.get('CODE'), field=field,
                            source_field=name, reason='INVALID_SOURCE_VALUE'))
                if len({fingerprint(value) for _, value in converted}) > 1:
                    issues.append(dict(layer=layer, code=raw.get('CODE'), field=field,
                        source_fields=[name for name, _ in converted], reason='SOURCE_ALIAS_CONFLICT'))
                    values[field] = None
                elif converted and len(converted) == len(observed):
                    fields[field], values[field] = converted[0]
                else:
                    values[field] = None
            result[layer].append(dict(values=values, fields=fields, geometry=record.get('geometry')))
    return result


def migrate_source_attributes(package, original, profile):
    """Return a copied, converged package and a field-by-field migration audit.

    ``original`` accepts flat source records or GeoJSON-style properties. Only
    explicit ``source_pbo_code(s)`` relations establish PBO identity. Other
    boxes and cables may select a unique compatible observed product, with
    proposed-design provenance. Unknowns and conflicts remain unresolved.
    """
    validate_field_convergence(package)
    out = deepcopy(package)
    schema = load_schema()
    domains = _domains(profile.get('value_domain_profile', out['field_convergence']['value_domain_profile']))
    before = _preserved(package)
    audit = dict(version='1', filled=0, replaced_generated=0, by_field={}, migrated=[],
        conflicts=[], pending=[], source_issues=[], source_digest=fingerprint(original),
        profile_digest=fingerprint(profile), source_drawings_are_not_new_survey=True,
        missing_required_before=validate_package(package)['missing_required_count'])
    sources = _sources(original, schema, domains, audit['source_issues'])
    groups = {layer: defaultdict(list) for layer in schema}
    for layer, records in sources.items():
        for source in records:
            if source['values'].get('CODE'):
                groups[layer][source['values']['CODE']].append(source)
    unique = {layer: {code: items[0] for code, items in rows.items() if len(items) == 1}
        for layer, rows in groups.items()}
    index = {layer: {r['properties']['CODE']: r for r in rows} for layer, rows in out['layers'].items()}
    evidence = {(e['layer'], e['code'], e['field']): e for e in out['field_evidence']}

    def pending(layer, code, fields, reason, **extra):
        audit['pending'].append(dict(layer=layer, code=code, fields=sorted(fields), reason=reason, **extra))

    def replaceable(layer, code, field, *, catalog=True):
        current = index[layer][code]['properties'][field]
        old = evidence[layer, code, field]
        if (not catalog and field in ADDRESS and old.get('rule_id') == 'UNIQUE_SOURCE_PROJECT_ATTRIBUTE'
                and old.get('basis') == 'RULE_INFERRED' and old.get('scope') == 'GENERATED_DESIGN'
                and old.get('review_status') == 'UNCONFIRMED_DESIGN'):
            return True
        return (field == 'REF_BPE' and isinstance(current, str) and current.startswith('RESEARCH-')
            and old.get('basis') == 'GENERATED_DESIGN'
            and old.get('review_status') == 'UNCONFIRMED_DESIGN')

    def put(layer, code, field, value, candidates, catalog=False, extra_refs=()):
        if field not in SAFE.get(layer, ()) or field not in schema[layer] or value is None:
            return
        props = index[layer][code]['properties']
        current = props[field]
        if not _missing(current) and current != value and not replaceable(layer, code, field, catalog=catalog):
            audit['conflicts'].append(dict(layer=layer, code=code, field=field,
                current=current, proposed=value, reason='EXISTING_ATTRIBUTE_CONFLICT'))
            return
        if current == value and not evidence[layer, code, field].get('rule_id', '').startswith(PREFIX):
            return
        refs = list(extra_refs)
        if catalog:
            refs.append('SOURCE_CATALOG:' + layer)
            refs.append('PLANNED_SELECTION_NOT_INSTALLED_ASSET')
        for source in sorted(candidates, key=lambda s: s['values']['CODE']):
            source_code = source['values']['CODE']
            refs.append(f'SOURCE_OBJECT:{layer}:{source_code}')
            source_field = source['fields'].get(field)
            if source_field:
                refs.append(f'SOURCE_FIELD:{layer}:{source_code}:{source_field}')
        refs.append('SOURCE_RECORDS_DIGEST:' + audit['source_digest'])
        event = dict(layer=layer, code=code, field=field, value=value,
            basis='RULE_INFERRED' if catalog else 'SURVEY_FACT',
            rule_id=PREFIX + ('UNIQUE_CAPACITY_CATALOG_SELECTION' if catalog else 'EXPLICIT_SOURCE_IDENTITY'),
            source_refs=list(dict.fromkeys(refs)), confidence=.7 if catalog else 1.,
            scope='GENERATED_DESIGN' if catalog else 'OBJECT',
            review_status='PROPOSED_SOURCE_CATALOG_SELECTION' if catalog else 'SOURCE_DRAWING_ATTRIBUTE_NOT_NEW_SURVEY')
        if current != value:
            props[field] = value
            audit['filled'] += 1
            audit['replaced_generated'] += int(not _missing(current))
            audit['by_field'][layer + '.' + field] = audit['by_field'].get(layer + '.' + field, 0) + 1
            audit['migrated'].append(deepcopy(event))
        evidence[layer, code, field].clear()
        evidence[layer, code, field].update(event)

    def bundle(layer, code, fields, candidates, *, catalog):
        if not candidates:
            pending(layer, code, fields, 'NO_COMPATIBLE_SOURCE_PRODUCT')
            return
        signatures = {tuple(s['values'].get(f) for f in fields) for s in candidates}
        if len(signatures) != 1:
            pending(layer, code, fields, 'AMBIGUOUS_SOURCE_PRODUCT_BUNDLE',
                source_codes=sorted(s['values']['CODE'] for s in candidates))
            return
        values = next(iter(signatures))
        props = index[layer][code]['properties']
        if any(v is not None and not _missing(props[f]) and props[f] != v and not replaceable(layer, code, f)
               for f, v in zip(fields, values)):
            audit['conflicts'].append(dict(layer=layer, code=code, fields=list(fields),
                reason='EXISTING_PRODUCT_BUNDLE_CONFLICT'))
            return
        for field, value in zip(fields, values):
            if value is None:
                pending(layer, code, [field], 'UNKNOWN_SOURCE_PRODUCT_ATTRIBUTE')
            else:
                put(layer, code, field, value, candidates, catalog=catalog)

    # Merged plans may carry a list; it is identity only when exactly one code
    # survives and is not assigned to a second newly generated PBO.
    bindings = defaultdict(set)
    for rel in out['relationships']['premise_pbo']:
        if rel.get('source_pbo_code'):
            bindings[rel['pbo_code']].add(rel['source_pbo_code'])
        for code in rel.get('source_pbo_codes', ()):
            if code:
                bindings[rel['pbo_code']].add(code)
    uses = Counter(c for refs in bindings.values() for c in refs)
    box_source = {}
    for code, refs in bindings.items():
        if len(refs) != 1 or any(uses[c] != 1 for c in refs):
            pending('BOITE', code, ADDRESS, 'NON_UNIQUE_SOURCE_PBO_MAPPING')
            continue
        source_code = next(iter(refs))
        source = unique['BOITE'].get(source_code)
        if source is None:
            pending('BOITE', code, ADDRESS, 'NON_UNIQUE_SOURCE_IDENTITY' if groups['BOITE'].get(source_code) else 'MISSING_SOURCE_IDENTITY')
            continue
        if source['values'].get('TYPE') != index['BOITE'][code]['properties']['TYPE']:
            pending('BOITE', code, ADDRESS, 'INCOMPATIBLE_SOURCE_TYPE')
            continue
        box_source[code] = source
        for field in ADDRESS:
            put('BOITE', code, field, source['values'].get(field), [source])

    for code, row in index['BOITE'].items():
        props = row['properties']
        source = box_source.get(code)
        exact = source and source['values'].get('CAPACITE') == props['CAPACITE']
        candidates = [source] if exact else [s for s in unique['BOITE'].values()
            if s['values'].get('TYPE') == props['TYPE'] and s['values'].get('CAPACITE') == props['CAPACITE']]
        bundle('BOITE', code, BOX_PRODUCT, candidates, catalog=not exact)

    for code, row in index['CABLE'].items():
        props = row['properties']
        # The source register calls riser distribution cables DISTRIBUTION;
        # new designs express their optical role as VERTICALITE.
        role = 'DISTRIBUTION' if props['TYPE_CABLE'] == 'VERTICALITE' and props['MODE_POSE'] == 'COLONNE MONTANTE' else props['TYPE_CABLE']
        candidates = [s for s in unique['CABLE'].values()
            if s['values'].get('CAPACITE') == props['CAPACITE']
            and s['values'].get('MODE_POSE') == props['MODE_POSE']
            and s['values'].get('TYPE_CABLE') == role]
        bundle('CABLE', code, CABLE_PRODUCT, candidates, catalog=True)

    # A support linked to the mapped source PBO can retain type-compatible
    # source facts. Generated supports without that relation need an unchanged
    # source CODE and point location, never nearest-neighbour inference.
    support_bindings = defaultdict(set)
    for code, source in box_source.items():
        target = index['BOITE'][code]['properties'].get('CODE_PTC')
        source_code = source['values'].get('CODE_PTC')
        if target and source_code:
            support_bindings[target].add(source_code)
    for layer in ('PTECH', 'SITE'):
        for code, row in index[layer].items():
            refs = support_bindings.get(code, set()) if layer == 'PTECH' else set()
            source = unique[layer].get(next(iter(refs))) if len(refs) == 1 else None
            mapped = source is not None
            if not refs:
                source = unique[layer].get(code)
                if source and fingerprint(source['geometry']) != fingerprint(row['geometry']):
                    source = None
            if (source is None or _missing(row['properties'].get('TYPE'))
                    or source['values'].get('TYPE') != row['properties'].get('TYPE')):
                pending(layer, code, SAFE[layer], 'NO_UNIQUE_COMPATIBLE_SOURCE_IDENTITY')
                continue
            extra_refs = [f'PBO_SOURCE_SUPPORT_MAPPING:{code}'] if mapped else []
            for field in sorted(SAFE[layer]):
                put(layer, code, field, source['values'].get(field), [source], extra_refs=extra_refs)

    if _preserved(out) != before:
        raise ValueError('SOURCE_ATTRIBUTE_MIGRATION_CHANGED_PROTECTED_DESIGN')
    out['field_convergence']['by_rule'] = dict(sorted(Counter(e['rule_id'] for e in out['field_evidence'] if e['value'] is not None).items()))
    out['quality'] = validate_package(out)
    validate_field_convergence(out)
    audit.update(missing_required_after=out['quality']['missing_required_count'],
        preserved_design_digest=before, preservation_status='PASS', field_convergence_status='PASS')
    out['source_attribute_migration'] = dict(version='1', source_digest=audit['source_digest'],
        profile_digest=audit['profile_digest'], preserved_design_digest=before,
        source_drawings_are_not_new_survey=True,
        migrated_field_count=sum(e.get('rule_id', '').startswith(PREFIX) for e in out['field_evidence']))
    return out, audit
