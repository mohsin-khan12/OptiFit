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

Arrays: the engine keeps one numpy array per frame column (brand, shape,
price ...), all in the same order as ``self.ids``. Position ``i`` in every
array is the same frame, so a filter is a True/False array ("mask") and the
scores are float arrays of the same length.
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
# parse_query is looked up in this module at search time, so the evaluation
# (optifit.evaluation.search_eval) can swap it for a plain parser.
from optifit.search.query import ParsedQuery, normalise_model, parse_query

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# Step 1. Settings
# ----------------------------------------------------------------------
# Score weights (see the module docstring).
W_PRODUCT = 0.55   # meaning of the product paragraph
W_REVIEW = 0.25    # meaning of its best-matching review
W_KEYWORD = 0.20   # keyword match (BM25)
W_MODEL = 1.0      # exact model number: always on top
W_COLOUR = 0.12    # the colour asked for

# The keyword index (SQLite FTS5) and how much a hit in each column counts.
FTS_TABLE = "frames_fts"
FTS_COLUMNS = ["brand", "model", "name", "colour", "material", "shape", "description", "reviews"]
FTS_WEIGHTS = [2.0, 6.0, 4.0, 2.0, 2.0, 2.0, 1.0, 0.5]

# When nothing passes the filters, these are dropped one at a time, in this order.
RELAX_ORDER = ["fit", "weight_class", "material_family", "shape"]

# A review is quoted as the reason for a match when it is this similar to the
# query, and not clearly less similar than the product paragraph itself.
REVIEW_QUOTE_MIN = 0.35
REVIEW_QUOTE_SLACK = 0.05

REVIEW_COLUMNS = "id, product_id, title, body, comfort, sports_use, age_effect"
VEC_PRODUCTS, VEC_REVIEWS, VEC_META = "vec_products", "vec_reviews", "vec_meta"
KNN_MAX = 4096  # sqlite-vec's largest k; above it the engine scans with vec_distance_cosine


# ----------------------------------------------------------------------
# Step 2. Small helpers and the result types
# ----------------------------------------------------------------------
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


def blob(vector: np.ndarray) -> bytes:
    """A vector as the raw float32 bytes sqlite-vec stores."""
    return np.asarray(vector, dtype=np.float32).tobytes()


def text_column(frames: list[dict], key: str) -> np.ndarray:
    """One text column of every frame as an array ('' where it is missing)."""
    return np.array([f[key] if f[key] is not None else "" for f in frames], dtype=object)


def number_column(frames: list[dict], key: str) -> np.ndarray:
    """One number column of every frame as an array (NaN where it is missing)."""
    return np.array([f[key] if f[key] is not None else np.nan for f in frames], dtype=float)


def at_least(values: np.ndarray, low: float) -> np.ndarray:
    """values >= low; a missing value (NaN) counts as not meeting it."""
    return np.nan_to_num(values, nan=-np.inf) >= low


def at_most(values: np.ndarray, high: float) -> np.ndarray:
    """values <= high; a missing value (NaN) counts as not meeting it."""
    return np.nan_to_num(values, nan=np.inf) <= high


@dataclass
class Hit:
    """One search result."""

    id: int
    score: float
    why: dict = field(default_factory=dict)
    variants: int = 1  # how many colours of this model matched
    match: dict = field(default_factory=dict)  # "% match" and what it is made of


@dataclass
class SearchResult:
    parsed: ParsedQuery
    hits: list[Hit]
    total: int
    relaxed: list[str]


