"""Prepare aligned Google/Esri RGB sources and run bounded local ONNX inference.

CLI: python vision_sources.py prepare|infer|run request.json [Google|Esri] [BUILDING|ROAD]
Request supplies paths to Google jpg/tif/meta, local python and two model files.
No model download, training, upload, provider change, or zoom escalation occurs.
"""
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request

ORIGIN = 20037508.342789244
TILE_ENDPOINT = 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def progress(event, **details):
    print(json.dumps(dict(event=event, utc=utc(), **details), ensure_ascii=False), flush=True)


def google_bounds(metadata):
    # Original g63 metadata order, deliberately not GeoJSON bbox order.
    xmin, xmax, ymin, ymax = metadata['extent_3857']
    if xmin >= xmax or ymin >= ymax:
        raise ValueError('GOOGLE_EXTENT_XMIN_XMAX_YMIN_YMAX')
    return [xmin, ymin, xmax, ymax]


def tile_plan(bounds, zoom=18):
    if zoom != 18:
        raise ValueError('ESRI_NATIVE18_ONLY_NO_ZOOM_ESCALATION')
    xmin, ymin, xmax, ymax = bounds
    span = 2 * ORIGIN / 2 ** zoom
    # Floating point values reconstructed from the same tile lattice can be
    # within 1e-10 tile of an integer; snap those before floor/ceil.
    def exact(value):
        nearest = round(value)
        return nearest if abs(value - nearest) < 1e-8 else value
    left = math.floor(exact((xmin + ORIGIN) / span))
    right = math.ceil(exact((xmax + ORIGIN) / span)) - 1
    top = math.floor(exact((ORIGIN - ymax) / span))
    bottom = math.ceil(exact((ORIGIN - ymin) / span)) - 1
    tiles = [(x, y) for y in range(top, bottom + 1) for x in range(left, right + 1)]
    if not tiles or len(tiles) > 40:
        raise ValueError('ESRI_AOI_TILE_CAP:' + str(len(tiles)))
    return dict(zoom=zoom, span_m=span, pixel_size_m=span / 256, columns=right-left+1,
        rows=bottom-top+1, left=left, top=top, tiles=tiles,
        bounds=[left*span-ORIGIN, ORIGIN-(bottom+1)*span, (right+1)*span-ORIGIN, ORIGIN-top*span])


def cache_matches(contract, hashes, model_sha):
    return (contract.get('source_image_sha256') == hashes['jpeg_sha256']
        and contract.get('source_geotiff_sha256') == hashes['geotiff_sha256']
        and contract.get('source_metadata_sha256') == hashes['metadata_sha256']
        and contract.get('model_sha256') == model_sha
        and contract.get('source_crop') == [0, 0, *contract.get('source_size', [])])


def image_hashes(directory):
    directory = Path(directory)
    return dict(jpeg_sha256=sha(directory/'source_imagery.jpg'),
                geotiff_sha256=sha(directory/'source_imagery.tif'),
                metadata_sha256=sha(directory/'imagery-source.json'))


def verify_rgb(directory):
    import numpy as np
    import rasterio
    from PIL import Image
    directory = Path(directory)
    with rasterio.open(directory/'source_imagery.tif') as dataset:
        if dataset.crs.to_epsg() != 3857 or dataset.count != 3:
            raise ValueError('RGB_EPSG3857_REQUIRED')
        pixels = dataset.read().transpose(1, 2, 0)
        result = dict(bounds=list(dataset.bounds), crs='EPSG:3857', width=dataset.width,
            height=dataset.height, affine=list(dataset.transform)[:6],
            projected_pixel_size_m=[abs(dataset.transform.a), abs(dataset.transform.e)])
    jpeg = np.asarray(Image.open(directory/'source_imagery.jpg').convert('RGB'))
    if not np.array_equal(jpeg, pixels):
        raise ValueError('JPEG_GEOTIFF_PIXEL_MISMATCH')
    return dict(**result, **image_hashes(directory), jpeg_geotiff_pixels_identical=True)


