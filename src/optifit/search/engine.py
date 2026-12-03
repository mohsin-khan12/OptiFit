"""Hybrid search over the ``frames`` and ``reviews`` tables.

For a query the engine:

1. parses it (``query.parse_query``) into hard filters (brand, shape,
   material family, gender, fit, price, smart, blue light) and free text;
2. scores every frame that passes the filters with
   ``0.55 x cos(query, product paragraph)``
   ``+ 0.25 x max cos(query, any of its reviews)``
   ``+ 0.20 x keyword score`` (SQLite FTS5 BM25, scaled to 0..1)
   ``+ 1.0`` when a model number in the query matches the frame exactly
   ``+ 0.12`` when a colour named in the query matches its colour family;
3. if the filters leave nothing, drops fit, then material, then shape and
   says so (``relaxed``);
4. keeps the best colour of each model (``group=True``) and returns the top
   results, each with why it matched.

Embeddings live in ``data/processed/search_index.npz``. They are rebuilt
when the encoder or the products change; reviews posted later are embedded
on arrival.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from optifit.data.load_raw import PROJECT_ROOT
from optifit.search.query import ParsedQuery, normalise_model, parse_query

log = logging.getLogger(__name__)

DEFAULT_INDEX = PROJECT_ROOT / "data" / "processed" / "search_index.npz"
W_PRODUCT, W_REVIEW, W_KEYWORD, W_MODEL, W_COLOUR = 0.55, 0.25, 0.20, 1.0, 0.12
FTS_TABLE = "frames_fts"
FTS_COLUMNS = ["brand", "model", "name", "colour", "material", "shape", "description", "reviews"]
FTS_WEIGHTS = [2.0, 6.0, 4.0, 2.0, 2.0, 2.0, 1.0, 0.5]
RELAX_ORDER = ["fit", "material_family", "shape"]


def review_text(title: str | None, body: str) -> str:
    return f"{title}. {body}" if title else body


@dataclass
class Hit:
    id: int
    score: float
    why: dict = field(default_factory=dict)
    variants: int = 1


@dataclass
class SearchResult:
    parsed: ParsedQuery
    hits: list[Hit]
    total: int
    relaxed: list[str]


class SearchEngine:
    def __init__(self, db_path: Path, encoder, index_path: Path = DEFAULT_INDEX):
        self.db_path = Path(db_path)
        self.index_path = Path(index_path)
        self.encoder = encoder
        self._lock = threading.RLock()
        self._load()

    # ------------------------------------------------------------------ build
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _load(self) -> None:
        conn = self._connect()
        try:
            frames = [dict(r) for r in conn.execute("SELECT * FROM frames ORDER BY id")]
            reviews = [dict(r) for r in conn.execute(
                "SELECT id, product_id, title, body FROM reviews ORDER BY id")]
        finally:
            conn.close()
        self.frames = frames
        self.ids = np.array([f["id"] for f in frames], dtype=np.int64)
        self.pos = {fid: i for i, fid in enumerate(self.ids.tolist())}
        col = lambda k: np.array([f[k] if f[k] is not None else "" for f in frames], dtype=object)
        self.brand, self.shape = col("brand"), col("shape")
        self.material_family, self.gender, self.fit = col("material_family"), col("gender"), col("fit")
        self.colour_family = col("colour_family")
        self.price = np.array([f["price"] if f["price"] is not None else np.nan for f in frames])
        self.price_hi = np.array([f["price_max"] if f["price_max"] is not None else np.nan
                                  for f in frames])
        self.is_smart = np.array([bool(f["is_smart"]) for f in frames])
        self.blue_block = np.array([bool(f["blue_block"]) for f in frames])
        self.model_key = [normalise_model(f["model"] or "") for f in frames]
        self.group_key = [(f["brand"], f["model"] or f"id{f['id']}") for f in frames]
        self._load_embeddings(reviews)
        self._build_fts(reviews)

    def _load_embeddings(self, reviews: list[dict]) -> None:
        cached = None
        if self.index_path.exists():
            data = np.load(self.index_path, allow_pickle=False)
            if (str(data["encoder"]) == self.encoder.name
                    and np.array_equal(data["product_ids"], self.ids)
                    and data["product_vecs"].shape[0] == len(self.ids)):
                cached = data
        if cached is not None:
            self.product_vecs = cached["product_vecs"]
            known = dict(zip(cached["review_ids"].tolist(), cached["review_vecs"]))
        else:
            log.info("Embedding %d product descriptions ...", len(self.frames))
            self.product_vecs = self.encoder.encode([f["description"] for f in self.frames])
            known = {}
        missing = [r for r in reviews if r["id"] not in known]
        if missing:
            log.info("Embedding %d reviews ...", len(missing))
            vecs = self.encoder.encode([review_text(r["title"], r["body"]) for r in missing])
            known.update({r["id"]: v for r, v in zip(missing, vecs)})
        reviews = [r for r in reviews if r["product_id"] in self.pos]
        self.review_ids = np.array([r["id"] for r in reviews], dtype=np.int64)
        self.review_pos = np.array([self.pos[r["product_id"]] for r in reviews], dtype=np.int64)
        self.review_texts = [review_text(r["title"], r["body"]) for r in reviews]
        dim = self.product_vecs.shape[1]
        self.review_vecs = (np.stack([known[r["id"]] for r in reviews]).astype(np.float32)
                            if reviews else np.zeros((0, dim), dtype=np.float32))
        if cached is None or missing:
            self._save()

    def _save(self) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp.npz")
        np.savez(tmp, encoder=np.array(self.encoder.name), product_ids=self.ids,
                 product_vecs=self.product_vecs, review_ids=self.review_ids,
                 review_vecs=self.review_vecs)
        tmp.replace(self.index_path)

    def _build_fts(self, reviews: list[dict]) -> None:
        by_product: dict[int, list[str]] = {}
        for r in reviews:
            by_product.setdefault(r["product_id"], []).append(review_text(r["title"], r["body"]))
        conn = self._connect()
        try:
            conn.execute(f"DROP TABLE IF EXISTS {FTS_TABLE}")
            conn.execute(f"CREATE VIRTUAL TABLE {FTS_TABLE} USING fts5("
                         f"{', '.join(FTS_COLUMNS)}, tokenize='porter unicode61')")
            conn.executemany(
                f"INSERT INTO {FTS_TABLE} (rowid, {', '.join(FTS_COLUMNS)}) "
                f"VALUES (?, {', '.join('?' for _ in FTS_COLUMNS)})",
                [(f["id"], f["brand"], f["model"], f["name"], f["colour"], f["material"],
                  f["shape"], f["description"], " ".join(by_product.get(f["id"], [])))
                 for f in self.frames])
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------- updates
    def add_review(self, review_id: int, product_id: int, title: str | None, body: str) -> None:
        """Make a newly posted review searchable."""
        if product_id not in self.pos:
            return
        text = review_text(title, body)
        vec = self.encoder.encode([text])
        with self._lock:
            self.review_ids = np.append(self.review_ids, review_id)
            self.review_pos = np.append(self.review_pos, self.pos[product_id])
            self.review_vecs = np.vstack([self.review_vecs, vec]).astype(np.float32)
            self.review_texts.append(text)
            conn = self._connect()
            try:
                conn.execute(f"UPDATE {FTS_TABLE} SET reviews = reviews || ' ' || ? WHERE rowid = ?",
                             (text, product_id))
                conn.commit()
            finally:
                conn.close()
            self._save()

    # -------------------------------------------------------------- search
    def _mask(self, p: ParsedQuery, skip: set[str] = frozenset()) -> np.ndarray:
        m = np.ones(len(self.ids), dtype=bool)
        if p.brand:
            m &= np.isin(self.brand, p.brand)
        if p.shape and "shape" not in skip:
            m &= np.isin(self.shape, p.shape)
        if p.material_family and "material_family" not in skip:
            fams = set(p.material_family)
            if "Metal" in fams:
                fams.add("Titanium")
            m &= np.isin(self.material_family, list(fams))
        if p.gender:
            g = set(p.gender)
            if g & {"Men", "Women"}:
                g.add("Unisex")
            m &= np.isin(self.gender, list(g))
        if p.fit and "fit" not in skip:
            m &= np.isin(self.fit, p.fit)
        if p.price_max is not None:
            m &= np.nan_to_num(self.price, nan=np.inf) <= p.price_max
        if p.price_min is not None:
            m &= np.nan_to_num(self.price_hi, nan=-np.inf) >= p.price_min
        if p.smart:
            m &= self.is_smart
        if p.blue_block:
            m &= self.blue_block
        return m

    def _keyword_scores(self, text: str) -> np.ndarray:
        scores = np.zeros(len(self.ids))
        terms = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1]
        if not terms:
            return scores
        match = " OR ".join(f'"{t}"*' for t in terms)
        weights = ", ".join(str(w) for w in FTS_WEIGHTS)
        conn = self._connect()
        try:
            rows = conn.execute(f"SELECT rowid, -bm25({FTS_TABLE}, {weights}) AS s FROM {FTS_TABLE} "
                                f"WHERE {FTS_TABLE} MATCH ?", (match,)).fetchall()
        except sqlite3.OperationalError:
            rows = []
        finally:
            conn.close()
        for rowid, s in rows:
            if rowid in self.pos:
                scores[self.pos[rowid]] = s
        top = scores.max()
        return scores / top if top > 0 else scores

    def search(self, query: str, filters: dict | None = None, limit: int = 24,
               group: bool = True) -> SearchResult:
        p = parse_query(query)
        for key, value in (filters or {}).items():  # explicit UI filters win
            if value not in (None, [], ""):
                setattr(p, key, value)

        mask, relaxed = self._mask(p), []
        for key in RELAX_ORDER:
            if mask.any():
                break
            if getattr(p, key):
                relaxed.append(key)
                mask = self._mask(p, set(relaxed))

        with self._lock:
            text = p.text or p.raw
            n = len(self.ids)
            if text.strip():
                qv = self.encoder.encode([text])[0]
                sem_p = self.product_vecs @ qv
                sem_r = np.zeros(n)
                best_review = np.full(n, -1)
                if len(self.review_vecs):
                    rs = self.review_vecs @ qv
                    order = np.argsort(rs)  # ascending, so the best review is written last
                    sem_r[self.review_pos[order]] = np.maximum(rs[order], 0)
                    best_review[self.review_pos[order]] = order
                kw = self._keyword_scores(text)
            else:
                sem_p, sem_r, kw, best_review = np.zeros(n), np.zeros(n), np.zeros(n), np.full(n, -1)
            model_hit = np.array([bool(k) and k in p.models for k in self.model_key])
            colour_hit = np.isin(self.colour_family, p.colour) if p.colour else np.zeros(n, bool)
            score = (W_PRODUCT * sem_p + W_REVIEW * sem_r + W_KEYWORD * kw + W_MODEL * model_hit
                     + W_COLOUR * colour_hit)
            review_texts = self.review_texts

        idx = np.flatnonzero(mask)
        idx = idx[np.argsort(-score[idx], kind="stable")]
        hits, seen = [], {}
        for i in idx:
            key = self.group_key[i]
            if group and key in seen:
                seen[key].variants += 1
                continue
            why = {"filters": p.filters()}
            if model_hit[i]:
                why["model"] = True
            if colour_hit[i]:
                why["colour"] = self.frames[i]["colour"]
            if best_review[i] >= 0 and sem_r[i] >= 0.35 and sem_r[i] >= sem_p[i] - 0.05:
                why["review"] = review_texts[best_review[i]]
            terms = [t for t in re.findall(r"[a-z]{3,}", text.lower())
                     if t in (self.frames[i]["description"] or "").lower()]
            if terms:
                why["terms"] = sorted(set(terms))
            hit = Hit(id=int(self.ids[i]), score=round(float(score[i]), 4), why=why)
            seen[key] = hit
            hits.append(hit)
        return SearchResult(parsed=p, hits=hits[:limit], total=len(hits), relaxed=relaxed)
