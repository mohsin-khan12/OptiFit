"""Shared fixtures: a small products table, cleaned, with reviews and an API client.

The API tests use the dependency-free HashingEncoder, so they run offline and
fast; the real MiniLM model is only used by the running website.
"""

import sqlite3

import pytest
from PIL import Image

RAW_COLUMNS = [
    "raw_id", "Brand", "Model Number", "Product Name", "Collection", "Colour Code",
    "Colour Shown", "Colours Available", "No. of Colours", "Lens", "Bridge", "Temple",
    "Lens Height", "Sizes Available", "Frame Type", "Material", "Shape", "Gender",
    "Product Type", "Blue Block Lenses", "Clip-On Included", "Price", "Currency", "Made In",
    "Fit / Notes", "Link", "image_count", "thumbnail_path",
]

PRODUCTS = [
    # id, brand, model, name, collection, colour, material, shape, gender, price, lens, bridge, notes
    (1, "Oakley", "OX8156", "Holbrook™", "Lifestyle Eyeglasses and Frames", "Satin Black",
     "O Matter™", "Square", "Men", "187.00", "55", "18", "Fit: Regular"),
    (2, "Oakley", "OX8156", "Holbrook™", "Lifestyle Eyeglasses and Frames", "Polished Clear",
     "O Matter™", "Square", "Men", "187.00", "57", "18", "Fit: Wide"),
    (3, "Oliver Peoples", "OV5186", "Gregory Peck", "", "Cocobolo", "Acetate", "", "Unisex (listed on Men's & Women's)",
     "414-454", "47", "23", "Face coverage: Standard; Inspired by a Hollywood classic."),
    (4, "Ray-Ban", "RX6489", "Aviator Optics", "", "Polished Arista Gold", "Metal", "Pilot", "Unisex",
     "210", "55", "14", "Frame fit: Standard"),
    (5, "Tom Ford", "FT5401", "Cat Eye Opticals", "", "F052 Dark Havana", "Acetate", "Cat Eye", "Women",
     "455", "52", "17", ""),
    (6, "Garrett Leight", "1001", "Hampton", "", "Black", "titanium", "Round", "Women",
     "395", "46", "22", ""),
    (7, "Oakley", "OX5150", "Sobriquet", "Prescription Sports Glasses", "Matte Rose Gold", "Titanium",
     "Round", "Women", "182.50", "50", "19", "Fit: Narrow; Sale price; full price 245.00"),
]


def _raw_row(p):
    pid, brand, model, name, coll, colour, mat, shape, gender, price, lens, bridge, notes = p
    values = {c: "" for c in RAW_COLUMNS}
    values.update({
        "raw_id": pid, "Brand": brand, "Model Number": model, "Product Name": name,
        "Collection": coll, "Colour Shown": colour, "No. of Colours": "2", "Lens": lens,
        "Bridge": bridge, "Temple": "140", "Material": mat, "Shape": shape, "Gender": gender,
        "Product Type": "Optical", "Price": price, "Currency": "USD", "Fit / Notes": notes,
        "Link": f"https://example.com/{pid}", "image_count": 1,
        "thumbnail_path": f"Images/{brand}/{model}-{pid}-1.png",
    })
    return values


def make_db(path):
    """A small raw products table, cleaned into frames, with sample reviews."""
    from optifit.data.clean import build_frames
    from optifit.data.reviews import seed_reviews

    with sqlite3.connect(path) as conn:
        cols = ", ".join(f'"{c}"' for c in RAW_COLUMNS)
        conn.execute(f"CREATE TABLE products ({cols})")
        conn.execute("CREATE TABLE product_images "
                     "(raw_id INTEGER, variant TEXT, view INTEGER, is_shown_colour INTEGER, image_path TEXT)")
        for p in PRODUCTS:
            row = _raw_row(p)
            conn.execute(f"INSERT INTO products ({cols}) VALUES ({', '.join('?' for _ in RAW_COLUMNS)})",
                         [row[c] for c in RAW_COLUMNS])
            conn.execute("INSERT INTO product_images VALUES (?, '', 1, 1, ?)",
                         (p[0], row["thumbnail_path"]))
    conn.close()
    build_frames(path)
    seed_reviews(path)
    return path


def make_images(root):
    for p in PRODUCTS:
        folder = root / p[1]
        folder.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (600, 300), (20, 20, 20, 255)).save(folder / f"{p[2]}-{p[0]}-1.png")
    return root


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "test.db")


@pytest.fixture
def images(tmp_path):
    return make_images(tmp_path / "Images")


@pytest.fixture
def client(db, images, tmp_path):
    from fastapi.testclient import TestClient

    from optifit.api.app import create_app
    from optifit.insights import LexiconSentiment
    from optifit.search.encoders import HashingEncoder

    app = create_app(db_path=db, images_dir=images, encoder=HashingEncoder(),
                     sentiment=LexiconSentiment(), summary_client=None,
                     static_dir=tmp_path / "no-dist",
                     thumbs_dir=tmp_path / "thumbs", secret_key="test-secret")
    with TestClient(app) as c:
        log_in(c)  # the whole site needs a login: tests start as the demo user
        yield c


PASSWORD = "correct horse battery"


def log_in(client, username="demo", password="demo"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["user"]


def log_in_as(client, username="Sam", password=PASSWORD):
    """Add an account on the server (there is no sign-up) and log the client in as it."""
    client.app.state.accounts.add_user(username, password)
    return log_in(client, username, password)
