"""OptiFit web API (FastAPI) and static file serving.

Run the website with:

    uv run optifit          (see optifit/__init__.py)

This file builds the website in one function, ``create_app``. The work is in
plain helper functions above it, so each endpoint stays a few lines long.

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
from optifit.insights import SCHEMA as INSIGHTS_SCHEMA
from optifit.insights import (AUTO, ReviewSummarizer, ThemeTagger, analyse, build_insights,
                              default_sentiment, overall_by_age, product_insights, store)
from optifit.pricecheck import RETAILERS, PriceChecker
from optifit.search.engine import SearchEngine

# ----------------------------------------------------------------------
# Step 1. Settings
# ----------------------------------------------------------------------
# Where the built React app and the resized photos live.
DEFAULT_STATIC = PROJECT_ROOT / "frontend" / "dist"
DEFAULT_THUMBS = PROJECT_ROOT / "data" / "processed" / "thumbs"
# The only thumbnail widths the page asks for (small, card, large).
THUMB_WIDTHS = {160, 480, 960}

# The columns a product card needs (catalogue, search results, saved frames).
CARD_COLUMNS = """f.id, f.brand, f.model, f.name, f.colour, f.colour_family, f.shape, f.material,
f.material_family, f.gender, f.fit, f.price, f.price_max, f.price_full, f.lens_width, f.bridge,
f.temple, f.weight_class, f.activities, f.thumbnail_path, f.is_smart"""
# Adds each frame's average star rating and number of reviews (r.rating, r.review_count).
RATING_JOIN = f"""LEFT JOIN (SELECT product_id, AVG(rating) AS rating, COUNT(*) AS review_count
                FROM {REVIEWS_TABLE} GROUP BY product_id) r ON r.product_id = f.id"""

# The catalogue sort orders, as SQL. "featured" puts the most reviewed, best rated first.
SORTS = {
    "featured": "COALESCE(r.review_count, 0) * COALESCE(r.rating, 0) DESC, f.id",
    "price_asc": "f.price IS NULL, f.price, f.id",
    "price_desc": "f.price DESC, f.id",
    "rating": "COALESCE(r.rating, 0) DESC, COALESCE(r.review_count, 0) DESC, f.id",
    "name": "f.name COLLATE NOCASE, f.id",
}
# The same sort orders in Python, used after one colour per model has been picked.
SORT_KEYS = {
    "featured": lambda row: (-(row["review_count"] or 0) * (row["rating"] or 0), row["id"]),
    "price_asc": lambda row: (row["price"] is None, row["price"] or 0, row["id"]),
    "price_desc": lambda row: (-(row["price"] or 0), row["id"]),
    "rating": lambda row: (-(row["rating"] or 0), -(row["review_count"] or 0), row["id"]),
    "name": lambda row: ((row["name"] or "").lower(), row["id"]),
}

# The text columns the catalogue can be filtered on (one checkbox list each).
FILTER_COLUMNS = ("brand", "shape", "material_family", "gender", "fit", "colour_family",
                  "weight_class", "nose_pad")
# The measurement filters: query prefix (lens_min, lens_max ...) -> column in frames.
MEASURES = {"lens": "lens_width", "bridge": "bridge", "temple": "temple"}

MAX_FAVORITES = 5
MAX_COMPARE = 5

# The anonymous cookie that keeps a visitor's saved frames (no login needed for it).
SESSION_COOKIE = "optifit_session"
SESSION_DAYS = 180
FAVORITES_SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    session_id TEXT NOT NULL,
    product_id INTEGER NOT NULL REFERENCES frames(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, product_id)
);
"""


# ----------------------------------------------------------------------
# Step 2. What the browser sends: request bodies and shared query filters
# ----------------------------------------------------------------------
class Credentials(BaseModel):
    """The login form."""

    username: str = Field(max_length=60)
    password: str = Field(max_length=200)


