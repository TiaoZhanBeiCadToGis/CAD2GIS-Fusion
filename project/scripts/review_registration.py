"""Review surveyed controls without silently changing a delivery."""
from pathlib import Path
import argparse,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cad2gis.registration_review import review_delivery
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('delivery',type=Path);p.add_argument('controls',type=Path)
    p.add_argument('--target-epsg',required=True);p.add_argument('--tolerance-m',type=float,required=True)
    a=p.parse_args();print(json.dumps(review_delivery(a.delivery,a.controls,a.target_epsg,a.tolerance_m),ensure_ascii=False,indent=2))
