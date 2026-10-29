"""Source-only CAD decoding; no business classification or invented connections."""
import math
from shapely.geometry import Point,LineString,Polygon,MultiPolygon,MultiLineString
from shapely.validation import explain_validity


def _trace(points):
    xy=[(float(p[0]),float(p[1])) for p in points]
    if not xy or not all(math.isfinite(v) for p in xy for v in p):
        raise ValueError('EMPTY_OR_NONFINITE_SOURCE_COORDINATES')
    if len(set(xy))==1:return Point(xy[0])
    return LineString(xy)


def _hatch_native_traces(boundary, entity):
    """Flatten native edges separately so ezdxf cannot insert inter-edge chords."""
    from ezdxf.path import from_hatch_boundary_path
    from ezdxf.entities.boundary_paths import EdgePath
    ocs=entity.ocs(); elevation=entity.dxf.elevation.z
    if not hasattr(boundary,'edges'):
        path=from_hatch_boundary_path(boundary,ocs,elevation)
        points=[(p.x,p.y) for p in path.flattening(.01)]
        if boundary.is_closed and points and points[-1]!=points[0]:
            points.append(points[0])
        return [points]
    traces=[]
    for edge in boundary.edges:
        if hasattr(edge,'control_points'):
            traces.append(_hatch_spline_points(edge,ocs,elevation))
            continue
        single=EdgePath();single.edges=[edge]
        path=from_hatch_boundary_path(single,ocs,elevation)
        points=[(p.x,p.y) for p in path.flattening(.01)]
        if not points:continue
        a=ocs.to_wcs((*edge.real_start_point,elevation))
        b=ocs.to_wcs((*edge.real_end_point,elevation))
        a=(a.x,a.y);b=(b.x,b.y)
        # A single-edge conversion appends a closing chord. It is not source
        # geometry; retain only the arc/spline/line preceding that chord.
        if math.dist(a,b)>1e-7 and len(points)>2 and points[-1]==points[0]:
            points.pop()
        if math.dist(points[0],a)>math.dist(points[0],b):a,b=b,a
        points[0]=a;points[-1]=b
        traces.append(points)
    return traces


def _hatch_spline_points(edge, ocs, elevation):
    """Sample the actual spline domain; control endpoints need not lie on it."""
    from ezdxf.math import BSpline,fit_points_to_cad_cv
    if edge.control_points:
        curve=BSpline(edge.control_points,order=edge.degree+1,knots=edge.knot_values,
                      weights=edge.weights or None)
    else:
        tangents=(edge.start_tangent,edge.end_tangent) if edge.start_tangent and edge.end_tangent else None
        curve=fit_points_to_cad_cv(edge.fit_points,tangents=tangents)
    knots=curve.knots(); degree=curve.degree
    # ezdxf.flattening() traverses all knots, including the exterior knots of
    # an unclamped spline. Evaluate only its mathematical support domain.
    start=knots[degree];end=knots[len(curve.control_points)]
    domain=sorted({k for k in knots if start<=k<=end})
    points=[curve.point(start)]
    def chord_distance(p,a,b):
        delta=b-a;length2=delta.dot(delta)
        t=max(0.,min(1.,(p-a).dot(delta)/length2)) if length2 else 0.
        return p.distance(a+delta*t)
    def subdiv(a,b,ta,tb,depth=0):
        tm=(ta+tb)/2;m=curve.point(tm)
        # Midpoint-only tests miss inflections whose midpoint lies on the
        # chord. Include interior probes and a conservative half-tolerance.
        divisions=max(4,degree+1)
        distance=max(chord_distance(curve.point(ta+(tb-ta)*i/divisions),a,b)
                     for i in range(1,divisions))
        if distance<=.005:
            points.append(b)
        elif depth>=24:
            raise ValueError('SPLINE_FLATTENING_DID_NOT_CONVERGE')
        else:
            subdiv(a,m,ta,tm,depth+1);subdiv(m,b,tm,tb,depth+1)
    for lo,hi in zip(domain,domain[1:]):
        for i in range(4):
            a=lo+(hi-lo)*i/4;b=lo+(hi-lo)*(i+1)/4
            subdiv(curve.point(a),curve.point(b),a,b)
    return [(p.x,p.y) for q in points for p in [ocs.to_wcs((q.x,q.y,elevation))]]


