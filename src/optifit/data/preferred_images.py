"""Preferred image: one straight-on front photo per frame.

``uv run optifit-preferred-images`` fills the ``preferred_images`` table, one
row per frame, and points ``frames.thumbnail_path`` at it, so cards, the
product gallery (shown first) and Compare all use the front photo.

How the photo is picked, among the shown colour's photos (videos skipped):

* a manual choice in ``data/silhouette_overrides.csv`` (``product_id,view``)
  wins; the silhouette step reads the same file, so one fix serves both;
* otherwise each photo is cut from its background and scored by
  ``silhouettes.front_score`` (wide, left-right symmetric, two lens openings).
  The brand's usual front view (``BRAND_HABIT``) wins if it scores at least
  ``CLEAR_SCORE``; a view from above or behind can score as high as the front,
  so the habit comes first. Otherwise the best score wins (the earlier view on
  a tie). A best score under ``CLEAR_SCORE`` is still used but marked
  ``unclear``, so those frames can be checked by eye.

The table lives apart from ``frames``, so ``optifit-prepare`` keeps it: the
clean step reads it back when it rebuilds ``frames``.
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT

log = logging.getLogger(__name__)

TABLE = "preferred_images"
CLEAR_SCORE = 0.5  # a best front score below this is flagged 'unclear'
MAX_VIEWS = 8  # photos further down a set are close-ups, cases and model shots
# The view each brand usually shoots straight-on. Tom Ford varies, so it has none.
BRAND_HABIT = {"Oakley": 2, "Ray-Ban": 2, "Oliver Peoples": 2, "Garrett Leight": 1}

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    product_id INTEGER PRIMARY KEY,   -- frames.id (= raw_id)
    image_path TEXT NOT NULL,
    view INTEGER NOT NULL,
    front_score REAL,                 -- 0..1, NULL for a manual choice
    source TEXT NOT NULL,             -- 'auto' or 'manual'
    confidence TEXT NOT NULL          -- 'clear' or 'unclear'
);
"""


def shown_colour_images(conn: sqlite3.Connection) -> dict[int, list[tuple[int, str]]]:
    """{raw_id: [(view, image_path), ...]} for the colour each product page shows."""
    out: dict[int, dict] = {}
    for raw_id, variant, view, path, shown in conn.execute(
            "SELECT raw_id, variant, view, image_path, is_shown_colour FROM product_images "
            "ORDER BY raw_id, is_shown_colour DESC, variant, view"):
        first = out.setdefault(raw_id, {"key": (shown, variant), "list": []})
        if (shown, variant) == first["key"]:
            first["list"].append((view, path))
    return {k: v["list"] for k, v in out.items()}


def pick_front(brand: str, images: list[tuple[int, str]], root: Path,
               force_view: int | None = None) -> dict | None:
    """The most front-facing photo of one frame, or None if it has no usable photo."""
    from optifit.data.clean import is_video
    from optifit.data.silhouettes import front_score, lens_regions, load_rgb, segment

    usable = [(v, p) for v, p in images if (root / p).is_file() and not is_video(root / p)]
    if not usable:
        return None
    if force_view is not None:
        for view, path in usable:
            if view == force_view:
                return {"image_path": path, "view": view, "front_score": None,
                        "source": "manual", "confidence": "clear"}
        log.warning("Override view %s not found; picking automatically", force_view)
    scored = []
    for view, path in usable[:MAX_VIEWS]:
        try:
            mask = segment(load_rgb(root / path))
        except OSError:
            continue
        scored.append((front_score(mask, lens_regions(mask)), view, path))
    if not scored:  # no photo could be read: keep the first one
        view, path = usable[0]
        return {"image_path": path, "view": view, "front_score": 0.0,
                "source": "auto", "confidence": "unclear"}
    # A view from above or behind (temples folded towards the camera) can score as
    # high as the front, so the brand's usual front view wins whenever it passes.
    habit = [s for s in scored if s[1] == BRAND_HABIT.get(brand) and s[0] >= CLEAR_SCORE]
    score, view, path = habit[0] if habit else max(scored, key=lambda s: (s[0], -s[1]))
    return {"image_path": path, "view": view, "front_score": round(score, 3),
            "source": "auto", "confidence": "clear" if score >= CLEAR_SCORE else "unclear"}


def _work(args):
    pid, brand, images, root, force = args
    try:
        return pid, pick_front(brand, images, Path(root), force)
    except Exception as e:  # one bad photo must not stop the run
        log.warning("Preferred image failed for %s: %s", pid, e)
        return pid, None


def apply_to_frames(conn: sqlite3.Connection) -> int:
    """Point frames.thumbnail_path at the preferred image. Returns rows changed."""
    try:
        cur = conn.execute(
            f"UPDATE frames SET thumbnail_path = (SELECT image_path FROM {TABLE} p "
            f"WHERE p.product_id = frames.id) "
            f"WHERE id IN (SELECT product_id FROM {TABLE})")
    except sqlite3.OperationalError:  # no frames or no preferred_images table yet
        return 0
    return cur.rowcount


def build_preferred_images(db_path: Path = DEFAULT_DB, root: Path = PROJECT_ROOT,
                           only: list[int] | None = None,
                           overrides: dict[int, int] | None = None, workers: int = 4) -> dict:
    """(Re)build preferred_images (all frames, or only some). Returns counts."""
    from optifit.data.silhouettes import read_overrides

    overrides = read_overrides() if overrides is None else overrides
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        products = conn.execute("SELECT raw_id, Brand FROM products ORDER BY raw_id").fetchall()
        if only:
            products = [p for p in products if p[0] in set(only)]
        images = shown_colour_images(conn)
        jobs = [(pid, brand, images.get(pid, []), str(root), overrides.get(pid))
                for pid, brand in products]
        if workers > 1 and len(jobs) > 20:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_work, jobs, chunksize=8))
        else:
            results = [_work(j) for j in jobs]
        conn.executemany(f"DELETE FROM {TABLE} WHERE product_id = ?",
                         [(pid,) for pid, _ in results])
        rows = [(pid, r["image_path"], r["view"], r["front_score"], r["source"], r["confidence"])
                for pid, r in results if r]
        conn.executemany(f"INSERT INTO {TABLE} VALUES (?, ?, ?, ?, ?, ?)", rows)
        apply_to_frames(conn)
        conn.commit()
    finally:
        conn.close()
    return {"frames": len(jobs), "picked": len(rows),
            "unclear": [pid for pid, r in results if r and r["confidence"] == "unclear"],
            "missing": [pid for pid, r in results if not r]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Pick one front-facing photo per frame.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--set", metavar="ID=VIEW", action="append", default=[],
                        help="use photo VIEW as the front of frame ID (saved to the overrides file)")
    parser.add_argument("--only", type=int, action="append", help="redo only these frame ids")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from optifit.data.silhouettes import write_override

    only = list(args.only or [])
    for item in args.set:
        pid, _, view = item.partition("=")
        write_override(int(pid), int(view))
        only.append(int(pid))
    c = build_preferred_images(args.db, only=only or None)
    print(f"Preferred images: {c['picked']} of {c['frames']} frames "
          f"({len(c['unclear'])} unclear, {len(c['missing'])} without a usable photo).")
    if c["unclear"]:
        print("Unclear (check by eye, fix with --set ID=VIEW):", ", ".join(map(str, c["unclear"])))


if __name__ == "__main__":
    main()
