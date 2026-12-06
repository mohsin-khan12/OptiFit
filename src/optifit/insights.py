"""Review intelligence: sentiment and themes for every review, summed up per frame.

``uv run optifit-insights`` (also run by ``optifit-prepare``) fills the
``review_insights`` table, one row per review. Reviews posted on the website
are analysed as they are saved.

* **Sentiment** comes from a local RoBERTa model fine-tuned for
  positive / neutral / negative (``cardiffnlp/twitter-roberta-base-sentiment-latest``,
  about 500 MB, downloaded once from Hugging Face, then offline). The whole
  review (title and text) gets one label; each sentence of the text also gets
  its own, so a 4-star review can still name a complaint.
* **Themes**: each sentence is matched to six themes (comfort, fit, weight,
  durability, style, value) with the MiniLM sentence model the search already
  uses: the cosine similarity to a few example sentences per theme. A short
  keyword list per theme backs it up, so "overpriced" is always about value.
* **Per frame** (``product_insights``): % positive / neutral / negative, how
  often each theme comes up and how positively, and the most common praise and
  complaint with a quote.

``OPTIFIT_SENTIMENT=lexicon`` swaps the model for a small word list (used by
the tests and when the model cannot be loaded). ``ReviewSummarizer`` writes an
optional one-line summary per frame with Claude, only when ANTHROPIC_API_KEY is
set, cached until the frame gets a new review.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from optifit.data.load_raw import DEFAULT_DB
from optifit.data.reviews import REVIEWS_TABLE

log = logging.getLogger(__name__)

TABLE = "review_insights"
SENTIMENT_MODEL = "cardiffnlp/twitter-roberta-base-sentiment-latest"
LABELS = ("negative", "neutral", "positive")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    review_id INTEGER PRIMARY KEY REFERENCES {REVIEWS_TABLE}(id) ON DELETE CASCADE,
    sentiment TEXT NOT NULL CHECK (sentiment IN ('negative', 'neutral', 'positive')),
    positive REAL NOT NULL,        -- model probabilities for the whole review
    neutral REAL NOT NULL,
    negative REAL NOT NULL,
    themes TEXT NOT NULL,          -- JSON list of the themes the review mentions
    sentences TEXT NOT NULL,       -- JSON [{"text", "sentiment", "themes"}]
    model TEXT NOT NULL            -- sentiment model + encoder, to know when to redo
);
"""

# A few example sentences per theme; a review sentence takes the themes it is closest to.
THEMES: dict[str, list[str]] = {
    "comfort": ["Comfortable to wear all day.", "No pressure marks, nothing hurts.",
                "The nose pads dig in and hurt after a few hours.",
                "They pinch behind my ears.", "Easy on the face for long days at the computer."],
    "fit": ["They fit my face size perfectly.", "Too narrow for my face.",
            "Too wide, they keep slipping down.", "True to size.",
            "The temples were too long and needed adjusting.", "They stay put and do not move."],
    "weight": ["Very light, I forget I am wearing them.", "Heavy on the nose.",
               "Lightweight frame.", "Heavier than I expected."],
    "durability": ["Well made and sturdy, the hinges feel strong.", "They feel flimsy and cheap.",
                   "Solid build quality and fine craftsmanship.", "The hinge broke after a month."],
    "style": ["They look great and I get compliments.", "The shape is very flattering on me.",
              "The colour is beautiful in person.", "The colour looked different from the photos.",
              "Stylish, timeless design."],
    "value": ["Great value for money.", "Far too expensive for what you get.",
              "Fair price for the quality.", "Overpriced."],
}
KEYWORDS: dict[str, str] = {
    "comfort": r"comfortab|pressure|pinch|dig in|hurt|sore",
    "fit": r"\bfit|too (?:narrow|wide|small|big)|slip|slide|true to size|stay put|adjust|roomy",
    "weight": r"(?<!blue )\blight(?! lens)|heavy|heavier|feather|weigh",
    "durability": r"sturdy|flimsy|hinge|well made|quality|craftsman|solid|broke|durab",
    "style": r"look|shape|colou?r|style|flatter|compliment|elegant|vintage|classic|glamorous",
    "value": r"price|value|expensive|cheap|afford|worth|money|overpriced|pricey",
}
THEME_MIN = 0.45   # cosine needed for a theme (MiniLM)
THEME_MARGIN = 0.06  # also keep themes this close to the best one
THEMES_VERSION = 2  # bump when THEMES or KEYWORDS change: every review is re-analysed


