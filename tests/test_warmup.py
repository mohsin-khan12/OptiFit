"""The start-up stand-in: answers at once, then hands over to the real app."""

from __future__ import annotations

import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from optifit.api.warmup import Warmup


def _real_app():
    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return app


def test_warmup_answers_while_loading_then_hands_over():
    go = threading.Event()

    def factory():
        go.wait(5)
        return _real_app()

    warm = Warmup(factory, exit_on_error=False)
    with TestClient(warm) as c:
        r = c.get("/api/health")
        assert r.status_code == 200 and r.json()["status"] == "starting"
        r = c.get("/api/products")
        assert r.status_code == 503 and r.headers["retry-after"] == "5"
        r = c.get("/frames/1")
        assert r.status_code == 503 and "waking up" in r.text
        go.set()
        for _ in range(100):
            if warm.app is not None:
                break
            time.sleep(0.02)
        assert c.get("/api/health").json() == {"status": "ok"}
