"""Moving non-preferred photos to Images/unused and back."""

import csv
import sqlite3

from optifit.data.archive_images import archive_images, restore_images
from optifit.data.link_images import link_images, scan_images
from optifit.data.load_raw import load_raw


def _setup(tmp_path):
    csv_path, db = tmp_path / "frames.csv", tmp_path / "t.db"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["Brand", "Model Number", "Colour Code", "Link"],
                                 ["Oakley", "OX8156", "01", "https://oakley.com/ox8156/01"]])
    load_raw(csv_path, db)
    images = tmp_path / "Images"
    (images / "Oakley").mkdir(parents=True)
    for name in ["OX8156-01-1.png", "OX8156-01-2.png", "OX8156-01-3.png", "OX9999-01-1.png"]:
        (images / "Oakley" / name).write_bytes(b"x")
    link_images(images, db)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE preferred_images (product_id INTEGER, image_path TEXT)")
        conn.execute("INSERT INTO preferred_images VALUES (1, 'Images/Oakley/OX8156-01-2.png')")
    conn.close()
    return images, db


def _linked(db):
    with sqlite3.connect(db) as conn:
        rows = sorted(p for (p,) in conn.execute("SELECT image_path FROM product_images"))
    conn.close()
    return rows


def test_archive_moves_all_but_preferred_and_restore_undoes_it(tmp_path):
    images, db = _setup(tmp_path)

    counts = archive_images(images, db)
    assert (counts["moved"], counts["kept"]) == (3, 1)
    assert sorted(p.name for p in (images / "Oakley").iterdir()) == ["OX8156-01-2.png"]
    assert sorted(p.name for p in (images / "unused" / "Oakley").iterdir()) == [
        "OX8156-01-1.png", "OX8156-01-3.png", "OX9999-01-1.png"]
    assert _linked(db) == ["Images/Oakley/OX8156-01-2.png"]
    # the unused folder is not read as a brand
    parsed, _ = scan_images(images)
    assert [i.path.name for i in parsed] == ["OX8156-01-2.png"]

    assert restore_images(images, db) == 3
    assert len(list((images / "Oakley").iterdir())) == 4
    assert not (images / "unused" / "manifest.csv").exists()
    assert len(_linked(db)) == 3  # OX9999 matches no product, as before