def _hatch_closed_face_with_spurs(traces, unmatched):
    """Recover only a unique bounded native face; keep its open spurs explicit."""
    from shapely.ops import polygonize_full,unary_union
    if len(unmatched)!=2:return None
    faces,cuts,spurs,invalid=polygonize_full(unary_union([LineString(p) for p in traces]))
    if len(faces.geoms)!=1 or not cuts.is_empty or not invalid.is_empty or len(spurs.geoms)!=2:return None
    face=faces.geoms[0];anchors=[]
    for spur in spurs.geoms:
        anchor=face.boundary.intersection(spur)
        if anchor.geom_type!='Point' or face.contains(spur.interpolate(.5,normalized=True)):return None
        endpoints=[Point(p) for p in (spur.coords[0],spur.coords[-1])]
        tip=max(endpoints,key=lambda p:p.distance(anchor))
        if min(tip.distance(Point(p)) for p in unmatched)>1e-7:return None
        anchors.append(anchor)
    if anchors[0].distance(anchors[1])>1e-7:return None
    # Noding deduplicates strokes. Restore the original multiplicity when
    # checking fill, otherwise a twice-traced loop incorrectly becomes solid.
    native_boundary=[]
    for trace in traces:
        for a,b in zip(trace,trace[1:]):
            part=LineString([a,b]).intersection(face.boundary)
            for line in getattr(part,'geoms',[part]):
                if line.geom_type=='LineString':native_boundary.append(list(line.coords))
    if not _hatch_parity(face.representative_point(),native_boundary):return None
    return face,dict(new_edge_count=0,noded_face_count=1,residual_spur_count=2,
        residual_spur_length=spurs.length,source_spurs_wkt=spurs.wkt,
        native_boundary_multiplicity_retained=True,
        closed_face_wkt=face.wkt,common_source_intersection=list(anchors[0].coords)[0],
        scope='Source-supported bounded face only; original open spurs retained, implicit renderer closure not asserted.')


def _hatch_parity(point, traces):
    """Ray crossings retain repeated edges, unlike unioned polygon linework."""
    x,y=point.x,point.y;odd=False
    for points in traces:
        for (ax,ay),(bx,by) in zip(points,points[1:]):
            if (ay>y)!=(by>y) and x < ax+(y-ay)*(bx-ax)/(by-ay):odd=not odd
    return odd


