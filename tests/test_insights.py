"""Review intelligence: sentiment, themes, per-frame summary, Claude summary, evaluation."""

import json
import sqlite3
from types import SimpleNamespace

from optifit import insights as ins
from optifit.insights_eval import LABELS_FILE, load_labels, sentiment_scores, theme_scores
from optifit.search.encoders import HashingEncoder
from tests.conftest import log_in_as


def test_split_sentences():
    assert ins.split_sentences("Great fit. Too heavy! Ok?") == ["Great fit.", "Too heavy!", "Ok?"]
    assert ins.split_sentences(None) == [] and ins.split_sentences("") == []


def test_lexicon_sentiment():
    probs = ins.LexiconSentiment().predict(["Love these, perfect fit.", "Too heavy, returned them.",
                                            "The size was as described."])
    assert [ins.label(p) for p in probs] == ["positive", "negative", "neutral"]


def test_theme_tagger_keywords_and_order():
    tagger = ins.ThemeTagger(HashingEncoder())
    tags = tagger.tag(["A bit overpriced.", "They are heavier than I expected and slide down my nose.",
                       "The hinges feel strong."])
    assert "value" in tags[0]
    assert {"weight", "fit"} <= set(tags[1])
    assert "durability" in tags[2]
    assert all(t == [n for n in ins.THEMES if n in t] for t in tags)  # theme order kept


def test_analyse_review_and_sentences():
    tagger = ins.ThemeTagger(HashingEncoder())
    (row,) = ins.analyse([{"id": 9, "title": "Love these",
                           "body": "Perfect fit and very light. A bit overpriced."}],
                         ins.LexiconSentiment(), tagger)
    assert row["review_id"] == 9 and row["sentiment"] == "positive"
    sents = json.loads(row["sentences"])
    assert [s["sentiment"] for s in sents] == ["positive", "negative"]
    assert "value" in sents[1]["themes"] and "value" in json.loads(row["themes"])
    (empty,) = ins.analyse([{"id": 1, "title": "Returned them", "body": None}],
                           ins.LexiconSentiment(), tagger)
    assert empty["sentiment"] == "negative" and json.loads(empty["sentences"]) == []


def test_build_insights_is_incremental(db):
    enc, sent = HashingEncoder(), ins.LexiconSentiment()
    first = ins.build_insights(db, sent, enc)
    with sqlite3.connect(db) as conn:
        n = conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
    assert first["analysed"] == n == first["total"] > 0
    assert first["positive"] + first["neutral"] + first["negative"] == n
    assert ins.build_insights(db, sent, enc)["analysed"] == 0
    sent.name = "lexicon-v2"  # another model: everything is redone
    assert ins.build_insights(db, sent, enc)["analysed"] == n


def test_product_insights(db):
    ins.build_insights(db, ins.LexiconSentiment(), HashingEncoder())
    with sqlite3.connect(db) as conn:
        pid = conn.execute("SELECT product_id FROM reviews GROUP BY 1 ORDER BY COUNT(*) DESC").fetchone()[0]
        out = ins.product_insights(conn, pid)
        assert ins.product_insights(conn, 999) is None
    assert out["count"] > 0
    assert abs(out["positive_pct"] + out["neutral_pct"] + out["negative_pct"] - 100) <= 1
    assert all(t["theme"] in ins.THEMES and t["mentions"] == t["positive"] + t["neutral"] + t["negative"]
               for t in out["themes"])
    for p in out["praise"] + out["complaints"]:
        assert set(p) == {"theme", "count", "quote"}


