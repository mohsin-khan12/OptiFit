"""Hybrid search over the ``frames`` and ``reviews`` tables.

For a query the engine:

1. parses it (``query.parse_query``) into hard filters (brand, shape,
   material family, gender, fit, weight, nose pads, activities, sizes,
   price, smart, blue light) and free text;
2. scores every frame that passes the filters with
   ``0.55 x cos(query, product paragraph)``
   ``+ 0.25 x max cos(query, any of its reviews)``
   ``+ 0.20 x keyword score`` (SQLite FTS5 BM25, scaled to 0..1)
   ``+ 1.0`` when a model number in the query matches the frame exactly
   ``+ 0.12`` when a colour named in the query matches its colour family;
3. if the filters leave nothing, drops fit, then weight, then material,
   then shape and says so (``relaxed``);
4. keeps the best colour of each model (``group=True``) and returns the top
   results, each with why it matched and a "% match" (see ``match.py``).

Vector store: the embeddings live in the same SQLite database, in two
sqlite-vec ``vec0`` tables with cosine distance:

* ``vec_products`` - one vector per frame (rowid = ``frames.id``);
* ``vec_reviews``  - one vector per review (rowid = ``reviews.id``).

``vec_meta`` records the encoder and a fingerprint of the product
paragraphs; when either changes the vectors are rebuilt. Reviews that are
missing from ``vec_reviews`` are embedded at start-up, and a review posted
through the API is embedded and inserted at once. A query is answered with
a k-nearest-neighbour ``MATCH`` over the vectors (or a full
``vec_distance_cosine`` scan above sqlite-vec's k limit), so the similarity
search itself runs inside SQLite.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import sqlite_vec

from optifit.data.reviews import review_search_text
from optifit.search.match import match as match_info
from optifit.search.query import ParsedQuery, normalise_model, parse_query

log = logging.getLogger(__name__)

W_PRODUCT, W_REVIEW, W_KEYWORD, W_MODEL, W_COLOUR = 0.55, 0.25, 0.20, 1.0, 0.12
FTS_TABLE = "frames_fts"
FTS_COLUMNS = ["brand", "model", "name", "colour", "material", "shape", "description", "reviews"]
FTS_WEIGHTS = [2.0, 6.0, 4.0, 2.0, 2.0, 2.0, 1.0, 0.5]
RELAX_ORDER = ["fit", "weight_class", "material_family", "shape"]
REVIEW_COLUMNS = "id, product_id, title, body, comfort, sports_use, age_effect"
VEC_PRODUCTS, VEC_REVIEWS, VEC_META = "vec_products", "vec_reviews", "vec_meta"
KNN_MAX = 4096  # sqlite-vec's largest k; above it the engine scans with vec_distance_cosine


def review_text(review: dict) -> str:
    """Title, body and the structured ratings in words."""
    return review_search_text(review)


def connect(db_path: Path) -> sqlite3.Connection:
    """A connection with the sqlite-vec extension loaded."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    return conn


def blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


@dataclass
class Hit:
    id: int
    score: float
    why: dict = field(default_factory=dict)
    variants: int = 1
    match: dict = field(default_factory=dict)  # "% match" and what it is made of


@dataclass
class SearchResult:
    parsed: ParsedQuery
    hits: list[Hit]
    total: int
    relaxed: list[str]


