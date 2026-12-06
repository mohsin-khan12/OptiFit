"""End-to-end fixtures: the real website (built React pages + FastAPI) on a test database.

One server per test session runs in a background thread on a free port. It
uses the small test catalogue from ``tests/conftest.py``, the offline hashing
encoder and word-list sentiment, two drawn front photos so Compare has
silhouettes, and a fake Claude client so the price check needs no network.
Every test gets a fresh browser context, so favourites (a cookie) and the
compare list (localStorage) start empty.
"""

from __future__ import annotations

import socket
import threading
import time
from types import SimpleNamespace as NS

import pytest

from optifit.data.load_raw import PROJECT_ROOT
from tests.conftest import make_db, make_images

DIST = PROJECT_ROOT / "frontend" / "dist"


class FakePrices:
    """Stands in for the Anthropic client: every lookup gets the same canned search and report."""

    def __init__(self):
        from tests.test_pricecheck import REPORT, SEARCH

        self.calls = 0
        self._reply = NS(stop_reason="tool_use", content=[SEARCH, REPORT])
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        return self._reply


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def site(tmp_path_factory):
    if not (DIST / "index.html").exists():
        pytest.skip("frontend not built: run `cd frontend && npm run build`")
    import uvicorn

    from optifit.api.app import create_app
    from optifit.data.silhouettes import build_silhouettes
    from optifit.insights import LexiconSentiment
    from optifit.search.encoders import HashingEncoder
    from tests.test_silhouettes import draw_front

    root = tmp_path_factory.mktemp("site")
    db = make_db(root / "e2e.db")
    images = make_images(root / "Images")
    for pid, brand, model in [(1, "Oakley", "OX8156"), (5, "Tom Ford", "FT5401")]:
        draw_front(images / brand / f"{model}-{pid}-1.png")
    build_silhouettes(db, images, workers=1)

    prices = FakePrices()
    app = create_app(db_path=db, images_dir=images, encoder=HashingEncoder(),
                     sentiment=LexiconSentiment(), summary_client=None, price_client=prices,
                     static_dir=DIST, thumbs_dir=root / "thumbs", secret_key="e2e")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    else:
        pytest.fail("test server did not start")
    yield NS(url=f"http://127.0.0.1:{port}", db=db, prices=prices)
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="session")
def base_url(site):
    """pytest-playwright opens relative URLs (page.goto("/frames")) against this."""
    return site.url


@pytest.fixture
def browser_context_args(browser_context_args):
    return {**browser_context_args, "viewport": {"width": 1280, "height": 900}}


@pytest.fixture
def logged_out():
    """Marks a test that starts at the login screen (see the autouse fixture below)."""
    return True


@pytest.fixture(autouse=True)
def _logged_in(request, site):
    """The whole site needs a login: most tests start logged in as the demo user."""
    if "logged_out" in request.fixturenames or "page" not in request.fixturenames:
        return
    page = request.getfixturevalue("page")
    r = page.request.post(f"{site.url}/api/auth/login", data={"username": "demo", "password": "demo"})
    assert r.ok, r.text()
