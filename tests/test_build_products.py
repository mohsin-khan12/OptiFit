"""Tests for building the products table of the selected brands."""

import csv
import sqlite3

import pytest

from optifit.data.build_products import PRODUCTS_TABLE, build_products
from optifit.data.link_images import DEFAULT_IMAGES_DIR, IMAGES_TABLE
from optifit.data.load_raw import DEFAULT_CSV, load_raw

HEADER = ["Brand", "Model Number", "Colour Code", "Link"]
ROWS = [
    ["Oakley", "OX8156", "01", "https://oakley.com/ox8156/01"],           # 1 kept
    ["Oliver Peoples", "OV5186", "", "https://op.com/products/0ov5186-1011"],  # 2 kept
    ["Ray-Ban", "", "", "https://ray-ban.com/RX6238"],                     # 3 no model
    ["Ray-Ban", "RX5242", "2034", "https://ray-ban.com/rx5242"],           # 4 no images
    ["Persol", "PO3007V", "95", "https://persol.com/po3007v"],             # 5 other brand
]
FILES = {
    "Oakley": ["OX8156-01-1.png", "OX8156-01-2.png"],
    "Oliver Peoples": ["OV5186-1005-1.png", "OV5186-1011-1.png"],
    "Ray-Ban": ["RX6238-2509-1.jpg"],
    "Persol": ["PO3007V-95-1.png"],
}


def _fetch(db, sql):
    with sqlite3.connect(db) as conn:
        result = conn.execute(sql).fetchall()
    conn.close()
    return result


@pytest.fixture
def project(tmp_path):
    csv_path, db = tmp_path / "frames.csv", tmp_path / "test.db"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([HEADER, *ROWS])
    load_raw(csv_path, db)
    images = tmp_path / "Images"
    for brand, names in FILES.items():
        (images / brand).mkdir(parents=True)
        for name in names:
            (images / brand / name).write_bytes(b"")
    return images, db


def test_keeps_selected_brands_with_images_only(project):
    images, db = project
    summary = build_products(db, images)

    assert _fetch(db, f"SELECT raw_id, Brand, image_count, thumbnail_path "
                      f"FROM {PRODUCTS_TABLE} ORDER BY raw_id") == [
        (1, "Oakley", 2, "Images/Oakley/OX8156-01-1.png"),
        (2, "Oliver Peoples", 2, "Images/Oliver Peoples/OV5186-1011-1.png"),
    ]
    assert [r[0] for r in summary["dropped_products"]] == [3, 4]
    assert [i.path.name for i in summary["unmatched_images"]] == ["RX6238-2509-1.jpg"]


def test_keeps_raw_columns_and_no_orphan_images(project):
    images, db = project
    build_products(db, images)

    cols = [name for _, name, *_ in _fetch(db, f"PRAGMA table_info({PRODUCTS_TABLE})")]
    assert cols[:5] == ["raw_id", *HEADER]
    assert cols[-2:] == ["image_count", "thumbnail_path"]
    assert _fetch(db, f"SELECT DISTINCT raw_id FROM {IMAGES_TABLE} ORDER BY raw_id") == [
        (1,), (2,)]  # Persol's image is dropped with its product


@pytest.mark.skipif(not (DEFAULT_CSV.exists() and DEFAULT_IMAGES_DIR.exists()),
                    reason="project CSV or Images folder not present")
def test_real_data_leaves_out_only_the_three_ray_ban_rows(tmp_path):
    db = tmp_path / "test.db"
    load_raw(DEFAULT_CSV, db)
    summary = build_products(db)
    assert [(b, m, c) for _, b, m, c in summary["dropped_products"]] == [
        ("Ray-Ban", "", ""), ("Ray-Ban", "", ""), ("Ray-Ban", "RX5242", "2034")]
