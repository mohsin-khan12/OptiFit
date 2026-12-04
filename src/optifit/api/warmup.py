"""Answer at once while the real app loads in the background.

A host such as Render's free plan wakes a sleeping service on the first
visit, and until the port is open the visitor gets an error page. ``Warmup``
opens the port straight away: until ``create_app`` has finished (data
download, search model, index), pages get a short "starting up" page that
reloads itself, the API gets 503 with ``Retry-After``, and ``/api/health``
says ``starting`` (status 200, so the host does not restart a container that
is simply still loading). Then every request goes to the real app.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="5"><title>OptiFit is starting</title>
<style>body{font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;
margin:0;color:#222;background:#fafaf8}main{text-align:center;max-width:28rem;padding:1rem}
.dot{display:inline-block;width:.6rem;height:.6rem;margin:0 .2rem;border-radius:50%;
background:#222;animation:b 1.2s infinite}.dot:nth-child(2){animation-delay:.2s}
.dot:nth-child(3){animation-delay:.4s}@keyframes b{50%{opacity:.2}}</style></head>
<body><main><h1>OptiFit</h1><p>The site is waking up. This takes about a minute
after a quiet spell; the page reloads by itself.</p><p><span class="dot"></span>
<span class="dot"></span><span class="dot"></span></p></main></body></html>"""


class Warmup:
    """An ASGI app that stands in for ``factory()`` until it has been built."""

    def __init__(self, factory: Callable, exit_on_error: bool = True) -> None:
        self.app = None
        self.started = time.monotonic()
        self._factory, self._exit_on_error = factory, exit_on_error
        threading.Thread(target=self._build, daemon=True, name="optifit-load").start()

    def _build(self) -> None:
        try:
            self.app = self._factory()
            log.info("OptiFit is ready (%.0f s).", time.monotonic() - self.started)
        except Exception:
            log.exception("OptiFit could not start.")
            if self._exit_on_error:
                os._exit(1)  # let the host restart the container
            raise

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":  # the real app has no start-up hooks
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if self.app is not None:
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return
        path = scope.get("path", "")
        waited = round(time.monotonic() - self.started)
        if path == "/api/health":
            status, ctype = 200, "application/json"
            body = json.dumps({"status": "starting", "seconds": waited}).encode()
        elif path.startswith("/api/"):
            status, ctype = 503, "application/json"
            body = json.dumps({"detail": "OptiFit is starting, try again shortly."}).encode()
        else:
            status, ctype, body = 503, "text/html; charset=utf-8", PAGE.encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", ctype.encode()), (b"retry-after", b"5"),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})
