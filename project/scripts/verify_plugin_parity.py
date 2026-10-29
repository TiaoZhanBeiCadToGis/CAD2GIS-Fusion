"""Compare all business attributes and geometry across plugin and batch runs."""
import argparse
import json
from pathlib import Path
import pyogrio
import pandas as pd


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',type=Path,required=True)
    p.add_argument('--installed',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();rows=[]
    for layer in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO'):
        left=pyogrio.read_dataframe(a.baseline,layer=layer)
        right=pyogrio.read_dataframe(a.installed,layer=layer)
        assert set(left.columns)==set(right.columns),(layer,'schema')
        left=left.sort_values('HANDLE').reset_index(drop=True)
        right=right.sort_values('HANDLE').reset_index(drop=True)
        assert len(left)==len(right),(layer,'count')
        assert left.crs==right.crs,(layer,'CRS')
        fields=[c for c in left.columns if c!='geometry']
        pd.testing.assert_frame_equal(left[fields],right[fields],check_dtype=False,check_like=True,check_exact=True)
        assert all(x.equals_exact(y,1e-9) for x,y in zip(left.geometry,right.geometry)),(layer,'geometry')
        rows.append(dict(layer=layer,features=len(left),all_attributes_equal=True,geometry_equal=True))
    a.output.write_text(json.dumps(dict(passed=True,layers=rows),ensure_ascii=False,indent=2),encoding='utf8')
    print('All eight layers: attributes and geometry agree')


if __name__=='__main__':
    main()
