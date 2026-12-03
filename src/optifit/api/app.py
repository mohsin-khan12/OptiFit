"""OptiFit web API (FastAPI) and static file serving.

Endpoints (all JSON, under ``/api``):

* ``GET  /api/health``                      status and counts
* ``GET  /api/facets``                      filter options with counts, price range
* ``GET  /api/products``                    catalogue: filters, sort, paging
* ``GET  /api/products/{id}``               one frame with images, colours, rating summary
* ``GET  /api/products/{id}/reviews``       its reviews, newest first
* ``POST /api/products/{id}/reviews``       add a review (made searchable at once)
* ``GET  /api/compare?ids=1&ids=2``         two (or more) frames side by side
* ``GET  /api/search?q=...``                natural-language hybrid search

Images are served from ``/images/<Brand>/<file>`` and resized copies from
``/thumbs/<width>/<Brand>/<file>`` (cached as WebP under data/processed). The
built React app (``frontend/dist``) is served at ``/``.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from optifit.data.clean import is_video
from optifit.data.link_images import DEFAULT_IMAGES_DIR
from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT
from optifit.data.reviews import REVIEWS_TABLE, create_table
from optifit.search.engine import DEFAULT_INDEX, SearchEngine

DEFAULT_STATIC = PROJECT_ROOT / "frontend" / "dist"
DEFAULT_THUMBS = PROJECT_ROOT / "data" / "processed" / "thumbs"
THUMB_WIDTHS = {160, 480, 960}

CARD_COLUMNS = """f.id, f.brand, f.model, f.name, f.colour, f.colour_family, f.shape, f.material,
f.material_family, f.gender, f.fit, f.price, f.price_max, f.price_full, f.lens_width, f.bridge,
f.temple, f.thumbnail_path, f.is_smart"""
RATING_JOIN = f"""LEFT JOIN (SELECT product_id, AVG(rating) AS rating, COUNT(*) AS review_count
                FROM {REVIEWS_TABLE} GROUP BY product_id) r ON r.product_id = f.id"""
SORTS = {
    "featured": "COALESCE(r.review_count, 0) * COALESCE(r.rating, 0) DESC, f.id",
    "price_asc": "f.price IS NULL, f.price, f.id",
    "price_desc": "f.price DESC, f.id",
    "rating": "COALESCE(r.rating, 0) DESC, COALESCE(r.review_count, 0) DESC, f.id",
    "name": "f.name COLLATE NOCASE, f.id",
}
FILTER_COLUMNS = ("brand", "shape", "material_family", "gender", "fit", "colour_family")


class ReviewIn(BaseModel):
    author: str = Field(min_length=2, max_length=60)
    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=120)
    body: str = Field(min_length=10, max_length=2000)
    face_width: Literal["Narrow", "Medium", "Wide"] | None = None

    @field_validator("author", "body", "title")
    @classmethod
    def strip(cls, v):
        return v.strip() if isinstance(v, str) else v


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
               encoder=None, index_path: Path = DEFAULT_INDEX,
               static_dir: Path = DEFAULT_STATIC, thumbs_dir: Path = DEFAULT_THUMBS) -> FastAPI:
    db_path, images_dir, thumbs_dir = Path(db_path), Path(images_dir), Path(thumbs_dir)
    if encoder is None:
        from optifit.search.encoders import default_encoder
        encoder = default_encoder()

    with sqlite3.connect(db_path) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'frames'").fetchone():
            raise RuntimeError("No 'frames' table: run `uv run optifit-prepare` first.")
        create_table(conn)
    conn.close()

    engine = SearchEngine(db_path, encoder, index_path)
    app = FastAPI(title="OptiFit API", version="1.0",
                  description="Discover, compare and match optical frames.")
    app.state.engine = engine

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
            lo, hi = conn.execute("SELECT MIN(price), MAX(price) FROM frames").fetchone()
            out["price"] = {"min": lo, "max": hi}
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
        sort: Literal["featured", "price_asc", "price_desc", "rating", "name"] = "featured",
        group: bool = True,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 24,
    ):
        where, args = [], []
        chosen = {"brand": brand, "shape": shape, "material_family": material_family,
                  "gender": gender, "fit": fit, "colour_family": colour_family}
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
        finally:
            conn.close()
        f["thumbnail"] = image_url(f.pop("thumbnail_path"), 480)
        for key in ("is_smart",):
            f[key] = bool(f[key])
        for key in ("blue_block", "clip_on"):
            f[key] = None if f[key] is None else bool(f[key])
        images = [i for i in images
                  if not is_video(images_dir / i["image_path"].split("/", 1)[-1])]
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
                       "distribution": {str(k): dist.get(k, 0) for k in range(5, 0, -1)}}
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
                f"SELECT * FROM {REVIEWS_TABLE} WHERE product_id = ? ORDER BY {order} LIMIT ?",
                (product_id, limit))]
        finally:
            conn.close()
        for r in rows:
            r["is_sample"] = bool(r["is_sample"])
        return {"items": rows, "count": len(rows)}

    @app.post("/api/products/{product_id}/reviews", status_code=201)
    def add_review(product_id: int, review: ReviewIn):
        conn = db()
        try:
            if not conn.execute("SELECT 1 FROM frames WHERE id = ?", (product_id,)).fetchone():
                raise HTTPException(404, f"No frame with id {product_id}")
            cur = conn.execute(
                f"INSERT INTO {REVIEWS_TABLE} (product_id, author, rating, title, body, face_width, "
                f"created_at, is_sample) VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                (product_id, review.author, review.rating, review.title or None, review.body,
                 review.face_width, date.today().isoformat()))
            conn.commit()
            row = dict(conn.execute(f"SELECT * FROM {REVIEWS_TABLE} WHERE id = ?",
                                    (cur.lastrowid,)).fetchone())
        finally:
            conn.close()
        engine.add_review(row["id"], product_id, row["title"], row["body"])
        row["is_sample"] = False
        return row

    @app.get("/api/compare")
    def compare(ids: Annotated[list[int], Query(min_length=2, max_length=4)]):
        out = []
        for pid in ids:
            out.append(product(pid))
        return {"items": out}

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
        limit: Annotated[int, Query(ge=1, le=100)] = 24,
        group: bool = True,
    ):
        filters = {"brand": brand, "shape": shape, "material_family": material_family,
                   "gender": gender, "fit": fit, "price_min": price_min, "price_max": price_max}
        result = engine.search(q, filters, limit=limit, group=group)
        cards = fetch_cards([h.id for h in result.hits])
        items = []
        for h in result.hits:
            c = cards[h.id]
            c.update(score=h.score, why=h.why, variants=h.variants)
            items.append(c)
        return {"query": q, "filters": result.parsed.filters(), "relaxed": result.relaxed,
                "total": result.total, "items": items}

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
            return FileResponse(static_dir / "index.html")

    return app