# ----------------------------------------------------------------------
# Step 3. The search engine
# ----------------------------------------------------------------------
class SearchEngine:
    def __init__(self, db_path: Path, encoder):
        self.db_path = Path(db_path)
        self.encoder = encoder
        # A posted review changes the review lookups; the lock stops a search
        # from reading them halfway through that change.
        self._lock = threading.RLock()
        self._load()

    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    # --- 3a. Load the frames and reviews, and build the indexes ---
    def _load(self) -> None:
        conn = self._connect()
        try:
            frames = [dict(r) for r in conn.execute("SELECT * FROM frames ORDER BY id")]
            reviews = [dict(r) for r in conn.execute(
                f"SELECT {REVIEW_COLUMNS} FROM reviews ORDER BY id")]
        finally:
            conn.close()

        # Frames, in id order, and the position of each id in the arrays below.
        self.frames = frames
        self.ids = np.array([f["id"] for f in frames], dtype=np.int64)
        self.pos = {frame_id: i for i, frame_id in enumerate(self.ids.tolist())}

        # One array per column used by the filters.
        self.brand = text_column(frames, "brand")
        self.shape = text_column(frames, "shape")
        self.material_family = text_column(frames, "material_family")
        self.gender = text_column(frames, "gender")
        self.fit = text_column(frames, "fit")
        self.colour_family = text_column(frames, "colour_family")
        self.weight_class = text_column(frames, "weight_class")
        self.nose_pad = text_column(frames, "nose_pad")
        # "Everyday, Sport" -> {"Everyday", "Sport"}
        self.activities = [set((f["activities"] or "").split(", ")) - {""} for f in frames]
        self.lens = number_column(frames, "lens_width")
        self.bridge = number_column(frames, "bridge")
        self.temple = number_column(frames, "temple")
        self.price = number_column(frames, "price")
        self.price_hi = number_column(frames, "price_max")
        self.is_smart = np.array([bool(f["is_smart"]) for f in frames])
        self.blue_block = np.array([bool(f["blue_block"]) for f in frames])
        # "OX-8156" -> "ox8156", to compare model numbers however they are typed.
        self.model_key = [normalise_model(f["model"] or "") for f in frames]
        # The colours of one model share this key, so they can be shown once.
        self.group_key = [(f["brand"], f["model"] or f"id{f['id']}") for f in frames]

        # Reviews: which frame each belongs to, and its search text.
        reviews = [r for r in reviews if r["product_id"] in self.pos]
        self.review_pos = {r["id"]: self.pos[r["product_id"]] for r in reviews}
        self.review_texts = {r["id"]: review_text(r) for r in reviews}

        self._sync_vectors(reviews)
        self._build_fts(reviews)

    @property
    def review_ids(self) -> list[int]:
        return list(self.review_texts)

    def _fingerprint(self) -> str:
        """Changes when the encoder or any product paragraph changes."""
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

            # 1. Products: re-embed them all when the paragraphs or the encoder changed.
            #    The review vectors come from the same encoder, so they are redone too.
            fingerprint = self._fingerprint()
            if meta.get("fingerprint") != fingerprint:
                log.info("Embedding %d product descriptions ...", len(self.frames))
                vectors = self.encoder.encode([f["description"] for f in self.frames])
                if len(vectors):
                    dim = int(vectors.shape[1])
                else:
                    dim = int(getattr(self.encoder, "dim", 384))
                for table in (VEC_PRODUCTS, VEC_REVIEWS):
                    conn.execute(f"DROP TABLE IF EXISTS {table}")
                    conn.execute(f"CREATE VIRTUAL TABLE {table} USING vec0("
                                 f"embedding float[{dim}] distance_metric=cosine)")
                conn.executemany(f"INSERT INTO {VEC_PRODUCTS} (rowid, embedding) VALUES (?, ?)",
                                 [(int(i), blob(v)) for i, v in zip(self.ids, vectors)])
                conn.executemany(f"INSERT OR REPLACE INTO {VEC_META} VALUES (?, ?)",
                                 [("encoder", self.encoder.name), ("dim", str(dim)),
                                  ("fingerprint", fingerprint)])

            # 2. Reviews: drop vectors of deleted reviews, embed the new ones.
            stored = {row[0] for row in conn.execute(f"SELECT rowid FROM {VEC_REVIEWS}")}
            wanted = {r["id"] for r in reviews}
            deleted = stored - wanted
            if deleted:
                conn.executemany(f"DELETE FROM {VEC_REVIEWS} WHERE rowid = ?",
                                 [(i,) for i in deleted])
            new = [r for r in reviews if r["id"] not in stored]
            if new:
                log.info("Embedding %d reviews ...", len(new))
                vectors = self.encoder.encode([self.review_texts[r["id"]] for r in new])
                conn.executemany(f"INSERT INTO {VEC_REVIEWS} (rowid, embedding) VALUES (?, ?)",
                                 [(r["id"], blob(v)) for r, v in zip(new, vectors)])
            conn.commit()
        finally:
            conn.close()

    def _build_fts(self, reviews: list[dict]) -> None:
        """Rebuild the keyword index: one row per frame, with its reviews' text."""
        review_text_by_frame: dict[int, list[str]] = {}
        for r in reviews:
            review_text_by_frame.setdefault(r["product_id"], []).append(self.review_texts[r["id"]])
        rows = [(f["id"], f["brand"], f["model"], f["name"], f["colour"], f["material"],
                 f["shape"], f["description"], " ".join(review_text_by_frame.get(f["id"], [])))
                for f in self.frames]
        conn = self._connect()
        try:
            conn.execute(f"DROP TABLE IF EXISTS {FTS_TABLE}")
            conn.execute(f"CREATE VIRTUAL TABLE {FTS_TABLE} USING fts5("
                         f"{', '.join(FTS_COLUMNS)}, tokenize='porter unicode61')")
            conn.executemany(
                f"INSERT INTO {FTS_TABLE} (rowid, {', '.join(FTS_COLUMNS)}) "
                f"VALUES (?, {', '.join('?' for _ in FTS_COLUMNS)})", rows)
            conn.commit()
        finally:
            conn.close()

    # --- 3b. A review posted on the website ---
    def add_review(self, review: dict) -> None:
        """Make a newly posted review searchable (``review`` has the reviews columns)."""
        review_id, product_id = review["id"], review["product_id"]
        if product_id not in self.pos:
            return
        text = review_text(review)
        vector = self.encoder.encode([text])[0]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"INSERT OR REPLACE INTO {VEC_REVIEWS} (rowid, embedding) VALUES (?, ?)",
                             (review_id, blob(vector)))
                conn.execute(f"UPDATE {FTS_TABLE} SET reviews = reviews || ' ' || ? WHERE rowid = ?",
                             (text, product_id))
                conn.commit()
            finally:
                conn.close()
            self.review_pos[review_id] = self.pos[product_id]
            self.review_texts[review_id] = text

    # --- 3c. Meaning: cosine similarity from the vector tables ---
    def _similar(self, conn: sqlite3.Connection, table: str,
                 query_vector: np.ndarray) -> list[tuple[int, float]]:
        """(rowid, cosine similarity) for every vector in ``table``, from sqlite-vec."""
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if count == 0:
            return []
        if count <= KNN_MAX:
            rows = conn.execute(f"SELECT rowid, distance FROM {table} WHERE embedding MATCH ? "
                                f"AND k = ?", (blob(query_vector), count)).fetchall()
        else:
            rows = conn.execute(f"SELECT rowid, vec_distance_cosine(embedding, ?) FROM {table}",
                                (blob(query_vector),)).fetchall()
        # sqlite-vec gives a cosine *distance*; similarity = 1 - distance.
        return [(rowid, 1.0 - distance) for rowid, distance in rows]

    def _semantic(self, query_vector: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Per frame: cos to its paragraph, best cos over its reviews, and that review's id.

        A frame with no review keeps 0 and review id -1.
        """
        n = len(self.ids)
        product_similarity = np.zeros(n)
        review_similarity = np.zeros(n)
        best_review = np.full(n, -1)
        conn = self._connect()
        try:
            for rowid, similarity in self._similar(conn, VEC_PRODUCTS, query_vector):
                if rowid in self.pos:
                    product_similarity[self.pos[rowid]] = similarity
            for rowid, similarity in self._similar(conn, VEC_REVIEWS, query_vector):
                i = self.review_pos.get(rowid)
                if i is None:
                    continue
                # Keep the most similar review of each frame.
                if best_review[i] < 0 or similarity > review_similarity[i]:
                    review_similarity[i] = max(similarity, 0.0)
                    best_review[i] = rowid
        finally:
            conn.close()
        return product_similarity, review_similarity, best_review

    # --- 3d. Filters ---
    def _mask(self, p: ParsedQuery, skip: set[str] = frozenset()) -> np.ndarray:
        """True for each frame that passes every filter in ``p`` (except those in ``skip``)."""
        mask = np.ones(len(self.ids), dtype=bool)
        if p.brand:
            mask &= np.isin(self.brand, p.brand)
        if p.shape and "shape" not in skip:
            mask &= np.isin(self.shape, p.shape)
        if p.material_family and "material_family" not in skip:
            families = set(p.material_family)
            if "Metal" in families:  # titanium is a metal too
                families.add("Titanium")
            mask &= np.isin(self.material_family, list(families))
        if p.gender:
            genders = set(p.gender)
            if genders & {"Men", "Women"}:  # unisex frames suit both
                genders.add("Unisex")
            mask &= np.isin(self.gender, list(genders))
        if p.fit and "fit" not in skip:
            mask &= np.isin(self.fit, p.fit)
        # Price: a frame with a price range counts if any part of the range fits.
        if p.price_max is not None:
            mask &= at_most(self.price, p.price_max)
        if p.price_min is not None:
            mask &= at_least(self.price_hi, p.price_min)
        if p.weight_class and "weight_class" not in skip:
            mask &= np.isin(self.weight_class, p.weight_class)
        if p.nose_pad:
            mask &= np.isin(self.nose_pad, p.nose_pad)
        if p.activities:  # the frame must suit every activity asked for
            wanted = set(p.activities)
            mask &= np.array([wanted <= suited for suited in self.activities])
        for values, low, high in ((self.lens, p.lens_min, p.lens_max),
                                  (self.bridge, p.bridge_min, p.bridge_max),
                                  (self.temple, p.temple_min, p.temple_max)):
            if low is not None:
                mask &= at_least(values, low)
            if high is not None:
                mask &= at_most(values, high)
        if p.smart:
            mask &= self.is_smart
        if p.blue_block:
            mask &= self.blue_block
        return mask

    # --- 3e. Keywords: BM25 from SQLite FTS5 ---
    def _keyword_scores(self, text: str) -> np.ndarray:
        """A 0..1 keyword score per frame (the best match gets 1)."""
        scores = np.zeros(len(self.ids))
        terms = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1]
        if not terms:
            return scores
        # "light"* OR "titanium"* : any term, also as the start of a longer word.
        fts_query = " OR ".join(f'"{t}"*' for t in terms)
        weights = ", ".join(str(w) for w in FTS_WEIGHTS)
        conn = self._connect()
        try:
            # bm25() is lower for better matches, so it is negated.
            rows = conn.execute(f"SELECT rowid, -bm25({FTS_TABLE}, {weights}) AS s FROM {FTS_TABLE} "
                                f"WHERE {FTS_TABLE} MATCH ?", (fts_query,)).fetchall()
        except sqlite3.OperationalError:
            rows = []
        finally:
            conn.close()
        for rowid, score in rows:
            if rowid in self.pos:
                scores[self.pos[rowid]] = score
        top = scores.max()
        if top > 0:
            return scores / top
        return scores

    # --- 3f. The search itself ---
    def search(self, query: str, filters: dict | None = None, limit: int = 24,
               group: bool = True) -> SearchResult:
        # 1. Understand the query; filters picked on the page win over the words.
        p = parse_query(query)
        for key, value in (filters or {}).items():
            if value not in (None, [], ""):
                setattr(p, key, value)

        # 2. Filter; if nothing is left, drop filters in RELAX_ORDER until something is.
        mask = self._mask(p)
        relaxed = []
        for key in RELAX_ORDER:
            if mask.any():
                break
            if getattr(p, key):
                relaxed.append(key)
                mask = self._mask(p, set(relaxed))

        # 3. Score every frame.
        with self._lock:
            text = p.text or p.raw
            n = len(self.ids)
            if text.strip():
                query_vector = self.encoder.encode([text])[0]
                product_sim, review_sim, best_review = self._semantic(query_vector)
                keyword = self._keyword_scores(text)
            else:  # filters only, no words: every frame scores 0
                product_sim, review_sim, keyword = np.zeros(n), np.zeros(n), np.zeros(n)
                best_review = np.full(n, -1)
            model_hit = np.array([bool(key) and key in p.models for key in self.model_key])
            if p.colour:
                colour_hit = np.isin(self.colour_family, p.colour)
            else:
                colour_hit = np.zeros(n, bool)
            text_score = W_PRODUCT * product_sim + W_REVIEW * review_sim + W_KEYWORD * keyword
            score = text_score + W_MODEL * model_hit + W_COLOUR * colour_hit
            review_texts = self.review_texts

        # 4. Best first; with ``group`` on, one colour per model.
        kept = np.flatnonzero(mask)
        kept = kept[np.argsort(-score[kept], kind="stable")]
        hits = []
        hit_by_model: dict[tuple, Hit] = {}
        for i in kept:
            model = self.group_key[i]
            if group and model in hit_by_model:
                hit_by_model[model].variants += 1
                continue
            frame = self.frames[i]

            # Why it matched, shown under the result card.
            why = {"filters": p.filters()}
            if model_hit[i]:
                why["model"] = True
            if colour_hit[i]:
                why["colour"] = frame["colour"]
            if (best_review[i] >= 0 and review_sim[i] >= REVIEW_QUOTE_MIN
                    and review_sim[i] >= product_sim[i] - REVIEW_QUOTE_SLACK):
                why["review"] = review_texts[best_review[i]]
            description = (frame["description"] or "").lower()
            terms = [t for t in re.findall(r"[a-z]{3,}", text.lower()) if t in description]
            if terms:
                why["terms"] = sorted(set(terms))

            hit = Hit(id=int(self.ids[i]), score=round(float(score[i]), 4), why=why,
                      match=match_info(p, frame, float(text_score[i]), bool(model_hit[i])))
            hit_by_model[model] = hit
            hits.append(hit)
        return SearchResult(parsed=p, hits=hits[:limit], total=len(hits), relaxed=relaxed)
