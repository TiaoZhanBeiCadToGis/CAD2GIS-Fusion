"""Recover physical routes on mixed frame layers from a sheet-local contract.

Requires an explicit thick-fibre/thin-street legend, a deployment statement,
one enclosing sheet, and independently named power-pole symbols. This does not
turn a layer named 'network' or 'frame' into a telecom rule.
"""
from collections import defaultdict
import copy
import re

from shapely.geometry import Point, Polygon


def recover_sheet_routes(dxf_path, primitives, annotations, *, source_sha256):
    report = dict(rule='sheet_legend_width_and_pole_witness_v1', source_sha256=source_sha256,
                  status='NO_CONTRACT', selected={}, witnesses=[])
    thick = [a for a in annotations if re.fullmatch(r'[（(]\s*粗\s*[）)]\s*光缆', (a.text_content or '').strip())]
    thin = [a for a in annotations if re.fullmatch(r'[（(]\s*细\s*[）)]\s*街道', (a.text_content or '').strip())]
    notes = [a for a in annotations if re.search(r'布放[^\n]{0,30}\d+\s*芯\s*光缆', a.text_content or '')]
    if len(thick)!=1 or len(thin)!=1 or len(notes)!=1:
        return report
    witnesses = thick+thin+notes
    if any(a.geometry is None or a.geometry.geom_type!='Point' for a in witnesses):
        return report
    import ezdxf
    from .input_parser import _extract_line_entity, _extract_insert_entity
    doc = ezdxf.readfile(dxf_path)
    model = list(doc.modelspace())
    frames = []
    for e in model:
        if e.dxftype()!='LWPOLYLINE' or not e.closed:
            continue
        coords = list(e.get_points('xy'))
        if len(coords) not in (4,5):
            continue
        polygon = Polygon(coords)
        if polygon.is_valid and polygon.area>0 and all(polygon.covers(a.geometry) for a in witnesses):
            frames.append((polygon.area, e.dxf.handle, polygon))
    if not frames:
        report['status']='NO_ENCLOSING_SHEET'; return report
    _, frame_handle, sheet = min(frames, key=lambda r:r[0])
    supports = [e for e in model if e.dxftype()=='INSERT' and re.fullmatch(r'(?:电力|电)杆',e.dxf.name)
                and sheet.covers(Point(e.dxf.insert.x,e.dxf.insert.y))]
    if len(supports)<3:
        report['status']='INSUFFICIENT_POLE_WITNESSES'; return report
    widths = defaultdict(list)
    for e in model:
        if e.dxftype()!='LWPOLYLINE' or e.closed or e.dxf.const_width<=0:
            continue
        p = _extract_line_entity(e, str(dxf_path))
        if p.geometry.geom_type=='LineString' and sheet.covers(p.geometry):
            widths[round(e.dxf.const_width,8)].append(p)
    substantial = [w for w,ps in widths.items() if len(ps)>=3]
    if not substantial:
        report['status']='NO_REPEATED_THICK_ROUTE_STYLE'; return report
    width = max(substantial)
    # The legend's thin/thick distinction must exist in this actual sheet.
    if not any(e.dxftype()=='LWPOLYLINE' and e.dxf.const_width==0 and not e.closed
               and sheet.covers(_extract_line_entity(e,str(dxf_path)).geometry) for e in model):
        report['status']='NO_THIN_GEOMETRY_CONTRAST'; return report
    pole_points = {e.dxf.handle:Point(e.dxf.insert.x,e.dxf.insert.y) for e in supports}
    radius = width*8
    candidates = widths[width]
    contacts = {p.handle:[h for h,g in pole_points.items() if min(g.distance(Point(p.geometry.coords[0])),g.distance(Point(p.geometry.coords[-1])))<=radius] for p in candidates}
    selected = [p for p in candidates if contacts[p.handle]]
    if len(selected)<3 or len(selected)/len(candidates)<.75:
        report['status']='INSUFFICIENT_ENDPOINT_SUPPORT'; return report
    used = {h for p in selected for h in contacts[p.handle]}
    selected.extend(_extract_insert_entity(e,str(dxf_path)) for e in supports if e.dxf.handle in used)
    for p in selected:
        target = 'CABLE' if p.geometry.geom_type=='LineString' else 'PTECH'
        report['selected'][p.handle]=dict(target=target, source_layer=p.layer,
            target_code='4203011' if target=='CABLE' else '4104011', anchor_handles=contacts.get(p.handle,[]))
    # Replace only admitted occurrences, preserving all other drawing evidence.
    lookup = {p.handle:p for p in primitives}
    restored=[]
    for p in selected:
        if p.handle in lookup:
            target = lookup[p.handle]
            previous = copy.deepcopy(target.block_attrs or {})
            target.geometry=p.geometry
        else:
            target=p; primitives.append(target); previous={}
        target.block_attrs=dict(previous, layout_role='PHYSICAL', layout_detector=report['rule'],
            sheet_source_contract=dict(report['selected'][p.handle], source_sha256=source_sha256,
                                       rule=report['rule'], frame_handle=frame_handle))
        restored.append(dict(handle=p.handle, previous_role=previous.get('layout_role')))
    report.update(status='SOURCE_CONTRACT_BOUND', sheet_handle=frame_handle, sheet_bounds=list(sheet.bounds),
                  witnesses=[dict(handle=a.handle,text=a.text_content) for a in witnesses],
                  width=width, endpoint_radius=radius, restored=restored,
                  engineering_approval=False, note='Project note capacity/code remain project-level evidence; not copied onto every segment.')
    return report
