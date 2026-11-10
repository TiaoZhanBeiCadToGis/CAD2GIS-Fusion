"""Public-road geometry for explicitly proposed, never certified construction."""
import math
from itertools import pairwise

import networkx as nx
from pyproj import CRS
from shapely.geometry import LineString, Point
from shapely.ops import substring
from shapely.strtree import STRtree

ALLOWED_HIGHWAYS = {'residential', 'service', 'unclassified', 'tertiary', 'secondary',
                    'primary', 'living_street', 'track', 'footway', 'path'}


class ProposedCorridors:
    def __init__(self, lines, buildings, *, crs, source_digest):
        axes = CRS.from_user_input(crs).axis_info
        if not CRS.from_user_input(crs).is_projected or not axes or any(
                abs(a.unit_conversion_factor - 1) > 1e-9 for a in axes[:2]):
            raise ValueError('PROPOSED_METRIC_CRS_REQUIRED')
        self.crs, self.source_digest = crs, source_digest
        self.buildings = list(buildings)
        if any(b.is_empty or not b.is_valid or b.geom_type not in {'Polygon', 'MultiPolygon'}
               for b in self.buildings):
            raise ValueError('PROPOSED_VALID_BUILDINGS_REQUIRED')
        self.building_tree = STRtree(self.buildings)
        self.nodes, self.segments, self.excluded = {}, [], []
        self._cuts, self._graph, self._paths = {}, None, {}
        seen = set()
        for line in sorted(lines, key=lambda x: str(x['way_id'])):
            way = str(line['way_id'])
            if way in seen:
                raise ValueError('PROPOSED_DUPLICATE_WAY')
            seen.add(way)
            tags, geometry, ids = line['tags'], line['geometry'], line['node_ids']
            if not isinstance(geometry, LineString) or not geometry.is_valid or len(ids) != len(geometry.coords):
                raise ValueError('PROPOSED_SOURCE_NODE_GEOMETRY_REQUIRED')
            coords = list(geometry.coords)
            if any(not all(math.isfinite(v) for v in c[:2]) for c in coords):
                raise ValueError('PROPOSED_FINITE_COORDINATES_REQUIRED')
            for key, coord in zip(ids, coords, strict=True):
                node = 'osm/node/' + str(key)
                point = Point(coord)
                if node in self.nodes and not self.nodes[node].equals_exact(point, 1e-7):
                    raise ValueError('PROPOSED_NODE_POSITION_CONFLICT')
                self.nodes[node] = point
            if (tags.get('highway') not in ALLOWED_HIGHWAYS
                    or tags.get('access') in {'no', 'private'}
                    or tags.get('bridge', 'no') not in {'no', 'false', '0', ''}
                    or tags.get('tunnel', 'no') not in {'no', 'false', '0', ''}
                    or str(tags.get('layer', '0')) not in {'0', ''}):
                self.excluded.append({'way_id': way, 'reason': 'ROAD_TYPE_ACCESS_OR_GRADE_UNVERIFIED'})
                continue
            for i, (left, right) in enumerate(pairwise(coords)):
                piece = LineString([left, right])
                if piece.length <= 1e-8:
                    continue
                if not self.clear(piece):
                    self.excluded.append({'way_id': way, 'segment': i, 'reason': 'BUILDING_INTERSECTION'})
                    continue
                index = len(self.segments)
                self.segments.append({'geometry': piece, 'source_object_id': 'OSM:way/' + way,
                                      'source_segment': i})
                self._cuts[index] = {0.0: 'osm/node/' + str(ids[i]),
                                     piece.length: 'osm/node/' + str(ids[i + 1])}
        self.tree = STRtree([s['geometry'] for s in self.segments])

    def clear(self, line, *, target=None):
        """Permit only the connected final entry into an endpoint's own building."""
        for index in self.building_tree.query(line, predicate='intersects'):
            building = self.buildings[index]
            contact = building.intersection(line)
            if contact.length <= 1e-8:
                continue
            if (target is not None and building.covers(target)
                    and contact.geom_type == 'LineString' and contact.covers(target)):
                continue
            return False
        return True

    def anchor(self, point, max_distance):
        """Projection is a derived proposal on one source segment, not a junction."""
        if self._graph is not None:
            raise ValueError('PROPOSED_ANCHORS_ALREADY_FROZEN')
        if not self.segments:
            return None
        choices = self.tree.query(point, predicate='dwithin', distance=max_distance)
        if not len(choices):
            return None
        index = min(choices, key=lambda i: (self.segments[i]['geometry'].distance(point), int(i)))
        line = self.segments[index]['geometry']
        distance = line.project(point)
        if distance < 1e-7:
            distance = 0.0
        elif line.length - distance < 1e-7:
            distance = line.length
        else:
            distance = min(line.length, max(0.0, round(distance, 6)))
        if distance not in self._cuts[index]:
            node = f"projection:{self.segments[index]['source_object_id']}:{self.segments[index]['source_segment']}:{distance:.6f}"
            self._cuts[index][distance] = node
            self.nodes[node] = line.interpolate(distance)
        return self._cuts[index][distance]

    def build(self):
        graph = nx.Graph()
        for index, segment in enumerate(self.segments):
            cuts = sorted(self._cuts[index].items())
            for (start, a), (end, b) in pairwise(cuts):
                geometry = substring(segment['geometry'], start, end)
                if a == b or geometry.length < 1e-8:
                    continue
                data = {**segment, 'geometry': geometry, 'length_m': geometry.length,
                        'from_node': a, 'to_node': b, 'segment_kind': 'NEW_ROAD_CORRIDOR',
                        'source_start_m': start, 'source_end_m': end}
                if not graph.has_edge(a, b) or geometry.length < graph[a][b]['length_m']:
                    graph.add_edge(a, b, **data)
        self._graph = graph

    def path(self, start, end):
        if self._graph is None:
            raise ValueError('PROPOSED_GRAPH_NOT_FROZEN')
        if start not in self._graph or end not in self._graph:
            return None
        if start not in self._paths:
            parents, _ = nx.dijkstra_predecessor_and_distance(self._graph, start, weight='length_m')
            self._paths[start] = {node: min(previous) if previous else None for node, previous in parents.items()}
        parents = self._paths[start]
        if end not in parents:
            return None
        nodes = [end]
        while nodes[-1] != start:
            nodes.append(parents[nodes[-1]])
        nodes.reverse()
        result = []
        for a, b in pairwise(nodes):
            data = self._graph[a][b].copy()
            if data['from_node'] != a:
                data['geometry'] = LineString(list(data['geometry'].coords)[::-1])
                data['source_start_m'], data['source_end_m'] = data['source_end_m'], data['source_start_m']
            data['from_node'], data['to_node'] = a, b
            result.append(data)
        return result
