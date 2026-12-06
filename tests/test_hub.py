"""Hugging Face Hub export and review backup, with a fake Hub client (no network)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from PIL import Image

from optifit.hub import ReviewBackup, export_db, export_images, fetch, webp_name
from tests.conftest import PASSWORD, log_in_as

REVIEW = {"author": "Sam", "rating": 4, "title": "Light", "body": "Very light, fits well.",
          "comfort": 5, "age_group": "20-30", "age_effect": "Younger"}


class FakeHub:
    """Stores uploaded files in a dict, like a dataset repo."""

    def __init__(self, tmp: Path):
        self.files: dict[str, bytes] = {}
        self.tmp = tmp

    def list_repo_files(self, repo_id, repo_type):
        return list(self.files)

    def hf_hub_download(self, repo_id, name, repo_type):
        out = self.tmp / name.replace("/", "_")
        out.write_bytes(self.files[name])
        return str(out)

    def upload_file(self, path_or_fileobj, path_in_repo, repo_id, repo_type, commit_message):
        self.files[path_in_repo] = path_or_fileobj


def test_export_images_resizes_to_webp(images, tmp_path):
    (images / "unused").mkdir()
    Image.new("RGB", (50, 50)).save(images / "unused" / "old.png")
    big = next(images.rglob("*.png"))
    Image.new("RGB", (2000, 1000), "red").save(big)

    n = export_images(images, tmp_path / "out", size=960)

    assert n == len([p for p in images.rglob("*.png") if "unused" not in p.parts])
    rel = big.relative_to(images).as_posix()
    with Image.open(tmp_path / "out" / "Images" / webp_name(rel)) as im:
        assert im.format == "WEBP" and max(im.size) == 960
    assert not (tmp_path / "out" / "Images" / "unused").exists()


def test_export_db_rewrites_paths_and_drops_visitor_data(db, tmp_path):
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE favorites (session_id TEXT, product_id INTEGER)")
        conn.execute("INSERT INTO favorites VALUES ('abc', 1)")
    conn.close()

    changed = export_db(db, tmp_path / "hub.db")

    out = sqlite3.connect(tmp_path / "hub.db")
    paths = [r[0] for r in out.execute("SELECT image_path FROM product_images")]
    assert paths and all(p.endswith(".webp") for p in paths)
    assert all(r[0].endswith(".webp") for r in out.execute("SELECT thumbnail_path FROM frames"))
    assert out.execute("SELECT COUNT(*) FROM favorites").fetchone()[0] == 0
    assert "product_images.image_path" in changed
    out.close()


def test_fetch_does_nothing_without_a_repo(tmp_path, monkeypatch):
    monkeypatch.delenv("OPTIFIT_HF_DATASET", raising=False)
    assert fetch(root=tmp_path) is False


def test_posted_review_is_backed_up_and_restored(client, db, tmp_path):
    hub = FakeHub(tmp_path)
    backup = ReviewBackup("me/optifit-data", "render", api=hub)
    log_in_as(client, "Sam")
    row = client.post("/api/products/1/reviews", json=REVIEW).json()
    backup.save(row, wait=True)
    assert "reviews/render.jsonl" in hub.files

    # a wiped disk: the review is gone from the database ...
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM reviews WHERE is_sample = 0")
    conn.close()
    # ... and a new start-up puts it back, once
    fresh = ReviewBackup("me/optifit-data", "render", api=hub)
    assert fresh.restore(db) == 1
    assert fresh.restore(db) == 0
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT author, rating FROM reviews WHERE is_sample = 0").fetchall() \
            == [("Sam", 4)]
    conn.close()


def test_app_backs_up_reviews_when_configured(db, images, tmp_path):
    from fastapi.testclient import TestClient

    from optifit.api.app import create_app
    from optifit.insights import LexiconSentiment
    from optifit.search.encoders import HashingEncoder

    hub = FakeHub(tmp_path)
    backup = ReviewBackup("me/optifit-data", "space", api=hub)
    app = create_app(db_path=db, images_dir=images, encoder=HashingEncoder(),
                     sentiment=LexiconSentiment(), summary_client=None,
                     static_dir=tmp_path / "no-dist", thumbs_dir=tmp_path / "thumbs",
                     backup=backup)
    with TestClient(app) as c:
        log_in_as(c, "Sam")
        assert c.post("/api/products/1/reviews", json=REVIEW).status_code == 201
    for _ in range(100):
        if "reviews/space.jsonl" in hub.files:
            break
        import time
        time.sleep(0.02)
    assert b'"author": "Sam"' in hub.files["reviews/space.jsonl"]


def test_accounts_are_backed_up_and_restored(db, images, tmp_path):
    """A wiped disk loses the users table; the next start-up puts the accounts back."""
    from fastapi.testclient import TestClient

    from optifit.api.app import create_app
    from optifit.insights import LexiconSentiment
    from optifit.search.encoders import HashingEncoder

    hub = FakeHub(tmp_path)

    def start():
        app = create_app(db_path=db, images_dir=images, encoder=HashingEncoder(),
                         sentiment=LexiconSentiment(), summary_client=None,
                         static_dir=tmp_path / "no-dist", thumbs_dir=tmp_path / "thumbs",
                         backup=ReviewBackup("me/optifit-data", "render", api=hub),
                         secret_key="same-key")
        return TestClient(app)

    # accounts are added on the server (optifit-add-user), which backs them up
    with start() as c:
        user = log_in_as(c, "Mittens")
        cookie = c.cookies.get("optifit_auth")
        backup = ReviewBackup("me/optifit-data", "render", api=hub)
        backup.save_account(c.app.state.accounts.get(user["id"]), wait=True)
    import time
    for _ in range(100):
        if "accounts/render.jsonl" in hub.files:
            break
        time.sleep(0.02)
    saved = hub.files["accounts/render.jsonl"]
    assert b'"username": "Mittens"' in saved and PASSWORD.encode() not in saved
    assert b"scrypt$" in saved

    with sqlite3.connect(db) as conn:  # the restart wipes the disk
        conn.execute("DELETE FROM users WHERE username = 'Mittens'")
    conn.close()
    with start() as c:
        # the old login cookie still works, and so does the password
        c.cookies.set("optifit_auth", cookie)
        assert c.get("/api/auth/me").json()["user"]["id"] == user["id"]
        c.cookies.clear()
        r = c.post("/api/auth/login", json={"username": "mittens", "password": PASSWORD})
        assert r.status_code == 200 and r.json()["user"]["username"] == "Mittens"


def test_export_db_drops_accounts(client, db, tmp_path):
    log_in_as(client, "Private")
    export_db(db, tmp_path / "hub.db")
    out = sqlite3.connect(tmp_path / "hub.db")
    assert out.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    out.close()