# ----------------------------------------------------------------------
# Step 1. Sentiment models
# ----------------------------------------------------------------------
class RobertaSentiment:
    """The local 3-class RoBERTa sentiment model, loaded on first use."""

    name = SENTIMENT_MODEL

    def __init__(self) -> None:
        self._pipe = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self._pipe is None:
                for n in ("httpx", "huggingface_hub", "transformers"):
                    logging.getLogger(n).setLevel(logging.ERROR)
                from transformers import pipeline
                try:
                    self._pipe = pipeline("text-classification", model=SENTIMENT_MODEL, top_k=None,
                                          device=-1, model_kwargs={"local_files_only": True})
                except Exception:
                    self._pipe = pipeline("text-classification", model=SENTIMENT_MODEL, top_k=None,
                                          device=-1)
        return self._pipe

    def predict(self, texts: list[str]) -> list[dict[str, float]]:
        if not texts:
            return []
        out = self.load()(texts, batch_size=32, truncation=True, max_length=256)
        return [{d["label"].lower(): float(d["score"]) for d in row} for row in out]


class LexiconSentiment:
    """A small word-list classifier: the offline fallback and the test stand-in."""

    name = "lexicon"
    POS = re.compile(r"\b(love|great|perfect|perfectly|comfortable|light|lightweight|happy|nice|"
                     r"good|worth|beautiful|excellent|sturdy|strong|flattering|compliments|"
                     r"stylish|rich|premium|refined|elegant|handy|secure|finally|wanted)\b", re.I)
    NEG = re.compile(r"\b(not|too|heavy|heavier|slide|slides|slipping|dig|pinch|pinches|"
                     r"disappointed|flimsy|overpriced|expensive|returned|stiff|bad|hurt|broke|"
                     r"off|different|saved|niggle|move|thick)\b", re.I)

    def predict(self, texts: list[str]) -> list[dict[str, float]]:
        out = []
        for t in texts:
            p, n = len(self.POS.findall(t)), len(self.NEG.findall(t))
            if p == n:
                out.append({"negative": 0.15, "neutral": 0.7, "positive": 0.15})
            elif p > n:
                out.append({"negative": 0.05, "neutral": 0.15, "positive": 0.8})
            else:
                out.append({"negative": 0.8, "neutral": 0.15, "positive": 0.05})
        return out


def default_sentiment():
    """The model named by OPTIFIT_SENTIMENT (default RoBERTa, falling back to the word list)."""
    if os.environ.get("OPTIFIT_SENTIMENT", "roberta").lower() == "lexicon":
        return LexiconSentiment()
    model = RobertaSentiment()
    try:
        model.load()
        return model
    except Exception as exc:  # offline on first run, missing package ...
        log.warning("Could not load %s (%s); using the word list.", SENTIMENT_MODEL, exc)
        return LexiconSentiment()


def label(probs: dict[str, float]) -> str:
    return max(LABELS, key=lambda k: probs.get(k, 0.0))


# ----------------------------------------------------------------------
# Step 2. Themes
# ----------------------------------------------------------------------
def split_sentences(text: str | None) -> list[str]:
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if len(p.strip()) > 2]


class ThemeTagger:
    """Tags sentences with themes by similarity to example sentences, plus keywords."""

    def __init__(self, encoder) -> None:
        self.encoder = encoder
        self.names = list(THEMES)
        vecs = encoder.encode([s for name in self.names for s in THEMES[name]])
        self.owner = np.array([i for i, name in enumerate(self.names) for _ in THEMES[name]])
        self.vecs = vecs
        self.keywords = {name: re.compile(KEYWORDS[name], re.I) for name in self.names}
        # the hashing test encoder gives much lower cosines than MiniLM
        self.min = THEME_MIN if "MiniLM" in encoder.name else 0.25

    def tag(self, sentences: list[str]) -> list[list[str]]:
        if not sentences:
            return []
        sims = self.encoder.encode(sentences) @ self.vecs.T
        out = []
        for s, row in zip(sentences, sims):
            best = np.array([row[self.owner == i].max() for i in range(len(self.names))])
            top = best.max()
            themes = {self.names[i] for i in range(len(self.names))
                      if best[i] >= self.min and best[i] >= top - THEME_MARGIN}
            themes |= {n for n, rx in self.keywords.items() if rx.search(s)}
            out.append([n for n in self.names if n in themes])
        return out


