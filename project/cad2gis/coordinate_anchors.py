"""Extract object-owned named geographic references; no proximity association.

An annotation's owner insertion point is NOT the position of the named asset.
The caller must bind the original input digest and resolve the named object in
the applicable physical drawing before using these references for calibration.
"""
from collections import defaultdict
import math
import re


SCHEMA = 'fiberweave-named-coordinate-anchors-1'
IDENTITY_TAGS = frozenset({'PLACE', 'ID', 'CODE', 'NAME', 'NOM', 'POLE_ID', 'POLE_CODE',
                          'PTECH_ID', 'PTECH_CODE', 'POINT_ID', 'POINT_NAME', 'ASSET_ID', 'DEVICE_ID'})
PAIR_TAGS = frozenset({'COORDINAT', 'KOORDINAT', 'COORDINATE', 'COORDINATES', 'GPS',
                      'LATLON', 'LONLAT', 'LATITUDE_LONGITUDE', 'LONGITUDE_LATITUDE'})
LAT_TAGS = frozenset({'LAT', 'LATITUDE', 'LINTANG'})
LON_TAGS = frozenset({'LON', 'LNG', 'LONGITUDE', 'BUJUR'})
METADATA_TAGS = frozenset({'DATUM', 'CRS', 'EPSG', 'COORDINATE_SYSTEM', 'GEODETIC_DATUM', 'HORIZONTAL_DATUM'})
_NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)'
_PAIR = re.compile(rf'^\s*({_NUMBER})\s*(°?)\s*[,;/]\s*({_NUMBER})\s*(°?)\s*$')
_SINGLE = re.compile(rf'^\s*({_NUMBER})\s*°?\s*$')
_LABELED = re.compile(rf'\b(LAT(?:ITUDE)?|LON(?:GITUDE)?|LNG)\s*[:=]\s*({_NUMBER})\s*°?', re.I)
_LEGEND = re.compile(r'图例|legend|symbol.?sample', re.I)


def _valid(latitude, longitude):
    return math.isfinite(latitude) and math.isfinite(longitude) and abs(latitude) <= 90 and abs(longitude) <= 180


def _pair(value, tag):
    value = value.replace('%%d', '°').replace('%%D', '°')
    labeled = list(_LABELED.finditer(value))
    if labeled:
        remainder = _LABELED.sub('', value).strip(' ,;/\t\r\n')
        values = defaultdict(list)
        for match in labeled:
            values['latitude' if match[1].upper().startswith('LAT') else 'longitude'].append(float(match[2]))
        if remainder or set(values) != {'latitude', 'longitude'} or any(len(v) != 1 for v in values.values()):
            return None, 'AMBIGUOUS_COORDINATE_LABELS'
        latitude, longitude = values['latitude'][0], values['longitude'][0]
        if not _valid(latitude, longitude):
            return None, 'COORDINATE_OUT_OF_RANGE'
        return (latitude, longitude, 'EXPLICIT_LATITUDE_LONGITUDE_LABELS'), None
    match = _PAIR.fullmatch(value)
    if not match:
        return None, 'UNSUPPORTED_COORDINATE_FORMAT'
    a, b = float(match[1]), float(match[3])
    if tag in {'LATLON', 'LATITUDE_LONGITUDE', 'LONLAT', 'LONGITUDE_LATITUDE'}:
        latitude, longitude = (a, b) if tag.startswith('LAT') else (b, a)
        if not _valid(latitude, longitude):
            return None, 'COORDINATE_OUT_OF_RANGE'
        return (latitude, longitude, 'EXPLICIT_ATTRIBUTE_TAG_ORDER'), None
    if not (match[2] == match[4] == '°'):
        return None, 'GEOGRAPHIC_UNIT_UNDECLARED'
    possibilities = [(a, b), (b, a)]
    possibilities = [(lat, lon) for lat, lon in possibilities if _valid(lat, lon)]
    if len(possibilities) != 1:
        return None, 'AMBIGUOUS_LATITUDE_LONGITUDE_ORDER' if possibilities else 'COORDINATE_OUT_OF_RANGE'
    return (*possibilities[0], 'UNIQUE_GEOGRAPHIC_RANGE'), None


