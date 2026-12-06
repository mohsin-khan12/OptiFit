"""OptiFit web API (FastAPI) and static file serving.

Endpoints (all JSON, under ``/api``):

* ``GET  /api/health``                      status and counts
* ``GET  /api/facets``                      filter options with counts, price range
* ``GET  /api/products``                    catalogue: filters, sort, paging
* ``GET  /api/products/{id}``               one frame with images, colours, rating summary and
                                            review insights (sentiment, themes, praise, complaints)
* ``GET  /api/products/{id}/reviews``       its reviews, newest first
* ``POST /api/products/{id}/reviews``       add a review as the logged-in user (made
                                            searchable at once; 401 when logged out)
* ``POST /api/auth/login``                  log in (429 after five wrong passwords)
* ``POST /api/auth/logout``                 log out
* ``GET  /api/auth/me``                     the logged-in user, or null
* ``GET  /api/products/{id}/review-summary`` one-line Claude summary of its reviews
                                            (only with ANTHROPIC_API_KEY; cached)
* ``GET  /api/insights/age``                review sentiment and themes per age group, all frames
* ``GET  /api/compare?ids=1&ids=2``         2 to 5 frames side by side, with their front
                                            silhouettes (mm) and a shape similarity per pair
* ``GET  /api/search?q=...``                natural-language hybrid search
* ``GET  /api/favorites``                   this visitor's saved frames (up to 5)
* ``PUT  /api/favorites/{id}``              save a frame (409 when 5 are saved)
* ``DELETE /api/favorites/{id}``            remove a saved frame
* ``POST /api/favorites/price-check``       AED prices of the saved frames at three UAE
                                            retailers, via Claude web search (cached 4 h)

**Everything needs a login** (``require_login``, on by default): until the
signed ``optifit_auth`` cookie is there, every ``/api`` call except health and
``/api/auth/*`` answers 401, and so do ``/images`` and ``/thumbs``; the page
shows only its login screen. There is no sign-up: a demo account is made at
start-up and others are added on the server (see optifit.accounts). A review
is posted under the logged-in username. Favourites are kept per browser in the
anonymous ``optifit_session`` cookie.

Images are served from ``/images/<Brand>/<file>`` and resized copies from
``/thumbs/<width>/<Brand>/<file>`` (cached as WebP under data/processed). The
built React app (``frontend/dist``) is served at ``/``.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator

from optifit.accounts import AUTH_COOKIE, LOGIN_DAYS, AccountError, Accounts, public
from optifit.data.clean import is_video
from optifit.data.link_images import DEFAULT_IMAGES_DIR
from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT
from optifit.data.reviews import AGE_EFFECTS, AGE_GROUPS, REVIEWS_TABLE, create_table
from optifit.data.silhouettes import compare_silhouettes
from optifit.insights import (AUTO, SCHEMA as INSIGHTS_SCHEMA, ReviewSummarizer, ThemeTagger,
                              analyse, build_insights, overall_by_age, product_insights, store)
from optifit.pricecheck import RETAILERS, PriceChecker
from optifit.search.engine import SearchEngine

DEFAULT_STATIC = PROJECT_ROOT / "frontend" / "dist"
DEFAULT_THUMBS = PROJECT_ROOT / "data" / "processed" / "thumbs"
THUMB_WIDTHS = {160, 480, 960}

CARD_COLUMNS = """f.id, f.brand, f.model, f.name, f.colour, f.colour_family, f.shape, f.material,
f.material_family, f.gender, f.fit, f.price, f.price_max, f.price_full, f.lens_width, f.bridge,
f.temple, f.weight_class, f.activities, f.thumbnail_path, f.is_smart"""
RATING_JOIN = f"""LEFT JOIN (SELECT product_id, AVG(rating) AS rating, COUNT(*) AS review_count
                FROM {REVIEWS_TABLE} GROUP BY product_id) r ON r.product_id = f.id"""
SORTS = {
    "featured": "COALESCE(r.review_count, 0) * COALESCE(r.rating, 0) DESC, f.id",
    "price_asc": "f.price IS NULL, f.price, f.id",
    "price_desc": "f.price DESC, f.id",
    "rating": "COALESCE(r.rating, 0) DESC, COALESCE(r.review_count, 0) DESC, f.id",
    "name": "f.name COLLATE NOCASE, f.id",
}
FILTER_COLUMNS = ("brand", "shape", "material_family", "gender", "fit", "colour_family",
                  "weight_class", "nose_pad")
MEASURES = {"lens": "lens_width", "bridge": "bridge", "temple": "temple"}  # filter prefix -> column
MAX_FAVORITES = 5
MAX_COMPARE = 5
SESSION_COOKIE = "optifit_session"
FAVORITES_SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    session_id TEXT NOT NULL,
    product_id INTEGER NOT NULL REFERENCES frames(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, product_id)
);
"""


