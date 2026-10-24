"""Drain an idle desktop API before the launcher replaces its Python process."""
import threading

from starlette.responses import JSONResponse


class BackendLifecycle:
    def __init__(self):
        self.lock = threading.Lock()
        self.active_requests = 0
        self.draining = False

    def enter(self):
        with self.lock:
            if self.draining:
                return False
            self.active_requests += 1
            return True

    def leave(self):
        with self.lock:
            self.active_requests -= 1

    def drain_if_idle(self, active_jobs):
        with self.lock:
            jobs = active_jobs()
            if self.active_requests or jobs:
                return False
            self.draining = True
            return True


class LifecycleMiddleware:
    def __init__(self, app, state):
        self.app = app
        self.state = state

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['path'] in {'/health', '/runtime/prepare-restart'}:
            return await self.app(scope, receive, send)
        if not self.state.enter():
            return await JSONResponse(
                {'detail': 'Backend is restarting; retry shortly.'},
                status_code=503, headers={'Retry-After': '2'},
            )(scope, receive, send)
        try:
            # Track uploads, responses and streaming downloads to completion.
            await self.app(scope, receive, send)
        finally:
            self.state.leave()
