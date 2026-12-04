"""Preferred images: the front photo is picked, overrides win, frames point at it."""

import sqlite3

from optifit.data.preferred_images import TABLE, build_preferred_images, pick_front
from tests.test_silhouettes import draw_front, draw_side


def _photos(root):
    (root / "Images" / "Tom Ford").mkdir(parents=True)
    draw_side(root / "Images" / "Tom Ford" / "FT1-F01-1.png")
    draw_front(root / "Images" / "Tom Ford" / "FT1-F01-2.png")
    return [(1, "Images/Tom Ford/FT1-F01-1.png"), (2, "Images/Tom Ford/FT1-F01-2.png")]


def test_front_photo_beats_side_view(tmp_path):
    images = _photos(tmp_path)
    p = pick_front("Tom Ford", images, tmp_path)  # Tom Ford's usual front is view 1
    assert (p["view"], p["source"], p["confidence"]) == (2, "auto", "clear")


def test_override_wins_and_side_view_alone_is_unclear(tmp_path):
    images = _photos(tmp_path)
    assert pick_front("Tom Ford", images, tmp_path, force_view=1)["source"] == "manual"
    assert pick_front("Tom Ford", images[:1], tmp_path)["confidence"] == "unclear"
    assert pick_front("Tom Ford", [], tmp_path) is None


def test_build_sets_frames_thumbnail(tmp_path):
    images = _photos(tmp_path)
    db = tmp_path / "t.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE products (raw_id INTEGER, Brand TEXT)")
        conn.execute("INSERT INTO products VALUES (1, 'Tom Ford')")
        conn.execute("CREATE TABLE product_images (raw_id, variant, view, is_shown_colour, image_path)")
        conn.executemany("INSERT INTO product_images VALUES (1, 'F01', ?, 1, ?)", images)
        conn.execute("CREATE TABLE frames (id INTEGER PRIMARY KEY, thumbnail_path TEXT)")
        conn.execute("INSERT INTO frames VALUES (1, ?)", (images[0][1],))
    conn.close()

    counts = build_preferred_images(db, root=tmp_path, overrides={}, workers=1)
    assert counts["picked"] == 1 and not counts["unclear"]
    with sqlite3.connect(db) as conn:
        assert conn.execute(f"SELECT view FROM {TABLE}").fetchone() == (2,)
        assert conn.execute("SELECT thumbnail_path FROM frames").fetchone() == (images[1][1],)
    conn.close()
