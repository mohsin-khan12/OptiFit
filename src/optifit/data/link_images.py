"""Link product image files in ``Images/`` to rows of the ``raw_data`` table.

Images are stored one folder per brand and named after the product::

    Images/<Brand>/<MODEL>-<COLOUR>-<VIEW>.<ext>    e.g. Oakley/OX8156-01-2.png
    Images/<Brand>/<MODEL>-<VIEW>.<ext>             e.g. Garrett Leight/1001-3.png
    Images/<Brand>/<MODEL>-<slug>-<VIEW>.<ext>      e.g. Garrett Leight/1002-brooks-1.jpg

Model numbers and colour codes are normalised (upper case, only letters and
digits kept) before matching, so ``ox8156``, ``OX 8156`` and ``OX-8156`` all
match ``OX8156``. An image belongs to a row when the brand and model match and

* the row has a colour code and the image's colour matches it, or
* the row has no colour code (one row per model, e.g. Oliver Peoples), in
  which case every colourway of that model is linked to the row.

Garrett Leight reuses a few model numbers for different products; there the
file's suffix is the product slug from the row's ``Link`` (``1002-brooks``),
and a file without a suffix goes to the remaining row with that model.

The result is written to the ``product_images`` table (one row per image file, with
a path like ``Images/Oakley/OX8156-01-2.png``). Re-running rebuilds it; run it again after
``optifit-load-raw``, since ``raw_id`` follows the CSV row order.

Usage::

    uv run optifit-link-images
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT, RAW_TABLE

DEFAULT_IMAGES_DIR = PROJECT_ROOT / "Images"
IMAGES_TABLE = "product_images"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
UNUSED_DIR = "unused"  # Images/unused/<Brand>/: set-aside photos, not linked

_VIEW_SUFFIX = re.compile(r"^(?P<name>.+)-(?P<view>\d+)$")


def normalise_code(value: str) -> str:
    """Upper-case and drop everything but letters and digits: 'ox-8156 ' -> 'OX8156'."""
    return re.sub(r"[^A-Z0-9]", "", value.upper())


@dataclass(frozen=True)
class ImageFile:
    brand: str
    model: str  # normalised
    variant: str  # normalised colour code or product slug ('' if none)
    view: int
    path: Path


def parse_image(path: Path, brand: str) -> ImageFile | None:
    """Split '<MODEL>[-<variant>]-<view>.<ext>' into its parts; None if it does not fit."""
    match = _VIEW_SUFFIX.match(path.stem)
    if not match:
        return None
    model, _, variant = match["name"].partition("-")
    return ImageFile(brand, normalise_code(model), normalise_code(variant),
                     int(match["view"]), path)


def brand_dirs(images_dir: Path) -> list[Path]:
    """The brand folders under Images/ (the 'unused' folder is not a brand)."""
    return sorted(p for p in images_dir.iterdir() if p.is_dir() and p.name != UNUSED_DIR)


def scan_images(images_dir: Path) -> tuple[list[ImageFile], list[Path]]:
    """Return (parsed images, files whose names could not be parsed)."""
    parsed, unparsed = [], []
    for brand_dir in brand_dirs(images_dir):
        for path in sorted(brand_dir.iterdir()):
            if path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            image = parse_image(path, brand_dir.name)
            (parsed if image else unparsed).append(image or path)
    return parsed, unparsed


def _link_slug(link: str) -> str:
    """'https://www.garrettleight.com/products/brooks' -> 'BROOKS'."""
    return normalise_code(link.rstrip("/").rsplit("/", 1)[-1])


def _shown_colour(colour: str, link: str) -> str:
    """The row's colour code, or for rows without one (Oliver Peoples) the code that
    ends the product link: '.../products/0ov5186-1011' -> '1011'."""
    if colour.strip():
        return normalise_code(colour)
    tail = link.rstrip("/").rsplit("/", 1)[-1]
    return normalise_code(tail.rsplit("-", 1)[-1]) if "-" in tail else ""


def match_images(
    images: list[ImageFile], rows: list[tuple[int, str, str, str, str]]
) -> tuple[dict[int, list[ImageFile]], list[ImageFile]]:
    """Match images to raw rows (raw_id, brand, model, colour code, link).

    Returns ({raw_id: images}, unmatched images).
    """
    by_model: dict[tuple[str, str], list[tuple[int, str, str]]] = defaultdict(list)
    for raw_id, brand, model, colour, link in rows:
        if model.strip():
            by_model[(brand, normalise_code(model))].append(
                (raw_id, normalise_code(colour), _link_slug(link)))

    variants = defaultdict(set)  # file suffixes seen per model, to spot slug-named rows
    for image in images:
        variants[(image.brand, image.model)].add(image.variant)

    matched: dict[int, list[ImageFile]] = defaultdict(list)
    unmatched: list[ImageFile] = []
    for image in images:
        key = (image.brand, image.model)
        target = _pick_row(image, by_model.get(key, []), variants[key])
        if target is None:
            unmatched.append(image)
        else:
            matched[target].append(image)
    return dict(matched), unmatched


def _pick_row(
    image: ImageFile, candidates: list[tuple[int, str, str]], seen_variants: set[str]
) -> int | None:
    # Rows with a colour code: the image's colour must match exactly.
    for raw_id, colour, _ in candidates:
        if colour and colour == image.variant:
            return raw_id
    colourless = [(raw_id, slug) for raw_id, colour, slug in candidates if not colour]
    if len(colourless) == 1:  # one row per model: link every colourway to it
        return colourless[0][0]
    # Several products share the model number: the file suffix is the product slug,
    # and a file without a suffix belongs to the one row no other file's slug names.
    for raw_id, slug in colourless:
        if image.variant and image.variant == slug:
            return raw_id
    unnamed = [raw_id for raw_id, slug in colourless if slug not in seen_variants]
    if not image.variant and len(unnamed) == 1:
        return unnamed[0]
    return None


def link_images(images_dir: Path = DEFAULT_IMAGES_DIR, db_path: Path = DEFAULT_DB) -> dict:
    """(Re)build the product_images table. Returns a summary of what matched."""
    images, unparsed = scan_images(images_dir)
    with sqlite3.connect(db_path) as conn:
        brands = [d.name for d in brand_dirs(images_dir)]
        rows = conn.execute(
            f'SELECT raw_id, Brand, "Model Number", "Colour Code", Link FROM {RAW_TABLE} '
            f"WHERE Brand IN ({', '.join('?' for _ in brands)})", brands).fetchall()
        matched, unmatched = match_images(images, rows)

        shown = {raw_id: _shown_colour(colour, link) for raw_id, _, _, colour, link in rows}
        records = [
            (raw_id, image.variant, image.view, int(image.variant == shown[raw_id]),
             image.path.relative_to(images_dir.parent).as_posix())
            for raw_id, imgs in matched.items() for image in imgs
        ]
        conn.execute(f"DROP TABLE IF EXISTS {IMAGES_TABLE}")
        conn.execute(f"""
