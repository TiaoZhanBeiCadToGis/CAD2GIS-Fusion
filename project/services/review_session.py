"""Serve one explicitly opened local QGIS package using the shared review API."""
from __future__ import annotations

import argparse
import json
from contextlib import asynccontextmanager
from pathlib import Path
import socket

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
import uvicorn

from cad2gis.delivery_review import DeliveryReview, atomic_json
from services.delivery_review_api import create_delivery_review_router


def create_app(delivery, workspace, ready=None, url=None):
    delivery, workspace = Path(delivery).resolve(), Path(workspace).resolve()
    project = Path(__file__).resolve().parents[1]
    registered = {'current': delivery}
    service = DeliveryReview(workspace, project, registered_deliveries=registered)
    bound = service.load('package', 'current')

    @asynccontextmanager
    async def lifespan(app):
        if ready:
            atomic_json(ready, dict(url=url, source_sha256=bound['source_sha256'], delivery=str(delivery)))
        yield

    app = FastAPI(title='FiberWeave delivery session', lifespan=lifespan)
    app.include_router(create_delivery_review_router(workspace, project, registered_deliveries=registered))
    @app.get('/', include_in_schema=False)
    def home():
        return RedirectResponse('/delivery-review/package/current/ui')
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delivery', type=Path, required=True)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--ready', type=Path, required=True)
    args = parser.parse_args()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
        url = f'http://127.0.0.1:{listener.getsockname()[1]}/delivery-review/package/current/ui'
        app = create_app(args.delivery, args.workspace, args.ready, url)
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning', access_log=False))
        server.run(sockets=[listener])


if __name__ == '__main__':
    main()
