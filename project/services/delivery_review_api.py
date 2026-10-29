"""HTTP adapter for the shared delivery review workspace."""
from pathlib import Path
import tempfile
import zipfile

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from cad2gis.delivery_review import DeliveryReview, DeliveryReviewError, safe_path


def create_delivery_review_router(output_root, project_root, job_resolver=None, registered_deliveries=None):
    service=DeliveryReview(output_root,project_root,job_resolver,registered_deliveries)
    router=APIRouter(prefix='/delivery-review',tags=['Delivery review'])
    static=Path(__file__).resolve().parents[1]/'cad2gis/static/delivery_review'
    leaflet=static.parent/'leaflet'

    def call(method,*args,**kwargs):
        try:
            return method(*args,**kwargs)
        except DeliveryReviewError as exc:
            raise HTTPException(exc.status,str(exc)) from exc
        except (ValueError,KeyError,TypeError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @router.get('/catalog')
    def catalog():
        return call(service.catalog)

    @router.get('/assets/{name:path}')
    def asset(name):
        root=leaflet if name.startswith('leaflet/') or name in {'leaflet.css','leaflet.js'} else static
        relative=name[len('leaflet/'):] if name.startswith('leaflet/') else name
        media_type='application/javascript' if Path(relative).suffix.lower() in {'.mjs','.js'} else 'text/css' if Path(relative).suffix.lower()=='.css' else None
        return FileResponse(call(safe_path,root,relative),media_type=media_type,headers={'Cache-Control':'no-cache'})

    @router.get('/{kind}/{identifier}/ui')
    def ui(kind,identifier):
        call(service.load,kind,identifier)
        return FileResponse(call(safe_path,static,'workspace.html'),headers={'Cache-Control':'no-store'})

    @router.get('/{kind}/{identifier}')
    @router.get('/{kind}/{identifier}/',include_in_schema=False)
    def metadata(kind,identifier):
        return call(service.metadata,kind,identifier)

    @router.get('/{kind}/{identifier}/business')
    def business(kind,identifier):
        return call(service.business,kind,identifier)

    @router.get('/{kind}/{identifier}/source')
    def source(kind,identifier,layout:str='Model',bbox:str|None=None,q:str='',offset:int=0,limit:int=1000,
               occurrence_ids:str='',handles:str=''):
        return call(service.source,kind,identifier,layout=layout,bbox=bbox,q=q,offset=offset,limit=limit,
                    occurrence_ids=[v for v in occurrence_ids.split(',') if v],handles=[v for v in handles.split(',') if v])

    @router.get('/{kind}/{identifier}/state')
    def state(kind,identifier):
        return call(service.state,kind,identifier)

    @router.get('/{kind}/{identifier}/handover')
    def handover(kind,identifier):
        return call(service.handover,kind,identifier)

    @router.post('/{kind}/{identifier}/adopt')
    def adopt(kind,identifier,payload:dict=Body(...)):
        return call(service.adopt,kind,identifier,payload)

    @router.put('/{kind}/{identifier}/state')
    def save_state(kind,identifier,payload:dict=Body(...)):
        return call(service.save_state,kind,identifier,payload)

    @router.post('/{kind}/{identifier}/fit')
    def fit(kind,identifier,payload:dict=Body(...)):
        return call(service.fit,kind,identifier,payload)

    @router.post('/{kind}/{identifier}/preview')
    def preview(kind,identifier,payload:dict=Body(...)):
        return call(service.preview,kind,identifier,payload)

    @router.post('/{kind}/{identifier}/apply')
    def apply(kind,identifier,payload:dict=Body(...)):
        return call(service.apply,kind,identifier,payload)

    @router.post('/{kind}/{identifier}/point')
    def point(kind,identifier,payload:dict=Body(...)):
        return call(service.point,kind,identifier,payload)

    @router.get('/{kind}/{identifier}/files/{path:path}')
    def file(kind,identifier,path):
        target=call(service.file,kind,identifier,path)
        if not target.is_file():
            raise HTTPException(404,'Artifact is not a file')
        return FileResponse(target,filename=target.name,content_disposition_type='inline' if target.suffix.lower() in {'.html','.svg','.png','.jpg','.pdf'} else 'attachment')

    @router.get('/{kind}/{identifier}/selected/bundle')
    def selected_bundle(kind,identifier):
        return export_bundle(call(service.selected,kind,identifier))

    @router.get('/{kind}/{identifier}/bundle')
    def bundle(kind,identifier):
        return export_bundle(call(service.load,kind,identifier))

    def export_bundle(context):
        identifier=context['id']
        with tempfile.NamedTemporaryFile(suffix='.zip',delete=False) as stream:
            path=Path(stream.name)
        try:
            with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as archive:
                for item in sorted(context['root'].rglob('*')):
                    if item.is_file() and item.suffix.lower()!='.zip':
                        safe=call(safe_path,context['root'],item.relative_to(context['root']))
                        archive.write(safe,item.relative_to(context['root']))
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return FileResponse(path,filename='FiberWeave-'+identifier+'.zip',background=BackgroundTask(path.unlink,missing_ok=True))

    return router
