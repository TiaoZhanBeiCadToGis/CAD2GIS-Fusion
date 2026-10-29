"""Portable, literal telecom nouns; never infer fibre from every utility line."""
import re

RULES = (
    (r'^(?:CMN[_ -])?FIB(?:RE|ER)[_ -]OPTIC$', 'LineString', '4203011', 'CABLE'),
    (r'^(?:新建|原有|现有)?光缆$', 'LineString', '4203011', 'CABLE'),
    (r'^COMMUNICATION[_ -]DUCTS?$', 'LineString', '4204011', 'INFRASTRUCTURE'),
    (r'^COMMUNICATION[_ -]BOXES$', 'Point', '4103011', 'BOITE'),
    (r'^(?:原有|新建|现有)?光缆交接箱$', 'Point', '4103011', 'BOITE'),
)


def bind_explicit_telecom_vocabulary(raw, primitives):
    matches = []
    for pattern, geometry, code, target in RULES:
        selected = [p for p in primitives if re.fullmatch(pattern, p.layer or '', re.I)
                    and p.geometry_type_name == geometry
                    and (geometry != 'Point' or p.entity_type in ('POINT', 'INSERT'))]
        for layer in sorted({p.layer for p in selected}):
            matches.append(dict(layer=layer, geometry_type=geometry, target_code=code, target_name=target))
    trace = dict(rule='literal_telecom_nouns_v1', status='BOUND' if matches else 'NO_LITERAL_TELECOM_EVIDENCE', rules=matches)
    if not matches:
        return trace
    dialect = raw.get('active_drawing_dialect', 'generic')
    profile = raw.setdefault('drawing_profiles', {}).setdefault(dialect, {})
    rules = profile.setdefault('confirmed_layer_rules', [])
    existing = {(r['layer'].casefold(), r.get('geometry_type')) for r in rules}
    rules.extend(r for r in matches if (r['layer'].casefold(), r['geometry_type']) not in existing)
    # No asset codes, capacities, inferred service polygons or CRS are granted.
    return trace
