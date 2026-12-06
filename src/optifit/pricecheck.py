"""Price check: current AED prices of a frame at three UAE optical retailers.

The shops are not scraped. For each frame one Claude API request runs
Anthropic's server-side web search, restricted to the three retailers'
domains, and Claude reports what it found by calling the ``report_prices``
tool (a strict JSON schema). The answer is then checked in code:

* the product link must be on that retailer's own domain and must be one of
  the pages the web search actually returned, otherwise confidence drops to
  "low";
* the model number Claude matched must equal the frame's model number
  (ignoring spaces, dashes and case), otherwise the result is marked as a
  different model;
* prices must be positive numbers in AED.

Results are cached in the ``price_checks`` table for ``CACHE_HOURS`` so
pressing the button again is free. The API key comes from the
``ANTHROPIC_API_KEY`` environment variable or a ``.env`` file in the project
root (never committed).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from optifit.data.load_raw import PROJECT_ROOT
from optifit.search.query import normalise_model

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
RETAILERS = {  # name shown on the site -> domain searched
    "Yateem Optician": "yateem.com",
    "Magrabi": "magrabi.com",
    "Dubai Optical": "dubaioptical.com",
}
CACHE_HOURS = 4
TIMEOUT_SECONDS = 120
MAX_SEARCHES = 6
MAX_CONTINUATIONS = 3
CONFIDENCE = ("high", "medium", "low")

SCHEMA = """
CREATE TABLE IF NOT EXISTS price_checks (
    product_id INTEGER PRIMARY KEY,
    result TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
"""

REPORT_TOOL = {
    "name": "report_prices",
    "description": "Report the price found at each retailer. Call it exactly once, at the end, "
                   "with one entry per retailer.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "retailer": {"type": "string", "enum": list(RETAILERS)},
                        "found": {"type": "boolean"},
                        "price_aed": {"type": ["number", "null"]},
                        "product_url": {"type": ["string", "null"]},
                        "matched_model": {"type": ["string", "null"]},
                        "matched_colour": {"type": ["string", "null"]},
                        "confidence": {"type": "string", "enum": list(CONFIDENCE)},
                        "note": {"type": ["string", "null"]},
                    },
                    "required": ["retailer", "found", "price_aed", "product_url", "matched_model",
                                 "matched_colour", "confidence", "note"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["results"],
        "additionalProperties": False,
    },
}

SYSTEM = (
    "You look up current retail prices of optical frames at three UAE retailers: "
    + ", ".join(f"{n} ({d})" for n, d in RETAILERS.items())
    + ". Use web search to find the product page of the exact frame at each retailer. "
    "A match needs the same brand and model number; prefer the same colour, and say in the note "
    "when only another colour or size is listed. Report the price in AED as shown on the "
    "retailer's page (frame price, VAT included, before any lenses). Only report a price you saw "
    "in the search results for that retailer's own page. If a retailer does not list the model, "
    "set found to false and leave price and link empty. When you are done, call report_prices "
    "once with exactly one entry for each of the three retailers."
)


def load_api_key() -> str | None:
    """ANTHROPIC_API_KEY from the environment, else from PROJECT_ROOT/.env."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key.strip()
    env = PROJECT_ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
                return value.strip().strip('"').strip("'")
    return None


def default_client():
    """An Anthropic client, or None when no API key is configured."""
    key = load_api_key()
    if not key:
        return None
    import anthropic

    return anthropic.Anthropic(api_key=key, timeout=TIMEOUT_SECONDS, max_retries=1)


def frame_query(f: dict) -> str:
    parts = [f"Brand: {f['brand']}", f"Model number: {f.get('model') or 'not known'}",
             f"Name: {f.get('name') or ''}", f"Colour: {f.get('colour') or 'any'}"]
    if f.get("lens_width"):
        parts.append(f"Size: {f['lens_width']:g}-{(f.get('bridge') or 0):g} (lens-bridge, mm)")
    return ("Find the current price of this optical frame (eyeglasses, not sunglasses) at each "
            "retailer.\n" + "\n".join(parts))


def _domain_ok(url: str | None, domain: str) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def _block(b, key):
    return b.get(key) if isinstance(b, dict) else getattr(b, key, None)


def _search_urls(content) -> set[str]:
    """Every URL the web search returned in this response."""
    urls = set()
    for b in content:
        if _block(b, "type") == "web_search_tool_result":
            results = _block(b, "content")
            if isinstance(results, list):  # an error result is a single object
                for r in results:
                    if _block(r, "url"):
                        urls.add(_block(r, "url").rstrip("/"))
    return urls


def _report(content) -> list[dict] | None:
    for b in content:
        if _block(b, "type") == "tool_use" and _block(b, "name") == "report_prices":
            data = _block(b, "input")
            if isinstance(data, str):
                data = json.loads(data)
            return data.get("results") if isinstance(data, dict) else None
    return None


def clean_results(frame: dict, raw: list[dict] | None, seen_urls: set[str]) -> list[dict]:
    """One checked entry per retailer, whatever Claude returned."""
    by_name = {r.get("retailer"): r for r in (raw or []) if isinstance(r, dict)}
    want_model = normalise_model(frame.get("model") or "")
    out = []
    for name, domain in RETAILERS.items():
        r = by_name.get(name)
        entry = {"retailer": name, "domain": domain, "status": "not_found", "price_aed": None,
                 "product_url": None, "matched_model": None, "matched_colour": None,
                 "confidence": None, "note": None}
        if r is None:
            entry["note"] = "No answer for this shop."
            out.append(entry)
            continue
        entry.update(matched_model=r.get("matched_model"), matched_colour=r.get("matched_colour"),
                     note=r.get("note"))
        price, url = r.get("price_aed"), r.get("product_url")
        confidence = r.get("confidence") if r.get("confidence") in CONFIDENCE else "low"
        if r.get("found") and isinstance(price, (int, float)) and price > 0:
            if not _domain_ok(url, domain):
                url, confidence = None, "low"
                entry["note"] = (entry["note"] or "") + " Link was not on the shop's site."
            elif seen_urls and url.rstrip("/") not in seen_urls:
                confidence = "low"
            got = normalise_model(r.get("matched_model") or "")
            if want_model and got and want_model not in got and got not in want_model:
                entry["status"] = "different_model"
            else:
                entry["status"] = "found"
            entry.update(price_aed=round(float(price), 2), product_url=url, confidence=confidence)
        elif _domain_ok(url, domain):
            entry["product_url"] = url  # e.g. listed but no price shown
        entry["note"] = entry["note"].strip() if entry["note"] else None
        out.append(entry)
    return out


def error_message(e: Exception) -> str:
    """The API's own words for a failed request (e.g. "credit balance is too low"), never a key."""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        msg = err.get("message") if isinstance(err, dict) else None
        if msg:
            return f"{msg} ({type(e).__name__})"
    return type(e).__name__


class PriceChecker:
    def __init__(self, db_path: Path, client=None, model: str = MODEL,
                 cache_hours: float = CACHE_HOURS):
        self.db_path = Path(db_path)
        self.client = client if client is not None else default_client()
        self.model = model
        self.cache = timedelta(hours=cache_hours)
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(SCHEMA)
        conn.close()

    @property
    def configured(self) -> bool:
        return self.client is not None

    # ------------------------------------------------------------------
    # Step 1. The cache (one row per frame)
    # ------------------------------------------------------------------
    def _cached(self, product_id: int) -> dict | None:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT result, checked_at FROM price_checks WHERE product_id = ?",
                               (product_id,)).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        if datetime.now(timezone.utc) - datetime.fromisoformat(row[1]) > self.cache:
            return None
        return {**json.loads(row[0]), "cached": True}

    def _store(self, product_id: int, result: dict) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("INSERT OR REPLACE INTO price_checks VALUES (?, ?, ?)",
                         (product_id, json.dumps(result), result["checked_at"]))
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Step 2. Ask Claude, then check its answer
    # ------------------------------------------------------------------
    def _ask(self, frame: dict):
        """Run the web-search request, resuming if the server pauses the turn."""
        messages = [{"role": "user", "content": frame_query(frame)}]
        content: list = []
        for _ in range(MAX_CONTINUATIONS + 1):
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "medium"},
                system=SYSTEM,
                tools=[
                    # no user_location: web search rejects the country code AE, and the
                    # allowed domains already keep the search on the UAE retailers
                    {"type": "web_search_20260209", "name": "web_search", "max_uses": MAX_SEARCHES,
                     "allowed_domains": list(RETAILERS.values())},
                    REPORT_TOOL,
                ],
                messages=messages,
            )
            content += list(response.content)
            if response.stop_reason != "pause_turn":
                return response.stop_reason, content
            # resume: send the turn so far back unchanged, with no extra user message
            messages = messages[:1] + [{"role": "assistant", "content": list(content)}]
        return "pause_turn", content

    def check(self, frame: dict, refresh: bool = False) -> dict:
        if not refresh:
            cached = self._cached(frame["id"])
            if cached:
                return cached
        checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        base = {"product_id": frame["id"], "checked_at": checked_at, "source": "web search",
                "model": self.model, "cached": False}
        if not self.configured:
            return {**base, "error": "Price check is not set up: add ANTHROPIC_API_KEY to .env.",
                    "results": clean_results(frame, None, set())}
        try:
            stop, content = self._ask(frame)
        except Exception as e:  # network, rate limit, auth: show "couldn't check" for this frame
            log.warning("Price check failed for %s: %s", frame["id"], e)
            return {**base, "error": f"Couldn't check: {error_message(e)}",
                    "results": [{**r, "status": "error"} for r in clean_results(frame, None, set())]}
        raw = _report(content)
        if raw is None:
            note = "The search was declined." if stop == "refusal" else "No result was reported."
            return {**base, "error": note,
                    "results": [{**r, "status": "error"} for r in clean_results(frame, None, set())]}
        result = {**base, "results": clean_results(frame, raw, _search_urls(content))}
        self._store(frame["id"], result)
        return result

    def check_many(self, frames: list[dict], refresh: bool = False) -> list[dict]:
        """Look up several frames at once (one request each, in parallel)."""
        if not frames:
            return []
        with ThreadPoolExecutor(max_workers=min(5, len(frames))) as pool:
            return list(pool.map(lambda f: self.check(f, refresh), frames))