class SearchEngine:
    def __init__(self, db_path: Path, encoder):
        self.db_path = Path(db_path)
        self.encoder = encoder
        self._lock = threading.RLock()
        self._load()

    # ------------------------------------------------------------------ build
    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def _load(self) -> None:
        conn = self._connect()
        try:
            frames = [dict(r) for r in conn.execute("SELECT * FROM frames ORDER BY id")]
            reviews = [dict(r) for r in conn.execute(
                f"SELECT {REVIEW_COLUMNS} FROM reviews ORDER BY id")]
        finally:
            conn.close()
        self.frames = frames
        self.ids = np.array([f["id"] for f in frames], dtype=np.int64)
        self.pos = {fid: i for i, fid in enumerate(self.ids.tolist())}
        col = lambda k: np.array([f[k] if f[k] is not None else "" for f in frames], dtype=object)
        self.brand, self.shape = col("brand"), col("shape")
        self.material_family, self.gender, self.fit = col("material_family"), col("gender"), col("fit")
        self.colour_family = col("colour_family")
        self.weight_class, self.nose_pad = col("weight_class"), col("nose_pad")
        self.activities = [set((f["activities"] or "").split(", ")) - {""} for f in frames]
        num = lambda k: np.array([f[k] if f[k] is not None else np.nan for f in frames], dtype=float)
        self.lens, self.bridge, self.temple = num("lens_width"), num("bridge"), num("temple")
        self.price = np.array([f["price"] if f["price"] is not None else np.nan for f in frames])
        self.price_hi = np.array([f["price_max"] if f["price_max"] is not None else np.nan
                                  for f in frames])
        self.is_smart = np.array([bool(f["is_smart"]) for f in frames])
        self.blue_block = np.array([bool(f["blue_block"]) for f in frames])
        self.model_key = [normalise_model(f["model"] or "") for f in frames]
        self.group_key = [(f["brand"], f["model"] or f"id{f['id']}") for f in frames]
        reviews = [r for r in reviews if r["product_id"] in self.pos]
        self.review_pos = {r["id"]: self.pos[r["product_id"]] for r in reviews}
        self.review_texts = {r["id"]: review_text(r) for r in reviews}
        self._sync_vectors(reviews)
        self._build_fts(reviews)

    @property
    def review_ids(self) -> list[int]:
        return list(self.review_texts)

    def _fingerprint(self) -> str:
        h = hashlib.sha1(self.encoder.name.encode())
        for f in self.frames:
            h.update(f"{f['id']}\x1f{f['description']}\x1e".encode())
        return h.hexdigest()

    def _sync_vectors(self, reviews: list[dict]) -> None:
        """Bring vec_products and vec_reviews in line with the tables and the encoder."""
        conn = self._connect()
        try:
            conn.execute(f"CREATE TABLE IF NOT EXISTS {VEC_META} (key TEXT PRIMARY KEY, value TEXT)")
            meta = dict(conn.execute(f"SELECT key, value FROM {VEC_META}").fetchall())
            fingerprint = self._fingerprint()
            if meta.get("fingerprint") != fingerprint:
                log.info("Embedding %d product descriptions ...", len(self.frames))
                vecs = self.encoder.encode([f["description"] for f in self.frames])
                dim = int(vecs.shape[1]) if len(vecs) else int(getattr(self.encoder, "dim", 384))
                for table in (VEC_PRODUCTS, VEC_REVIEWS):
                    conn.execute(f"DROP TABLE IF EXISTS {table}")
                    conn.execute(f"CREATE VIRTUAL TABLE {table} USING vec0("
                                 f"embedding float[{dim}] distance_metric=cosine)")
                conn.executemany(f"INSERT INTO {VEC_PRODUCTS} (rowid, embedding) VALUES (?, ?)",
                                 [(int(i), blob(v)) for i, v in zip(self.ids, vecs)])
                conn.executemany(f"INSERT OR REPLACE INTO {VEC_META} VALUES (?, ?)",
                                 [("encoder", self.encoder.name), ("dim", str(dim)),
                                  ("fingerprint", fingerprint)])
            stored = {r[0] for r in conn.execute(f"SELECT rowid FROM {VEC_REVIEWS}")}
            wanted = {r["id"] for r in reviews}
            stale = stored - wanted
            if stale:
                conn.executemany(f"DELETE FROM {VEC_REVIEWS} WHERE rowid = ?",
                                 [(i,) for i in stale])
            missing = [r for r in reviews if r["id"] not in stored]
            if missing:
                log.info("Embedding %d reviews ...", len(missing))
                vecs = self.encoder.encode([self.review_texts[r["id"]] for r in missing])
                conn.executemany(f"INSERT INTO {VEC_REVIEWS} (rowid, embedding) VALUES (?, ?)",
                                 [(r["id"], blob(v)) for r, v in zip(missing, vecs)])
            conn.commit()
        finally:
            conn.close()

    def _build_fts(self, reviews: list[dict]) -> None:
        by_product: dict[int, list[str]] = {}
        for r in reviews:
            by_product.setdefault(r["product_id"], []).append(self.review_texts[r["id"]])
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
    def add_review(self, review: dict) -> None:
        """Make a newly posted review searchable (``review`` has the reviews columns)."""
        review_id, product_id = review["id"], review["product_id"]
        if product_id not in self.pos:
            return
        text = review_text(review)
        vec = self.encoder.encode([text])[0]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"INSERT OR REPLACE INTO {VEC_REVIEWS} (rowid, embedding) VALUES (?, ?)",
                             (review_id, blob(vec)))
                conn.execute(f"UPDATE {FTS_TABLE} SET reviews = reviews || ' ' || ? WHERE rowid = ?",
                             (text, product_id))
                conn.commit()
            finally:
                conn.close()
            self.review_pos[review_id] = self.pos[product_id]
            self.review_texts[review_id] = text

    # ------------------------------------------------------------- vectors
    def _similar(self, conn: sqlite3.Connection, table: str, qv: np.ndarray) -> list[tuple[int, float]]:
        """(rowid, cosine similarity) for every vector in ``table``, from sqlite-vec."""
        n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if n == 0:
            return []
        if n <= KNN_MAX:
            rows = conn.execute(f"SELECT rowid, distance FROM {table} WHERE embedding MATCH ? "
                                f"AND k = ?", (blob(qv), n)).fetchall()
        else:
            rows = conn.execute(f"SELECT rowid, vec_distance_cosine(embedding, ?) FROM {table}",
                                (blob(qv),)).fetchall()
        return [(rowid, 1.0 - dist) for rowid, dist in rows]

    def _semantic(self, qv: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Per frame: cos to its paragraph, best cos over its reviews, and that review's id."""
        n = len(self.ids)
        sem_p, sem_r, best_review = np.zeros(n), np.zeros(n), np.full(n, -1)
        conn = self._connect()
        try:
            for rowid, sim in self._similar(conn, VEC_PRODUCTS, qv):
                if rowid in self.pos:
                    sem_p[self.pos[rowid]] = sim
            for rowid, sim in self._similar(conn, VEC_REVIEWS, qv):
                i = self.review_pos.get(rowid)
                if i is not None and (best_review[i] < 0 or sim > sem_r[i]):
                    sem_r[i], best_review[i] = max(sim, 0.0), rowid
        finally:
            conn.close()
        return sem_p, sem_r, best_review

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
        if p.weight_class and "weight_class" not in skip:
            m &= np.isin(self.weight_class, p.weight_class)
        if p.nose_pad:
            m &= np.isin(self.nose_pad, p.nose_pad)
        if p.activities:
            want = set(p.activities)
            m &= np.array([want <= a for a in self.activities])
        for values, lo, hi in ((self.lens, p.lens_min, p.lens_max),
                               (self.bridge, p.bridge_min, p.bridge_max),
                               (self.temple, p.temple_min, p.temple_max)):
            if lo is not None:
                m &= np.nan_to_num(values, nan=-np.inf) >= lo
            if hi is not None:
                m &= np.nan_to_num(values, nan=np.inf) <= hi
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
                sem_p, sem_r, best_review = self._semantic(qv)
                kw = self._keyword_scores(text)
            else:
                sem_p, sem_r, kw, best_review = np.zeros(n), np.zeros(n), np.zeros(n), np.full(n, -1)
            model_hit = np.array([bool(k) and k in p.models for k in self.model_key])
            colour_hit = np.isin(self.colour_family, p.colour) if p.colour else np.zeros(n, bool)
            text_score = W_PRODUCT * sem_p + W_REVIEW * sem_r + W_KEYWORD * kw
            score = text_score + W_MODEL * model_hit + W_COLOUR * colour_hit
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
            hit = Hit(id=int(self.ids[i]), score=round(float(score[i]), 4), why=why,
                      match=match_info(p, self.frames[i], float(text_score[i]), bool(model_hit[i])))
            seen[key] = hit
            hits.append(hit)
        return SearchResult(parsed=p, hits=hits[:limit], total=len(hits), relaxed=relaxed)