def fit_filters(
    weight_class: Annotated[list[str] | None, Query()] = None,
    nose_pad: Annotated[list[str] | None, Query()] = None,
    activities: Annotated[list[str] | None, Query()] = None,
    lens_min: float | None = None, lens_max: float | None = None,
    bridge_min: float | None = None, bridge_max: float | None = None,
    temple_min: float | None = None, temple_max: float | None = None,
) -> dict:
    """The fit-attribute filters shared by the catalogue and search."""
    return {"weight_class": weight_class, "nose_pad": nose_pad, "activities": activities,
            "lens_min": lens_min, "lens_max": lens_max, "bridge_min": bridge_min,
            "bridge_max": bridge_max, "temple_min": temple_min, "temple_max": temple_max}


def session_id(request: Request, response: Response) -> str:
    """The visitor's anonymous id from the cookie; a new one is issued if missing."""
    sid = request.cookies.get(SESSION_COOKIE, "")
    if not re.fullmatch(r"[0-9a-f]{32}", sid):
        sid = uuid.uuid4().hex
    response.set_cookie(SESSION_COOKIE, sid, max_age=180 * 24 * 3600, httponly=True,
                        samesite="lax")
    return sid


def current_user(request: Request) -> dict | None:
    """The logged-in user from the signed ``optifit_auth`` cookie, or None."""
    return request.app.state.accounts.user_for(request.cookies.get(AUTH_COOKIE))


class Credentials(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=200)


class ReviewIn(BaseModel):
    author: str | None = Field(default=None, max_length=60)  # ignored: the username is shown
    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=120)
    body: str | None = Field(default=None, max_length=2000)  # the written review is optional
    comfort: int = Field(ge=1, le=5)
    sports_use: int | None = Field(default=None, ge=1, le=5)  # empty: not used for sport
    age_effect: Literal[AGE_EFFECTS] | None = None
    face_width: Literal["Narrow", "Medium", "Wide"] | None = None
    age_group: Literal[AGE_GROUPS]  # required: insights are split by age

    @field_validator("author", "body", "title")
    @classmethod
    def strip(cls, v):
        v = v.strip() if isinstance(v, str) else v
        return v or None

    @model_validator(mode="after")
    def body_long_enough(self):
        if self.body is not None and len(self.body) < 10:
            raise ValueError("body must be at least 10 characters, or left empty")
        return self


def image_url(path: str | None, width: int | None = None) -> str | None:
    """'Images/Oakley/OX8156-01-1.png' -> '/images/Oakley/OX8156-01-1.png' (or a /thumbs URL)."""
    if not path:
        return None
    rel = path.split("/", 1)[1] if path.startswith("Images/") else path
    rel = quote(rel)
    return f"/thumbs/{width}/{rel}" if width else f"/images/{rel}"


def card(row: dict) -> dict:
    row = dict(row)
    thumb = row.pop("thumbnail_path", None)
    row["image"] = image_url(thumb, 480)
    row["is_smart"] = bool(row.get("is_smart"))
    if row.get("rating") is not None:
        row["rating"] = round(row["rating"], 2)
    row["review_count"] = row.get("review_count") or 0
    return row