def prepare_google(request):
    output = Path(request['output_directory'])/'Google/imagery'
    output.mkdir(parents=True, exist_ok=True)
    source = request['google_source']
    files = {'source_imagery.jpg': source['jpeg'], 'source_imagery.tif': source['geotiff'],
             'imagery-source.json': source['metadata']}
    for name, path in files.items():
        target = output/name
        if target.exists() and sha(target) != sha(path):
            raise ValueError('PRESERVE_EXISTING_SOURCE_CONFLICT:' + str(target))
        if not target.exists():
            shutil.copy2(path, target)
    actual = verify_rgb(output)
    expected = google_bounds(read(source['metadata']))
    if any(abs(a-b) > 1e-6 for a, b in zip(actual['bounds'], expected)):
        raise ValueError('GOOGLE_METADATA_VS_ACTUAL_TIF_EXTENT')
    metadata = dict(status='UPSTREAM_BYTES_REUSED', provider='Google', **actual,
        bounds_crs='EPSG:3857', upstream={name: dict(path=str(Path(path).resolve()), sha256=sha(path)) for name, path in files.items()},
        metadata_preserved_byte_for_byte=True, actual_analysis_jpeg_sha256=actual['jpeg_sha256'],
        actual_analysis_geotiff_sha256=actual['geotiff_sha256'], source_acquisition_date='UNKNOWN',
        true_sensor_resolution_unknown=True, ground_wall_verified=False, measured_height_m=None,
        access_permission_confirmed=False, construction_permission_confirmed=False,
        model_weights_bundled=False, commercial_redistribution_permission_confirmed=False,
        analysis_mosaic_jpeg_reencoded=False, jpeg_decode_is_geotiff_pixel_basis=True,
        original_sources_modified=False, model_work_scale_is_not_sensor_resolution=True)
    dump(output/'source-metadata.json', metadata)
    progress('google_prepared', bounds=actual['bounds'], pixel_size=actual['projected_pixel_size_m'])
    return metadata


def prepare_esri(request):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from PIL import Image
    root = Path(request['output_directory'])
    output = root/'Esri/imagery'
    output.mkdir(parents=True, exist_ok=True)
    if (output/'source-metadata.json').exists():
        metadata = read(output/'source-metadata.json')
        if verify_rgb(output)['jpeg_sha256'] == metadata['jpeg_sha256']:
            progress('esri_source_prepared_cache_verified')
            return metadata
        raise ValueError('ESRI_EXISTING_SOURCE_HASH_CONFLICT')
    if not (root/'Google/imagery/source_imagery.tif').exists():
        # A provider-specific prepare remains reusable on a clean destination.
        prepare_google(request)
    google = verify_rgb(root/'Google/imagery')
    plan = tile_plan(google['bounds'], 18)
    tiles_dir = output/'upstream_tiles'
    tiles_dir.mkdir(exist_ok=True)
    deadline = time.perf_counter() + 90.
    records = []

    def fetch(tile):
        x, y = tile
        url = TILE_ENDPOINT.format(z=18, x=x, y=y)
        path = tiles_dir/(str(x)+'-'+str(y)+'.jpg')
        started, start_utc = time.perf_counter(), utc()
        if path.exists():
            data = path.read_bytes()
            origin = 'DOWNLOADED_TILE_CACHE_REUSED'
        else:
            remaining = deadline-time.perf_counter()
            if remaining <= 0:
                raise TimeoutError('DOWNLOAD_TOTAL_90_SECONDS')
            req = urllib.request.Request(url, headers={'User-Agent': 'CAD2GIS-Research/1.0'})
            chunks = []
            with urllib.request.urlopen(req, timeout=min(12., remaining)) as response:
                if response.status != 200:
                    raise ValueError('TILE_HTTP_STATUS:' + str(response.status))
                while True:
                    if time.perf_counter() >= deadline:
                        raise TimeoutError('DOWNLOAD_TOTAL_90_SECONDS')
                    piece = response.read(65536)
                    if not piece:
                        break
                    chunks.append(piece)
            data = b''.join(chunks)
            origin = 'OFFICIAL_ESRI_TILE_DOWNLOADED'
        image = Image.open(io.BytesIO(data)).convert('RGB')
        if image.size != (256, 256):
            raise ValueError('ESRI_TILE_NOT_256_RGB:' + str(tile))
        if not path.exists():
            path.write_bytes(data)
        row = dict(x=x, y=y, z=18, url=url, path=str(path.resolve()), sha256=hashlib.sha256(data).hexdigest(),
            bytes=len(data), origin=origin, started_utc=start_utc, finished_utc=utc(),
            elapsed_seconds=time.perf_counter()-started)
        progress('tile_ready', x=x, y=y, origin=origin, bytes=len(data))
        return row, image

    mosaic = Image.new('RGB', (plan['columns']*256, plan['rows']*256))
    executor = ThreadPoolExecutor(max_workers=4)
    futures = [executor.submit(fetch, tile) for tile in plan['tiles']]
    try:
        for future in as_completed(futures, timeout=max(.1, deadline-time.perf_counter())):
            row, image = future.result()
            records.append(row)
            mosaic.paste(image, ((row['x']-plan['left'])*256, (row['y']-plan['top'])*256))
    finally:
        for future in futures:
            future.cancel()
        executor.shutdown(wait=True, cancel_futures=True)
    if len(records) != len(plan['tiles']):
        raise ValueError('ESRI_INCOMPLETE_AOI')
    dump(output/'tile-manifest.json', dict(plan=plan, tiles=sorted(records, key=lambda r:(r['y'], r['x'])),
        download_total_limit_seconds=90, request_limit_seconds=12, maximum_concurrency=4))
    # Native 18 here exactly matches the Google AOI: 4x6 complete tiles.
    # Fail closed rather than hide a crop, warp, resampling, or incomplete edge.
    if any(abs(a-b) > 1e-6 for a, b in zip(plan['bounds'], google['bounds'])):
        raise ValueError('NATIVE18_LATTICE_MUST_MATCH_GOOGLE_AOI:' + str(plan['bounds']))
    mosaic.save(output/'source_imagery.jpg', quality=95, subsampling=0)
    jpeg = np.asarray(Image.open(output/'source_imagery.jpg').convert('RGB'))
    affine = from_origin(plan['bounds'][0], plan['bounds'][3], plan['pixel_size_m'], plan['pixel_size_m'])
    with rasterio.open(output/'source_imagery.tif', 'w', driver='GTiff', count=3,
        height=jpeg.shape[0], width=jpeg.shape[1], dtype='uint8', crs='EPSG:3857', transform=affine,
        compress='deflate') as dataset:
        dataset.write(jpeg.transpose(2,0,1))
    metadata = dict(provider='Esri World Imagery', status='REFERENCE_ONLY', zoom=18,
        tile_endpoint=TILE_ENDPOINT, bounds=plan['bounds'], bounds_crs='EPSG:3857',
        common_extent_3857=google['bounds'], extent_3857=plan['bounds'],
        extent_3857_order='xmin,ymin,xmax,ymax', pixel_width=mosaic.width, pixel_height=mosaic.height,
        nominal_projected_pixel_spacing_m=plan['pixel_size_m'], source_jpeg_sha256=sha(output/'source_imagery.jpg'),
        source_geotiff_sha256=sha(output/'source_imagery.tif'), upstream_tile_manifest_sha256=sha(output/'tile-manifest.json'),
        captured_utc=utc(), source_acquisition_date='UNKNOWN', native_zoom=True, resampling_before_model=False,
        same_geographic_aoi_as_google=True, sensor_resolution_unknown=True,
        ground_wall_verified=False, height_m=None, access_permission_confirmed=False,
        construction_permission_confirmed=False, commercial_redistribution_permission_confirmed=False)
    dump(output/'imagery-source.json', metadata)
    actual = verify_rgb(output)
    metadata.update(actual)
    metadata.update(analysis_mosaic_jpeg_reencoded=True, analysis_mosaic_jpeg_quality=95,
        jpeg_decode_is_geotiff_pixel_basis=True, original_sources_modified=False,
        model_work_scale_is_not_sensor_resolution=True, upstream_georeference=plan,
        upstream_georeference_sha256=hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest(),
        upstream_image_sha256=[row['sha256'] for row in sorted(records, key=lambda row:(row['y'],row['x']))])
    dump(output/'source-metadata.json', metadata)
    progress('esri_prepared', tiles=len(records), source_size=[mosaic.width,mosaic.height],
             bounds=actual['bounds'], pixel_size=actual['projected_pixel_size_m'])
    return metadata


