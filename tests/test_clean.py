"""Tests for cleaning and normalising products into frames, and the sample reviews."""

import sqlite3

import pytest

from optifit.data.clean import (colour_family, derived_fit, normalise_gender, normalise_material,
                                normalise_shape, parse_full_price, parse_price, stated_fit)


@pytest.mark.parametrize("raw, expected", [
    ("187.00", (187.0, 187.0)), ("465-493", (465.0, 493.0)), ("1,250", (1250.0, 1250.0)),
    ("", (None, None)),
])
def test_parse_price(raw, expected):
    assert parse_price(raw) == expected


def test_full_price_from_notes():
    assert parse_full_price("Fit: Narrow; Sale price; full price 245.00") == 245.0
    assert parse_full_price("Fit: Narrow") is None


@pytest.mark.parametrize("raw, expected", [
    ("Rectangular", "Rectangle"), ("Soft Square", "Square"), ("Pilot", "Aviator"),
    ("Navigator", "Aviator"), ("Phantos", "Panto"), ("Cat Eye", "Cat Eye"), ("", None),
])
def test_shape_families(raw, expected):
    assert normalise_shape(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("O Matter™", ("O Matter", "Plastic")), ("titanium", ("Titanium", "Titanium")),
    ("C-5™", ("C-5", "Metal")), ("Acetate / Metal", ("Acetate / Metal", "Mixed")),
    ("Buffalo Horn / Titanium", ("Buffalo Horn / Titanium", "Mixed")), ("", (None, None)),
])
def test_materials(raw, expected):
    assert normalise_material(raw) == expected


def test_gender_and_fit():
    assert normalise_gender("Unisex (listed on Men's & Women's)") == "Unisex"
    assert normalise_gender("") is None
    assert stated_fit("Frame fit: Petite") == "Narrow"
    assert stated_fit("Fit: Regular; Bridge") == "Medium"
    assert derived_fit(2 * 47 + 23) == "Narrow" and derived_fit(2 * 57 + 18) == "Wide"


@pytest.mark.parametrize("raw, expected", [
    ("F052 Dark Havana", "Tortoise"), ("Polished Black On Gold", "Black"),
    ("Matte Rose Gold", "Gold"), ("Polished Clear", "Clear"), ("Raintree", None),
])
def test_colour_family(raw, expected):
    assert colour_family(raw) == expected


def test_frames_table(db):
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM frames")}
    conn.close()
    assert len(rows) == 7
    holbrook = rows[1]
    assert holbrook["name"] == "Holbrook" and holbrook["material"] == "O Matter"
    assert holbrook["price"] == 187.0 and holbrook["fit"] == "Medium"
    assert holbrook["fit_source"] == "brand" and holbrook["frame_width"] == 128
    op = rows[3]
    assert (op["price"], op["price_max"], op["gender"], op["shape"]) == (414, 454, "Unisex", None)
    assert rows[7]["price_full"] == 245.0
    assert "Holbrook by Oakley (model OX8156)" in holbrook["description"]
    assert "lightweight" in rows[7]["description"]


def test_sample_reviews_are_deterministic(db):
    from optifit.data.reviews import seed_reviews

    def snapshot():
        with sqlite3.connect(db) as conn:
            out = conn.execute("SELECT product_id, rating, body FROM reviews ORDER BY id").fetchall()
        conn.close()
        return out

    first = snapshot()
    seed_reviews(db)
    assert snapshot() == first
    assert all(1 <= r[1] <= 5 for r in first)


def test_videos_named_jpg_are_detected(tmp_path):
    from optifit.data.clean import is_video

    video, picture = tmp_path / "a.jpg", tmp_path / "b.jpg"
    video.write_bytes(b"\x00\x00\x00 ftypmp42" + b"\x00" * 20)
    picture.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 20)
    assert is_video(video) and not is_video(picture)


def test_fit_attributes():
    from optifit.data.clean import activities, nose_pad, weight_class

    assert weight_class("O Matter", "Plastic", "Full Rim", "") == ("Light", "material")
    assert weight_class("Acetate", "Acetate", "Full Rim", "Lightweight design") == ("Light", "brand notes")
    assert weight_class("Acetate", "Acetate", "Full Rim", "") == ("Standard", "material")
    assert weight_class(None, None, None, "") == (None, None)
    assert nose_pad("Bridge/Nosepad: Adjustable nose pads", "") == "Adjustable nose pads"
    assert nose_pad("Fit: Regular", "Keyhole bridge frame") == "Keyhole bridge"
    assert nose_pad("", "Holbrook") is None
    assert activities("Prescription Sports Glasses", 0, 0, 0) == "Sport"
    assert activities("", 1, 1, 0) == "Everyday, Screen work, Driving"


def test_fit_columns_are_typed(db):
    conn = sqlite3.connect(db)
    rows = dict(conn.execute("SELECT id, weight_class FROM frames").fetchall())
    acts = dict(conn.execute("SELECT id, activities FROM frames").fetchall())
    types = conn.execute("SELECT DISTINCT typeof(lens_width), typeof(bridge), typeof(temple) "
                         "FROM frames").fetchall()
    conn.close()
    assert rows[1] == "Light" and rows[3] == "Standard" and rows[6] == "Light"
    assert acts[7] == "Sport" and acts[1] == "Everyday"
    assert types == [("real", "real", "real")]