def create_app(db_path: Path = DEFAULT_DB, images_dir: Path = DEFAULT_IMAGES_DIR,
               encoder=None, price_client=None, sentiment=None, summary_client=AUTO,
               static_dir: Path = DEFAULT_STATIC, thumbs_dir: Path = DEFAULT_THUMBS,
               backup=None, secret_key: str | None = None,
               require_login: bool = True) -> FastAPI:
    """The website. ``backup`` (an optifit.hub.ReviewBackup) keeps posted reviews and
    accounts off-disk; ``secret_key`` signs login cookies (default: OPTIFIT_SECRET_KEY);
    ``require_login`` keeps the API and photos closed to visitors who are not logged in."""
    db_path, images_dir, thumbs_dir = Path(db_path), Path(images_dir), Path(thumbs_dir)
    if encoder is None:
        from optifit.search.encoders import default_encoder
        encoder = default_encoder()

    with sqlite3.connect(db_path) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'frames'").fetchone():
            raise RuntimeError("No 'frames' table: run `uv run optifit-prepare` first.")
        create_table(conn)
        conn.executescript(FAVORITES_SCHEMA)
    conn.close()
    accounts = Accounts(db_path, secret_key)
    accounts.ensure_demo_user()
    if backup is not None:  # put back reviews posted before the last restart
        backup.restore(db_path)

    engine = SearchEngine(db_path, encoder)

    # review intelligence: the sentiment model loads only when a review needs it
    class Reviewer:
        def __init__(self):
            self._model, self._tagger = sentiment, None

        @property
        def model(self):
            if self._model is None:
                from optifit.insights import default_sentiment
                self._model = default_sentiment()
            return self._model

        @property
        def tagger(self):
            if self._tagger is None:
                self._tagger = ThemeTagger(encoder)
            return self._tagger

    reviewer = Reviewer()
    with sqlite3.connect(db_path) as conn:
        conn.executescript(INSIGHTS_SCHEMA)
        missing = conn.execute(f"SELECT COUNT(*) FROM {REVIEWS_TABLE} WHERE id NOT IN "
                               f"(SELECT review_id FROM review_insights)").fetchone()[0]
    conn.close()
    if missing:
        build_insights(db_path, reviewer.model, encoder)
    summarizer = ReviewSummarizer(db_path, client=summary_client)
    app = FastAPI(title="OptiFit API", version="1.0",
                  description="Discover, compare and match optical frames.")
    app.state.engine = engine
    app.state.accounts = accounts

    if require_login:
        @app.middleware("http")
        async def login_wall(request: Request, call_next):
            path = request.url.path
            closed = path.startswith(("/api/", "/images/", "/thumbs/")) and                 path != "/api/health" and not path.startswith("/api/auth/")
            if closed and current_user(request) is None:
                return JSONResponse({"detail": "Please log in."}, status_code=401)
            return await call_next(request)
    prices = PriceChecker(db_path, client=price_client)
    app.state.prices = prices

    def db() -> sqlite3.Connection:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def fetch_cards(ids: list[int]) -> dict[int, dict]:
        if not ids:
            return {}
        conn = db()
        try:
            rows = conn.execute(
                f"SELECT {CARD_COLUMNS}, r.rating, r.review_count FROM frames f {RATING_JOIN} "
                f"WHERE f.id IN ({','.join('?' for _ in ids)})", ids).fetchall()
        finally:
            conn.close()
        return {r["id"]: card(dict(r)) for r in rows}

    # ------------------------------------------------------------------ meta
    @app.get("/api/health")
    def health():
        conn = db()
        try:
            frames = conn.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
            reviews = conn.execute(f"SELECT COUNT(*) FROM {REVIEWS_TABLE}").fetchone()[0]
        finally:
            conn.close()
        return {"status": "ok", "frames": frames, "reviews": reviews, "encoder": encoder.name}

    @app.get("/api/facets")
    def facets():
        conn = db()
        try:
            out = {}
            for col in FILTER_COLUMNS:
                out[col] = [{"value": v, "count": n} for v, n in conn.execute(
                    f"SELECT {col}, COUNT(*) FROM frames WHERE {col} IS NOT NULL "
                    f"GROUP BY {col} ORDER BY COUNT(*) DESC")]
            counts: dict[str, int] = {}
            for (acts,) in conn.execute("SELECT activities FROM frames WHERE activities IS NOT NULL"):
                for a in acts.split(", "):
                    counts[a] = counts.get(a, 0) + 1
            out["activities"] = [{"value": v, "count": n}
                                 for v, n in sorted(counts.items(), key=lambda kv: -kv[1])]
            lo, hi = conn.execute("SELECT MIN(price), MAX(price) FROM frames").fetchone()
            out["price"] = {"min": lo, "max": hi}
            out["measures"] = {}
            for key, col in MEASURES.items():
                lo, hi = conn.execute(f"SELECT MIN({col}), MAX({col}) FROM frames").fetchone()
                out["measures"][key] = {"min": lo, "max": hi}
            out["total"] = conn.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
        finally:
            conn.close()
        return out

    # ------------------------------------------------------------- catalogue
    @app.get("/api/products")
    def products(
        brand: Annotated[list[str] | None, Query()] = None,
        shape: Annotated[list[str] | None, Query()] = None,
        material_family: Annotated[list[str] | None, Query()] = None,
        gender: Annotated[list[str] | None, Query()] = None,
        fit: Annotated[list[str] | None, Query()] = None,
        colour_family: Annotated[list[str] | None, Query()] = None,
        price_min: float | None = None,
        price_max: float | None = None,
        fitf: Annotated[dict, Depends(fit_filters)] = None,
        sort: Literal["featured", "price_asc", "price_desc", "rating", "name"] = "featured",
        group: bool = True,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 24,
    ):
        where, args = [], []
        chosen = {"brand": brand, "shape": shape, "material_family": material_family,
                  "gender": gender, "fit": fit, "colour_family": colour_family,
                  "weight_class": fitf["weight_class"], "nose_pad": fitf["nose_pad"]}
        for col, values in chosen.items():
            if values:
                values = list(values)
                if col == "gender" and set(values) & {"Men", "Women"}:
                    values.append("Unisex")
                where.append(f"f.{col} IN ({','.join('?' for _ in values)})")
                args += values
        if price_min is not None:
            where.append("COALESCE(f.price_max, f.price) >= ?")
            args.append(price_min)
        if price_max is not None:
            where.append("f.price <= ?")
            args.append(price_max)
        for activity in fitf["activities"] or []:  # a frame must suit every chosen activity
            where.append("(', ' || f.activities || ', ') LIKE ?")
            args.append(f"%, {activity}, %")
        for key, col in MEASURES.items():
            if fitf[f"{key}_min"] is not None:
                where.append(f"f.{col} >= ?")
                args.append(fitf[f"{key}_min"])
            if fitf[f"{key}_max"] is not None:
                where.append(f"f.{col} <= ?")
                args.append(fitf[f"{key}_max"])
        where_sql = "WHERE " + " AND ".join(where) if where else ""
        order = SORTS[sort]
        group_by = "f.brand, COALESCE(f.model, 'id' || f.id)" if group else "f.id"
        sql = f"""
WITH base AS (
    SELECT {CARD_COLUMNS}, r.rating, r.review_count,
           ROW_NUMBER() OVER (PARTITION BY {group_by} ORDER BY {order}) AS pos,
           COUNT(*) OVER (PARTITION BY {group_by}) AS variants
    FROM frames f {RATING_JOIN} {where_sql}
)
SELECT * FROM base WHERE pos = 1"""
        conn = db()
        try:
            rows = conn.execute(sql, args).fetchall()
        finally:
            conn.close()
        items = [dict(r) for r in rows]
        key = {
            "featured": lambda r: (-(r["review_count"] or 0) * (r["rating"] or 0), r["id"]),
            "price_asc": lambda r: (r["price"] is None, r["price"] or 0, r["id"]),
            "price_desc": lambda r: (-(r["price"] or 0), r["id"]),
            "rating": lambda r: (-(r["rating"] or 0), -(r["review_count"] or 0), r["id"]),
            "name": lambda r: ((r["name"] or "").lower(), r["id"]),
        }[sort]
        items.sort(key=key)
        total = len(items)
        start = (page - 1) * page_size
        page_items = []
        for r in items[start:start + page_size]:
            r.pop("pos", None)
            page_items.append(card(r))
        return {"items": page_items, "total": total, "page": page, "page_size": page_size}

    @app.get("/api/products/{product_id}")
    def product(product_id: int):
        conn = db()
        try:
            row = conn.execute("SELECT * FROM frames WHERE id = ?", (product_id,)).fetchone()
            if row is None:
                raise HTTPException(404, f"No frame with id {product_id}")
            f = dict(row)
            images = [dict(r) for r in conn.execute(
                "SELECT variant, view, is_shown_colour, image_path FROM product_images "
                "WHERE raw_id = ? ORDER BY is_shown_colour DESC, variant, view", (product_id,))]
            siblings = [dict(r) for r in conn.execute(
                "SELECT id, colour, colour_family, price, lens_width, bridge, temple, thumbnail_path "
                "FROM frames WHERE brand = ? AND model = ? AND id != ? ORDER BY id",
                (f["brand"], f["model"], product_id))] if f["model"] else []
            dist = dict(conn.execute(
                f"SELECT rating, COUNT(*) FROM {REVIEWS_TABLE} WHERE product_id = ? GROUP BY rating",
                (product_id,)).fetchall())
            comfort, sport, sport_n = conn.execute(
                f"SELECT AVG(comfort), AVG(sports_use), COUNT(sports_use) FROM {REVIEWS_TABLE} "
                f"WHERE product_id = ?", (product_id,)).fetchone()
            ages = dict(conn.execute(
                f"SELECT age_effect, COUNT(*) FROM {REVIEWS_TABLE} WHERE product_id = ? "
                f"AND age_effect IS NOT NULL GROUP BY age_effect", (product_id,)).fetchall())
            f["insights"] = product_insights(conn, product_id)
        finally:
            conn.close()
        preferred = f.pop("thumbnail_path")
        f["thumbnail"] = image_url(preferred, 480)
        for key in ("is_smart",):
            f[key] = bool(f[key])
        for key in ("blue_block", "clip_on"):
            f[key] = None if f[key] is None else bool(f[key])
        images = [i for i in images
                  if not is_video(images_dir / i["image_path"].split("/", 1)[-1])]
        # the preferred front photo (frames.thumbnail_path) leads the gallery
        images.sort(key=lambda i: i["image_path"] != preferred)
        f["images"] = [{"url": image_url(i["image_path"]),
                        "large": image_url(i["image_path"], 960),
                        "thumb": image_url(i["image_path"], 160),
                        "variant": i["variant"] or "", "view": i["view"],
                        "is_shown_colour": bool(i["is_shown_colour"])} for i in images]
        f["siblings"] = [{**{k: v for k, v in s.items() if k != "thumbnail_path"},
                          "image": image_url(s["thumbnail_path"], 160)} for s in siblings]
        count = sum(dist.values())
        f["rating"] = {"average": round(sum(k * v for k, v in dist.items()) / count, 2) if count else None,
                       "count": count,
                       "distribution": {str(k): dist.get(k, 0) for k in range(5, 0, -1)},
                       "comfort": round(comfort, 2) if comfort is not None else None,
                       "sports_use": round(sport, 2) if sport is not None else None,
                       "sports_use_count": sport_n,
                       "age_effect": {a: ages.get(a, 0) for a in AGE_EFFECTS}}
        return f

    @app.get("/api/products/{product_id}/reviews")
    def reviews(product_id: int,
                sort: Literal["newest", "highest", "lowest"] = "newest",
                limit: Annotated[int, Query(ge=1, le=200)] = 50):
        order = {"newest": "created_at DESC, id DESC", "highest": "rating DESC, id DESC",
                 "lowest": "rating, id DESC"}[sort]
        conn = db()
        try:
            if not conn.execute("SELECT 1 FROM frames WHERE id = ?", (product_id,)).fetchone():
                raise HTTPException(404, f"No frame with id {product_id}")
            rows = [dict(r) for r in conn.execute(
                f"SELECT r.*, i.sentiment FROM {REVIEWS_TABLE} r LEFT JOIN review_insights i "
                f"ON i.review_id = r.id WHERE r.product_id = ? ORDER BY {order} LIMIT ?",
                (product_id, limit))]
        finally:
            conn.close()
        for r in rows:
            r["is_sample"] = bool(r["is_sample"])
        return {"items": rows, "count": len(rows)}

    @app.post("/api/products/{product_id}/reviews", status_code=201)
    def add_review(product_id: int, review: ReviewIn,
                   user: Annotated[dict | None, Depends(current_user)]):
        if user is None:
            raise HTTPException(401, "Please log in to post a review.")
        conn = db()
        try:
            if not conn.execute("SELECT 1 FROM frames WHERE id = ?", (product_id,)).fetchone():
                raise HTTPException(404, f"No frame with id {product_id}")
            cur = conn.execute(
                f"INSERT INTO {REVIEWS_TABLE} (product_id, author, rating, title, body, comfort, "
                f"sports_use, age_effect, face_width, age_group, created_at, user_id, is_sample) "
                f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (product_id, user["username"], review.rating, review.title, review.body,
                 review.comfort, review.sports_use, review.age_effect, review.face_width,
                 review.age_group, date.today().isoformat(), user["id"]))
            conn.commit()
            row = dict(conn.execute(f"SELECT * FROM {REVIEWS_TABLE} WHERE id = ?",
                                    (cur.lastrowid,)).fetchone())
            # sentiment and themes at once, so the product page is up to date
            store(conn, analyse([row], reviewer.model, reviewer.tagger))
            conn.commit()
        finally:
            conn.close()
        engine.add_review(row)
        if backup is not None:
            backup.save(row)
        row["is_sample"] = False
        return row

    @app.get("/api/insights/age")
    def insights_by_age():
        conn = db()
        try:
            return {"items": overall_by_age(conn)}
        finally:
            conn.close()

    @app.get("/api/products/{product_id}/review-summary")
    def review_summary(product_id: int):
        conn = db()
        try:
            row = conn.execute("SELECT name FROM frames WHERE id = ?", (product_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise HTTPException(404, f"No frame with id {product_id}")
        return summarizer.summary(product_id, row["name"])

    @app.get("/api/compare")
    def compare(ids: Annotated[list[int], Query(min_length=2, max_length=MAX_COMPARE)]):
        out = []
        for pid in ids:
            out.append(product(pid))
        conn = db()
        try:
            shapes = compare_silhouettes(conn, [p["id"] for p in out])
        finally:
            conn.close()
        return {"items": out, **shapes}

    # ----------------------------------------------------------------- search
    @app.get("/api/search")
    def search(
        q: Annotated[str, Query(max_length=300)] = "",
        brand: Annotated[list[str] | None, Query()] = None,
        shape: Annotated[list[str] | None, Query()] = None,
        material_family: Annotated[list[str] | None, Query()] = None,
        gender: Annotated[list[str] | None, Query()] = None,
        fit: Annotated[list[str] | None, Query()] = None,
        price_min: float | None = None,
        price_max: float | None = None,
        fitf: Annotated[dict, Depends(fit_filters)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 24,
        group: bool = True,
    ):
        filters = {"brand": brand, "shape": shape, "material_family": material_family,
                   "gender": gender, "fit": fit, "price_min": price_min, "price_max": price_max,
                   **fitf}
        result = engine.search(q, filters, limit=limit, group=group)
        cards = fetch_cards([h.id for h in result.hits])
        items = []
        for h in result.hits:
            c = cards[h.id]
            c.update(score=h.score, why=h.why, variants=h.variants, match=h.match)
            items.append(c)
        return {"query": q, "filters": result.parsed.filters(), "relaxed": result.relaxed,
                "total": result.total, "items": items}

    # -------------------------------------------------------------- accounts
    def logged_in(request: Request, response: Response, user: dict) -> dict:
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(AUTH_COOKIE, accounts.token(user), max_age=LOGIN_DAYS * 24 * 3600,
                            httponly=True, samesite="lax", secure=secure)
        return {"user": public(user)}

    @app.post("/api/auth/login")
    def log_in(body: Credentials, request: Request, response: Response):
        try:
            user = accounts.log_in(body.username, body.password)
        except AccountError as e:
            raise HTTPException(e.status, str(e)) from None
        return logged_in(request, response, user)

    @app.post("/api/auth/logout")
    def log_out(response: Response):
        response.delete_cookie(AUTH_COOKIE, httponly=True, samesite="lax")
        return {"user": None}

    @app.get("/api/auth/me")
    def me(user: Annotated[dict | None, Depends(current_user)]):
        return {"user": public(user) if user else None}

    # ------------------------------------------------------------- favorites
    def saved(sid: str) -> dict:
        conn = db()
        try:
            ids = [r[0] for r in conn.execute(
                "SELECT product_id FROM favorites WHERE session_id = ? ORDER BY created_at, rowid",
                (sid,))]
        finally:
            conn.close()
        cards = fetch_cards(ids)
        return {"ids": ids, "items": [cards[i] for i in ids if i in cards],
                "max": MAX_FAVORITES}

    @app.get("/api/favorites")
    def favorites(sid: Annotated[str, Depends(session_id)]):
        return saved(sid)

    @app.put("/api/favorites/{product_id}")
    def add_favorite(product_id: int, sid: Annotated[str, Depends(session_id)]):
        conn = db()
        try:
            if not conn.execute("SELECT 1 FROM frames WHERE id = ?", (product_id,)).fetchone():
                raise HTTPException(404, f"No frame with id {product_id}")
            have = {r[0] for r in conn.execute(
                "SELECT product_id FROM favorites WHERE session_id = ?", (sid,))}
            if product_id not in have:
                if len(have) >= MAX_FAVORITES:
                    raise HTTPException(409, f"You can save up to {MAX_FAVORITES} frames. "
                                             "Remove one first.")
                conn.execute("INSERT INTO favorites (session_id, product_id, created_at) "
                             "VALUES (?, ?, ?)",
                             (sid, product_id, datetime.now(timezone.utc).isoformat()))
                conn.commit()
        finally:
            conn.close()
        return saved(sid)

    @app.delete("/api/favorites/{product_id}")
    def remove_favorite(product_id: int, sid: Annotated[str, Depends(session_id)]):
        conn = db()
        try:
            conn.execute("DELETE FROM favorites WHERE session_id = ? AND product_id = ?",
                         (sid, product_id))
            conn.commit()
        finally:
            conn.close()
        return saved(sid)

    @app.post("/api/favorites/price-check")
    def price_check(sid: Annotated[str, Depends(session_id)], refresh: bool = False):
        """Current AED prices of this visitor's saved frames at the three retailers."""
        ids = saved(sid)["ids"]
        conn = db()
        try:
            frames = {r["id"]: dict(r) for r in conn.execute(
                f"SELECT * FROM frames WHERE id IN ({','.join('?' for _ in ids)})", ids)} if ids else {}
        finally:
            conn.close()
        cards = fetch_cards(ids)
        results = prices.check_many([frames[i] for i in ids if i in frames], refresh=refresh)
        return {"configured": prices.configured, "retailers": list(RETAILERS),
                "items": [{**r, "product": cards.get(r["product_id"])} for r in results]}

    # ----------------------------------------------------------------- files
    @app.get("/thumbs/{width}/{path:path}")
    def thumb(width: int, path: str):
        if width not in THUMB_WIDTHS:
            raise HTTPException(400, f"width must be one of {sorted(THUMB_WIDTHS)}")
        src = (images_dir / path).resolve()
        if not src.is_relative_to(images_dir.resolve()) or not src.is_file():
            raise HTTPException(404, "Image not found")
        out = thumbs_dir / str(width) / (path + ".webp")
        if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
            from PIL import Image, UnidentifiedImageError
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                im = Image.open(src)
                im.load()
            except (UnidentifiedImageError, OSError):
                raise HTTPException(404, "Not a readable image")
            with im:
                im = im.convert("RGBA") if im.mode in ("P", "LA") else im
                if im.mode == "RGBA":  # flatten transparency onto white tiles
                    bg = Image.new("RGB", im.size, "white")
                    bg.paste(im, mask=im.split()[3])
                    im = bg
                im = im.convert("RGB")
                im.thumbnail((width, width * 2))
                tmp = out.with_suffix(".tmp")
                im.save(tmp, "WEBP", quality=82)
                tmp.replace(out)
        return FileResponse(out, media_type="image/webp",
                            headers={"Cache-Control": "public, max-age=604800"})

    if images_dir.exists():
        app.mount("/images", StaticFiles(directory=images_dir), name="images")

    static_dir = Path(static_dir)
    if static_dir.exists():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets", check_dir=False),
                  name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str, request: Request):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            candidate = (static_dir / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(static_dir.resolve()):
                return FileResponse(candidate)
            # Always revalidate the page, so a rebuilt frontend is picked up at once
            # (the hashed files under /assets can be cached as usual).
            return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})

    return app
