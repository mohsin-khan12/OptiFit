"""Set aside every photo that is not a frame's preferred image.

``uv run optifit-archive-images`` moves each non-preferred photo from
``Images/<Brand>/`` to ``Images/unused/<Brand>/`` (same file name; nothing is
deleted) and removes those photos from ``product_images``, so the website only
shows what is still in place. Every move is listed in
``Images/unused/manifest.csv`` (``original,moved_to``).

``uv run optifit-archive-images --restore`` moves them all back and relinks
``product_images`` from the folders.

Run it after ``optifit-preferred-images``: the photos it keeps are the rows of
``preferred_images``.
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sqlite3
from pathlib import Path

from optifit.data.link_images import (
    DEFAULT_IMAGES_DIR,
    IMAGE_EXTENSIONS,
    IMAGES_TABLE,
    UNUSED_DIR,
    brand_dirs,
    link_images,
)
from optifit.data.load_raw import DEFAULT_DB

MANIFEST = "manifest.csv"


def _rel(path: Path, images_dir: Path) -> str:
    """'Images/<Brand>/<file>', the form product_images uses."""
    return path.relative_to(images_dir.parent).as_posix()


def archive_images(images_dir: Path = DEFAULT_IMAGES_DIR, db_path: Path = DEFAULT_DB) -> dict:
    """Move non-preferred photos to Images/unused/<Brand>/. Returns counts."""
    with sqlite3.connect(db_path) as conn:
        keep = {p for (p,) in conn.execute("SELECT image_path FROM preferred_images")}
    conn.close()
    if not keep:
        raise SystemExit("preferred_images is empty: run optifit-preferred-images first")

    unused = images_dir / UNUSED_DIR
    manifest = unused / MANIFEST
    moved: list[tuple[str, str]] = []
    kept = 0
    for brand_dir in brand_dirs(images_dir):
        for path in sorted(brand_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            if _rel(path, images_dir) in keep:
                kept += 1
                continue
            target = unused / brand_dir.name / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise SystemExit(f"{target} already exists; not overwriting it")
            shutil.move(path, target)
            moved.append((_rel(path, images_dir), _rel(target, images_dir)))

    if moved:
        new = not manifest.exists()
        with open(manifest, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(["original", "moved_to"])
            w.writerows(moved)
        with sqlite3.connect(db_path) as conn:
            conn.executemany(f"DELETE FROM {IMAGES_TABLE} WHERE image_path = ?",
                             [(o,) for o, _ in moved])
        conn.close()
    return {"moved": len(moved), "kept": kept, "manifest": manifest}


def restore_images(images_dir: Path = DEFAULT_IMAGES_DIR, db_path: Path = DEFAULT_DB) -> int:
    """Move every photo in the manifest back and relink product_images. Returns files moved."""
    manifest = images_dir / UNUSED_DIR / MANIFEST
    if not manifest.exists():
        return 0
    root = images_dir.parent
    with open(manifest, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    back = 0
    for r in rows:
        src, dst = root / r["moved_to"], root / r["original"]
        if src.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(src, dst)
            back += 1
    manifest.unlink()
    link_images(images_dir, db_path)
    return back


def main() -> None:
    parser = argparse.ArgumentParser(description="Move non-preferred photos to Images/unused.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--images", type=Path, default=DEFAULT_IMAGES_DIR)
    parser.add_argument("--restore", action="store_true", help="move them all back")
    args = parser.parse_args()
    if args.restore:
        n = restore_images(args.images, args.db)
        print(f"Moved {n} photos back and relinked '{IMAGES_TABLE}'.")
        return
    c = archive_images(args.images, args.db)
    print(f"Moved {c['moved']} photos to {args.images / UNUSED_DIR} "
          f"(kept {c['kept']} preferred). List: {c['manifest']}")


if __name__ == "__main__":
    main()
