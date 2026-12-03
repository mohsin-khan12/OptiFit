"""Step 3 of data preparation: build the ``products`` table for the selected brands.

``products`` holds the ``raw_data`` rows of the five brands chosen in
``notebooks/A_eda_brand_selection.ipynb`` that have at least one product image.
Products without images are left out (e.g. two Ray-Ban rows with no model
number, and RX5242 in colour 2034). ``product_images`` is trimmed to the kept
products, and image files that match no product are not in it, so the two
tables always agree. No image files are deleted from disk.

Columns are the raw columns unchanged (TEXT), plus ``image_count`` and
``thumbnail_path`` (the first image ``images_for`` returns). ``raw_id`` is
kept so rows join to ``raw_data`` and ``product_images``.

The image links are rebuilt first, so this one command is enough after
``optifit-load-raw``. Re-running rebuilds both tables.

Usage::

    uv run optifit-build-products
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from optifit.data.link_images import DEFAULT_IMAGES_DIR, IMAGES_TABLE, link_images
from optifit.data.load_raw import DEFAULT_DB, RAW_TABLE

PRODUCTS_TABLE = "products"
SELECTED_BRANDS = ("Oliver Peoples", "Ray-Ban", "Oakley", "Tom Ford", "Garrett Leight")


def build_products(
    db_path: Path = DEFAULT_DB,
    images_dir: Path = DEFAULT_IMAGES_DIR,
    brands: tuple[str, ...] = SELECTED_BRANDS,
) -> dict:
    """(Re)build product_images and products. Returns a summary of what was kept."""
    link_summary = link_images(images_dir, db_path)
    placeholders = ", ".join("?" for _ in brands)

    with sqlite3.connect(db_path) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {PRODUCTS_TABLE}")
        conn.execute(f"""
CREATE TABLE {PRODUCTS_TABLE} AS
WITH ranked AS (
    SELECT raw_id, image_path,
           COUNT(*) OVER (PARTITION BY raw_id) AS image_count,
           ROW_NUMBER() OVER (PARTITION BY raw_id
                              ORDER BY is_shown_colour DESC, variant, view) AS pos
    FROM {IMAGES_TABLE}
)
SELECT r.*, ranked.image_count, ranked.image_path AS thumbnail_path
FROM {RAW_TABLE} AS r
JOIN ranked ON ranked.raw_id = r.raw_id AND ranked.pos = 1
WHERE r.Brand IN ({placeholders})
ORDER BY r.raw_id""", brands)
        conn.execute(
            f"CREATE UNIQUE INDEX idx_{PRODUCTS_TABLE}_raw_id ON {PRODUCTS_TABLE}(raw_id)")
        # Keep only images of kept products (e.g. drop other brands' folders).
        conn.execute(f"DELETE FROM {IMAGES_TABLE} "
                     f"WHERE raw_id NOT IN (SELECT raw_id FROM {PRODUCTS_TABLE})")
        image_total = conn.execute(f"SELECT COUNT(*) FROM {IMAGES_TABLE}").fetchone()[0]
        kept = conn.execute(
            f"SELECT Brand, COUNT(*) FROM {PRODUCTS_TABLE} GROUP BY Brand ORDER BY Brand"
        ).fetchall()
        dropped = conn.execute(f"""
SELECT raw_id, Brand, "Model Number", "Colour Code" FROM {RAW_TABLE}
WHERE Brand IN ({placeholders})
  AND raw_id NOT IN (SELECT raw_id FROM {PRODUCTS_TABLE})
ORDER BY raw_id""", brands).fetchall()
    conn.close()

    return {"kept_by_brand": dict(kept), "kept": sum(n for _, n in kept),
            "dropped_products": dropped,
            "images": image_total,
            "unmatched_images": link_summary["unmatched_images"]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the products table.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database file")
    parser.add_argument("--images", type=Path, default=DEFAULT_IMAGES_DIR, help="images folder")
    args = parser.parse_args()

    s = build_products(args.db, args.images)
    print(f"Built '{PRODUCTS_TABLE}': {s['kept']} products with {s['images']} images.")
    for brand, n in s["kept_by_brand"].items():
        print(f"  {brand}: {n}")
    print(f"Left out {len(s['dropped_products'])} products with no images:")
    for raw_id, brand, model, colour in s["dropped_products"]:
        print(f"  raw_id {raw_id}: {brand} {model or '(no model number)'} {colour}".rstrip())
    groups = sorted({f"{i.brand}/{i.path.name.rsplit('-', 1)[0]}"
                     for i in s["unmatched_images"]})
    print(f"Left out {len(s['unmatched_images'])} image files that match no product: "
          + ", ".join(groups))


if __name__ == "__main__":
    main()
