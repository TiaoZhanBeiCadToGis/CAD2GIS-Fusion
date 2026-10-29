"""Source-local repeated geometry evidence; no country or drawing whitelist.

Uses exact segment distances, scale-relative tolerances, and
explicit heading/anchor witnesses. Ambiguous motifs remain review candidates.
"""
from collections import defaultdict
from itertools import combinations
import math
import re

from shapely.affinity import translate
from shapely.geometry import box
from shapely.strtree import STRtree

ROUTE = re.compile(r'^(?:FO\s*\d+\s*CORE(?:\s+.*)?|FIBER\s+\d+C(?:_\d+T)?|CMN_FIBRE_OPTIC|(?:新建|原有|现有)?光缆)$', re.I)
ANCHOR = re.compile(r'^(?:(?:NEW|EXT|EXISTING)\s+POLE(?:\s+.*)?|FDT(?:\s+.*)?|FAT(?:\s+F\d+)?|(?:原有|新建)?光缆交接箱)$', re.I)
HEADING = re.compile(r'^(?:LEGEND|LEGENDA|图\s*例)\s*[:：]?$', re.I)


def _model(item):
    attrs = item.block_attrs or {}
    return not attrs.get('layout_role') and str(attrs.get('layout_name', 'Model')).casefold() in ('model', 'modelspace', '')


def _shape_key(item):
    g = item.geometry
    if g is None or g.geom_type != 'LineString' or g.is_ring or g.length <= 0:
        return None
    points = list(g.coords)
    # Translation and traversal direction are immaterial; scale is not.
    variants = []
    for ordered in (points, points[::-1]):
        ox, oy = ordered[0][:2]
        variants.append(tuple((round((p[0]-ox)/g.length, 7), round((p[1]-oy)/g.length, 7)) for p in ordered))
    return len(points), round(math.log10(g.length), 6), min(variants)


def partition_repeated_geometry(primitives, annotations, *, source_sha256, reviewed=False):
    report = dict(schema_version='fiberweave-partition-evidence-1', source_sha256=source_sha256,
                  authority='SOURCE_GEOMETRY_WITH_INDEPENDENT_WITNESSES', reviewed_policy_preserved=reviewed,
                  translated_routes=[], catalogues=[], marked_handles=[])
    pool = [p for p in primitives if _model(p) and p.geometry is not None and not p.geometry.is_empty]
    routes = [p for p in pool if ROUTE.fullmatch(p.layer or '') and _shape_key(p)]
    anchors = [p for p in pool if p.entity_type in ('INSERT', 'POINT') and ANCHOR.fullmatch(p.layer or '')]
    anchor_tree = STRtree([p.geometry for p in anchors]) if anchors else None
    headings = [p for p in annotations if p.geometry is not None and HEADING.fullmatch((p.text_content or '').strip())]
    groups = defaultdict(list)
    for p in routes:
        groups[(p.layer.casefold(), _shape_key(p))].append(p)

    def witness_handles(line, radius):
        if anchor_tree is None:
            return []
        return sorted(anchors[int(i)].handle for i in anchor_tree.query(line, predicate='dwithin', distance=radius))

    def mark(items, role, rule):
        if reviewed:
            return
        for p in items:
            p.block_attrs = dict(p.block_attrs or {})
            if not p.block_attrs.get('layout_role'):
                p.block_attrs.update(layout_role=role, layout_detector=rule,
                                     partition_source_sha256=source_sha256)
                report['marked_handles'].append(p.handle)

    for members in groups.values():
        for a, b in combinations(sorted(members, key=lambda p:p.handle), 2):
            radius = max(a.geometry.length * .002, 1e-8)
            delta = (b.geometry.centroid.x-a.geometry.centroid.x, b.geometry.centroid.y-a.geometry.centroid.y)
            if math.hypot(*delta) <= 10 * radius:
                continue
            shifted = translate(a.geometry, *delta)
            if shifted.hausdorff_distance(b.geometry) > radius * .001:
                continue
            wa, wb = witness_handles(a.geometry, radius), witness_handles(b.geometry, radius)
            row = dict(handles=[a.handle,b.handle], translation=list(delta), anchor_radius=radius,
                       anchor_handles=[wa,wb], decision='REVIEW_AMBIGUOUS')
            if bool(wa) != bool(wb):
                excluded = b if wa else a
                row.update(decision='REVIEWED_POLICY_PRESERVED' if reviewed else 'SCHEMATIC_ROUTE',
                           schematic_handle=excluded.handle)
                mark([excluded], 'SCHEMATIC_ZONE', 'translated_route_anchor_contrast')
            report['translated_routes'].append(row)

    motifs = defaultdict(list)
    for p in pool:
        key = _shape_key(p)
        if key:
            motifs[key].append(p)
    for members in motifs.values():
        if len(members) < 4:
            continue
        # Find aligned subsets, rather than requiring the whole layer to align.
        tolerance = members[0].geometry.length * 1e-5
        subsets = {}
        for axis in ('x', 'y'):
            buckets = defaultdict(list)
            for p in members:
                buckets[round(getattr(p.geometry.centroid,axis)/tolerance)].append(p)
            for subset in buckets.values():
                if len(subset) >= 4:
                    subsets[tuple(sorted(p.handle for p in subset))] = subset
        for handles, subset in subsets.items():
            styles = {(p.layer.casefold(), p.color, p.linetype) for p in subset}
            if len(styles) < 4:
                continue
            bounds = [p.geometry.bounds for p in subset]
            panel = box(min(b[0] for b in bounds), min(b[1] for b in bounds), max(b[2] for b in bounds), max(b[3] for b in bounds))
            span = max(panel.bounds[2]-panel.bounds[0], panel.bounds[3]-panel.bounds[1], tolerance)
            titles = [h.handle for h in headings if h.geometry.distance(panel) <= span]
            handle_set = set(handles)
            # A real route passing through the panel vetoes automatic exclusion.
            crossing = [r.handle for r in routes if r.handle not in handle_set and r.geometry.intersects(panel)]
            near_anchors = witness_handles(panel, span*.03)
            confirmed = bool(titles) and not crossing and not near_anchors
            decision = 'LEGEND_MEMBERS' if confirmed and not reviewed else 'REVIEW_CATALOGUE'
            report['catalogues'].append(dict(handles=list(handles), bounds=list(panel.bounds),
                title_handles=titles, crossing_route_handles=crossing, anchor_handles=near_anchors, decision=decision))
            if confirmed:
                mark(subset, 'LEGEND', 'repeated_geometry_style_catalogue')
    report['marked_handles'] = sorted(set(report['marked_handles']))
    return report