def test_api_insights_follow_new_reviews(client):
    before = client.get("/api/products/6").json()["insights"]
    n = before["count"] if before else 0
    log_in_as(client)
    r = client.post("/api/products/6/reviews", json={
        "author": "Sam", "rating": 1, "comfort": 1, "age_group": "60-70",
        "body": "Far too heavy and they slide down my nose. Overpriced and flimsy."})
    assert r.status_code == 201
    after = client.get("/api/products/6").json()["insights"]
    assert after["count"] == n + 1 and after["negative_pct"] > 0
    assert any(c["theme"] in ("weight", "value", "durability", "fit") for c in after["complaints"])
    sixty = [g for g in after["by_age"] if g["age_group"] == "60-70"]
    assert sixty and sixty[0]["negative_pct"] > 0 and sixty[0]["complaint"] in ins.THEMES
    cmp = client.get("/api/compare", params={"ids": [6, 1]}).json()
    assert "positive_pct" in cmp["items"][0]["insights"]


def test_review_summary_off_without_key(client):
    body = client.get("/api/products/1/review-summary").json()
    assert body == {"available": False, "reason": "not configured"}
    assert client.get("/api/products/999/review-summary").status_code == 404


class FakeClaude:
    def __init__(self):
        self.calls = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text="Light and comfortable, a bit pricey.")])


def test_review_summary_cached_until_new_review(db):
    fake = FakeClaude()
    s = ins.ReviewSummarizer(db, client=fake)
    with sqlite3.connect(db) as conn:
        pid = conn.execute("SELECT product_id FROM reviews LIMIT 1").fetchone()[0]
    out = s.summary(pid, "Holbrook")
    assert out == {"available": True, "summary": "Light and comfortable, a bit pricey.", "cached": False}
    assert "Holbrook" in fake.calls[0]["messages"][0]["content"]
    assert s.summary(pid, "Holbrook")["cached"] is True and len(fake.calls) == 1
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO reviews (product_id, author, rating, title, comfort, created_at, is_sample) "
                     "VALUES (?, 'A', 5, 'Great', 5, '2026-12-01', 0)", (pid,))
    assert s.summary(pid, "Holbrook")["cached"] is False and len(fake.calls) == 2


def test_eval_scores_and_labels_file():
    s = sentiment_scores(["positive", "negative", "neutral", "positive"],
                         ["positive", "negative", "negative", "positive"])
    assert s["accuracy"] == 0.75 and s["confusion"]["neutral"]["negative"] == 1
    t = theme_scores([{"fit", "value"}], [{"fit", "style"}])
    assert t["all"]["precision"] == 0.5 and t["all"]["recall"] == 0.5 and t["fit"]["f1"] == 1.0
    rows = load_labels(LABELS_FILE)
    assert len(rows) == 50
    assert {r["sentiment"] for r in rows} == set(ins.LABELS)
    assert all(r["themes"] <= set(ins.THEMES) for r in rows)


def test_sample_reviews_get_age_groups_and_old_tables_upgrade(db, tmp_path):
    from optifit.data.reviews import AGE_GROUPS, create_table

    with sqlite3.connect(db) as conn:
        groups = [r[0] for r in conn.execute("SELECT age_group FROM reviews WHERE is_sample = 1")]
        assert groups and set(groups) <= set(AGE_GROUPS)
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as conn:
        conn.execute("CREATE TABLE frames (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER, "
                     "author TEXT, rating INTEGER, title TEXT, body TEXT, comfort INTEGER, sports_use INTEGER, "
                     "age_effect TEXT, face_width TEXT, created_at TEXT, is_sample INTEGER)")
        conn.execute("INSERT INTO reviews VALUES (1, 1, 'A', 5, 't', 'b', 5, NULL, NULL, NULL, '2026-01-01', 1)")
        conn.execute("INSERT INTO reviews VALUES (2, 1, 'B', 4, 't', 'b', 4, NULL, NULL, NULL, '2026-01-01', 0)")
        create_table(conn)
        rows = dict(conn.execute("SELECT id, age_group FROM reviews").fetchall())
    assert rows[1] in AGE_GROUPS and rows[2] is None  # only sample reviews are made up


def test_overall_by_age(client):
    items = client.get("/api/insights/age").json()["items"]
    assert items and all(set(i) >= {"age_group", "count", "positive_pct", "praise", "complaint"} for i in items)