CREATE TABLE {IMAGES_TABLE} (
    raw_id INTEGER NOT NULL REFERENCES {RAW_TABLE}(raw_id),
    variant TEXT NOT NULL,
    view INTEGER NOT NULL,
    is_shown_colour INTEGER NOT NULL,
    image_path TEXT NOT NULL UNIQUE
)""")
        conn.execute(f"CREATE INDEX idx_{IMAGES_TABLE}_raw_id ON {IMAGES_TABLE}(raw_id)")
        conn.executemany(f"INSERT INTO {IMAGES_TABLE} VALUES (?, ?, ?, ?, ?)", records)
    conn.close()

    rows_without = [r for r in rows if r[0] not in matched]
    return {"images": len(images) + len(unparsed), "linked": len(records),
            "rows": len(rows), "rows_with_images": len(matched),
            "unmatched_images": unmatched, "unparsed_files": unparsed,
            "rows_without_images": rows_without}


def images_for(raw_id: int, db_path: Path = DEFAULT_DB) -> list[str]:
    """Image paths (e.g. ``Images/Oakley/OX8156-01-2.png``) for one product row.

    The colour shown on the product page comes first, then other colourways;
    within a colour, images are in view order. ``images_for(id)[0]`` is the thumbnail.
    """
    with sqlite3.connect(db_path) as conn:
        paths = [p for (p,) in conn.execute(
            f"SELECT image_path FROM {IMAGES_TABLE} WHERE raw_id = ? "
            "ORDER BY is_shown_colour DESC, variant, view", (raw_id,))]
    conn.close()
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description="Link Images/ files to raw_data rows.")
    parser.add_argument("--images", type=Path, default=DEFAULT_IMAGES_DIR, help="images folder")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database file")
    args = parser.parse_args()

    s = link_images(args.images, args.db)
    print(f"Linked {s['linked']} of {s['images']} images to {s['rows_with_images']} of "
          f"{s['rows']} products (table '{IMAGES_TABLE}').")
    groups = sorted({f"{i.brand}/{i.path.name.rsplit('-', 1)[0]}" for i in s["unmatched_images"]})
    for label, items in [("Image groups with no matching product", groups),
                         ("Files with unreadable names", [p.name for p in s["unparsed_files"]]),
                         ("Products with no images",
                          [f"{b} {m or '(no model number)'} {c} (raw_id {i})"
                           for i, b, m, c, _ in s["rows_without_images"]])]:
        if items:
            print(f"{label} ({len(items)}):")
            for item in items:
                print(f"  {item}")


if __name__ == "__main__":
    main()
