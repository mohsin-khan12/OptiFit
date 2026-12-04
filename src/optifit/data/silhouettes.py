"""Frame silhouettes: the outline of each frame's front view, in millimetres.

``uv run optifit-silhouettes`` builds the ``silhouettes`` table, once, offline:

1. **Pick the front view.** Brands order their photos differently (Oakley,
   Ray-Ban and Oliver Peoples put the straight-on front second, Tom Ford and
   Garrett Leight first, and some sets include model shots or the case). Each
   of the first views is segmented and scored: a front view is wide and
   left-right symmetric with two lens openings. The best-scoring view wins.
   ``data/silhouette_overrides.csv`` (``product_id,view``) forces a view by hand;
   ``optifit-silhouettes --set 611=2`` adds a line there and rebuilds that frame.
2. **Cut the frame from the background.** The photo is flattened onto white,
   pixels that differ clearly from the background colour (read from the
   border) are the frame, small gaps are closed, and the mirror reflection
   many photos show under the frame is cut off just below the lenses.
3. **Trace the outline.** The edge pixels of the frame (its outer edge and the
   two lens openings, each the convex hull of the background it encloses, so a
   temple seen through the lens does not cut it) are sampled down to ``N_POINTS`` points.
4. **Scale to mm.** With both lens openings found, mm per pixel is the
   brand's lens width over the openings' mean width in pixels ("lens"); for
   frames without closed rims it is the frame width (2 x lens + bridge, plus
   ``END_PIECES`` for the hinges) over the frame's pixel width ("frame width").
   Points are centred on the bridge: x = 0 halfway between the lenses,
   y = 0 at the middle of the lens height, y pointing up.

The table stores the points as JSON plus the size, the method and a quality
flag. ``similarity`` compares two outlines (Chamfer distance in mm).
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sqlite3
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy import ndimage

from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT

log = logging.getLogger(__name__)

TABLE = "silhouettes"
OVERRIDES = PROJECT_ROOT / "data" / "silhouette_overrides.csv"
N_POINTS = 600
WORK_WIDTH = 800  # images are resized to this width before segmenting
CANDIDATE_VIEWS = 4  # only the first views are considered for the front
COLOUR_THRESHOLD = 38  # distance from the background colour that counts as frame
END_PIECES = 1.08  # frame pixel width = (2 x lens + bridge) x this, when no lenses are found
BRAND_FRONT = {"Oakley": 2, "Ray-Ban": 2, "Oliver Peoples": 2, "Tom Ford": 1, "Garrett Leight": 1}

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    product_id INTEGER PRIMARY KEY REFERENCES frames(id),
    image_path TEXT NOT NULL,
    view INTEGER NOT NULL,
    source TEXT NOT NULL,          -- 'auto' or 'manual' (from the overrides file)
    scale_method TEXT NOT NULL,    -- 'lens' or 'frame width'
    width_mm REAL NOT NULL,
    height_mm REAL NOT NULL,
    front_score REAL NOT NULL,
    quality TEXT NOT NULL,         -- 'good' or 'rough'
    points TEXT NOT NULL           -- JSON [[x_mm, y_mm], ...], centred on the bridge, y up
);
"""


# --------------------------------------------------------------------- image
def load_rgb(path: Path, width: int = WORK_WIDTH) -> np.ndarray:
    """The photo flattened onto white and resized, as float RGB 0..255."""
    from PIL import Image

    with Image.open(path) as im:
        im.load()
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im).convert("RGB")
        if im.width > width:
            im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
        return np.asarray(im, dtype=np.float32)


def background_distance(rgb: np.ndarray) -> np.ndarray:
    """Per pixel: how far its colour is from the background (read from the border)."""
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg = np.median(border, axis=0)
    return np.sqrt(((rgb - bg) ** 2).sum(axis=2))


def _largest(mask: np.ndarray) -> np.ndarray:
    """The biggest connected piece, plus sizeable pieces level with it (e.g. a loose rim)."""
    labels, n = ndimage.label(mask)
    if n <= 1:
        return mask
    sizes = ndimage.sum(mask, labels, index=range(1, n + 1))
    main = int(np.argmax(sizes)) + 1
    rows = np.flatnonzero((labels == main).any(axis=1))
    keep = np.zeros(n + 1, bool)
    keep[main] = True
    for i, sl in enumerate(ndimage.find_objects(labels), start=1):
        if i != main and sizes[i - 1] > 0.02 * sizes[main - 1]:
            keep[i] = rows[0] <= (sl[0].start + sl[0].stop) / 2 <= rows[-1]
    return keep[labels]


