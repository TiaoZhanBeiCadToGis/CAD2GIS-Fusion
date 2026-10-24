"""Coarse deployment address evidence, distinct from contractor office addresses."""
from __future__ import annotations

import re
from collections import defaultdict

from .field_evidence import FieldEvidence
from .field_enrichment_support import append_comment, new_report, reconcile, text
from .project_profile import feature_layer

PREFIX = 'FINAL_ADDRESS_'
_CITY = re.compile(r'^(?:URBAN COMMUNITY OF|CITY\s*[:：]|VILLE\s*[:：])\s*(.+)$', re.I)
_MUNICIPALITY = re.compile(
    r'^(?:URBAN COMMUNITY OF\s+|COMMUNE\s*[:：]\s*|MUNICIPALITY\s*[:：]\s*)(.+)$', re.I)
_OFFICE = re.compile(r'\b(?:OFFICE|FLOOR|PLAZA|TEL|FAX|SUPPLIER|CONTRACTOR)\b', re.I)


def annotation_rows(annotations):
    rows = []
    for a in annotations:
        attrs = a.block_attrs or {}
        rows.append({'text': a.text_content, 'source_ref': f'DWG_TEXT:{a.handle}',
                     'layer': a.layer,
                     'context': attrs.get('spatial_role') or attrs.get('layout_role') or 'DWG_ANNOTATION'})
    return rows


def extract_drawing_address(rows):
    cities, addresses = defaultdict(set), defaultdict(set)
    municipalities = defaultdict(set)
    for row in rows:
        value, ref = text(row.get('text')), text(row.get('source_ref'))
        if not value or not ref or _OFFICE.search(value):
            continue
        context = text(row.get('context')).upper()
        city = _CITY.match(value)
        municipality = _MUNICIPALITY.match(value)
        # Explicit administrative captions are useful even when the title
        # region partition was missed. This does not admit arbitrary place text.
        if city:
            cities[city[1].strip()].add(ref)
        if municipality:
            municipalities[municipality[1].strip()].add(ref)
        if not context.startswith(('TITLE', 'PAPERSPACE', 'TABLE')):
            continue
        vocabulary = ' '.join(text(row.get(k)) for k in ('layer', 'block', 'layout'))
        # Project summary rows, not nearby company address prose. A trailing
        # postcode is only a drawing-level candidate, never a point survey.
        if ('DESIGN SUMMARY' in vocabulary.upper() and value.count(',') >= 2
                and re.search(r'\b(?:REGENCY|DISTRICT|PROVINCE|COMMUNE)\b', value, re.I)):
            addresses[value].add(ref)
    result = {'city': None, 'address': None, 'postcode': None, 'source_refs': [], 'conflicts': []}
    result['municipality'] = None
    result['municipality_source_refs'] = []
    if len(municipalities) == 1:
        result['municipality'], refs = next(iter(municipalities.items()))
        result['municipality_source_refs'] = sorted(refs)
    elif municipalities:
        result['conflicts'].append('AMBIGUOUS_TITLE_MUNICIPALITY')
    if len(cities) == 1:
        result['city'], refs = next(iter(cities.items()))
        result['source_refs'].extend(sorted(refs))
    elif cities:
        result['conflicts'].append('AMBIGUOUS_TITLE_CITY')
    if len(addresses) == 1:
        result['address'], refs = next(iter(addresses.items()))
        result['source_refs'].extend(sorted(refs))
        match = re.search(r'\b(\d{5}(?:-\d{4})?)\s*$', result['address'])
        if match:
            result['postcode'] = match[1]
    elif addresses:
        result['conflicts'].append('AMBIGUOUS_PROJECT_ADDRESS')
    return result


def apply_drawing_address(features, extracted):
    report = new_report()
    report['source'] = extracted
    for f in features:
        layer = feature_layer(f)
        if layer not in {'SITE', 'BOITE', 'PTECH', 'IMB'}:
            continue
        fields = ['CODE_POSTAL']
        if layer != 'IMB':
            fields.append('ADRESSSE')
        if layer in {'BOITE', 'PTECH', 'IMB'}:
            fields.append('VILLE')
        values = {'ADRESSSE': extracted.get('address') or extracted.get('city'),
                  'CODE_POSTAL': extracted.get('postcode'), 'VILLE': extracted.get('city')}
        proposals = {name: FieldEvidence(name, values[name], 'RULE_INFERRED', 'SOURCE',
            PREFIX + name, tuple(extracted.get('source_refs') or []), .65, 'DRAWING_PROJECT')
            for name in fields if values[name] and extracted.get('source_refs')}
        if layer in {'SITE', 'IMB'}:
            fields.append('COMMUNE')
            if extracted.get('municipality') and extracted.get('municipality_source_refs'):
                proposals['COMMUNE'] = FieldEvidence(
                    'COMMUNE', extracted['municipality'], 'RULE_INFERRED', 'SOURCE',
                    PREFIX + 'COMMUNE', tuple(extracted['municipality_source_refs']),
                    .65, 'DRAWING_PROJECT')
        reconcile(f, proposals, fields, PREFIX, report)
        if extracted.get('address'):
            f.fixed_props['PROJECT_LOCATION_SOURCE_TEXT'] = extracted['address']
            append_comment(f, 'ADDRESS_SCOPE=coarse drawing project location; not surveyed per asset')
        for field in fields:
            if f.fixed_props.get(field) in (None, ''):
                report['unresolved'].append({'handle': f.handle, 'field': field,
                                            'reason': 'NO_UNAMBIGUOUS_TITLE_PLACE_OR_ONLINE_QUERY'})
    return report
