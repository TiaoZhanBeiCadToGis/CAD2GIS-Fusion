"""Recover source callout fields through explicit frame/leader ownership.

Coordinates and distances in a note are source statements, not permission to
move assets or replace measured cable lengths. No project-name/handle rules.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict

from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree

from .field_evidence import FieldEvidence, attach_field_evidence

ID = re.compile(r"\b[A-Z][A-Z0-9_-]*\.\d{3}(?:\.[A-Z]\d+)?\b", re.I)
CLOSURE = re.compile(r"^(?:IJY|CLOSURE|JOINT)\b.*?\b(\d+)\s*C\s*$", re.I)


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _write(feature, key, value, refs, rule):
    if value is None or value == "" or feature.fixed_props.get(key) not in (None, "", value):
        return False
    feature.fixed_props[key] = value
    attach_field_evidence(feature, FieldEvidence(
        key, value, "SOURCE_STRICT", "CAD_CALLOUT", rule,
        tuple(str(x) for x in refs), 1.0, "SOURCE_DRAWING"))
    return True


def _frame(primitive):
    g = primitive.geometry
    if g is None or g.is_empty:
        return None
    if g.geom_type == "Polygon":
        poly = g
    elif g.geom_type == "LineString" and len(g.coords) in (4, 5):
        # Some CAD frames omit the closing edge. Only rectangular 4-corner
        # outlines qualify, never an arbitrary open network polyline.
        poly = Polygon(g.coords)
    else:
        return None
    if not poly.is_valid or poly.area <= 0:
        return None
    rect = poly.minimum_rotated_rectangle
    if poly.symmetric_difference(rect).area > rect.area * 1e-3:
        return None
    return poly


def enrich_telecom_callouts(features, primitives, annotations):
    equipment = [f for f in features if f.standard_code in ("4102011", "4103011")]
    if not equipment:
        return {"frames": [], "tables": [], "fields_written": 0}
    report = {"frames": [], "tables": [], "fields_written": 0}
    def put(f, key, value, refs, rule):
        report["fields_written"] += int(_write(f, key, value, refs, rule))
    by_handle = {p.handle: p for p in primitives}
    texts = [a for a in annotations if a.text_content and a.geometry is not None
             and a.geometry.geom_type == "Point"]
    tree = STRtree([a.geometry for a in texts])
    def inside(g):
        return [texts[int(i)] for i in tree.query(g, predicate="intersects")]
    closures = [f for f in equipment if f.standard_code == "4103011"
                and (str(f.fixed_props.get("TYPE") or "").upper() == "BPE"
                     or "CLOSURE" in str(f.layer).upper())]
    footprints = {}
    for f in equipment:
        p = by_handle.get(f.handle)
        bounds = p.block_attrs.get("symbol_bounds") if p else None
        footprints[f.handle] = box(*bounds) if bounds else f.geometry
    # Typed local closure labels are associated only when unique in both
    # directions and within a scale bounded symbol neighbourhood.
    proposals = defaultdict(list)
    label_counts = defaultdict(int)
    for a in texts:
        match = CLOSURE.fullmatch(a.text_content.strip())
        if not match:
            continue
        label_counts[re.sub(r'\s*([-_/.])\s*', r'\1', a.text_content.strip())] += 1
        candidates = []
        for f in closures:
            fp = footprints[f.handle]
            width = max(fp.bounds[2]-fp.bounds[0], fp.bounds[3]-fp.bounds[1], 1)
            if fp.distance(a.geometry) <= width * 3:
                candidates.append(f)
        if len(candidates) == 1:
            proposals[candidates[0].handle].append((a, match))
    for f in closures:
        matches = proposals[f.handle]
        if len(matches) != 1:
            continue
        a, match = matches[0]
        refs = [f.handle, a.handle]
        source_name = a.text_content.strip()
        source_code = re.sub(r'\s*([-_/.])\s*', r'\1', source_name)
        from .project_profile import CODE_VALUE_RE
        if CODE_VALUE_RE.fullmatch(source_code) and label_counts[source_code] == 1:
            put(f, "CODE", source_code, refs, "typed_closure_symbol_label_normalized_spacing")
        put(f, "NOM", source_name, refs, "typed_closure_symbol_label")
        put(f, "SOURCE_DEVICE_LABEL", source_name, refs, "typed_closure_symbol_label")
        put(f, "CAPACITE", int(match.group(1)), refs, "typed_closure_symbol_label")
        if f.fixed_props.get('CODE') == source_code:
            put(f, "CODE_SOURCE", "SOURCE_CLOSURE_LABEL", refs, "typed_closure_symbol_label")
            put(f, "CODE_STATUS", "SOURCE_CONFIRMED", refs, "typed_closure_symbol_label")
    # First prove frame -> leader -> equipment. A frame can contain multiple
    # destination IDs without splitting its physical closure into duplicates.
    leaders = [p for p in primitives if p.geometry is not None
               and p.geometry.geom_type == "LineString" and not p.geometry.is_ring]
    leader_tree = STRtree([p.geometry for p in leaders])
    owned = []
    for p in primitives:
        if not re.search(r"info|note|annotation", p.layer, re.I):
            continue
        frame = _frame(p)
        if frame is None:
            continue
        ts = inside(frame)
        if not any(re.search(r"splice\s+configuration", a.text_content, re.I) for a in ts):
            continue
        links = []
        for i in leader_tree.query(frame.buffer(.1)):
            leader = leaders[int(i)]
            if leader.handle == p.handle or leader.layer != p.layer:
                continue
            for outer, inner in ((leader.geometry.coords[0], leader.geometry.coords[-1]),
                                 (leader.geometry.coords[-1], leader.geometry.coords[0])):
                end = Point(outer)
                if frame.boundary.distance(Point(inner)) > .1 or frame.covers(end):
                    continue
                targets = [f for f in closures if footprints[f.handle].distance(end) <= 1.0]
                if len(targets) == 1:
                    links.append((targets[0], leader))
        unique = {(f.handle, l.handle): (f, l) for f, l in links}
        if len(unique) != 1:
            continue
        target, leader = next(iter(unique.values()))
        # An explicit annotation leader terminating at one optical endpoint
        # identifies the logical closure contact even when INSERT's base point
        # sits inside the symbol. Preserve that base point and every cable.
        from .optical_source_grammar import OPTICAL_LAYER
        outer = next(Point(c) for c in (leader.geometry.coords[0], leader.geometry.coords[-1])
                     if not frame.covers(Point(c)))
        contacts = [r for r in primitives if OPTICAL_LAYER.fullmatch(r.layer or '')
                    and r.geometry_type_name == 'LineString'
                    and min(outer.distance(Point(r.geometry.coords[0])),
                            outer.distance(Point(r.geometry.coords[-1]))) <= 1e-6]
        if len(contacts) == 1:
            refs_contact = [target.handle, p.handle, leader.handle, contacts[0].handle]
            put(target, 'SOURCE_DEVICE_POINT_WKT', target.geometry.wkt, refs_contact, 'closure_leader_optical_endpoint')
            put(target, 'TOPOLOGY_ANCHOR_WKT', outer.wkt, refs_contact, 'closure_leader_optical_endpoint')
            put(target, 'CONNECTED_CABLE_HANDLE', contacts[0].handle, refs_contact, 'closure_leader_optical_endpoint')
            target.geometry = outer
        ts.sort(key=lambda a: (-a.geometry.y, a.geometry.x))
        body = "\n".join(a.text_content.strip() for a in ts)
        refs = [target.handle, p.handle, leader.handle] + [a.handle for a in ts]
        destination_texts = [a.text_content for a in ts
                             if re.match(r"\s*FDT\s+ID\b", a.text_content, re.I)]
        ids = sorted(set(ID.findall("\n".join(destination_texts))))
        put(target, "CALLOUT_TEXT", body, refs, "source_frame_leader_contact")
        put(target, "DESTINATION_IDS_JSON", _dump(ids), refs, "source_frame_leader_contact")
        distance = re.search(r"Distance\s+from\s+Closure\s*:\s*([\d.]+)\s*m\b", body, re.I)
        if distance:
            put(target, "CALLOUT_DISTANCE_M", float(distance.group(1)), refs, "source_frame_leader_contact")
        splice = body.split("Splice Configuration", 1)[-1].lstrip(" :\n")
        put(target, "SPLICE_CONFIGURATION", splice, refs, "source_frame_leader_contact")
        put(target, "CALLOUT_BINDING_JSON", _dump({"frame": p.handle, "leader": leader.handle,
            "text_handles": [a.handle for a in ts], "method": "explicit_source_leader"}), refs, "source_frame_leader_contact")
        owned.append((target, frame, ids, refs))
        report["frames"].append({"frame": p.handle, "leader": leader.handle,
                                 "target": target.handle, "destination_ids": ids})
    # Structured tables own exact named assets. Tables adjacent to a proven
    # splice frame can describe that closure only when destination IDs agree.
    _bind_tables(features, primitives, equipment, owned, put, report)
    return report


def finalize_named_callout_tables(features, primitives, report):
    """Bind exact equipment/pole IDs after source identifier normalization."""
    equipment = [f for f in features if f.standard_code in ('4102011', '4103011')]
    def put(f, key, value, refs, rule):
        if f.fixed_props.get(key) == value:
            return
        report['fields_written'] += int(_write(f, key, value, refs, rule))
    _bind_tables(features, primitives, equipment, [], put, report)


def _bind_tables(features, primitives, equipment, owned, put, report):
    code_index = defaultdict(list)
    for f in features:
        code = str(f.fixed_props.get("CODE") or "").upper().replace(" ", "")
        if code:
            code_index[code].append(f)
    for p in primitives:
        values = {k[4:].upper(): str(v) for k,v in p.block_attrs.items() if k.startswith("att_")}
        occurrences = p.block_attrs.get('attribute_occurrences') or []
        if re.search(r'FDT.?Info', p.layer, re.I) and occurrences:
            named = {str(row.get('value', '')).upper().replace(' ', '') for row in occurrences}
            owner_handles = {item.handle for code in named for item in code_index.get(code, [])}
            owners = [f for f in equipment if f.handle in owner_handles]
            if len(owners) == 1:
                refs = [p.handle, owners[0].handle] + [r['handle'] for r in occurrences if r.get('handle')]
                put(owners[0], 'DEVICE_CALLOUT_JSON', _dump(occurrences), refs, 'exact_owned_attribute_identifier')
        if not re.search(r"slack\s+cable", values.get("ID", ""), re.I):
            continue
        targets = code_index.get(values.get("PLACE", "").upper().replace(" ", ""), [])
        frame_bounds = p.block_attrs.get("symbol_bounds")
        dests = sorted(set(ID.findall(values.get("IDENTITY2", ""))))
        if not targets and frame_bounds and dests:
            table = box(*frame_bounds)
            candidates = []
            for f, frame, ids, refs in owned:
                overlap = min(table.bounds[2], frame.bounds[2])-max(table.bounds[0], frame.bounds[0])
                width = min(table.bounds[2]-table.bounds[0], frame.bounds[2]-frame.bounds[0])
                height = table.bounds[3]-table.bounds[1]
                if dests == ids and overlap >= .8*width and table.distance(frame) <= .5*height:
                    candidates.append(f)
            targets = candidates
        if len(targets) != 1:
            continue
        f = targets[0]
        refs = [p.handle, f.handle]
        put(f, "SLACK_TABLE_JSON", _dump(values), refs, "named_asset_or_owned_splice_table")
        if re.fullmatch(r"\d+(?:\.\d+)?", values.get("SLACK", "")):
            put(f, "SLACK_M", float(values["SLACK"]), refs, "named_asset_or_owned_splice_table")
        put(f, "SOURCE_COORDINATE_TEXT", values.get("COORDINAT"), refs, "named_asset_or_owned_splice_table")
        report["tables"].append({"table": p.handle, "target": f.handle, "source_place": values.get("PLACE")})
    return report