# ----------------------------------------------------------------------
# Step 3. Analyse reviews and sum them up per frame
# ----------------------------------------------------------------------
RATING_PROBS = {
    5: {"negative": 0.0, "neutral": 0.1, "positive": 0.9}, 4: {"negative": 0.05, "neutral": 0.25, "positive": 0.7},
    3: {"negative": 0.2, "neutral": 0.6, "positive": 0.2}, 2: {"negative": 0.7, "neutral": 0.25, "positive": 0.05},
    1: {"negative": 0.9, "neutral": 0.1, "positive": 0.0},
}


def analyse(reviews: list[dict], sentiment, tagger: ThemeTagger) -> list[dict]:
    """Rows for ``review_insights`` from review dicts (id, title, body, rating)."""
    # 1. The texts: each whole review (title and body) and each sentence of its body.
    whole_texts = [". ".join(x for x in (r.get("title"), r.get("body")) if x) or ""
                   for r in reviews]
    sentences_per_review = [split_sentences(r.get("body")) for r in reviews]
    all_sentences = [s for sentences in sentences_per_review for s in sentences]

    # 2. Run the models. Many sample reviews share sentences, so each distinct
    #    text is sent to the model only once (dict.fromkeys drops repeats, keeps order).
    distinct_texts = [t for t in dict.fromkeys(whole_texts + all_sentences) if t]
    probabilities = dict(zip(distinct_texts, sentiment.predict(distinct_texts)))
    distinct_sentences = list(dict.fromkeys(all_sentences))
    themes_of = dict(zip(distinct_sentences, tagger.tag(distinct_sentences)))

    # 3. One row per review.
    rows = []
    for review, whole_text, sentences in zip(reviews, whole_texts, sentences_per_review):
        if whole_text:
            review_probs = probabilities[whole_text]
        else:
            # No words at all (title and text are optional): use the stars instead.
            review_probs = RATING_PROBS.get(review.get("rating"), RATING_PROBS[3])
        items = [{"text": s, "sentiment": label(probabilities[s]), "themes": themes_of[s]}
                 for s in sentences]
        # Every theme the review mentions, in the order of THEMES.
        themes = sorted({t for item in items for t in item["themes"]}, key=list(THEMES).index)
        rows.append({
            "review_id": review["id"], "sentiment": label(review_probs),
            "positive": round(review_probs.get("positive", 0.0), 4),
            "neutral": round(review_probs.get("neutral", 0.0), 4),
            "negative": round(review_probs.get("negative", 0.0), 4),
            "themes": json.dumps(themes), "sentences": json.dumps(items),
            "model": model_tag(sentiment, tagger.encoder),
        })
    return rows


def model_tag(sentiment, encoder) -> str:
    return f"{sentiment.name} + {encoder.name} + themes v{THEMES_VERSION}"


def store(conn: sqlite3.Connection, rows: list[dict]) -> None:
    if not rows:
        return
    cols = list(rows[0])
    conn.executemany(f"INSERT OR REPLACE INTO {TABLE} ({', '.join(cols)}) VALUES "
                     f"({', '.join('?' for _ in cols)})", [tuple(r[c] for c in cols) for r in rows])


def build_insights(db_path: Path, sentiment, encoder, batch: int = 4000) -> dict:
    """Analyse every review without an up-to-date row. Returns counts."""
    tagger = ThemeTagger(encoder)
    tag = model_tag(sentiment, encoder)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        conn.execute(f"DELETE FROM {TABLE} WHERE model != ? OR review_id NOT IN "
                     f"(SELECT id FROM {REVIEWS_TABLE})", (tag,))
        todo = [dict(r) for r in conn.execute(
            f"SELECT id, title, body, rating FROM {REVIEWS_TABLE} WHERE id NOT IN "
            f"(SELECT review_id FROM {TABLE}) ORDER BY id")]
        for i in range(0, len(todo), batch):
            store(conn, analyse(todo[i:i + batch], sentiment, tagger))
            conn.commit()
        total = conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0]
        mix = dict(conn.execute(f"SELECT sentiment, COUNT(*) FROM {TABLE} GROUP BY 1").fetchall())
    conn.close()
    return {"analysed": len(todo), "total": total, **{k: mix.get(k, 0) for k in LABELS}}


