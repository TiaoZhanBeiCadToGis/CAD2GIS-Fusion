"""Lossless source strings in GIS transport, with explicit width exceptions.

Canonical candidate JSON is never changed. DBF numeric storage requires a typed
number; original strings and official width constraints remain in the ledger.
"""
from copy import deepcopy
from pathlib import Path
import json,sys

def adapt(package):
    native=deepcopy(package);ledger=[]
    for layer,rows in native['layers'].items():
        for index,row in enumerate(rows):
            for field,value in row['properties'].items():
                meta=native['schema'][layer][field]
                if isinstance(value,str) and meta['type']=='Integer':
                    if not value.isdigit():raise ValueError('NATIVE_NUMERIC_SOURCE_CONFLICT:'+layer+'.'+field)
                    row['properties'][field]=int(value)
                    ledger.append(dict(layer=layer,row=index,field=field,source_value=value,native_value=int(value),rule='EXPLICIT_NUMERIC_STORAGE_CAST_SOURCE_PRESERVED_IN_CANDIDATE'))
                if isinstance(value,str) and meta['type']=='Text' and len(value)>meta['width']:
                    old=meta['width'];meta['width']=len(value)
                    ledger.append(dict(layer=layer,field=field,official_width=package['schema'][layer][field]['width'],old_transport_width=old,native_width=len(value),rule='PRESERVE_FULL_SOURCE_TEXT_EXPLICIT_STORAGE_WIDTH_EXCEPTION'))
    native['native_storage_adaptations']=ledger
    return native,ledger

def run(root):
    for country in ['Morocco','Indonesia']:
        for mode in ['LENGTH','COST']:
            folder=root/country/(mode+'-records')
            native,ledger=adapt(json.loads((folder/'design-records.json').read_text(encoding='utf8')))
            (folder/'native-transport-records.json').write_text(json.dumps(native,ensure_ascii=False,indent=2),encoding='utf8')
            (folder/'native-storage-adaptations.json').write_text(json.dumps(dict(canonical_candidate_unchanged=True,official_field_names_and_types_retained=True,official_width_compliance=False if any('native_width' in r for r in ledger) else True,adaptations=ledger),ensure_ascii=False,indent=2),encoding='utf8')
            print('NATIVE_TRANSPORT',country,mode,len(ledger),'storage adaptations',flush=True)
if __name__=='__main__':run(Path(sys.argv[1]))
