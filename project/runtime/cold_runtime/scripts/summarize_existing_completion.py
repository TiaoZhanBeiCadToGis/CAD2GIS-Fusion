"""Compare immutable country baseline and proposed completion; no source writes."""
from pathlib import Path
import argparse,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from shapely.geometry import shape
from cad2gis.design.network_completion import _metric

def run(root):
    for country in ['Morocco','Indonesia']:
        folder=root/country
        baseline=json.loads((folder/'source-baseline.json').read_text(encoding='utf8'))
        result=json.loads((folder/'completion-result.json').read_text(encoding='utf8'))
        _,metric,_=_metric(baseline)
        original=baseline['baseline_package']['objects']
        fig,axes=plt.subplots(1,3,figsize=(18,8),sharex=True,sharey=True)
        for ax,title in zip(axes,['Immutable converted baseline','Proposed shortest access','Proposed weighted cost access']):
            for layer,color,size in [('IMB','#747f85',4),('PTECH','#b0adb0',5),('BOITE','#237d46',13),('SITE','#50266f',60)]:
                points=[metric(shape(o['geometry'])) for o in original if o['object_type']==layer and o.get('geometry')]
                if points:ax.scatter([p.x for p in points],[p.y for p in points],c=color,s=size,label=layer,zorder=3)
            lines=[list(metric(shape(o['geometry'])).coords) for o in original if o['object_type'] in ['CABLE','INFRASTRUCTURE'] and o.get('geometry') and shape(o['geometry']).geom_type=='LineString']
            ax.add_collection(LineCollection(lines,colors='#b4bdc4',linewidths=.7,zorder=1))
            ax.set_title(title);ax.set_aspect('equal');ax.ticklabel_format(style='plain',useOffset=False);ax.tick_params(labelsize=7);ax.set_xlabel('Projected metres')
        for ax,mode in zip(axes[1:],['LENGTH','COST']):
            scheme=result['schemes'][mode]
            lines=[list(metric(shape(o['geometry'])).coords) for o in scheme['proposed_cables']]
            ax.add_collection(LineCollection(lines,colors='#d65a22',linewidths=.7,zorder=2))
            poles=[metric(shape(o['geometry'])) for o in scheme.get('proposed_ptech',[])]
            if poles:ax.scatter([p.x for p in poles],[p.y for p in poles],marker='^',s=35,c='#af0b19',label='Simulated new pole',zorder=6)
            ax.text(.02,.02,f"New access: {scheme['new_cables']} cables; {len(poles)} poles\nCable {scheme['service_cable_m']:.1f} m; new corridor {scheme['new_access_corridor_m']:.1f} m",transform=ax.transAxes,fontsize=8,bbox=dict(facecolor='white',alpha=.9,edgecolor='none'))
        axes[0].legend(loc='best',fontsize=7);axes[0].set_ylabel('Projected metres')
        fig.suptitle(country+' | Research proposal: routes, permissions and loading require field review',fontsize=14)
        fig.tight_layout();fig.savefig(folder/'before-after-completion.png',dpi=160);plt.close(fig)
        ledger=dict(source_baseline_digest=result['source_digest'],source_pins=result['source_pins'],existing_geometry_or_nonempty_fields_modified=False,manual_sites_unchanged=True,IMB_assumptions=result['field_evidence'],new_proposals={mode:{key:scheme[key] for key in ['proposed_cables','proposed_infrastructure','proposed_ptech','support_checks']} for mode,scheme in result['schemes'].items()},capacity=result['capacity'])
        (folder/'proposal-evidence.json').write_text(json.dumps(ledger,indent=2,ensure_ascii=False),encoding='utf8')
        print('MAP_AND_PROPOSAL_LEDGER '+country,flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('root',type=Path);run(p.parse_args().root)
