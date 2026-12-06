"""Hugging Face Hub: the deployed site's data and its review backup.

The website needs two things that are not in git: the prepared SQLite
database (``data/optifit.db``, about 30 MB) and the 1,233 product photos
(``Images/<Brand>/...``, about 480 MB). For deployment they live in a
Hugging Face **dataset** repository instead:

* ``uv run optifit-hub-export`` copies the database and resizes every photo
  to at most 960 px as WebP (about a tenth of the size), into ``build/hub``.
  Add ``--upload <user>/optifit-data`` (with ``HF_TOKEN`` set) to push it.
* At start-up, ``uv run optifit`` (and the Docker image) downloads that
  dataset into the project folder when ``OPTIFIT_HF_DATASET`` is set and the
  database is missing, so a fresh container needs nothing but the repo id.

Hosting disks such as Render's free tier are wiped on every restart, so a
review posted on the live site would be lost. With ``HF_TOKEN`` (write access
to the dataset) set, each new review is also appended to
``reviews/<OPTIFIT_INSTANCE>.jsonl`` in the dataset, and every start-up puts
the reviews from all those files back before the search index is loaded.
User accounts (optifit.accounts) are kept the same way, in
``accounts/<OPTIFIT_INSTANCE>.jsonl``: the username, the salted scrypt hash of
the password and the creation time, never the password itself. Keep the
dataset private.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sqlite3
import threading
from pathlib import Path

from optifit.accounts import USER_COLUMNS, USERS_TABLE, restore_users
from optifit.data.link_images import DEFAULT_IMAGES_DIR
from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT
from optifit.data.reviews import REVIEWS_TABLE

log = logging.getLogger(__name__)

DATASET_ENV = "OPTIFIT_HF_DATASET"
DB_IN_REPO = "data/optifit.db"
REVIEWS_DIR = "reviews"
ACCOUNTS_DIR = "accounts"
REVIEW_COLUMNS = ("product_id", "author", "rating", "title", "body", "comfort", "sports_use",
                  "age_effect", "face_width", "age_group", "created_at", "user_id")
# Tables that hold visitor or cache data, emptied in the published copy.
PRIVATE_TABLES = ("favorites", "price_checks", USERS_TABLE)


# ----------------------------------------------------------------------
# Step 1. Export the database and photos for the Hub
# ----------------------------------------------------------------------
def webp_name(path: str) -> str:
    """'Images/Oakley/OX8156-01-1.png' -> 'Images/Oakley/OX8156-01-1.png.webp' (never collides)."""
    return path + ".webp"


def _to_webp(job: tuple[Path, Path, int, int]) -> None:
    from PIL import Image

    src, dst, size, quality = job
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im.draft("RGB", (size, size))  # JPEG: decode at reduced size, much faster
        im = im.convert("RGBA" if im.mode in ("P", "LA", "RGBA") else "RGB")
        im.thumbnail((size, size))
        tmp = dst.with_name(dst.name + ".tmp")
        im.save(tmp, "WEBP", quality=quality, method=4)
    tmp.replace(dst)  # a half-written file never looks finished


def export_images(images_dir: Path, out_dir: Path, size: int = 960, quality: int = 85,
                  workers: int | None = None) -> int:
    """Resize every photo under images_dir (except unused/) to WebP in out_dir/Images."""
    from concurrent.futures import ProcessPoolExecutor

    jobs, count = [], 0
    for src in sorted(images_dir.rglob("*")):
        rel = src.relative_to(images_dir)
        if not src.is_file() or rel.parts[0] == "unused":
            continue
        dst = out_dir / "Images" / webp_name(rel.as_posix())
        if not dst.exists():
            jobs.append((src, dst, size, quality))
        count += 1
    if workers == 1 or len(jobs) < 8:
        for job in jobs:
            _to_webp(job)
    else:
        with ProcessPoolExecutor(workers) as pool:
            list(pool.map(_to_webp, jobs, chunksize=8))
    return count


def export_db(db_path: Path, out_db: Path) -> dict:
    """Copy the database, point image paths at the WebP copies and drop visitor data."""
    out_db.parent.mkdir(parents=True, exist_ok=True)
    out_db.unlink(missing_ok=True)
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(out_db)
    with dst:
        src.backup(dst)
    src.close()
    changed = {}
    tables = [r[0] for r in dst.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE 'CREATE VIRTUAL%'")]
    for table in tables:
        if table in PRIVATE_TABLES:
            dst.execute(f'DELETE FROM "{table}"')
            continue
        for col in [r[1] for r in dst.execute(f'PRAGMA table_info("{table}")')]:
            n = dst.execute(f'UPDATE "{table}" SET "{col}" = "{col}" || \'.webp\' '
                            f'WHERE typeof("{col}") = \'text\' AND "{col}" LIKE \'Images/%\' '
                            f'AND "{col}" NOT LIKE \'%.webp\'').rowcount
            if n:
                changed[f"{table}.{col}"] = n
    dst.execute(f"DELETE FROM {REVIEWS_TABLE} WHERE is_sample = 0")  # live reviews come back
    dst.commit()                                                      # from the backup instead
    dst.execute("VACUUM")
    dst.close()
    return changed


def upload(out_dir: Path, repo_id: str) -> str:
    """Push out_dir to the dataset repo (created private if missing)."""
    from huggingface_hub import HfApi

    api = HfApi()
    api.create_repo(repo_id, repo_type="dataset", private=True, exist_ok=True)
    # One upload. (The old version also tried upload_large_folder first; that method
    # returns None, so the folder was then uploaded a second time.)
    api.upload_folder(repo_id=repo_id, repo_type="dataset", folder_path=out_dir,
                      commit_message="Publish OptiFit data")
    return f"https://huggingface.co/datasets/{repo_id}"


DATASET_CARD = """---
license: other
pretty_name: OptiFit catalogue
---
# OptiFit catalogue