def _owners(doc):
    from ezdxf.math import Matrix44

    def visit(owner, layout, chain=(), names=(), matrix=None):
        if owner.dxftype() != 'INSERT':
            return
        matrix = matrix if matrix is not None else Matrix44()
        name = owner.dxf.name
        if name in names or len(names) >= 24 or _LEGEND.search(name) or _LEGEND.search(owner.dxf.layer):
            return
        def point(value):
            p = matrix.transform(value)
            return [float(p.x), float(p.y)]
        handle = str(owner.dxf.handle).upper()
        attrs = []
        for attr in owner.attribs:
            attrs.append(dict(handle=str(attr.dxf.handle).upper(), tag=str(attr.dxf.tag),
                              text=str(attr.dxf.text), point=point(attr.dxf.insert)))
        if attrs:
            yield dict(owner_handle=handle, block_name=name, layout=layout, insert_chain=list(chain),
                       occurrence_id='/'.join((layout, *chain, handle)),
                       owner_insert_point=point(owner.dxf.insert), attributes=attrs,
                       source_geometry_role='ANNOTATION_OWNER_NOT_ASSET_ANCHOR')
        block = doc.blocks.get(name)
        if block is None or block.block.dxf.flags & 12:
            return
        child_matrix = owner.matrix44() @ matrix
        for child in block:
            if child.dxftype() == 'INSERT':
                yield from visit(child, layout, (*chain, handle), (*names, name), child_matrix)

    for layout in doc.layouts:
        for entity in layout:
            if entity.dxftype() == 'INSERT':
                yield from visit(entity, layout.name)


