"""Tests for matching Images/ files to raw_data rows."""

import csv

import pytest

from optifit.data.link_images import (
    DEFAULT_IMAGES_DIR,
    images_for,
    link_images,
    normalise_code,
)
from optifit.data.load_raw import DEFAULT_CSV, load_raw

HEADER = ["Brand", "Model Number", "Colour Code", "Link"]
ROWS = [
    ["Oakley", "OX8156", "01", "https://oakley.com/ox8156/01"],          # raw_id 1
    ["Oakley", "OX8156", "02", "https://oakley.com/ox8156/02"],          # 2
    ["Oliver Peoples", "OV5186", "", "https://op.com/products/0ov5186-1011"],  # 3
    ["Garrett Leight", "1002", "", "https://gl.com/products/glco-x-jjjjound"],  # 4
    ["Garrett Leight", "1002", "", "https://gl.com/products/brooks"],     # 5
    ["Ray-Ban", "RX5242", "2034", "https://ray-ban.com/rx5242"],          # 6, no images
]
FILES = {
    "Oakley": ["ox8156-01-1.png", "OX8156-01-2.png", "OX8156-02-1.jpg", "OX9999-01-1.png"],
    "Oliver Peoples": ["OV5186-1005-1.png", "OV5186-1011-2.png", "OV5186-1011-1.png"],
    "Garrett Leight": ["1002-1.png", "1002-brooks-1.jpg", "1002-brooks-2.jpg"],
    "Ray-Ban": ["notes.txt", "badname.png"],
}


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


def test_normalise_code():
    assert normalise_code(" ox-8156 ") == "OX8156"
    assert normalise_code("601_SB") == "601SB"


def test_matches_and_reports_misses(project):
    images, db = project
    summary = link_images(images, db)

    assert summary["linked"] == 9
    assert [i.path.name for i in summary["unmatched_images"]] == ["OX9999-01-1.png"]
    assert [p.name for p in summary["unparsed_files"]] == ["badname.png"]
    assert [r[0] for r in summary["rows_without_images"]] == [6]


def test_colour_must_match_when_row_has_one(project):
    images, db = project
    link_images(images, db)
    assert [p.rsplit("/", 1)[-1] for p in images_for(1, db)] == [
        "ox8156-01-1.png", "OX8156-01-2.png"]
    assert [p.rsplit("/", 1)[-1] for p in images_for(2, db)] == ["OX8156-02-1.jpg"]


def test_colourless_row_gets_every_colourway_shown_colour_first(project):
    images, db = project
    link_images(images, db)
    assert [p.rsplit("/", 1)[-1] for p in images_for(3, db)] == [
        "OV5186-1011-1.png", "OV5186-1011-2.png", "OV5186-1005-1.png"]


def test_shared_model_number_split_by_slug(project):
    images, db = project
    link_images(images, db)
    assert [p.rsplit("/", 1)[-1] for p in images_for(4, db)] == ["1002-1.png"]
    assert [p.rsplit("/", 1)[-1] for p in images_for(5, db)] == [
        "1002-brooks-1.jpg", "1002-brooks-2.jpg"]


@pytest.mark.skipif(not (DEFAULT_CSV.exists() and DEFAULT_IMAGES_DIR.exists()),
                    reason="project CSV or Images folder not present")
def test_real_images_mostly_match(tmp_path):
    db = tmp_path / "test.db"
    load_raw(DEFAULT_CSV, db)
    summary = link_images(DEFAULT_IMAGES_DIR, db)
    assert summary["linked"] / summary["images"] > 0.99
    assert not summary["unparsed_files"]