The prepared database and product photos behind the OptiFit website
(MAAI-7102 course project). `data/optifit.db` is the SQLite database (frames,
sample reviews, sqlite-vec search vectors, review insights); `Images/` holds
one front photo per frame, resized to 960 px WebP. `reviews/*.jsonl` are the
reviews posted on the live site, one file per deployment.

Product photos belong to their brands and are used here for coursework only.
"""


def export_main() -> None:
    parser = argparse.ArgumentParser(description="Export the database and photos for the Hub.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--images", type=Path, default=DEFAULT_IMAGES_DIR)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "build" / "hub")
    parser.add_argument("--size", type=int, default=960, help="longest side in pixels")
    parser.add_argument("--upload", metavar="REPO_ID",
                        help="dataset repo to push to, e.g. you/optifit-data (needs HF_TOKEN)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    n = export_images(args.images, args.out, args.size)
    mb = sum(f.stat().st_size for f in (args.out / "Images").rglob("*") if f.is_file()) / 1e6
    print(f"{n} photos as WebP ({mb:.0f} MB) in {args.out / 'Images'}")
    changed = export_db(args.db, args.out / DB_IN_REPO)
    print(f"Database copied to {args.out / DB_IN_REPO}; image paths updated: {changed}")
    (args.out / "README.md").write_text(DATASET_CARD, encoding="utf-8")
    if args.upload:
        print(f"Uploaded: {upload(args.out, args.upload)}")


# ----------------------------------------------------------------------
# Step 2. Download them at start-up
# ----------------------------------------------------------------------
def fetch(repo_id: str | None = None, root: Path = PROJECT_ROOT, force: bool = False) -> bool:
    """Download the dataset into root (data/optifit.db and Images/) if the database is missing."""
    repo_id = repo_id or os.environ.get(DATASET_ENV)
    db = root / DB_IN_REPO
    if not repo_id or (db.exists() and not force):
        return False
    from huggingface_hub import snapshot_download

    log.info("Downloading %s from the Hugging Face Hub ...", repo_id)
    snapshot_download(repo_id, repo_type="dataset", local_dir=root,
                      allow_patterns=[DB_IN_REPO, "Images/**"])
    return True


# ----------------------------------------------------------------------
# Step 3. Back up posted reviews and accounts
# ----------------------------------------------------------------------
class ReviewBackup:
    """Keeps posted reviews and user accounts in the dataset repo, so they survive a wiped disk.

    Each kind has one JSON-lines file per deployment: ``reviews/<instance>.jsonl``
    and ``accounts/<instance>.jsonl``.
    """

    COLUMNS = {REVIEWS_DIR: REVIEW_COLUMNS, ACCOUNTS_DIR: USER_COLUMNS}
    MESSAGES = {REVIEWS_DIR: "Back up a posted review", ACCOUNTS_DIR: "Back up a new account"}

    def __init__(self, repo_id: str, instance: str = "local", api=None) -> None:
        if api is None:
            from huggingface_hub import HfApi
            api = HfApi()
        self.repo_id, self.api, self.instance = repo_id, api, instance
        self.path_in_repo = self._path(REVIEWS_DIR)
        self._rows: dict[str, list[dict]] = {kind: [] for kind in self.COLUMNS}
        self._lock = threading.Lock()

    def _path(self, kind: str) -> str:
        return f"{kind}/{self.instance}.jsonl"

    @classmethod
    def from_env(cls) -> ReviewBackup | None:
        repo_id = os.environ.get(DATASET_ENV)
        if not repo_id or not os.environ.get("HF_TOKEN"):
            return None
        return cls(repo_id, os.environ.get("OPTIFIT_INSTANCE", "local"))

    def _download_all(self) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {kind: [] for kind in self.COLUMNS}
        for name in self.api.list_repo_files(self.repo_id, repo_type="dataset"):
            kind = name.split("/", 1)[0]
            if kind not in out or not name.endswith(".jsonl"):
                continue
            local = self.api.hf_hub_download(self.repo_id, name, repo_type="dataset")
            lines = Path(local).read_text(encoding="utf-8").splitlines()
            batch = [json.loads(line) for line in lines if line.strip()]
            if name == self._path(kind):
                self._rows[kind] = list(batch)
            out[kind] += batch
        return out

    def restore(self, db_path: Path) -> int:
        """Insert the backed-up accounts and reviews that the database does not have yet."""
        try:
            backed_up = self._download_all()
        except Exception as exc:  # no network, no repo yet ...
            log.warning("Could not read the review backup (%s).", exc)
            return 0
        added = 0
        cols = ", ".join(REVIEW_COLUMNS)
        with sqlite3.connect(db_path) as conn:
            users = restore_users(conn, backed_up[ACCOUNTS_DIR])
            for r in backed_up[REVIEWS_DIR]:
                values = [r.get(c) for c in REVIEW_COLUMNS]
                same = conn.execute(
                    f"SELECT 1 FROM {REVIEWS_TABLE} WHERE is_sample = 0 AND product_id = ? "
                    f"AND author = ? AND created_at = ? AND rating = ? AND body IS ?",
                    (r.get("product_id"), r.get("author"), r.get("created_at"), r.get("rating"),
                     r.get("body"))).fetchone()
                exists = conn.execute("SELECT 1 FROM frames WHERE id = ?",
                                      (r.get("product_id"),)).fetchone()
                if same or not exists:
                    continue
                conn.execute(f"INSERT INTO {REVIEWS_TABLE} ({cols}, is_sample) "
                             f"VALUES ({', '.join('?' for _ in REVIEW_COLUMNS)}, 0)", values)
                added += 1
        conn.close()
        if added or users:
            log.info("Restored %d accounts and %d posted reviews from %s.", users, added,
                     self.repo_id)
        return added

    def save(self, review: dict, wait: bool = False) -> threading.Thread:
        """Append one review and upload this instance's file in the background."""
        return self._append(REVIEWS_DIR, review, wait)

    def save_account(self, user: dict, wait: bool = False) -> threading.Thread:
        """Append one new account (its password hash, never the password)."""
        return self._append(ACCOUNTS_DIR, user, wait)

    def _append(self, kind: str, row: dict, wait: bool) -> threading.Thread:
        with self._lock:
            self._rows[kind].append({c: row.get(c) for c in self.COLUMNS[kind]})
        thread = threading.Thread(target=self._upload, args=(kind,), daemon=True)
        thread.start()
        if wait:
            thread.join()
        return thread

    def _upload(self, kind: str = REVIEWS_DIR) -> None:
        with self._lock:
            data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self._rows[kind])
            try:
                self.api.upload_file(path_or_fileobj=data.encode("utf-8"),
                                     path_in_repo=self._path(kind), repo_id=self.repo_id,
                                     repo_type="dataset", commit_message=self.MESSAGES[kind])
            except Exception as exc:
                log.warning("Could not back up the %s (%s).", kind, exc)


def copy_tree(src: Path, dst: Path) -> None:  # pragma: no cover - small helper for scripts
    shutil.copytree(src, dst, dirs_exist_ok=True)