def hatch_geometry(entity):
    """Decode CAD even-odd fill from native strokes, preserving raw evidence.

    ezdxf's drawing frontend filters style and textbox flags, then uses even-odd
    filling. Noding and polygonization recover faces but never choose fill by
    area, winding, make_valid, or buffer(0). Open source edges remain unresolved.
    """
    from shapely.ops import polygonize,unary_union
    style=int(entity.dxf.hatch_style)
    selected={id(p) for p in entity.paths.rendering_paths(style)}
    meta=dict(decoder='hatch_native_even_odd_v2',raw_boundary_count=len(entity.paths),
              hatch_style=style,boundary_flags=[p.path_type_flags for p in entity.paths],
              fill_rule='EVEN_ODD_AFTER_STYLE_FILTER',curve_flattening_distance=.01,
              source_boundary_traces=[],ignored_textbox_boundary_count=0,
              endpoint_normalization=dict(absolute_tolerance=1e-7,moved_endpoint_count=0,max_displacement=0.0))
    traces=[];all_traces=[];issues=[];rendered=0
    for index,boundary in enumerate(entity.paths):
        raw=_hatch_native_traces(boundary,entity)
        active=id(boundary) in selected and not boundary.path_type_flags & 8
        meta['source_boundary_traces'].append(dict(boundary_index=index,flags=boundary.path_type_flags,
            rendered=active,coordinates=raw))
        all_traces.extend(raw)
        if id(boundary) in selected and boundary.path_type_flags & 8:meta['ignored_textbox_boundary_count']+=1
        if not active:continue
        rendered+=1
        # Only endpoint roundoff is normalized, with an absolute drawing-unit
        # bound, never the much larger curve tessellation distance or CRS scale.
        nodes=[];buckets={};degree=[];normalized=[];tol=1e-7
        def endpoint(point):
            cell=(math.floor(point[0]/tol),math.floor(point[1]/tol))
            matches=[i for dx in (-1,0,1) for dy in (-1,0,1)
                     for i in buckets.get((cell[0]+dx,cell[1]+dy),[]) if math.dist(point,nodes[i])<=tol]
            if matches:
                i=min(matches);distance=math.dist(point,nodes[i])
                if distance:
                    stats=meta['endpoint_normalization'];stats['moved_endpoint_count']+=1
                    stats['max_displacement']=max(stats['max_displacement'],distance)
            else:
                i=len(nodes);nodes.append(point);degree.append(0);buckets.setdefault(cell,[]).append(i)
            degree[i]+=1
            return nodes[i]
        for points in raw:
            if len(points)<2:
                issues.append('DEGENERATE_HATCH_BOUNDARY');continue
            points=list(points)
            points[0]=endpoint(points[0]);points[-1]=endpoint(points[-1]);normalized.append(points)
        unmatched=[p for p,d in zip(nodes,degree) if d%2]
        if unmatched or (not hasattr(boundary,'edges') and not boundary.is_closed and raw and raw[0][0]!=raw[0][-1]):
            distances=[math.dist(a,b) for i,a in enumerate(unmatched) for b in unmatched[i+1:]]
            meta.setdefault('open_boundary_evidence',[]).append(dict(boundary_index=index,
                unmatched_endpoints=unmatched,nearest_unmatched_endpoint_distance=min(distances) if distances else None,
                source_gap_not_closed=True))
            recovered=_hatch_closed_face_with_spurs(normalized,unmatched) if hasattr(boundary,'edges') else None
            if recovered:
                face,proof=recovered
                meta.setdefault('source_closed_face_recovery',[]).append(dict(boundary_index=index,**proof))
                normalized=[list(face.exterior.coords),*(list(r.coords) for r in face.interiors)]
            else:issues.append('OPEN_HATCH_BOUNDARY')
        traces.extend(normalized)
    meta['rendered_boundary_count']=rendered
    lines=[_trace(p) for p in (traces or all_traces) if p]
    if not lines:raise ValueError('HATCH_HAS_NO_RENDERABLE_BOUNDARY')
    line_parts=[g for g in lines if g.geom_type=='LineString']
    boundary_geometry=(line_parts[0] if len(line_parts)==1 else MultiLineString(line_parts)) if line_parts else lines[0]
    if issues:
        meta.update(geometry_limitations=sorted(set(issues)),representation='BOUNDARIES_ONLY_FILL_UNRESOLVED')
        return boundary_geometry,meta
    faces=list(polygonize(unary_union(line_parts))) if traces and line_parts else []
    filled=[face for face in faces if _hatch_parity(face.representative_point(),traces)]
    geometry=unary_union(filled) if filled else boundary_geometry
    polygons=([geometry] if geometry.geom_type=='Polygon' else list(geometry.geoms)) if filled else []
    meta.update(representation='COMPLETE_RENDERED_BOUNDARIES' if filled else 'COMPLETE_EMPTY_FILL_WITH_SOURCE_BOUNDARIES',
        polygon_count=len(polygons),hole_count=sum(len(p.interiors) for p in polygons),
        filled_area=sum(p.area for p in polygons),noded_face_count=len(faces))
    if meta.get('source_closed_face_recovery'):
        meta.update(representation='RECOVERED_SOURCE_CLOSED_FACE_WITH_OPEN_SPURS',
                    geometry_limitations=['SOURCE_HATCH_TERMINAL_OVERSHOOTS_PRESERVED'])
    if filled and not geometry.is_valid:
        meta.update(geometry_limitations=['INVALID_HATCH_FILL: '+explain_validity(geometry)],
                    representation='BOUNDARIES_ONLY_FILL_UNRESOLVED')
        geometry=boundary_geometry
    return geometry,meta


