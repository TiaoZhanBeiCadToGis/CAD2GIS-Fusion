"""Read-only gallery endpoints plus a guarded, explicit local desktop launch."""
import tempfile
import zipfile
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from cad2gis import deliverable_gallery as gallery

router = APIRouter(prefix="/gallery", tags=["QGIS gallery"])


def _item(identifier: str) -> dict:
    try:
        return gallery.find_item(identifier)
    except KeyError:
        raise HTTPException(404, "Unknown gallery project") from None
    except (ValueError, OSError):
        raise HTTPException(503, "The gallery catalog is unavailable") from None


@router.get("")
def list_gallery(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        catalog = gallery.load_catalog()
        return {"schema_version": catalog["schema_version"],
                "generated_at": catalog.get("generated_at"),
                "items": [gallery.public_item(item) for item in catalog["items"]],
                "desktop": gallery.desktop_capability(gallery.local_browser_request(request))}
    except (ValueError, OSError):
        raise HTTPException(503, "The gallery catalog is unavailable") from None


@router.get("/{identifier}")
def get_gallery_item(identifier: str):
    return gallery.public_item(_item(identifier))


@router.get("/{identifier}/download")
def download_gallery_project(identifier: str):
    item = _item(identifier)
    if item.get('corpus_id'):
        root = gallery.project_path(item).parent
        with tempfile.NamedTemporaryFile(suffix='.zip', delete=False) as stream:
            path = Path(stream.name)
        try:
            with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
                for source in sorted(root.rglob('*')):
                    if source.is_file():
                        if not source.resolve().is_relative_to(root.resolve()) or source.is_symlink():
                            raise ValueError('Delivery contains an external link')
                        archive.write(source, item['id'] + '/' + source.relative_to(root).as_posix())
            return FileResponse(path, filename=f'{identifier}.zip', media_type='application/zip',
                                background=BackgroundTask(path.unlink, missing_ok=True))
        except Exception:
            path.unlink(missing_ok=True)
            raise
    path = gallery.package_path(item)
    if not path.is_file():
        raise HTTPException(404, "The complete project package is missing")
    return FileResponse(path, filename=f"{identifier}.zip", media_type="application/zip")


@router.get('/{identifier}/preview')
def gallery_preview(identifier: str):
    item = _item(identifier)
    if not item.get('corpus_id'):
        raise HTTPException(404, 'No live delivery preview')
    return FileResponse(gallery.project_path(item).parent / 'qgis-preview.png',
                        media_type='image/png', headers={'Cache-Control': 'no-cache'})


@router.post("/{identifier}/open", status_code=202)
def open_gallery_project(identifier: str, request: Request):
    if (not gallery.local_browser_request(request)
            or request.headers.get("x-fiberweave-action") != "open-qgis"):
        raise HTTPException(403, "QGIS can only be launched by an explicit action from the local FiberWeave website")
    item = _item(identifier)
    try:
        gallery.launch_project(item)
    except FileNotFoundError as error:
        raise HTTPException(404, str(error)) from None
    except (RuntimeError, OSError) as error:
        raise HTTPException(503, str(error)) from None
    return {"id": identifier, "status": "launch_requested", "message": "QGIS launch requested. Check the QGIS window."}
