"""Scale-aware detection of a labelled telecom swatch panel.

Requires repeated equal strokes, different explicit capacities, matching row
labels and a nearby model-space legend heading. A physical FO path inside the
proposed panel vetoes it. No country, drawing bounds or handles are configured.
"""
import math
import re

from .models import LegendRegion
from .optical_source_grammar import OPTICAL_LAYER


def swatch_panel_regions(primitives, annotations):
    labels = [p for p in annotations if p.geometry_type_name == "Point"
              and re.fullmatch(r"\s*\d+\s*CORE\s*", p.text_content or "", re.I)]
    titles = [p for p in annotations if p.geometry_type_name == "Point"
              and re.fullmatch(r"\s*(?:LEGENDS?|KETERANGAN|图例)\s*", p.text_content or "", re.I)]
    if len(labels) < 5 or not titles:
        return []
    routes = [p for p in primitives if OPTICAL_LAYER.fullmatch(p.layer or "")
              and p.geometry_type_name == "LineString" and p.geometry.length > 0]
    groups = []
    for p in routes:
        g = p.geometry
        x0, y0, x1, y1 = g.bounds
        length = x1 - x0
        if length <= 0 or y1 - y0 > length * 1e-6 or abs(g.length - length) > length * 1e-6:
            continue
        capacity = int(OPTICAL_LAYER.fullmatch(p.layer).group("capacity"))
        matches = [a for a in labels if int(re.search(r"\d+", a.text_content).group()) == capacity
                   and 0 <= a.geometry.x - x1 <= length
                   and abs(a.geometry.y - y0) <= length * .15]
        if len(matches) != 1:
            continue
        for group in groups:
            first = group[0][0].geometry.bounds
            if abs(first[0] - x0) < length * .01 and abs(first[2] - x1) < length * .01:
                group.append((p, matches[0], capacity))
                break
        else:
            groups.append([(p, matches[0], capacity)])
    out = []
    for group in groups:
        if len({c for _, _, c in group}) < 5:
            continue
        width = group[0][0].geometry.length
        ys = sorted(p.geometry.centroid.y for p, _, _ in group)
        if any(b - a > width for a, b in zip(ys, ys[1:])):
            continue
        cx = group[0][0].geometry.centroid.x
        cy = (min(ys) + max(ys)) / 2
        nearby = sorted(titles, key=lambda p: math.hypot(p.geometry.x - cx, p.geometry.y - cy))
        title = nearby[0]
        if math.hypot(title.geometry.x - cx, title.geometry.y - cy) > width * 16:
            continue
        # The heading and equal swatches establish the panel's drawing scale.
        # Include the adjacent symbol column; never cross an observed FO route.
        x0 = min(title.geometry.x, min(p.geometry.bounds[0] for p, _, _ in group)) - 3 * width
        x1 = max(title.geometry.x, max(a.geometry.x for _, a, _ in group)) + 3 * width
        y0 = min(a.geometry.y for _, a, _ in group) - 5 * width
        y1 = max(title.geometry.y, max(ys)) + width
        from shapely.geometry import box
        panel = box(x0, y0, x1, y1)
        swatches = {p.handle for p, _, _ in group}
        if any(p.handle not in swatches and p.geometry.intersects(panel) for p in routes):
            continue
        out.append(LegendRegion(xmin=x0, ymin=y0, xmax=x1, ymax=y1,
                               symbol_count=len(group), layer_diversity=len(group),
                               anchor_text=f"LABELLED_CAPACITY_SWATCH_PANEL:{title.handle}"))
    return out
