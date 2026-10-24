"""Source replay and independent control-point calibration from the repository."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    replay=sub.add_parser('replay');replay.add_argument('--bundle',type=Path,required=True)
    replay.add_argument('--source-sha256',required=True);replay.add_argument('--handles',nargs='+',required=True)
    replay.add_argument('--layout',default='Model');replay.add_argument('--output',type=Path,required=True)
    fit=sub.add_parser('calibrate');fit.add_argument('--points',type=Path,required=True)
    fit.add_argument('--source-crs',required=True);fit.add_argument('--target-crs',required=True)
    fit.add_argument('--tolerance-m',type=float,required=True);fit.add_argument('--method',choices=['similarity','affine'],default='similarity')
    fit.add_argument('--output',type=Path,required=True)
    fit.add_argument('--input-vector',type=Path,help='Optional GPKG/GeoJSON; all layers are transformed atomically into a new candidate package')
    args=parser.parse_args()
    if args.output.exists():parser.error('Output must be a new path; source and prior evidence are preserved')
    if args.command=='replay':
        from cad2gis.source_replay import replay
        result=replay(args.bundle,args.handles,expected_source_sha256=args.source_sha256,output_dir=args.output,layout_name=args.layout)
        print(json.dumps(dict(html_path=result['html_path'],missing_handles=result['missing_handles']),ensure_ascii=False));return
    from cad2gis.control_points import read_points,fit_control_points,calibrate_geometries
    from cad2gis.source_replay import file_hash
    report=fit_control_points(read_points(args.points),source_crs=args.source_crs,target_crs=args.target_crs,
        tolerance_m=args.tolerance_m,method=args.method,source_sha256=file_hash(args.input_vector) if args.input_vector else None)
    frames=[]
    if args.input_vector:
        import geopandas as gpd
        import pyogrio
        from pyproj import CRS
        for name,kind in pyogrio.list_layers(args.input_vector):
            if kind is None:continue
            frame=gpd.read_file(args.input_vector,layer=name)
            if args.source_crs!='LOCAL' and (frame.crs is None or not CRS.from_user_input(frame.crs).equals(CRS.from_user_input(args.source_crs))):
                raise ValueError('Input vector CRS differs from the control-point source CRS')
            frame=frame.copy();frame.geometry=calibrate_geometries(list(frame.geometry),report)
            frame=frame.set_crs(args.target_crs,allow_override=True)
            frame['FW_CALIBRATION_ID']=report['report_sha256'];frames.append((name,frame))
        if not frames:raise ValueError('No spatial layers in the supplied vector dataset')
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'calibration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    if frames:
        for name,frame in frames:frame.to_file(args.output/'calibrated_candidate.gpkg',layer=name,driver='GPKG')
        if file_hash(args.input_vector)!=report['source_sha256']:raise ValueError('Source vector changed during calibration')
    print(json.dumps(dict(status=report['status'],report=str(args.output/'calibration.json'),engineering_approval=False)))


if __name__=='__main__':main()