def decode_source_geometry(entity, fallback):
    kind=entity.dxftype();meta={'decoder':'source_geometry_v2'}
    if kind in ('DIMENSION','MULTILEADER','MLEADER'):
        from .source_annotations import annotation_geometry
        return annotation_geometry(entity,fallback)
    if kind=='HATCH':return hatch_geometry(entity)
    if kind=='LINE':
        geometry=_trace([entity.dxf.start,entity.dxf.end])
        if geometry.geom_type=='Point':meta['representation']='ZERO_LENGTH_LINE_AS_SOURCE_POINT'
        return geometry,meta
    if kind=='LWPOLYLINE':
        if len(entity) == 0:
            raise ValueError('EMPTY_POLYLINE_NO_SOURCE_POSITION')
        if len(entity) == 1:
            return _trace(entity.vertices_in_wcs()),dict(meta,representation='SINGLE_VERTEX_POLYLINE_AS_SOURCE_POINT')
        from ezdxf.path import make_path
        points=list(make_path(entity).flattening(.01))
        if points and len({(p.x,p.y) for p in points}) < 3:
            return _trace(points),dict(meta,representation='DEGENERATE_POLYLINE_SOURCE_TRACE')
    if kind=='LEADER':return _trace(entity.vertices),dict(meta,representation='LEADER_PATH_NOT_CABLE')
    if kind in ('WIPEOUT','IMAGE'):
        from ezdxf.path import make_path
        points=list(make_path(entity).flattening(.01));geometry=Polygon([(p.x,p.y) for p in points])
        meta['representation']='MASK_BOUNDARY' if kind=='WIPEOUT' else 'IMAGE_CLIPPING_BOUNDARY'
        if kind=='IMAGE':
            meta['external_resource']=dict(kind='RASTER_IMAGE',reference=entity.image_def.dxf.filename,
                                          status='EXTERNAL_PIXELS_NOT_BOUND')
        return geometry,meta
    if kind=='VIEWPORT':
        clip=entity.dxf.get('clipping_boundary_handle')
        if clip and entity.doc and entity.doc.entitydb.get(clip):
            geometry=fallback(entity.doc.entitydb[clip]);meta['clipping_boundary_handle']=clip
        else:
            c=entity.dxf.center;w=entity.dxf.width/2;h=entity.dxf.height/2
            geometry=Polygon([(c.x-w,c.y-h),(c.x+w,c.y-h),(c.x+w,c.y+h),(c.x-w,c.y+h)])
        meta.update(representation='PAPER_VIEWPORT_BOUNDARY_NOT_MODEL_GEOMETRY',
            viewport={key:list(value) if hasattr(value,'x') else value for key in ('view_center_point','view_height','view_target_point','view_direction_vector','view_twist_angle','flags') if (value:=entity.dxf.get(key)) is not None})
        return geometry,meta
    if kind=='MLINE':
        parts=[];virtual_types=[]
        for child in entity.virtual_entities():
            virtual_types.append(child.dxftype())
            if child.dxftype()=='HATCH':
                g,detail=hatch_geometry(child)
                if g.geom_type in ('Polygon','MultiPolygon'):
                    for poly in ([g] if g.geom_type=='Polygon' else g.geoms):
                        parts.extend([LineString(poly.exterior.coords),*(LineString(r.coords) for r in poly.interiors)])
                    meta['geometry_limitations']=['MLINE_FILL_STORED_AS_BOUNDARY']
                else:parts.extend(list(g.geoms) if g.geom_type=='MultiLineString' else [g])
            else:
                from ezdxf.path import make_path
                g=_trace(make_path(child).flattening(.01))
                if g.geom_type=='LineString':parts.append(g)
        if not parts:raise ValueError('MLINE_WITHOUT_RENDERABLE_SEGMENTS')
        return MultiLineString(parts),dict(meta,virtual_types=virtual_types,representation='MLINE_RENDERED_STROKES_NOT_CABLE')
    return fallback(entity),meta
