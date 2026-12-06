"""Price check with a recorded (fake) Claude API client: no network, no API key."""

from types import SimpleNamespace as NS

import pytest

from optifit.pricecheck import PriceChecker, clean_results

HOLBROOK = {"id": 1, "brand": "Oakley", "model": "OX8156", "name": "Holbrook",
            "colour": "Satin Black", "lens_width": 55.0, "bridge": 18.0}

SEARCH = NS(type="web_search_tool_result", content=[
    NS(type="web_search_result", url="https://dubaioptical.com/products/oakley-ox8156-satin-black",
       title="Oakley Holbrook OX8156"),
    NS(type="web_search_result", url="https://www.magrabi.com/ae-en/eyeglasses/oakley-holbrook-p-1",
       title="Oakley Holbrook"),
])
REPORT = NS(type="tool_use", name="report_prices", id="toolu_1", input={"results": [
    {"retailer": "Dubai Optical", "found": True, "price_aed": 690,
     "product_url": "https://dubaioptical.com/products/oakley-ox8156-satin-black",
     "matched_model": "OX8156", "matched_colour": "Satin Black", "confidence": "high", "note": None},
    {"retailer": "Magrabi", "found": True, "price_aed": 735.0,
     "product_url": "https://www.magrabi.com/ae-en/eyeglasses/oakley-holbrook-p-1",
     "matched_model": "OX 8156", "matched_colour": "Polished Clear", "confidence": "medium",
     "note": "Only the clear colour is listed."},
    {"retailer": "Yateem Optician", "found": False, "price_aed": None, "product_url": None,
     "matched_model": None, "matched_colour": None, "confidence": "high", "note": None},
]})


