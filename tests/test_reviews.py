"""Sample reviews: structured ratings, optional text and the table upgrade."""

import sqlite3

from optifit.data.reviews import AGE_EFFECTS, create_table, review_search_text, seed_reviews


def _rows(db):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT r.*, f.activities FROM reviews r "
                                          "JOIN frames f ON f.id = r.product_id")]
    conn.close()
    return rows


def test_sample_reviews_have_structured_ratings(db):
    rows = _rows(db)
    assert rows and all(1 <= r["comfort"] <= 5 for r in rows)
    assert all(r["sports_use"] is None or 1 <= r["sports_use"] <= 5 for r in rows)
    assert all(r["age_effect"] in AGE_EFFECTS + (None,) for r in rows)
    # every review of the sport frame says how it does for sport
    sport = [r for r in rows if r["activities"] == "Sport"]
    assert sport and all(r["sports_use"] is not None for r in sport)


def test_seeding_is_deterministic(db):
    first = [(r["comfort"], r["sports_use"], r["age_effect"], r["body"]) for r in _rows(db)]
    seed_reviews(db)
    again = [(r["comfort"], r["sports_use"], r["age_effect"], r["body"]) for r in _rows(db)]
    assert first == again


def test_review_search_text_puts_ratings_into_words():
    text = review_search_text({"title": "Great", "body": None, "comfort": 5, "sports_use": 1,
                               "age_effect": "Younger"})
    assert text.startswith("Great.")
    assert "Extremely comfortable" in text and "Useless for sport" in text
    assert "look younger" in text


def test_old_reviews_table_is_upgraded(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL,
            author TEXT NOT NULL, rating INTEGER NOT NULL, title TEXT, body TEXT NOT NULL,
            face_width TEXT, created_at TEXT NOT NULL, is_sample INTEGER NOT NULL DEFAULT 0);
        INSERT INTO reviews (product_id, author, rating, body, created_at)
            VALUES (1, 'Old', 4, 'Written before the upgrade.', '2025-01-01');
    """)
    create_table(conn)
    row = conn.execute("SELECT author, rating, comfort, sports_use, age_effect FROM reviews").fetchone()
    assert row == ("Old", 4, 4, None, None)
    conn.execute("INSERT INTO reviews (product_id, author, rating, comfort, created_at) "
                 "VALUES (1, 'New', 5, 5, '2026-01-01')")  # text is now optional
    conn.close()
