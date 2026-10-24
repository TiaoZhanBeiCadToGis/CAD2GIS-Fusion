"""Read-only gallery endpoints plus a guarded, explicit local desktop launch."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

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
def list_gallery(request: Request):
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
    path = gallery.package_path(_item(identifier))
    if not path.is_file():
        raise HTTPException(404, "The complete project package is missing")
    return FileResponse(path, filename=f"{identifier}.zip", media_type="application/zip")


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