def _quote(items: list[tuple[str, int]]) -> str:
    """The most repeated sentence, preferring ones about fewer themes, then shorter ones."""
    counts = Counter(t for t, _ in items)
    spread = dict(items)
    return min(counts, key=lambda t: (-counts[t], spread[t], len(t)))


def product_insights(conn: sqlite3.Connection, product_id: int) -> dict | None:
    """Sentiment mix, theme bars and top praise / complaints for one frame."""
    try:
        rows = conn.execute(
            f"SELECT i.sentiment, i.sentences, r.age_group FROM {TABLE} i JOIN {REVIEWS_TABLE} r "
            f"ON r.id = i.review_id WHERE r.product_id = ?", (product_id,)).fetchall()
    except sqlite3.OperationalError:
        return None
    if not rows:
        return None
    mix = Counter(r[0] for r in rows)
    n = len(rows)
    by_theme: dict[str, Counter] = defaultdict(Counter)
    quotes: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for _, sentences, _ in rows:
        for s in json.loads(sentences):
            for t in s["themes"]:
                by_theme[t][s["sentiment"]] += 1
                quotes[(t, s["sentiment"])].append((s["text"], len(s["themes"])))
    themes = []
    for t in THEMES:
        c = by_theme.get(t)
        if c:
            total = sum(c.values())
            themes.append({"theme": t, "mentions": total, "positive": c["positive"],
                           "neutral": c["neutral"], "negative": c["negative"]})
    themes.sort(key=lambda x: -x["mentions"])
    return {
        "by_age": by_age(rows),
        "count": n,
        "positive_pct": round(100 * mix["positive"] / n),
        "neutral_pct": round(100 * mix["neutral"] / n),
        "negative_pct": round(100 * mix["negative"] / n),
        "themes": themes,
        "praise": top_quotes(quotes, "positive"),
        "complaints": top_quotes(quotes, "negative"),
    }


def top_quotes(quotes: dict, kind: str, how_many: int = 2) -> list[dict]:
    """The most mentioned themes of one kind (positive or negative), each with a quote.

    ``quotes`` maps (theme, sentiment) to the sentences that said it. The
    same quote is never shown twice.
    """
    ranked = sorted(((theme, len(sentences)) for (theme, k), sentences in quotes.items()
                     if k == kind), key=lambda x: -x[1])
    out, used = [], set()
    for theme, count in ranked:
        quote = _quote(quotes[(theme, kind)])
        if quote in used:
            continue
        used.add(quote)
        out.append({"theme": theme, "count": count, "quote": quote})
        if len(out) == how_many:
            break
    return out


def by_age(rows) -> list[dict]:
    """Sentiment mix and the most praised / criticised theme per reviewer age group.

    ``rows`` are (sentiment, sentences JSON, age_group); reviews without an age
    group are left out.
    """
    from optifit.data.reviews import AGE_GROUPS

    groups: dict[str, list] = defaultdict(list)
    for sentiment, sentences, age in rows:
        if age:
            groups[age].append((sentiment, json.loads(sentences)))
    out = []
    for age in AGE_GROUPS:
        g = groups.get(age)
        if not g:
            continue
        mix = Counter(x[0] for x in g)
        good, bad = Counter(), Counter()
        for _, sents in g:
            for s in sents:
                for t in s["themes"]:
                    if s["sentiment"] == "positive":
                        good[t] += 1
                    elif s["sentiment"] == "negative":
                        bad[t] += 1
        n = len(g)
        out.append({"age_group": age, "count": n,
                    "positive_pct": round(100 * mix["positive"] / n),
                    "neutral_pct": round(100 * mix["neutral"] / n),
                    "negative_pct": round(100 * mix["negative"] / n),
                    "praise": good.most_common(1)[0][0] if good else None,
                    "complaint": bad.most_common(1)[0][0] if bad else None})
    return out


