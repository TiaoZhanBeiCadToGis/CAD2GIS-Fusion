"""Eight-layer names with separate business and source-occurrence identities."""
from collections import Counter
import hashlib
from pathlib import Path

from .network_postprocessor import BUSINESS_LAYERS
from .project_profile import feature_layer


def assign_asset_names(features, *, source_sha256, source_name):
    records, seen = [], set()
    for feature in features:
        layer = feature_layer(feature)
        if layer not in BUSINESS_LAYERS:
            continue
        props = feature.fixed_props
        occurrence = str(feature.handle)
        raw_key = '|'.join((source_sha256, layer, occurrence))
        key = hashlib.sha256(raw_key.encode('utf8')).hexdigest()
        if key in seen:
            raise ValueError('Duplicate source occurrence in business delivery: '+raw_key)
        seen.add(key)
        technical = f'{layer}-CAD-{occurrence.upper()}'
        # CODE remains governed by the existing source/manual/topology contract.
        code = str(props.get('CODE') or '').strip()
        existing = str(props.get('DISPLAY_LABEL') or '').strip()
        source_premise_label = str(props.get('SOURCE_PREMISE_LABEL') or '').strip()
        preserve_premise_label = (
            layer == 'IMB'
            and existing
            and existing == source_premise_label
            and props.get('LABEL_SOURCE') == 'SOURCE_HOME_NUMBER_TEXT'
        )
        # Homepass cartography keeps the exact source name/number. The formal
        # CODE remains available for business identity and topology relations.
        label = existing if preserve_premise_label else code or existing or technical
        origin = (
            'SOURCE_HOME_NUMBER_TEXT' if preserve_premise_label
            else 'FORMAL_CODE' if code
            else str(props.get('LABEL_SOURCE') or 'EXISTING_DISPLAY_LABEL') if existing
            else 'SOURCE_OCCURRENCE_ID'
        )
        props.update(OBJECT_KEY=key, TECHNICAL_ID=technical, SOURCE_PROJECT=Path(source_name).stem,
                     DISPLAY_LABEL=label, LABEL_SOURCE=origin, NAMING_RULE='source_occurrence_identity_v2')
        records.append(dict(layer=layer, handle=occurrence, source_handle=props.get('SOURCE_HANDLE', occurrence),
                            object_key=key, technical_id=technical, code=code or None,
                            display_label=label, label_source=origin, code_source=props.get('CODE_SOURCE')))
    counts = Counter(r['layer'] for r in records)
    return dict(schema_version='fiberweave-asset-naming-1', source_sha256=source_sha256,
                source_name=source_name, rules={layer:dict(technical_id=f'{layer}-CAD-<occurrence handle>',
                display_precedence=(['confirmed source premise label'] if layer == 'IMB' else [])
                    + ['formal CODE', 'existing evidence label', 'technical ID'],
                formal_code='source/manual/reviewed topology only; no generated technical ID promotion',
                count=counts[layer]) for layer in BUSINESS_LAYERS}, records=records)