def _hull(points: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Filled convex hull of (y, x) pixel points as a mask."""
    from PIL import Image, ImageDraw
    from scipy.spatial import ConvexHull, QhullError

    out = Image.new("1", (shape[1], shape[0]), 0)
    try:
        hull = points[ConvexHull(points).vertices]
    except (QhullError, ValueError):
        hull = points
    ImageDraw.Draw(out).polygon([(int(x), int(y)) for y, x in hull], fill=1, outline=1)
    return np.array(out, dtype=bool)


def lens_regions(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """The left and right lens openings as filled masks, or None if not both are found.

    An opening is background enclosed by the frame. A temple seen through the
    lens (the photos are taken a little from above) cuts it in pieces, so each
    lens is the convex hull of the pieces level with the biggest one on its side.
    Reflections underneath can enclose holes too, but they are smaller.
    """
    filled = ndimage.binary_fill_holes(mask)
    holes = filled & ~mask
    labels, n = ndimage.label(holes)
    if n == 0:
        return None
    cols = np.flatnonzero(filled.any(axis=0))
    cx = (cols[0] + cols[-1]) / 2
    objs = ndimage.find_objects(labels)
    sizes = ndimage.sum(holes, labels, index=range(1, n + 1))
    min_size = 0.02 * filled.sum()
    lenses = []
    for left in (True, False):
        side = [i for i in range(n) if sizes[i] >= min_size
                and ((objs[i][1].start + objs[i][1].stop) / 2 < cx) == left]
        if not side:
            return None
        big = max(side, key=lambda i: sizes[i])
        top, bottom = objs[big][0].start, objs[big][0].stop
        parts = [i for i in side if top <= (objs[i][0].start + objs[i][0].stop) / 2 <= bottom]
        pts = np.argwhere(np.isin(labels, np.array(parts) + 1))
        lenses.append(_hull(pts, mask.shape))
    a, b = lenses[0].sum(), lenses[1].sum()
    if min(a, b) < 0.5 * max(a, b):
        return None
    (_, _, lt, lb), (_, _, rt, rb) = _box(lenses[0]), _box(lenses[1])
    if min(lb, rb) < max(lt, rt):  # side by side, not one above the other
        return None
    return lenses[0], lenses[1]


def segment(rgb: np.ndarray, threshold: float = COLOUR_THRESHOLD) -> np.ndarray:
    """Boolean mask of the frame: clearly not background, without its reflection.

    Many photos stand the frame on a glossy floor, so a mirror image hangs
    under it. When both lenses are found, everything further below the lenses
    than a rim's width is cut off.
    """
    mask = background_distance(rgb) > threshold
    mask = ndimage.binary_closing(mask, structure=np.ones((3, 3)), iterations=2)
    mask = _largest(mask)
    lenses = lens_regions(mask)
    if lenses:
        (_, _, lt, lb), (_, _, rt, rb) = _box(lenses[0]), _box(lenses[1])
        lens_h = max(lb - lt, rb - rt)
        mask[int(max(lb, rb) + 0.12 * lens_h) + 1:] = False
        mask = _largest(mask)
    return mask


def _box(m: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(m)
    return xs.min(), xs.max(), ys.min(), ys.max()


def front_score(mask: np.ndarray, lenses=None) -> float:
    """0..1, high for a straight-on front: wide, symmetric, two lens openings."""
    if mask.sum() < 500:
        return 0.0
    rows = np.flatnonzero(mask.any(axis=1))
    cols = np.flatnonzero(mask.any(axis=0))
    crop = mask[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    h, w = crop.shape
    mirror = crop[:, ::-1]
    symmetry = (crop & mirror).sum() / max((crop | mirror).sum(), 1)
    aspect = min((w / h) / 2.4, 1.0) if h else 0.0  # fronts are about 2.5 to 3.5 times wider
    found = 1.0 if (lenses if lenses is not None else lens_regions(mask)) else 0.6
    return float(min(1.0, 1.6 * symmetry) * aspect * found)


def outline(mask: np.ndarray, lenses=None, n_points: int = N_POINTS) -> np.ndarray:
    """The frame's outer edge plus the edges of the lens openings, evenly sampled, as (x, y)."""
    filled = ndimage.binary_fill_holes(mask)
    edge = filled & ~ndimage.binary_erosion(filled)
    if lenses:
        for lens in lenses:
            edge |= lens & ~ndimage.binary_erosion(lens)
    else:  # no closed rims: keep every edge of the frame
        edge |= mask & ~ndimage.binary_erosion(mask)
    ys, xs = np.nonzero(edge)
    pts = np.stack([xs, ys], axis=1).astype(np.float64)
    if len(pts) > n_points:  # every k-th edge pixel: an even sample of the whole outline
        pts = pts[np.linspace(0, len(pts) - 1, n_points).round().astype(int)]
    return pts


def to_mm(mask: np.ndarray, pts: np.ndarray, lens_mm: float | None,
          bridge_mm: float | None, lenses=None) -> tuple[np.ndarray, str, bool]:
    """Scale pixel points to mm, centred on the bridge, y up. Returns (points, method, ok)."""
    cols = np.flatnonzero(mask.any(axis=0))
    rows = np.flatnonzero(mask.any(axis=1))
    if lenses and lens_mm:
        (l0, l1, lt, lb), (r0, r1, rt, rb) = _box(lenses[0]), _box(lenses[1])
        mm_per_px = lens_mm / np.mean([l1 - l0 + 1, r1 - r0 + 1])
        cx = (l1 + r0) / 2
        cy = ((lt + lb) / 2 + (rt + rb) / 2) / 2
        method, ok = "lens", True
    elif lens_mm:
        frame_mm = (2 * lens_mm + (bridge_mm or 18.0)) * END_PIECES
        mm_per_px = frame_mm / (cols[-1] - cols[0] + 1)
        cx, cy = (cols[0] + cols[-1]) / 2, (rows[0] + rows[-1]) / 2
        method, ok = "frame width", False
    else:
        return pts, "none", False
    out = np.empty_like(pts)
    out[:, 0] = (pts[:, 0] - cx) * mm_per_px
    out[:, 1] = (cy - pts[:, 1]) * mm_per_px
    return out, method, ok


# ---------------------------------------------------------------- building
def silhouette_for(frame: dict, images: list[tuple[int, str]], images_dir: Path,
                   force_view: int | None = None) -> dict | None:
    """Build one frame's silhouette from its (view, image_path) list."""
    from optifit.data.clean import is_video

    candidates = []
    for pos, (view, path) in enumerate(images):
        if force_view is not None and view != force_view:
            continue
        # the first photos still on disk (after optifit-archive-images only the preferred one)
        if force_view is None and pos >= CANDIDATE_VIEWS:
            continue
        file = images_dir / path.split("/", 1)[-1]
        if not file.is_file() or is_video(file):
            continue
        try:
            mask = segment(load_rgb(file))
        except OSError:
            continue
        lenses = lens_regions(mask)
        score = front_score(mask, lenses)
        # brand habit as a small tie-break
        if view == BRAND_FRONT.get(frame.get("brand")):
            score *= 1.1
        candidates.append((score, view, path, mask, lenses))
    if not candidates:
        return None
    score, view, path, mask, lenses = max(candidates, key=lambda c: c[0])
    if force_view is None and score < 0.25:
        return None
    pts_px = outline(mask, lenses)
    pts, method, ok = to_mm(mask, pts_px, frame.get("lens_width"), frame.get("bridge"), lenses)
    if method == "none":
        return None
    width = float(pts[:, 0].max() - pts[:, 0].min())
    height = float(pts[:, 1].max() - pts[:, 1].min())
    # a front is roughly 110 to 160 mm wide and 25 to 70 mm tall
    plausible = 95 <= width <= 175 and 20 <= height <= 80
    if not plausible and force_view is None:
        return None  # the cut went wrong (temples, a model shot, a merged shadow): no outline beats a wrong one
    return {
        "product_id": frame["id"], "image_path": path, "view": view,
        "source": "manual" if force_view is not None else "auto", "scale_method": method,
        "width_mm": round(width, 1), "height_mm": round(height, 1),
        "front_score": round(min(score, 1.0), 3),
        "quality": "good" if ok and plausible and score >= 0.4 else "rough",
        "points": json.dumps(np.round(pts, 1).tolist(), separators=(",", ":")),
    }


def read_overrides(path: Path = OVERRIDES) -> dict[int, int]:
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as fh:
        return {int(r["product_id"]): int(r["view"]) for r in csv.DictReader(fh)
                if r.get("product_id") and r.get("view")}


def write_override(product_id: int, view: int, path: Path = OVERRIDES) -> None:
    rows = read_overrides(path)
    rows[product_id] = view
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["product_id", "view"])
        for pid in sorted(rows):
            w.writerow([pid, rows[pid]])


