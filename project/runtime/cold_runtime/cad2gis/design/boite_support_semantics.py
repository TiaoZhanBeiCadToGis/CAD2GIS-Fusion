"""Validate BOITE support identity without conflating installation and support type.

BOITE.MODE_POSE describes its mounting context; PTECH.TYPE describes the
physical support. A building-mounted PBO on a facade anchor is valid. This pass
never fills or copies either field.
"""
from .design_metric_context import metric_crs as context_metric_crs
from collections import Counter
import math
from pyproj import CRS,Transformer
from shapely.geometry import shape
from shapely.ops import transform


def validate_boite_support_semantics(package,require_complete=True,*,tolerance_m=1e-4,metric_crs=None):
    """Return independent association/count audit, or raise on binding defects.

    Source data may have CODE_PTC without an external relation ledger. When a
    ``boite_support`` ledger is present, its unique rows must agree with the
    official reference and, in complete mode, cover every BOITE.
    """
    if not math.isfinite(tolerance_m) or tolerance_m<=0:raise ValueError('BOITE_SUPPORT_TOLERANCE')
    def index(layer):
        result={}
        for row in package['layers'][layer]:
            code=row['properties'].get('CODE')
            if not isinstance(code,str) or not code or code in result:raise ValueError('BOITE_SUPPORT_DUPLICATE_OR_EMPTY_CODE:'+layer)
            geometry=shape(row['geometry'])
            if geometry.geom_type!='Point' or geometry.is_empty or not geometry.is_valid:raise ValueError('BOITE_SUPPORT_POINT_GEOMETRY:'+code)
            result[code]=row
        return result
    boxes=index('BOITE');supports=index('PTECH');relations=package.get('relationships',{})
    ledger_present='boite_support' in relations;ledger={}
    for row in relations.get('boite_support',[]):
        code=row['boite_code'];support=row['ptech_code']
        if code not in boxes or support not in supports or code in ledger:raise ValueError('BOITE_SUPPORT_RELATION_REFERENCE_OR_DUPLICATE')
        if boxes[code]['properties'].get('CODE_PTC')!=support:raise ValueError('BOITE_SUPPORT_RELATION_DISAGREEMENT:'+code)
        ledger[code]=row
    if ledger_present and require_complete and set(ledger)!=set(boxes):raise ValueError('BOITE_SUPPORT_RELATION_COVERAGE')
    source_crs=CRS.from_user_input(package['crs'])
    if metric_crs is None:metric_crs=package.get('physical_design',{}).get('metric_crs')
    if metric_crs is None:
        if source_crs.is_projected and source_crs.axis_info and abs(source_crs.axis_info[0].unit_conversion_factor-1.)<1e-9:metric_crs=source_crs
        else:
            rows=list(supports.values()) or list(boxes.values())
            if rows:
                centre=shape(rows[0]['geometry']);lon,lat=Transformer.from_crs(source_crs,'EPSG:4326',always_xy=True).transform(centre.x,centre.y)
                metric_crs=f'EPSG:{(32600 if lat>=0 else 32700)+min(60,max(1,int((lon+180)//6)+1))}'
            else:metric_crs=context_metric_crs()
    target=CRS.from_user_input(metric_crs)
    if not target.is_projected or not target.axis_info or abs(target.axis_info[0].unit_conversion_factor-1.)>1e-9:raise ValueError('BOITE_SUPPORT_METRIC_CRS')
    project=Transformer.from_crs(source_crs,target,always_xy=True).transform
    matrix=Counter();mounts=Counter();unresolved=[];errors=[];proposed=[];source_pairs=[];unspecified=[]
    field_evidence={(r.get('layer'),r.get('code'),r.get('field')):r for r in package.get('field_evidence',[])}
    for code,row in boxes.items():
        props=row['properties'];support=props.get('CODE_PTC')
        if support is None or support=='':
            if require_complete:raise ValueError('BOITE_SUPPORT_MISSING_REFERENCE:'+code)
            unresolved.append(code);continue
        if support not in supports:raise ValueError('BOITE_SUPPORT_UNKNOWN_REFERENCE:'+code)
        other=supports[support];distance=transform(project,shape(row['geometry'])).distance(transform(project,shape(other['geometry'])))
        if distance>tolerance_m:raise ValueError('BOITE_SUPPORT_NOT_COLOCATED:'+code)
        errors.append(distance);mounts[support]+=1
        key=(props.get('TYPE'),props.get('MODE_POSE'),other['properties'].get('TYPE'));matrix[key]+=1
        if props.get('TYPE')=='PBO' and other['properties'].get('TYPE')=='CHAMBRE':
            relation=ledger.get(code,{})
            evidence=field_evidence.get(('BOITE',code,'CODE_PTC'),{})
            basis=relation.get('basis',evidence.get('basis'))
            if basis in {'GENERATED_DESIGN','PROPOSED','TOPOLOGY_STRICT'}:proposed.append(code)
            elif basis in {'SURVEY_FACT','SOURCE_FACT','SOURCE_IDENTITY','SOURCE_REUSED','SOURCE_DRAWING_ATTRIBUTE'}:source_pairs.append(code)
            else:unspecified.append(code)
    return dict(status='INCOMPLETE' if unresolved else 'PASS',boite_count=len(boxes),ptech_count=len(supports),
        referenced_support_count=len(mounts),resolved_boite_count=sum(mounts.values()),unresolved_boite_codes=sorted(unresolved),
        pair_matrix=[dict(boite_type=a,mode_pose=b,ptech_type=c,count=count) for (a,b,c),count in sorted(matrix.items(),key=lambda item:str(item[0]))],
        boite_type_counts=dict(Counter(row['properties'].get('TYPE') for row in boxes.values())),
        ptech_type_counts=dict(Counter(row['properties'].get('TYPE') for row in supports.values())),
        multiple_boites_per_support={code:count for code,count in sorted(mounts.items()) if count>1},
        relationship_ledger_present=ledger_present,relationship_rows_checked=len(ledger),
        explicit_proposed_pbo_chamber_count=len(proposed),explicit_proposed_pbo_chamber_codes=sorted(proposed),
        source_pbo_chamber_codes=sorted(source_pairs),pbo_chamber_context_unconfirmed_codes=sorted(unspecified),
        mode_pose_and_ptech_type_are_independent=True,fields_modified=False,
        max_colocation_error_m=max(errors,default=0.),tolerance_m=tolerance_m,metric_crs=target.to_string())
