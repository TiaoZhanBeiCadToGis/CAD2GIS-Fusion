"""Fixed-endpoint route alternatives restricted to source physical carriers.

Results are review candidates, never permissions or overwrites of source facts.
No gap tolerance, invented free-space chord or relocation is permitted.
"""
from itertools import pairwise
import networkx as nx
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

class SourceCarrierRouter:
    def __init__(self, carriers):
        merged=unary_union([g for g in carriers if g is not None and not g.is_empty])
        self.lines=list(merged.geoms) if hasattr(merged,'geoms') else [merged]

    def shorter(self, original):
        if original.geom_type!='LineString' or original.is_empty:return original
        ends=[Point(original.coords[0]),Point(original.coords[-1])]
        graph=nx.Graph()
        # Insert endpoint projections only when already on the source carrier.
        for line in self.lines:
            if line.geom_type!='LineString':continue
            for a,b in pairwise(line.coords):
                segment=LineString([a,b]);points=[(0.,tuple(a[:2])),(segment.length,tuple(b[:2]))]
                for end in ends:
                    if segment.distance(end)<=1e-8:
                        points.append((segment.project(end),(end.x,end.y)))
                points=sorted(set(points))
                for (_,x),(_,y) in pairwise(points):
                    if x==y:continue
                    d=Point(x).distance(Point(y))
                    if not graph.has_edge(x,y) or d<graph[x][y]['weight']:graph.add_edge(x,y,weight=d)
        a,b=(tuple(p.coords[0]) for p in ends)
        if a not in graph or b not in graph:return original
        try:path=nx.shortest_path(graph,a,b,weight='weight')
        except nx.NetworkXNoPath:return original
        if len(path)<2:return original
        candidate=LineString(path)
        return candidate if candidate.is_simple and candidate.length<original.length-1e-6 else original