def append_timing(request, stage, started, started_utc, status, **details):
    path = Path(request['output_directory'])/'stage-timings.json'
    records = read(path) if path.exists() else []
    row = dict(stage=stage, status=status, started_utc=started_utc, finished_utc=utc(),
        elapsed_seconds=time.perf_counter()-started, clock='time.perf_counter', **details)
    records.append(row)
    dump(path, records)
    progress('stage_finished', **row)


def infer_one(request, provider, class_name):
    source = Path(request['output_directory'])/provider/'imagery'
    dest = Path(request['output_directory'])/provider/'results'/(class_name.lower()+'_full')
    model = request['models'][class_name]
    model_hash = sha(model['path'])
    if model_hash != model['sha256']:
        raise ValueError('MODEL_SHA256_MISMATCH:' + class_name)
    hashes = image_hashes(source)
    started, started_utc = time.perf_counter(), utc()
    if (dest/'candidate_contract.json').exists():
        existing = read(dest/'candidate_contract.json')
        if cache_matches(existing, hashes, model_hash):
            append_timing(request, provider+'_'+class_name, started, started_utc, 'EXISTING_OUTPUT_VERIFIED',
                inference_origin=existing.get('inference_origin', 'CACHE_REUSED'), new_inference_performed=False)
            return str((dest/'candidate_contract.json').resolve())
        raise ValueError('EXISTING_INFERENCE_INPUT_HASH_CONFLICT:' + str(dest))
    cache = request.get('google_cache', {}).get(class_name) if provider == 'Google' else None
    if cache:
        old = Path(cache)
        contract = read(old/'candidate_contract.json')
        if not cache_matches(contract, hashes, model_hash):
            raise ValueError('GOOGLE_CACHE_ACTUAL_SOURCE_HASH_MISMATCH:' + class_name)
        shutil.copytree(old, dest)
        # Keep original cache contract bytes intact. Reuse provenance belongs
        # beside it, never retrospectively rewritten as new model execution.
        dump(dest/'cache-reuse.json', dict(status='CACHE_REUSED', original_contract_path=str((old/'candidate_contract.json').resolve()),
            original_contract_sha256=sha(old/'candidate_contract.json'), copied_contract_sha256=sha(dest/'candidate_contract.json'),
            actual_input_hashes=hashes, model_sha256=model_hash, new_inference_performed=False,
            original_summary=read(old/'summary.json'), verified_utc=utc()))
        append_timing(request, provider+'_'+class_name, started, started_utc, 'CACHE_REUSED', new_inference_performed=False)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        command = [request['model_python'], '-B', str(Path(__file__).with_name('local_model_runner.py')),
            '--mode', 'full', '--source', str(source), '--output-directory', str(dest),
            '--model', model['path'], '--sha256', model_hash, '--class-name', class_name,
            '--target-gsd', str(.5 if class_name == 'BUILDING' else .21), '--threads', '4', '--budget-s', '285']
        progress('new_cpu_inference_starting', provider=provider, class_name=class_name,
            target_work_gsd_m=.5 if class_name=='BUILDING' else .21, hard_budget_seconds=300)
        status = 'FAILED'
        try:
            # The model itself emits tile progress. The orchestration process
            # enforces an independent hard wall even during a single ONNX call.
            proc = subprocess.Popen(command, env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1'))
            try:
                code = proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                proc.kill();proc.wait()
                raise TimeoutError('MODEL_HARD_300_SECONDS:' + provider+'_'+class_name)
            if code:
                raise ValueError('MODEL_PROCESS_FAILED:' + str(code))
            if not cache_matches(read(dest/'candidate_contract.json'), hashes, model_hash):
                raise ValueError('NEW_INFERENCE_SOURCE_HASH_CONTRACT')
            status = 'REAL_NEW_CPU_INFERENCE'
        finally:
            append_timing(request, provider+'_'+class_name, started, started_utc, status,
                new_inference_performed=True, hard_budget_seconds=300,
                target_work_gsd_m=.5 if class_name=='BUILDING' else .21)
    return str((dest/'candidate_contract.json').resolve())


def sources_array(request):
    sources = []
    for provider in ['Google', 'Esri']:
        root = Path(request['output_directory'])/provider
        building, road = root/'results/building_full/candidate_contract.json', root/'results/road_full/candidate_contract.json'
        if building.exists() and road.exists():
            sources.append(dict(provider=provider, image_path=str((root/'imagery/source_imagery.jpg').resolve()),
                image_metadata=str((root/'imagery/imagery-source.json').resolve()),
                source_metadata=str((root/'imagery/source-metadata.json').resolve()),
                building_contract=str(building.resolve()), road_contract=str(road.resolve())))
    dump(Path(request['output_directory'])/'sources.json', sources)
    return sources


def run_stage(request, provider):
    started, started_utc = time.perf_counter(), utc()
    status = 'FAILED'
    try:
        result = prepare_google(request) if provider=='Google' else prepare_esri(request)
        status = 'PASS'
        return result
    finally:
        append_timing(request, 'PREPARE_'+provider, started, started_utc, status, hard_budget_seconds=300)


def main():
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    phase, file = sys.argv[1:3]
    request = read(file)
    provider = sys.argv[3] if len(sys.argv)>3 else None
    class_name = sys.argv[4].upper() if len(sys.argv)>4 else None
    if phase == '_prepare_worker':
        run_stage(request, provider)
        return
    if phase not in {'prepare','infer','run'} or provider not in {None,'Google','Esri'} or class_name not in {None,'BUILDING','ROAD'}:
        raise ValueError('CLI_PHASE_PROVIDER_OR_CLASS')
    providers = [provider] if provider else ['Google','Esri']
    for item in providers:
        if phase in {'prepare','run'}:
            proc = subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'_prepare_worker',str(Path(file).resolve()),item],
                env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONDONTWRITEBYTECODE='1'))
            try:
                code=proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                proc.kill();proc.wait();raise TimeoutError('PREPARE_HARD_300_SECONDS:'+item)
            if code:
                raise ValueError('PREPARE_FAILED:'+item)
        if phase in {'infer','run'}:
            for name in ([class_name] if class_name else ['BUILDING','ROAD']):
                infer_one(request,item,name)
    progress('sources_ready', sources=sources_array(request))


if __name__ == '__main__':
    main()
