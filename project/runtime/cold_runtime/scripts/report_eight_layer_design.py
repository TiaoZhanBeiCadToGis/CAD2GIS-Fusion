"""Post-verification maps, scope costs and coarse-ground conflict diagnostics."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,check_freeze,sha
from cad2gis.design.eight_layer_output import validate_package,adapt_design


def report(run,records,delivery,previous,manual_maps,template_root):
    import geopandas as gpd
    from shapely.geometry import shape
    from shapely.ops import unary_union,transform
    from pyproj import Transformer
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    run,records,delivery,previous,manual_maps,template_root=map(Path,[run,records,delivery,previous,manual_maps,template_root])
    pins=read(records/'source-pins.json');frozen=check_freeze(run)
    if pins['freeze_digest']!=frozen['freeze_digest']:raise ValueError('REPORT_SOURCE_BINDING')
    for name,digest in pins['pins'].items():
        if sha(run/name)!=digest:raise ValueError('REPORT_SOURCE_CHANGED')
    verification=read(records/'independent-verification.json')
    if verification['status']!='PASS' or verification['freeze_digest']!=frozen['freeze_digest']:raise ValueError('REPORT_NOT_VERIFIED')
    package=read(records/'design-records.json');quality=validate_package(package)
    for name in ['audit.json','field-evidence.json','schema.json','model_codes.json','premise_pbo.json','premise_pbo.csv','cable_infrastructure.json','cable_infrastructure.csv','source-pins.json']:
        (delivery/name).write_bytes((records/name).read_bytes())
    dump(delivery/'design-quality.json',quality)
    groups=Counter((r['layer'],r['field']) for r in quality['missing_required'])
    dump(delivery/'missing-fields-summary.json',[dict(layer=k[0],field=k[1],missing_records=v) for k,v in sorted(groups.items())])
    current=read(run/'result.json');catalog=read(run/'catalog.json');value=read(run/'input.json')
    from cad2gis.scene.models import fingerprint
    identity=package['relationships']['model_codes'];sample=next(r['code'] for r in identity if r['layer']=='BOITE')
    namespace=sample.split('-')[1]
    outside={r['properties']['TYPE'] for r in package['layers']['INFRASTRUCTURE']} - {'IMMEUBLE',None}
    outside_mode=next(iter(outside)) if len(outside)==1 else None
    rebuilt=adapt_design(value,catalog,current,namespace=namespace,outside_mode=outside_mode)
    if fingerprint(rebuilt)!=fingerprint(package):raise ValueError('REPORT_PACKAGE_SOURCE_REBUILD')
    p,s=catalog['problem'],current['solution'];cs={r['carrier_id']:r for r in p['carriers']}
    selected=current['check']['budget']['selected_carriers'];meta=catalog['access_evidence']['__surface__'];crs=catalog['metric_crs']
    previous_frozen=check_freeze(previous);old_result=read(previous/'result.json');old_catalog=read(previous/'catalog.json')
    old_prices=read(previous/'prices.json');new_prices=read(run/'prices.json')
    # Component metadata can be added without changing the frozen base rates.
    # Declare that schema difference explicitly; do not imply identical ground
    # conditions or an audited construction saving.
    if (read(previous/'input.json')['premises']!=value['premises'] or
        {k:v for k,v in old_prices.items() if k!='construction'}!=
        {k:v for k,v in new_prices.items() if k!='construction'}):raise ValueError('REPORT_DEMAND_PRICE_MISMATCH')
    from cad2gis.design.engineering_quote import engineering_quote
    old_quote=engineering_quote(old_catalog['problem'],old_result['solution']);new_quote=verification['engineering_quote']
    cost=dict(currency='MAD_HT_RESEARCH',previous=dict(budget=old_result['check']['budget'],quote=old_quote),
        revised=dict(budget=current['check']['budget'],quote=new_quote),same_demand_and_base_research_rates=True,
        construction_component_schema_changed=old_prices.get('construction')!=new_prices.get('construction'),
        same_physical_constraints=False,complete_engineering_quote=False,direct_engineering_savings_claim=False)
    dump(delivery/'cost-comparison.json',cost)
    mode_summary=Counter();route_costs=Counter()
    for r in package['relationships']['cable_infrastructure']:
        mode_summary[r['proposed_mode'] or 'UNCONFIRMED']+=1
    for k in selected:route_costs[cs[k]['surface_kind']]+=cs[k]['fixed_cost']
    dump(delivery/'installation-scope.json',dict(proposed_cable_carrier_relation_counts=dict(mode_summary),
        search_carrier_allowances_by_kind=dict(route_costs),new_civil_reuse_confirmed=False,
        pipe_composition_and_actual_installation_prices_confirmed=False,
        indoor_unmeasured_records=quality['null_geometry'].get('CABLE',0),
        note='SOUTERRAIN is a proposed buried carrier mode, not proof of bare direct-burial fibre.'))
    # References are read only after the independent source/rebuild gate.
    audits={}
    for label,folder in [('PLAN','Plan_de_récolement/Shape'),('EJA02','EJA02-MRJ02/Shape'),('HCA02','HCA02/Shape'),('HCA03','HCA03/Shape')]:
        cable=gpd.read_file(template_root/folder/'CABLE.shp');infra=gpd.read_file(template_root/folder/'INFRASTRUCTURE.shp')
        underground=cable[cable['MODE_POSE']=='SOUTERRAIN'];refs=underground['CODE_INFRA']
        populated=refs.notna() & refs.astype(str).str.strip().ne('')
        infra_codes=set(infra['CODE'].dropna().astype(str).str.strip())
        audits[label]=dict(cables=len(cable),modes={str(k):int(v) for k,v in cable['MODE_POSE'].value_counts(dropna=False).items()},
            underground=len(underground),underground_populated_infra=int(populated.sum()),
            underground_exact_infra_code_match=int(refs.astype(str).str.strip().isin(infra_codes).sum()),
            composition_examples=sorted(set(infra['COMPOSITIO'].dropna().astype(str)))[:25])
    dump(delivery/'four-template-installation-audit.json',dict(projects=audits,
        german_photo_claim='USER_PROVIDED_DESCRIPTION_NOT_AN_INDEPENDENT_PHOTO_REVIEW',
        german_dimensions_or_rates_applied=False))
    review=delivery/'review';review.mkdir(exist_ok=True)
    gp=review/'ground_review.gpkg'
    def frame(rows):return gpd.GeoDataFrame(rows,geometry='geometry',crs=crs)
    shapes=[dict(kind='CURRENT_COARSE_OR_INTERPRETED_ROOF',confirmed=False,geometry=shape(g)) for g in meta.get('hard_roofs',meta['roofs'])]
    frame(shapes).to_file(gp,layer='roof_candidates',driver='GPKG',index=False)
    if meta.get('uncertain_areas'):
        frame([dict(kind='GROUND_CLASSIFICATION_PENDING_NOT_A_CONFIRMED_ROOF',geometry=shape(g)) for g in meta['uncertain_areas']]).to_file(gp,layer='uncertain_ground',driver='GPKG',index=False)
    frame([dict(kind='UNCONFIRMED_ROAD_SURFACE',geometry=shape(meta['pavement']))]).to_file(gp,layer='road_candidates',driver='GPKG',index=False)
    tf=Transformer.from_crs(value['crs'],crs,always_xy=True)
    originals=[dict(id=r['id'],kind='ORIGINAL_COARSE_OUTLINE',geometry=transform(tf.transform,shape(r['geometry']))) for r in value['context'] if r['role']=='buildings']
    frame(originals).to_file(gp,layer='original_coarse_outlines',driver='GPKG',index=False)
    manual=gpd.read_file(manual_maps/'actual_routes.gpkg',layer='manual_CABLE').to_crs(crs)
    coarse=unary_union([r['geometry'] for r in originals]);overlap=manual.geometry.intersection(coarse)
    conflicts=[dict(source_index=int(i),meaning='OPTICAL_ROUTE_OVERLAP_NOT_PROOF_OF_TRENCH_OR_BARRIER_ERROR',geometry=g) for i,g in enumerate(overlap) if not g.is_empty and g.length>1e-7]
    if conflicts:frame(conflicts).to_file(gp,layer='manual_overlap_review',driver='GPKG',index=False)
    dump(review/'ground-diagnostics.json',dict(manual_lines_overlapping_coarse_envelopes=len(conflicts),
        overlapping_optical_route_m=sum(g.length for g in overlap),survey_grade=False,
        meaning='Review geometry precision and facade/indoor/underground mode separately; no automatic ground clearance.',
        image_interpretation_replaces_full_survey=False))
    # Same source image, scale, IMB markers and single-carrier strokes for all
    # panels. No colored optical fan-out offset biases this comparison.
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','SimHei','DejaVu Sans']
    img=Image.open(delivery/'source_imagery.jpg');imeta=read(delivery/'imagery-source.json');e=imeta['extent3857']
    def network(cat,result):
        gs=cat['geometries'];keys=result['check']['budget']['selected_carriers']
        kinds={c['carrier_id']:c['surface_kind'] for c in cat['problem']['carriers']}
        return gpd.GeoDataFrame([dict(kind=kinds[k],geometry=shape(gs[k])) for k in keys],geometry='geometry',crs=cat['metric_crs']).to_crs(3857)
    networks=[manual.to_crs(3857),network(old_catalog,old_result),network(catalog,current)]
    imbs=gpd.read_file(delivery/'design.gpkg',layer='IMB').to_crs(3857)
    b=imbs.total_bounds;pal={'FREE_GROUND':'#19d3a7','BUILDING_ENTRY':'#4799ed','ROAD_CROSSING':'#f33474','BUILDING_PASSAGE':'#ffb72b','ROOT_BOUNDARY_APPROACH':'#be703d','UNCERTAIN_GROUND':'#f8c94c'}
    for title_suffix,bounds in [('住宅区',b),('全图',networks[2].total_bounds)]:
        fig,axes=plt.subplots(1,3,figsize=(24,9))
        for ax,data,title in zip(axes,networks,['人工光缆：独立参照','旧智能：先前冻结方案的承载','新智能：地表修正与联合优化承载']):
            ax.imshow(img,extent=[e[0],e[2],e[1],e[3]],alpha=.9)
            if 'kind' in data:
                for kind,color in pal.items():
                    part=data[data.kind==kind]
                    if len(part):part.plot(ax=ax,color=color,lw=2.0 if kind=='BUILDING_PASSAGE' else 1.4,linestyle='--' if kind=='BUILDING_PASSAGE' else '-')
            else:data.plot(ax=ax,color='#ffdf54',lw=1.4)
            imbs.plot(ax=ax,facecolor='#fff8ad',edgecolor='#212121',markersize=18,zorder=10)
            for row in imbs.itertuples():ax.annotate(row.CODE[-4:],(row.geometry.x,row.geometry.y),xytext=(2,2),textcoords='offset points',fontsize=5.5,color='white',bbox=dict(facecolor='black',alpha=.5,edgecolor='none',pad=.3),zorder=11)
            ax.set_xlim(bounds[0]-25,bounds[2]+25);ax.set_ylim(bounds[1]-25,bounds[3]+25);ax.set_aspect('equal');ax.axis('off');ax.set_title(title,fontsize=13)
        fig.suptitle('PLAN · 全部51栋 / 1018需求 · '+title_suffix,fontsize=18)
        fig.text(.5,.045,'绿＝候选地面承载；蓝＝入户；粉＝穿路；橙虚线＝建筑通道待核；黄＝地表分类待核。人工光缆不等于开挖沟槽。\n图形均基于公开影像与未确认地表资料；不代表测绘精度或施工许可。Esri / Maxar / Earthstar Geographics / GIS User Community。',ha='center',fontsize=10)
        fig.subplots_adjust(left=.01,right=.99,bottom=.13,top=.85,wspace=.025)
        fig.savefig(delivery/('PLAN_人工_G31_地表修正_'+title_suffix+'.png'),dpi=170);plt.close(fig)
    if check_freeze(run)!=frozen or check_freeze(previous)!=previous_frozen:raise ValueError('REPORT_FROZEN_SOURCE_CHANGED')
    print(dict(status='REPORT_EXPORTED',coverage=verification['coverage_buildings'],units=verification['units'],
        previous_priced_subset=old_quote['known_priced_subset'],revised_priced_subset=new_quote['known_priced_subset'],template_counts={k:v['cables'] for k,v in audits.items()}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('run','records','delivery','previous','manual-maps','template-root'):p.add_argument('--'+k,type=Path,required=True)
    a=p.parse_args();report(a.run,a.records,a.delivery,a.previous,a.manual_maps,a.template_root)