def overall_by_age(conn: sqlite3.Connection) -> list[dict]:
    """``by_age`` over every review on the site."""
    try:
        rows = conn.execute(
            f"SELECT i.sentiment, i.sentences, r.age_group FROM {TABLE} i JOIN {REVIEWS_TABLE} r "
            f"ON r.id = i.review_id").fetchall()
    except sqlite3.OperationalError:
        return []
    return by_age(rows)


# ----------------------------------------------------------------------
# Step 4. One-line Claude summary per frame
# ----------------------------------------------------------------------
SUMMARY_TABLE = "review_summaries"
SUMMARY_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {SUMMARY_TABLE} (
    product_id INTEGER PRIMARY KEY,
    review_count INTEGER NOT NULL,   -- regenerate when this changes
    summary TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""
SUMMARY_SYSTEM = (
    "You summarise customer reviews of one pair of glasses for a shopping website. "
    "Write one plain sentence of at most 30 words that tells a shopper what reviewers "
    "agree on, the main praise and the main complaint if there is one. Use only what the "
    "reviews say; do not invent facts, numbers or names. No quotes, no preamble.")


AUTO = "auto"


class ReviewSummarizer:
    """One-line Claude summary of a frame's reviews, cached in the database.

    ``client="auto"`` makes an Anthropic client from ANTHROPIC_API_KEY on first
    use; ``None`` turns summaries off; anything else is used as the client.
    """

    def __init__(self, db_path: Path, client=AUTO) -> None:
        self.db_path = Path(db_path)
        self._client = None if client == AUTO else client
        self._client_checked = client != AUTO
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(SUMMARY_SCHEMA)
        conn.close()

    @property
    def client(self):
        if not self._client_checked:
            from optifit.pricecheck import default_client
            self._client = default_client()
            self._client_checked = True
        return self._client

    def summary(self, product_id: int, name: str) -> dict:
        conn = sqlite3.connect(self.db_path)
        try:
            reviews = conn.execute(
                f"SELECT rating, title, body FROM {REVIEWS_TABLE} WHERE product_id = ? "
                f"ORDER BY id", (product_id,)).fetchall()
            cached = conn.execute(
                f"SELECT review_count, summary FROM {SUMMARY_TABLE} WHERE product_id = ?",
                (product_id,)).fetchone()
            if not reviews:
                return {"available": False, "reason": "no reviews"}
            if cached and cached[0] == len(reviews):
                return {"available": True, "summary": cached[1], "cached": True}
            if self.client is None:
                return {"available": False, "reason": "not configured"}
            text = "\n".join(f"- {r[0]}/5. {r[1] or ''}. {r[2] or ''}".strip() for r in reviews[:60])
            from optifit.pricecheck import MODEL
            try:
                msg = self.client.messages.create(
                    model=MODEL, max_tokens=200, system=SUMMARY_SYSTEM,
                    messages=[{"role": "user", "content": f"Frame: {name}\nReviews:\n{text}"}])
            except Exception as exc:  # network, auth, rate limit
                log.warning("Review summary failed: %s", exc)
                return {"available": False, "reason": "error"}
            if getattr(msg, "stop_reason", None) == "refusal":
                return {"available": False, "reason": "error"}
            out = " ".join(b.text for b in msg.content if getattr(b, "type", "") == "text").strip()
            if not out:
                return {"available": False, "reason": "error"}
            conn.execute(f"INSERT OR REPLACE INTO {SUMMARY_TABLE} VALUES (?, ?, ?, ?, ?)",
                         (product_id, len(reviews), out, MODEL,
                          datetime.now(timezone.utc).isoformat(timespec="seconds")))
            conn.commit()
            return {"available": True, "summary": out, "cached": False}
        finally:
            conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sentiment and themes for every review.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from optifit.search.encoders import default_encoder

    t = time.time()
    c = build_insights(args.db, default_sentiment(), default_encoder())
    print(f"Review insights: analysed {c['analysed']} reviews in {time.time() - t:.0f}s; "
          f"{c['total']} in all ({c['positive']} positive, {c['neutral']} neutral, "
          f"{c['negative']} negative).")


if __name__ == "__main__":
    main()
