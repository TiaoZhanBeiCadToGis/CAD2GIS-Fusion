"""Resolve typed pole text from independent, repeated source placement evidence.

CAD labels can sit closer to the next pole than to their own symbol.  Learn
only from intrinsically one-to-one source pairs; never use an existing CODE,
handle arithmetic, a country, or minimum-distance assignment as an answer key.
The learned displacement is drawing-local and normalized by source symbol
size.  It can disambiguate a pair only at drafting precision, with unique
ownership in both directions.  No search radius is expanded.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import math
import re
from statistics import median


_TOKEN = re.compile(r'(?:[A-Z][A-Z0-9]*[.-])+P\d{1,6}', re.I)
_LAYER = re.compile(r'POLE[ _-]+ID(?:[ _-].*)?', re.I)
_OFFSET_TOLERANCE = 1e-6
_MIN_CALIBRATION_PAIRS = 3


def resolve_pole_label_ownership(poles, annotations):
    """Return source assignments for ``(feature_index, feature, footprint)``.

    Callers supply physical annotations and eligible pole source footprints.
    Results do not mutate features; each retains its calibration witnesses.
    """
    labels = []
    for annotation in annotations:
        token = str(annotation.text_content or '').strip()
        point = annotation.geometry
        if (_LAYER.fullmatch(annotation.layer or '') and _TOKEN.fullmatch(token)
                and not re.search(r'(?:^|[.-])X{2,}', token, re.I)
                and point is not None and not point.is_empty and point.geom_type == 'Point'):
            labels.append((annotation, token.upper()))
    counts = Counter(token for _, token in labels)
    labels = [(a, token) for a, token in labels if counts[token] == 1]

    targets, candidates, edges = {}, {}, {}
    for index, feature, footprint in poles:
        point = feature.geometry
        if point is None or point.is_empty or point.geom_type != 'Point':
            continue
        left, bottom, right, top = footprint.bounds
        size = max(right-left, top-bottom)
        if not math.isfinite(size) or size <= 0:
            continue
        # Different source symbol proportions/base points cannot share a
        # placement template, even though their semantic class is the same.
        signature = tuple(round(value / size, 6) for value in
                          (right-left, top-bottom, left-point.x, bottom-point.y))
        targets[index] = feature
        candidates[index] = []
        for label_index, (annotation, token) in enumerate(labels):
            if point.distance(annotation.geometry) > 4 * size:
                continue
            candidates[index].append(label_index)
            group = (str(annotation.layer).strip().upper(), annotation.entity_type,
                     annotation.orientation, signature)
            offset = ((annotation.geometry.x-point.x)/size,
                      (annotation.geometry.y-point.y)/size)
            edges[index, label_index] = (group, offset)

    owners = Counter(j for matches in candidates.values() for j in matches)
    assignments, anchors = {}, defaultdict(list)
    for index, matches in candidates.items():
        if len(matches) != 1 or owners[matches[0]] != 1:
            continue
        label_index = matches[0]
        feature = targets[index]
        annotation, token = labels[label_index]
        existing = str((feature.fixed_props or {}).get('CODE') or '').strip().upper()
        if existing and existing != token:
            continue
        group, offset = edges[index, label_index]
        anchors[group].append((index, label_index, offset))
        assignments[index] = dict(annotation=annotation, code=token,
            method='UNIQUE_TYPED_POLE_ID_TEXT', trace=None, calibration_refs=[])

    templates = defaultdict(list)
    for group, witnesses in anchors.items():
        seen = set()
        for _, _, seed in witnesses:
            cohort = [row for row in witnesses
                      if math.dist(row[2], seed) <= _OFFSET_TOLERANCE]
            identity = tuple(sorted((str(targets[i].handle), str(labels[j][0].handle))
                                    for i, j, _ in cohort))
            if len(cohort) < _MIN_CALIBRATION_PAIRS or identity in seen:
                continue
            seen.add(identity)
            offset = tuple(median(row[2][axis] for row in cohort) for axis in (0, 1))
            residual = max(math.dist(row[2], offset) for row in cohort)
            if residual <= _OFFSET_TOLERANCE:
                templates[group].append((offset, identity, residual))

    occupied_labels = {matches[0] for index, matches in candidates.items() if index in assignments}
    resolved = {}
    for index, matches in candidates.items():
        if index in assignments:
            continue
        existing = str((targets[index].fixed_props or {}).get('CODE') or '').strip().upper()
        resolved[index] = {}
        for label_index in matches:
            annotation, token = labels[label_index]
            if label_index in occupied_labels or (existing and existing != token):
                continue
            group, offset = edges[index, label_index]
            agreeing = [template for template in templates[group]
                        if math.dist(offset, template[0]) <= _OFFSET_TOLERANCE]
            if agreeing:
                # More witnesses are explanatory evidence, never a score for
                # choosing between two competing annotation tokens.
                template = sorted(agreeing, key=lambda row: (-len(row[1]), row[1]))[0]
                resolved[index][label_index] = (offset, template)
    resolved_owners = Counter(j for matches in resolved.values() for j in matches)
    for index, matches in resolved.items():
        if len(matches) != 1:
            continue
        label_index, (offset, template) = next(iter(matches.items()))
        if resolved_owners[label_index] != 1:
            continue
        annotation, token = labels[label_index]
        predicted, witnesses, anchor_residual = template
        assignments[index] = dict(annotation=annotation, code=token,
            method='CALIBRATED_TYPED_POLE_ID_TEXT',
            calibration_refs=[f'DWG_CALIBRATION_PAIR:{pole}:{text}' for pole, text in witnesses],
            trace=dict(rule='DRAWING_REPEATED_POLE_LABEL_OFFSET_V1',
                calibration_pair_count=len(witnesses),
                calibration_pairs=[dict(pole_handle=pole, text_handle=text) for pole, text in witnesses],
                normalized_offset=list(offset), calibrated_normalized_offset=list(predicted),
                normalized_offset_residual=math.dist(offset, predicted),
                calibration_max_normalized_residual=anchor_residual,
                normalized_offset_tolerance=_OFFSET_TOLERANCE))
    return assignments