def _work(args):
    frame, images, images_dir, force = args
    try:
        return frame["id"], silhouette_for(frame, images, Path(images_dir), force)
    except Exception as e:  # one bad photo must not stop the run
        log.warning("Silhouette failed for %s: %s", frame["id"], e)
        return frame["id"], None


def build_silhouettes(db_path: Path = DEFAULT_DB, images_dir: Path | None = None,
                      only: list[int] | None = None, overrides: dict[int, int] | None = None,
                      workers: int = 4) -> dict:
    """(Re)build the silhouettes table. Returns counts."""
    from optifit.data.link_images import DEFAULT_IMAGES_DIR

    images_dir = Path(images_dir or DEFAULT_IMAGES_DIR)
    overrides = read_overrides() if overrides is None else overrides
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        frames = [dict(r) for r in conn.execute(
            "SELECT id, brand, model, lens_width, bridge FROM frames ORDER BY id")]
        if only:
            frames = [f for f in frames if f["id"] in set(only)]
        imgs: dict = {}
        # the shown colour's photos; frames without that flag use their first colourway
        for r in conn.execute("SELECT raw_id, variant, view, image_path, is_shown_colour "
                              "FROM product_images ORDER BY raw_id, is_shown_colour DESC, variant, view"):
            first = imgs.setdefault(r["raw_id"], {"key": (r["is_shown_colour"], r["variant"]), "list": []})
            if (r["is_shown_colour"], r["variant"]) == first["key"]:
                first["list"].append((r["view"], r["image_path"]))
        imgs = {k: v["list"] for k, v in imgs.items()}
        jobs = [(f, imgs.get(f["id"], []), str(images_dir), overrides.get(f["id"])) for f in frames]
        if workers > 1 and len(jobs) > 20:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_work, jobs, chunksize=8))
        else:
            results = [_work(j) for j in jobs]
        ids = [pid for pid, _ in results]
        conn.executemany(f"DELETE FROM {TABLE} WHERE product_id = ?", [(i,) for i in ids])
        rows = [s for _, s in results if s]
        if rows:
            cols = list(rows[0])
            conn.executemany(f"INSERT INTO {TABLE} ({', '.join(cols)}) VALUES "
                             f"({', '.join('?' for _ in cols)})", [tuple(r[c] for c in cols) for r in rows])
        conn.commit()
    finally:
        conn.close()
    good = sum(1 for r in rows if r["quality"] == "good")
    return {"frames": len(jobs), "built": len(rows), "good": good, "rough": len(rows) - good,
            "missing": len(jobs) - len(rows)}