class ReviewIn(BaseModel):
    """The review form. FastAPI answers 422 by itself when a field breaks these rules."""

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
    def strip(cls, value):
        """Trim spaces; an empty text becomes None."""
        if isinstance(value, str):
            value = value.strip()
        return value or None

    @model_validator(mode="after")
    def body_long_enough(self):
        if self.body is not None and len(self.body) < 10:
            raise ValueError("body must be at least 10 characters, or left empty")
        return self


def fit_filters(
    weight_class: Annotated[list[str] | None, Query()] = None,
    nose_pad: Annotated[list[str] | None, Query()] = None,
    activities: Annotated[list[str] | None, Query()] = None,
    lens_min: float | None = None, lens_max: float | None = None,
    bridge_min: float | None = None, bridge_max: float | None = None,
    temple_min: float | None = None, temple_max: float | None = None,
) -> dict:
    """The fit filters shared by the catalogue and the search, as one dict.

    FastAPI reads them from the address (``?weight_class=Light&lens_min=50``)
    through ``Depends(fit_filters)``, so both endpoints accept the same ones.
    """
    return {"weight_class": weight_class, "nose_pad": nose_pad, "activities": activities,
            "lens_min": lens_min, "lens_max": lens_max, "bridge_min": bridge_min,
            "bridge_max": bridge_max, "temple_min": temple_min, "temple_max": temple_max}


def session_id(request: Request, response: Response) -> str:
    """The visitor's anonymous id from the cookie; a new one is issued if it is missing."""
    sid = request.cookies.get(SESSION_COOKIE, "")
    if not re.fullmatch(r"[0-9a-f]{32}", sid):
        sid = uuid.uuid4().hex
    response.set_cookie(SESSION_COOKIE, sid, max_age=SESSION_DAYS * 24 * 3600, httponly=True,
                        samesite="lax")
    return sid


def current_user(request: Request) -> dict | None:
    """The logged-in user from the signed ``optifit_auth`` cookie, or None."""
    return request.app.state.accounts.user_for(request.cookies.get(AUTH_COOKIE))