def extract_named_coordinate_anchors(doc, *, source_sha256=None):
    """Extract same-INSERT identity/coordinate attributes, preserving all refs.

    The optional digest is asserted by the caller; this function cannot verify
    original DWG bytes from a converted DXF document. No datum or survey accuracy
    is inferred from degree symbols, city names, CRS guesses or map alignment.
    """
    if source_sha256 is not None and not re.fullmatch(r'[0-9a-fA-F]{64}', str(source_sha256)):
        raise ValueError('source_sha256 must be the original input SHA256 digest')
    source_sha256 = source_sha256.lower() if source_sha256 is not None else None
    grouped, rejected = defaultdict(list), []
    for owner in _owners(doc):
        attrs = owner['attributes']
        pairs = [a for a in attrs if a['tag'].upper().strip() in PAIR_TAGS and a['text'].strip()]
        lats = [a for a in attrs if a['tag'].upper().strip() in LAT_TAGS and a['text'].strip()]
        lons = [a for a in attrs if a['tag'].upper().strip() in LON_TAGS and a['text'].strip()]
        if not (pairs or lats or lons):
            continue
        identities = [a for a in attrs if a['tag'].upper().strip() in IDENTITY_TAGS and a['text'].strip()]
        # A source callout can identify both a slack cable and its PLACE. The
        # explicit role vocabulary plus numeric SLACK distinguishes those fields;
        # ordinary conflicting ID/CODE values must still be rejected.
        places = [a for a in identities if a['tag'].upper().strip() == 'PLACE']
        slack = [a for a in attrs if a['tag'].upper().strip() == 'SLACK'
                 and _SINGLE.fullmatch(a['text'].strip())]
        cable_labels = [a for a in identities if a['tag'].upper().strip() == 'ID'
                        and re.match(r'^Slack\s+Cable\s+\d+\s*C(?:\b|[.\-])', a['text'].strip(), re.I)]
        if places and pairs and slack and cable_labels:
            identities = [a for a in identities if a not in cable_labels]
            owner['identity_resolution'] = dict(rule='PLACE_IN_EXPLICIT_SLACK_CABLE_CALLOUT',
                                                non_anchor_identities=cable_labels)
        else:
            owner['identity_resolution'] = dict(rule='UNIQUE_EXPLICIT_IDENTITY_ATTRIBUTE', non_anchor_identities=[])
        identity_values = {a['text'].strip() for a in identities}
        if len(identity_values) != 1:
            rejected.append(dict(reason='MISSING_IDENTITY' if not identities else 'AMBIGUOUS_IDENTITY', occurrence=owner))
            continue
        identifier = next(iter(identity_values))
        coordinates, errors = [], []
        for attr in pairs:
            result, error = _pair(attr['text'].strip(), attr['tag'].upper().strip())
            if error:
                errors.append(dict(reason=error, attribute=attr))
            else:
                coordinates.append((*result, [attr]))
        if lats or lons:
            if len(lats) != 1 or len(lons) != 1:
                errors.append(dict(reason='AMBIGUOUS_OR_INCOMPLETE_LATITUDE_LONGITUDE_ATTRIBUTES'))
            else:
                lat_match, lon_match = _SINGLE.fullmatch(lats[0]['text']), _SINGLE.fullmatch(lons[0]['text'])
                if not lat_match or not lon_match or not _valid(float(lat_match[1]), float(lon_match[1])):
                    errors.append(dict(reason='INVALID_LATITUDE_LONGITUDE_ATTRIBUTES'))
                else:
                    coordinates.append((float(lat_match[1]), float(lon_match[1]), 'SEPARATE_LATITUDE_LONGITUDE_TAGS', [lats[0], lons[0]]))
        unique = {(row[0], row[1]) for row in coordinates}
        if errors or len(unique) != 1:
            rejected.append(dict(identifier=identifier,
                                 reason='INVALID_COORDINATE_ATTRIBUTES' if errors else 'COORDINATE_CONFLICT_WITHIN_OWNER',
                                 errors=errors, occurrence=owner))
            continue
        latitude, longitude = next(iter(unique))
        grouped[identifier].append(dict(latitude=latitude, longitude=longitude,
            coordinate_order_basis=coordinates[0][2], occurrence=owner,
            identity_attributes=identities, coordinate_attributes=[a for row in coordinates for a in row[3]],
            declared_coordinate_metadata=[a for a in attrs if a['tag'].upper().strip() in METADATA_TAGS]))
    anchors, conflicts = [], []
    for identifier in sorted(grouped):
        rows = grouped[identifier]
        if len({(r['latitude'], r['longitude']) for r in rows}) != 1:
            conflicts.append(dict(identifier=identifier, reason='IDENTIFIER_COORDINATE_CONFLICT', candidates=rows))
            continue
        row = rows[0]
        anchors.append(dict(identifier=identifier, latitude=row['latitude'], longitude=row['longitude'],
            status='SOURCE_GEOGRAPHIC_REFERENCE', geographic_crs=None, accuracy_verified=False,
            coordinate_order_basis=row['coordinate_order_basis'], native_asset_point=None,
            source_sha256=source_sha256, occurrences=[r['occurrence'] for r in rows],
            identity_attributes=[a for r in rows for a in r['identity_attributes']],
            coordinate_attributes=[a for r in rows for a in r['coordinate_attributes']],
            declared_coordinate_metadata=[a for r in rows for a in r['declared_coordinate_metadata']]))
    return dict(schema_version=SCHEMA, anchors=anchors, rejected=rejected, conflicts=conflicts,
                source_sha256=source_sha256,
                binding_status='CALLER_ASSERTED_SOURCE_HASH' if source_sha256 else 'CALLER_SOURCE_HASH_REQUIRED',
                automatic_transform_allowed=False, independent_survey_accuracy_verified=False,
                contract=dict(identity_tags=sorted(IDENTITY_TAGS), coordinate_pair_tags=sorted(PAIR_TAGS),
                              association='SAME_INSERT_ATTRIBUTES_ONLY', degree_pair_order='UNIQUE_RANGE_OR_EXPLICIT_LABELS'),
                limitations=['The original identifier is preserved; no EXT prefix or other alias is stripped.',
                             'Owner and text insertion points locate annotations, not the named physical asset.',
                             'Geographic reference values do not establish WGS84, survey precision or independent check-point acceptance.',
                             'The original input SHA256 and any cross-drawing association must be verified by the caller.'])