# -------------------------------------------------------------- comparing
def similarity(a: np.ndarray, b: np.ndarray) -> dict:
    """How alike two outlines are, at true scale.

    ``gap_mm`` is the symmetric Chamfer distance: the average distance from a
    point on one outline to the nearest point on the other. ``score`` maps it
    to 0..100 (100 = identical; a 2 mm average gap scores about 50).
    """
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=2))
    gap = float((d.min(axis=1).mean() + d.min(axis=0).mean()) / 2)
    return {"gap_mm": round(gap, 2), "score": round(100 * float(np.exp(-gap * np.log(2) / 2)))}


def load_silhouettes(conn: sqlite3.Connection, ids: list[int]) -> dict[int, dict]:
    """Stored silhouettes for these frames (none if the table was never built)."""
    if not ids:
        return {}
    try:
        rows = conn.execute(
            f"SELECT product_id, view, source, scale_method, width_mm, height_mm, quality, points "
            f"FROM {TABLE} WHERE product_id IN ({', '.join('?' for _ in ids)})", ids).fetchall()
    except sqlite3.OperationalError:
        return {}
    cols = ["product_id", "view", "source", "scale_method", "width_mm", "height_mm", "quality", "points"]
    out = {}
    for r in rows:
        d = dict(zip(cols, r))
        d["points"] = json.loads(d["points"])
        out[d["product_id"]] = d
    return out


def compare_silhouettes(conn: sqlite3.Connection, ids: list[int]) -> dict:
    """Silhouettes of the frames being compared, plus a similarity for every pair."""
    sil = load_silhouettes(conn, ids)
    have = [i for i in ids if i in sil]
    pairs = []
    for k, a in enumerate(have):
        for b in have[k + 1:]:
            pairs.append({"a": a, "b": b, **similarity(sil[a]["points"], sil[b]["points"])})
    return {"silhouettes": {str(i): sil[i] for i in have}, "similarity": pairs}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build frame silhouettes for the Compare overlay.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--images", type=Path, default=None)
    parser.add_argument("--set", metavar="ID=VIEW", action="append", default=[],
                        help="use photo VIEW as the front of frame ID (saved to the overrides file)")
    parser.add_argument("--only", type=int, action="append", help="rebuild only these frame ids")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    only = list(args.only or [])
    for item in args.set:
        pid, _, view = item.partition("=")
        write_override(int(pid), int(view))
        only.append(int(pid))
        print(f"Frame {pid}: front photo set to view {view} in {OVERRIDES.name}.")
    counts = build_silhouettes(args.db, args.images, only=only or None)
    print(f"Silhouettes: {counts['built']} of {counts['frames']} frames "
          f"({counts['good']} good, {counts['rough']} rough, {counts['missing']} without one).")


if __name__ == "__main__":
    main()
