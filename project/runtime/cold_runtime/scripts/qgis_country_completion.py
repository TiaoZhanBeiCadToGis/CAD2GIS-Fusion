"""Country native exporter: full GPKG and audited DBF text limits."""
from copy import deepcopy
from pathlib import Path
import json,sys,shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import qgis_eight_layer_design as export

def run(source,target):
    package=json.loads(Path(source).read_text(encoding='utf8'));dbf=deepcopy(package);truncations=[]
    for layer,rows in dbf['layers'].items():
        for field,meta in dbf['schema'][layer].items():
            if meta['type']=='Text':meta['width']=min(meta['width'],254)
        for row in rows:
            for field,value in row['properties'].items():
                if isinstance(value,str) and len(value.encode('utf8'))>254:
                    short=value.encode('utf8')[:254].decode('utf8',errors='ignore').rstrip()
                    row['properties'][field]=short
                    truncations.append(dict(layer=layer,code=row['properties']['CODE'],field=field,full_value=value,shapefile_value=short,reason='DBF_254_BYTE_STORAGE_LIMIT_FULL_VALUE_IN_GPKG_AND_CANONICAL_CANDIDATE'))
    make=export.make_memory;validate=export.validate_layer
    export.make_memory=lambda p,n,short=False:make(dbf if short else p,n,short=short)
    export.validate_layer=lambda l,p,n,short=False:validate(l,dbf if short else p,n,short=short)
    report=export.run(source,target)
    folder=Path(target)
    ledger=dict(full_source_text_retained_in_gpkg=True,official_width_compliance=False,native_storage_adaptations=package['native_storage_adaptations'],shapefile_text_truncations=truncations)
    (folder/'native-storage-exceptions.json').write_text(json.dumps(ledger,ensure_ascii=False,indent=2),encoding='utf8')
    for name in ['audit.json','native-storage-adaptations.json']:
        path=Path(source).parent/name
        if path.exists():shutil.copy2(path,folder/name)
    print('COUNTRY_STORAGE_EXCEPTIONS',len(truncations),'DBF values; GPKG retains full text',flush=True)
if __name__=='__main__':run(sys.argv[1],sys.argv[2])