# ----------------------------------------------------------------------
# Step 3. Small helpers for the database and for images
# ----------------------------------------------------------------------
def open_db(db_path: Path) -> sqlite3.Connection:
    """A connection whose rows can be read by column name (row["brand"])."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def question_marks(values: list) -> str:
    """'?, ?, ?' for an SQL ``IN (...)`` with one placeholder per value."""
    return ",".join("?" for _ in values)


def frame_exists(conn: sqlite3.Connection, product_id: int) -> bool:
    return conn.execute("SELECT 1 FROM frames WHERE id = ?", (product_id,)).fetchone() is not None


def image_url(path: str | None, width: int | None = None) -> str | None:
    """'Images/Oakley/OX8156-01-1.png' -> '/images/Oakley/OX8156-01-1.png' (or a /thumbs URL)."""
    if not path:
        return None
    if path.startswith("Images/"):
        path = path.split("/", 1)[1]
    path = quote(path)  # spaces and other characters made safe for a URL
    if width:
        return f"/thumbs/{width}/{path}"
    return f"/images/{path}"


def card(row: dict) -> dict:
    """A database row turned into what a product card on the page needs."""
    row = dict(row)
    thumbnail = row.pop("thumbnail_path", None)
    row["image"] = image_url(thumbnail, 480)
    row["is_smart"] = bool(row.get("is_smart"))
    if row.get("rating") is not None:
        row["rating"] = round(row["rating"], 2)
    row["review_count"] = row.get("review_count") or 0
    return row


def fetch_cards(db_path: Path, ids: list[int]) -> dict[int, dict]:
    """Product cards for these frame ids, as {id: card}."""
    if not ids:
        return {}
    conn = open_db(db_path)
    try:
        rows = conn.execute(
            f"SELECT {CARD_COLUMNS}, r.rating, r.review_count FROM frames f {RATING_JOIN} "
            f"WHERE f.id IN ({question_marks(ids)})", ids).fetchall()
    finally:
        conn.close()
    return {row["id"]: card(dict(row)) for row in rows}


def make_thumbnail(source: Path, out: Path, width: int) -> None:
    """Save a resized WebP copy of an image (transparent parts turned white)."""
    from PIL import Image, UnidentifiedImageError

    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        image = Image.open(source)
        image.load()
    except (UnidentifiedImageError, OSError):
        raise HTTPException(404, "Not a readable image")
    with image:
        if image.mode in ("P", "LA"):
            image = image.convert("RGBA")
        if image.mode == "RGBA":  # flatten transparency onto a white tile
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.split()[3])
            image = background
        image = image.convert("RGB")
        image.thumbnail((width, width * 2))
        # Write to a temporary file first, so a half-written thumbnail is never served.
        # Each request gets its own temporary name, so two requests never clash.
        temporary = out.with_name(f"{out.name}.{uuid.uuid4().hex}.tmp")
        image.save(temporary, "WEBP", quality=82)
        temporary.replace(out)


# ----------------------------------------------------------------------
# Step 4. The catalogue query
# ----------------------------------------------------------------------
def catalogue_where(chosen: dict, price_min, price_max, fit: dict) -> tuple[str, list]:
    """The SQL WHERE clause and its values for the catalogue filters.

    ``chosen`` maps a column to the values ticked for it, ``fit`` is the dict
    from ``fit_filters``.
    """
    conditions, values = [], []

    # Ticked checkboxes: the frame's value must be one of them.
    for column, ticked in chosen.items():
        if not ticked:
            continue
        ticked = list(ticked)
        # Unisex frames are shown to both men and women.
        if column == "gender" and set(ticked) & {"Men", "Women"}:
            ticked.append("Unisex")
        conditions.append(f"f.{column} IN ({question_marks(ticked)})")
        values += ticked

    # Price: a frame with a price range counts if any part of the range fits.
    if price_min is not None:
        conditions.append("COALESCE(f.price_max, f.price) >= ?")
        values.append(price_min)
    if price_max is not None:
        conditions.append("f.price <= ?")
        values.append(price_max)

    # Activities are stored as "Everyday, Sport"; a frame must suit every chosen activity.
    for activity in fit["activities"] or []:
        conditions.append("(', ' || f.activities || ', ') LIKE ?")
        values.append(f"%, {activity}, %")

    # Measurements in mm: lens width, bridge and temple length.
    for prefix, column in MEASURES.items():
        if fit[f"{prefix}_min"] is not None:
            conditions.append(f"f.{column} >= ?")
            values.append(fit[f"{prefix}_min"])
        if fit[f"{prefix}_max"] is not None:
            conditions.append(f"f.{column} <= ?")
            values.append(fit[f"{prefix}_max"])

    where_sql = "WHERE " + " AND ".join(conditions) if conditions else ""
    return where_sql, values


def catalogue_rows(db_path: Path, where_sql: str, values: list, sort: str,
                   group: bool) -> list[dict]:
    """The frames that pass the filters, sorted.

    With ``group`` on, a model in several colours is shown once: the window
    function numbers the colours of each model in sort order (``pos``) and
    counts them (``variants``), and only the first one is kept.
    """
    if group:
        group_by = "f.brand, COALESCE(f.model, 'id' || f.id)"
    else:
        group_by = "f.id"
    sql = f"""