class FakeClient:
    """Replays a list of responses and records the requests."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def reply(*content, stop="tool_use"):
    return NS(stop_reason=stop, content=list(content))


def test_lookup_parses_and_checks_results(tmp_path):
    fake = FakeClient([reply(SEARCH, REPORT)])
    checker = PriceChecker(tmp_path / "p.db", client=fake)
    out = checker.check(HOLBROOK)
    by = {r["retailer"]: r for r in out["results"]}
    assert by["Dubai Optical"]["status"] == "found" and by["Dubai Optical"]["price_aed"] == 690.0
    assert by["Dubai Optical"]["confidence"] == "high"
    assert by["Magrabi"]["status"] == "found"  # "OX 8156" is the same model
    assert by["Yateem Optician"]["status"] == "not_found"
    assert out["source"] == "web search" and out["cached"] is False and "checked_at" in out
    # the request: web search limited to the three shops, the strict report tool, a current model
    call = fake.calls[0]
    tools = {t["name"]: t for t in call["tools"]}
    assert tools["web_search"]["type"] == "web_search_20260209"
    assert set(tools["web_search"]["allowed_domains"]) == {"yateem.com", "magrabi.com",
                                                            "dubaioptical.com"}
    assert tools["report_prices"]["strict"] is True
    assert call["model"] == "claude-opus-5-5" and "OX8156" in call["messages"][0]["content"]


def test_results_are_cached(tmp_path):
    fake = FakeClient([reply(SEARCH, REPORT)])
    checker = PriceChecker(tmp_path / "p.db", client=fake)
    checker.check(HOLBROOK)
    again = checker.check(HOLBROOK)  # no second response queued: must come from the cache
    assert again["cached"] is True and len(fake.calls) == 1
    expired = PriceChecker(tmp_path / "p.db", client=FakeClient([reply(SEARCH, REPORT)]),
                           cache_hours=0)
    assert expired.check(HOLBROOK)["cached"] is False


def test_untrusted_answers_are_downgraded():
    raw = [
        {"retailer": "Dubai Optical", "found": True, "price_aed": 500,
         "product_url": "https://evil.example.com/oakley", "matched_model": "OX8156",
         "matched_colour": None, "confidence": "high", "note": None},
        {"retailer": "Magrabi", "found": True, "price_aed": 400,
         "product_url": "https://www.magrabi.com/ae-en/x", "matched_model": "OX8164",
         "matched_colour": None, "confidence": "high", "note": None},
        {"retailer": "Yateem Optician", "found": True, "price_aed": -5,
         "product_url": "https://yateem.com/ae-en/p", "matched_model": "OX8156",
         "matched_colour": None, "confidence": "high", "note": None},
    ]
    by = {r["retailer"]: r for r in clean_results(HOLBROOK, raw, {"https://dubaioptical.com/x"})}
    assert by["Dubai Optical"]["product_url"] is None and by["Dubai Optical"]["confidence"] == "low"
    assert by["Magrabi"]["status"] == "different_model"
    assert by["Magrabi"]["confidence"] == "low"  # link not among the search results
    assert by["Yateem Optician"]["status"] == "not_found"  # a negative price is ignored


def test_pause_turn_is_resumed(tmp_path):
    fake = FakeClient([reply(SEARCH, stop="pause_turn"), reply(REPORT)])
    out = PriceChecker(tmp_path / "p.db", client=fake).check(HOLBROOK)
    assert len(fake.calls) == 2
    second = fake.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant"]
    assert {r["retailer"]: r["status"] for r in out["results"]}["Dubai Optical"] == "found"


@pytest.mark.parametrize("response, message", [
    (RuntimeError("network down"), "Couldn't check"),
    (reply(NS(type="text", text="Sorry"), stop="end_turn"), "No result"),
    (reply(stop="refusal"), "declined"),
])
def test_failures_show_couldnt_check(tmp_path, response, message):
    out = PriceChecker(tmp_path / "p.db", client=FakeClient([response])).check(HOLBROOK)
    assert message in out["error"]
    assert {r["status"] for r in out["results"]} == {"error"}
    assert len(out["results"]) == 3


def test_without_api_key_it_says_how_to_set_up(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("optifit.pricecheck.load_api_key", lambda: None)
    checker = PriceChecker(tmp_path / "p.db")
    assert checker.configured is False
    assert "ANTHROPIC_API_KEY" in checker.check(HOLBROOK)["error"]


def test_price_check_endpoint(db, images, tmp_path):
    from fastapi.testclient import TestClient

    from optifit.api.app import create_app
    from optifit.search.encoders import HashingEncoder
    from tests.conftest import log_in

    fake = FakeClient([reply(SEARCH, REPORT), reply(SEARCH, REPORT)])
    app = create_app(db_path=db, images_dir=images, encoder=HashingEncoder(), price_client=fake,
                     static_dir=tmp_path / "no-dist", thumbs_dir=tmp_path / "thumbs")
    with TestClient(app) as c:
        log_in(c)
        assert c.post("/api/favorites/price-check").json()["items"] == []  # nothing saved yet
        c.put("/api/favorites/1")
        c.put("/api/favorites/5")
        body = c.post("/api/favorites/price-check").json()
        assert body["configured"] is True
        assert body["retailers"] == ["Yateem Optician", "Magrabi", "Dubai Optical"]
        assert [i["product_id"] for i in body["items"]] == [1, 5]
        assert body["items"][0]["product"]["brand"] == "Oakley"
        assert len(fake.calls) == 2  # one request per saved frame
        cached = c.post("/api/favorites/price-check").json()
        assert all(i["cached"] for i in cached["items"]) and len(fake.calls) == 2


def test_error_message_shows_the_api_reason():
    from optifit.pricecheck import error_message

    class BadRequestError(Exception):
        body = {"type": "error", "error": {"type": "invalid_request_error",
                                           "message": "Your credit balance is too low."}}

    assert error_message(BadRequestError()) == "Your credit balance is too low. (BadRequestError)"
    assert error_message(TimeoutError()) == "TimeoutError"