WITH base AS (
    SELECT {CARD_COLUMNS}, r.rating, r.review_count,
           ROW_NUMBER() OVER (PARTITION BY {group_by} ORDER BY {SORTS[sort]}) AS pos,
           COUNT(*) OVER (PARTITION BY {group_by}) AS variants
    FROM frames f {RATING_JOIN} {where_sql}
)
SELECT * FROM base WHERE pos = 1"""
    conn = open_db(db_path)
    try:
        rows = [dict(row) for row in conn.execute(sql, values).fetchall()]
    finally:
        conn.close()
    rows.sort(key=SORT_KEYS[sort])
    return rows


# ----------------------------------------------------------------------
# Step 5. One frame's full details (the product page)
# ----------------------------------------------------------------------
def rating_summary(conn: sqlite3.Connection, product_id: int) -> dict:
    """Average stars, the 5-to-1 star bars, comfort, sport use and age effect."""
    stars = dict(conn.execute(
        f"SELECT rating, COUNT(*) FROM {REVIEWS_TABLE} WHERE product_id = ? GROUP BY rating",
        (product_id,)).fetchall())
    comfort, sport, sport_count = conn.execute(
        f"SELECT AVG(comfort), AVG(sports_use), COUNT(sports_use) FROM {REVIEWS_TABLE} "
        f"WHERE product_id = ?", (product_id,)).fetchone()
    ages = dict(conn.execute(
        f"SELECT age_effect, COUNT(*) FROM {REVIEWS_TABLE} WHERE product_id = ? "
        f"AND age_effect IS NOT NULL GROUP BY age_effect", (product_id,)).fetchall())

    count = sum(stars.values())
    average = None
    if count:
        average = round(sum(star * n for star, n in stars.items()) / count, 2)
    return {"average": average,
            "count": count,
            "distribution": {str(star): stars.get(star, 0) for star in range(5, 0, -1)},
            "comfort": round(comfort, 2) if comfort is not None else None,
            "sports_use": round(sport, 2) if sport is not None else None,
            "sports_use_count": sport_count,
            "age_effect": {effect: ages.get(effect, 0) for effect in AGE_EFFECTS}}


def product_details(db_path: Path, images_dir: Path, product_id: int) -> dict:
    """Everything the product page shows about one frame (404 if there is no such frame)."""
    conn = open_db(db_path)
    try:
        row = conn.execute("SELECT * FROM frames WHERE id = ?", (product_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"No frame with id {product_id}")
        frame = dict(row)
        images = [dict(r) for r in conn.execute(
            "SELECT variant, view, is_shown_colour, image_path FROM product_images "
            "WHERE raw_id = ? ORDER BY is_shown_colour DESC, variant, view", (product_id,))]
        # The other colours of the same model.
        siblings = []
        if frame["model"]:
            siblings = [dict(r) for r in conn.execute(
                "SELECT id, colour, colour_family, price, lens_width, bridge, temple, "
                "thumbnail_path FROM frames WHERE brand = ? AND model = ? AND id != ? ORDER BY id",
                (frame["brand"], frame["model"], product_id))]
        frame["rating"] = rating_summary(conn, product_id)
        frame["insights"] = product_insights(conn, product_id)
    finally:
        conn.close()

    front_photo = frame.pop("thumbnail_path")
    frame["thumbnail"] = image_url(front_photo, 480)
    frame["is_smart"] = bool(frame["is_smart"])
    # These two can be unknown (None), so None stays None instead of becoming False.
    for key in ("blue_block", "clip_on"):
        frame[key] = None if frame[key] is None else bool(frame[key])

    # Some "photos" are really short videos; the gallery leaves them out.
    images = [image for image in images
              if not is_video(images_dir / image["image_path"].split("/", 1)[-1])]
    # The preferred front photo (frames.thumbnail_path) leads the gallery.
    images.sort(key=lambda image: image["image_path"] != front_photo)
    frame["images"] = [{"url": image_url(image["image_path"]),
                        "large": image_url(image["image_path"], 960),
                        "thumb": image_url(image["image_path"], 160),
                        "variant": image["variant"] or "",
                        "view": image["view"],
                        "is_shown_colour": bool(image["is_shown_colour"])}
                       for image in images]

    frame["siblings"] = []
    for sibling in siblings:
        thumbnail = sibling.pop("thumbnail_path")
        sibling["image"] = image_url(thumbnail, 160)
        frame["siblings"].append(sibling)
    return frame


# ----------------------------------------------------------------------
# Step 6. Build the website
# ----------------------------------------------------------------------
def create_app(db_path: Path = DEFAULT_DB, images_dir: Path = DEFAULT_IMAGES_DIR,
               encoder=None, price_client=None, sentiment=None, summary_client=AUTO,
               static_dir: Path = DEFAULT_STATIC, thumbs_dir: Path = DEFAULT_THUMBS,
               backup=None, secret_key: str | None = None,
               require_login: bool = True) -> FastAPI:
    """The website.

    The arguments let the tests swap in small stand-ins: ``encoder`` (search
    model), ``sentiment`` (review sentiment model), ``price_client`` and
    ``summary_client`` (Claude). ``backup`` (an optifit.hub.ReviewBackup)
    keeps posted reviews and accounts off-disk; ``secret_key`` signs login
    cookies (default: OPTIFIT_SECRET_KEY); ``require_login`` keeps the API
    and photos closed to visitors who are not logged in.
    """
    db_path, images_dir, thumbs_dir = Path(db_path), Path(images_dir), Path(thumbs_dir)
    static_dir = Path(static_dir)
    if encoder is None:
        from optifit.search.encoders import default_encoder
        encoder = default_encoder()

    # --- 6a. Check the database and make the tables the website writes to ---
    with sqlite3.connect(db_path) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'frames'").fetchone():
            raise RuntimeError("No 'frames' table: run `uv run optifit-prepare` first.")
        create_table(conn)
        conn.executescript(FAVORITES_SCHEMA)
    conn.close()

    # --- 6b. Accounts, and reviews posted before the last restart ---
    accounts = Accounts(db_path, secret_key)
    accounts.ensure_demo_user()
    if backup is not None:
        backup.restore(db_path)

    # --- 6c. The search engine (embeds whatever is new) ---
    engine = SearchEngine(db_path, encoder)

    # --- 6d. Review sentiment and themes ---
    # The sentiment model is large, so it is loaded only when a review needs it.
    review_models = {"sentiment": sentiment, "tagger": None}

    def sentiment_model():
        if review_models["sentiment"] is None:
            review_models["sentiment"] = default_sentiment()
        return review_models["sentiment"]

    def theme_tagger():
        if review_models["tagger"] is None:
            review_models["tagger"] = ThemeTagger(encoder)
        return review_models["tagger"]

    # Analyse any review that has no sentiment yet (for example, restored ones).
    with sqlite3.connect(db_path) as conn:
        conn.executescript(INSIGHTS_SCHEMA)
        missing = conn.execute(f"SELECT COUNT(*) FROM {REVIEWS_TABLE} WHERE id NOT IN "
                               f"(SELECT review_id FROM review_insights)").fetchone()[0]
    conn.close()
    if missing:
        build_insights(db_path, sentiment_model(), encoder)

    # --- 6e. The two Claude features: review summaries and the price check ---
    summarizer = ReviewSummarizer(db_path, client=summary_client)
    prices = PriceChecker(db_path, client=price_client)

    # --- 6f. The FastAPI app itself ---
    app = FastAPI(title="OptiFit API", version="1.0",
                  description="Discover, compare and match optical frames.")
    # Kept on the app so the tests (and current_user) can reach them.
    app.state.engine = engine
    app.state.accounts = accounts
    app.state.prices = prices

    if require_login:
        @app.middleware("http")
        async def login_wall(request: Request, call_next):
            """Answer 401 to a visitor who is not logged in, except for health and login."""
            path = request.url.path
            is_private = path.startswith(("/api/", "/images/", "/thumbs/"))
            is_open = path == "/api/health" or path.startswith("/api/auth/")
            if is_private and not is_open and current_user(request) is None:
                return JSONResponse({"detail": "Please log in."}, status_code=401)
            return await call_next(request)

    # ------------------------------------------------------------------
    # Status and filter options
    # ------------------------------------------------------------------
    @app.get("/api/health")
    def health():
        conn = open_db(db_path)
        try:
            frames = conn.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
            reviews = conn.execute(f"SELECT COUNT(*) FROM {REVIEWS_TABLE}").fetchone()[0]
        finally:
            conn.close()
        return {"status": "ok", "frames": frames, "reviews": reviews, "encoder": encoder.name}

    @app.get("/api/facets")
    def facets():
        """Every filter value with how many frames have it, plus the price and size ranges."""
        conn = open_db(db_path)
        try:
            out = {}
            for column in FILTER_COLUMNS:
                rows = conn.execute(
                    f"SELECT {column}, COUNT(*) FROM frames WHERE {column} IS NOT NULL "
                    f"GROUP BY {column} ORDER BY COUNT(*) DESC")
                out[column] = [{"value": value, "count": count} for value, count in rows]

            # A frame can suit several activities ("Everyday, Sport"), so count each one.
            activity_counts: dict[str, int] = {}
            for (activities,) in conn.execute(
                    "SELECT activities FROM frames WHERE activities IS NOT NULL"):
                for activity in activities.split(", "):
                    activity_counts[activity] = activity_counts.get(activity, 0) + 1
            most_common_first = sorted(activity_counts.items(), key=lambda item: -item[1])
            out["activities"] = [{"value": value, "count": count}
                                 for value, count in most_common_first]

            low, high = conn.execute("SELECT MIN(price), MAX(price) FROM frames").fetchone()
            out["price"] = {"min": low, "max": high}
            out["measures"] = {}
            for prefix, column in MEASURES.items():
                low, high = conn.execute(
                    f"SELECT MIN({column}), MAX({column}) FROM frames").fetchone()
                out["measures"][prefix] = {"min": low, "max": high}
            out["total"] = conn.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
        finally:
            conn.close()
        return out

    # ------------------------------------------------------------------
    # The catalogue and the product page
    # ------------------------------------------------------------------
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
        chosen = {"brand": brand, "shape": shape, "material_family": material_family,
                  "gender": gender, "fit": fit, "colour_family": colour_family,
                  "weight_class": fitf["weight_class"], "nose_pad": fitf["nose_pad"]}
        where_sql, values = catalogue_where(chosen, price_min, price_max, fitf)
        rows = catalogue_rows(db_path, where_sql, values, sort, group)

        # One page of results.
        start = (page - 1) * page_size
        page_items = []
        for row in rows[start:start + page_size]:
            row.pop("pos", None)
            page_items.append(card(row))
        return {"items": page_items, "total": len(rows), "page": page, "page_size": page_size}

    @app.get("/api/products/{product_id}")
    def product(product_id: int):
        return product_details(db_path, images_dir, product_id)

    @app.get("/api/compare")
    def compare(ids: Annotated[list[int], Query(min_length=2, max_length=MAX_COMPARE)]):
        """Several frames side by side, with their outlines and how alike each pair is."""
        items = [product_details(db_path, images_dir, product_id) for product_id in ids]
        conn = open_db(db_path)
        try:
            shapes = compare_silhouettes(conn, [item["id"] for item in items])
        finally:
            conn.close()
        return {"items": items, **shapes}

    # ------------------------------------------------------------------
    # Reviews
    # ------------------------------------------------------------------
    @app.get("/api/products/{product_id}/reviews")
    def reviews(product_id: int,
                sort: Literal["newest", "highest", "lowest"] = "newest",
                limit: Annotated[int, Query(ge=1, le=200)] = 50):
        order = {"newest": "created_at DESC, id DESC",
                 "highest": "rating DESC, id DESC",
                 "lowest": "rating, id DESC"}[sort]
        conn = open_db(db_path)
        try:
            if not frame_exists(conn, product_id):
                raise HTTPException(404, f"No frame with id {product_id}")
            rows = [dict(row) for row in conn.execute(
                f"SELECT r.*, i.sentiment FROM {REVIEWS_TABLE} r LEFT JOIN review_insights i "
                f"ON i.review_id = r.id WHERE r.product_id = ? ORDER BY {order} LIMIT ?",
                (product_id, limit))]
        finally:
            conn.close()
        for row in rows:
            row["is_sample"] = bool(row["is_sample"])
        return {"items": rows, "count": len(rows)}

    @app.post("/api/products/{product_id}/reviews", status_code=201)
    def add_review(product_id: int, review: ReviewIn,
                   user: Annotated[dict | None, Depends(current_user)]):
        if user is None:
            raise HTTPException(401, "Please log in to post a review.")
        conn = open_db(db_path)
        try:
            if not frame_exists(conn, product_id):
                raise HTTPException(404, f"No frame with id {product_id}")
            cursor = conn.execute(
                f"INSERT INTO {REVIEWS_TABLE} (product_id, author, rating, title, body, comfort, "
                f"sports_use, age_effect, face_width, age_group, created_at, user_id, is_sample) "
                f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (product_id, user["username"], review.rating, review.title, review.body,
                 review.comfort, review.sports_use, review.age_effect, review.face_width,
                 review.age_group, date.today().isoformat(), user["id"]))
            conn.commit()
            row = dict(conn.execute(f"SELECT * FROM {REVIEWS_TABLE} WHERE id = ?",
                                    (cursor.lastrowid,)).fetchone())
            # Sentiment and themes at once, so the product page is up to date.
            store(conn, analyse([row], sentiment_model(), theme_tagger()))
            conn.commit()
        finally:
            conn.close()
        engine.add_review(row)  # searchable at once
        if backup is not None:
            backup.save(row)
        row["is_sample"] = False
        return row

    @app.get("/api/insights/age")
    def insights_by_age():
        conn = open_db(db_path)
        try:
            return {"items": overall_by_age(conn)}
        finally:
            conn.close()

    @app.get("/api/products/{product_id}/review-summary")
    def review_summary(product_id: int):
        conn = open_db(db_path)
        try:
            row = conn.execute("SELECT name FROM frames WHERE id = ?", (product_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise HTTPException(404, f"No frame with id {product_id}")
        return summarizer.summary(product_id, row["name"])

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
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

        # Each hit becomes a product card, plus why it matched and its "% match".
        cards = fetch_cards(db_path, [hit.id for hit in result.hits])
        items = []
        for hit in result.hits:
            item = cards[hit.id]
            item.update(score=hit.score, why=hit.why, variants=hit.variants, match=hit.match)
            items.append(item)
        return {"query": q, "filters": result.parsed.filters(), "relaxed": result.relaxed,
                "total": result.total, "items": items}

    # ------------------------------------------------------------------
    # Logging in and out
    # ------------------------------------------------------------------
    @app.post("/api/auth/login")
    def log_in(body: Credentials, request: Request, response: Response):
        try:
            user = accounts.log_in(body.username, body.password)
        except AccountError as error:
            raise HTTPException(error.status, str(error)) from None
        # The cookie is marked secure when the site is served over https.
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(AUTH_COOKIE, accounts.token(user), max_age=LOGIN_DAYS * 24 * 3600,
                            httponly=True, samesite="lax", secure=secure)
        return {"user": public(user)}

    @app.post("/api/auth/logout")
    def log_out(response: Response):
        response.delete_cookie(AUTH_COOKIE, httponly=True, samesite="lax")
        return {"user": None}

    @app.get("/api/auth/me")
    def me(user: Annotated[dict | None, Depends(current_user)]):
        return {"user": public(user) if user else None}

    # ------------------------------------------------------------------
    # Saved frames (favourites) and the price check
    # ------------------------------------------------------------------
    def saved_ids(sid: str) -> list[int]:
        """This visitor's saved frame ids, oldest first."""
        conn = open_db(db_path)
        try:
            rows = conn.execute("SELECT product_id FROM favorites WHERE session_id = ? "
                                "ORDER BY created_at, rowid", (sid,)).fetchall()
        finally:
            conn.close()
        return [row[0] for row in rows]

    def saved_frames(sid: str) -> dict:
        """What the Saved page shows: the ids, their cards and the limit."""
        ids = saved_ids(sid)
        cards = fetch_cards(db_path, ids)
        return {"ids": ids, "items": [cards[i] for i in ids if i in cards],
                "max": MAX_FAVORITES}

    @app.get("/api/favorites")
    def favorites(sid: Annotated[str, Depends(session_id)]):
        return saved_frames(sid)

    @app.put("/api/favorites/{product_id}")
    def add_favorite(product_id: int, sid: Annotated[str, Depends(session_id)]):
        conn = open_db(db_path)
        try:
            if not frame_exists(conn, product_id):
                raise HTTPException(404, f"No frame with id {product_id}")
            already_saved = {row[0] for row in conn.execute(
                "SELECT product_id FROM favorites WHERE session_id = ?", (sid,))}
            if product_id not in already_saved:
                if len(already_saved) >= MAX_FAVORITES:
                    raise HTTPException(409, f"You can save up to {MAX_FAVORITES} frames. "
                                             "Remove one first.")
                conn.execute("INSERT INTO favorites (session_id, product_id, created_at) "
                             "VALUES (?, ?, ?)",
                             (sid, product_id, datetime.now(timezone.utc).isoformat()))
                conn.commit()
        finally:
            conn.close()
        return saved_frames(sid)

    @app.delete("/api/favorites/{product_id}")
    def remove_favorite(product_id: int, sid: Annotated[str, Depends(session_id)]):
        conn = open_db(db_path)
        try:
            conn.execute("DELETE FROM favorites WHERE session_id = ? AND product_id = ?",
                         (sid, product_id))
            conn.commit()
        finally:
            conn.close()
        return saved_frames(sid)

    @app.post("/api/favorites/price-check")
    def price_check(sid: Annotated[str, Depends(session_id)], refresh: bool = False):
        """Current AED prices of this visitor's saved frames at the three retailers."""
        ids = saved_ids(sid)
        frames = {}
        if ids:
            conn = open_db(db_path)
            try:
                for row in conn.execute(
                        f"SELECT * FROM frames WHERE id IN ({question_marks(ids)})", ids):
                    frames[row["id"]] = dict(row)
            finally:
                conn.close()
        cards = fetch_cards(db_path, ids)
        results = prices.check_many([frames[i] for i in ids if i in frames], refresh=refresh)
        items = [{**result, "product": cards.get(result["product_id"])} for result in results]
        return {"configured": prices.configured, "retailers": list(RETAILERS), "items": items}

    # ------------------------------------------------------------------
    # Photos, thumbnails and the React page
    # ------------------------------------------------------------------
    @app.get("/thumbs/{width}/{path:path}")
    def thumb(width: int, path: str):
        """A resized copy of a photo, made on first request and kept on disk."""
        if width not in THUMB_WIDTHS:
            raise HTTPException(400, f"width must be one of {sorted(THUMB_WIDTHS)}")
        source = (images_dir / path).resolve()
        # is_relative_to stops paths such as "../../secret" from leaving the images folder.
        if not source.is_relative_to(images_dir.resolve()) or not source.is_file():
            raise HTTPException(404, "Image not found")
        out = thumbs_dir / str(width) / (path + ".webp")
        if not out.exists() or out.stat().st_mtime < source.stat().st_mtime:
            make_thumbnail(source, out, width)
        return FileResponse(out, media_type="image/webp",
                            headers={"Cache-Control": "public, max-age=604800"})

    if images_dir.exists():
        app.mount("/images", StaticFiles(directory=images_dir), name="images")

    if static_dir.exists():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets", check_dir=False),
                  name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def react_page(full_path: str, request: Request):
            """Any other address: a file of the built page, or the page itself (index.html)."""
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            candidate = (static_dir / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(static_dir.resolve()):
                return FileResponse(candidate)
            # Always revalidate the page, so a rebuilt frontend is picked up at once
            # (the hashed files under /assets can be cached as usual).
            return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})

    return app
