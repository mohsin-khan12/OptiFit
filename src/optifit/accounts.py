"""User accounts: log in and log out, with no extra dependencies.

There is no sign-up on the website. At start-up a **demo account** is made
if it is missing (``OPTIFIT_DEMO_USER`` / ``OPTIFIT_DEMO_PASSWORD``, default
``demo`` / ``demo``; set ``OPTIFIT_DEMO_USER`` to an empty value for none).
Other users are added on the server with ``uv run optifit-add-user <name>``.

* Passwords are stored only as salted **scrypt** hashes (``hashlib.scrypt``),
  checked in constant time.
* A logged-in visitor holds a **signed cookie** (``optifit_auth``): the user id
  and an expiry, signed with HMAC-SHA256 under ``OPTIFIT_SECRET_KEY``. Nothing
  about the login is kept on the server, so a restart (Render's free disk is
  wiped on every one) does not log anybody out, as long as the key stays the
  same. The signature also covers a fingerprint of the password hash, so a
  new password ends every older login.
* Without ``OPTIFIT_SECRET_KEY`` a random key is made at start-up: fine for a
  laptop, but everyone is logged out when the server restarts.
* Five wrong passwords for one username within 15 minutes lock that username
  for the rest of the window (HTTP 429), which slows down password guessing.

Accounts survive a wiped disk the same way posted reviews do: see
optifit.hub.ReviewBackup, which keeps them in the Hugging Face dataset.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone

log = logging.getLogger(__name__)

USERS_TABLE = "users"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {USERS_TABLE} (
    id TEXT PRIMARY KEY,                               -- random hex, stable across restores
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,                       -- scrypt$n$r$p$salt$hash
    created_at TEXT NOT NULL
);
"""
USER_COLUMNS = ("id", "username", "password_hash", "created_at")
USERNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,29}")  # 3 to 30 characters
MIN_PASSWORD, MAX_PASSWORD = 8, 128
SECRET_ENV = "OPTIFIT_SECRET_KEY"
DEMO_USER_ENV, DEMO_PASSWORD_ENV = "OPTIFIT_DEMO_USER", "OPTIFIT_DEMO_PASSWORD"
AUTH_COOKIE = "optifit_auth"
LOGIN_DAYS = 30
MAX_FAILURES, FAILURE_WINDOW = 5, 15 * 60  # seconds

# scrypt cost: 16 MB of memory and about 50 ms per hash, fine on a 512 MB server
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R,
                            p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        got = hashlib.scrypt(password.encode("utf-8"), salt=_unb64(salt), n=int(n), r=int(r),
                             p=int(p), dklen=len(_unb64(digest)))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, _unb64(digest))


# a hash to check against when the username does not exist, so a wrong
# username takes as long as a wrong password
_DUMMY_HASH = hash_password(secrets.token_hex(8))


class AccountError(Exception):
    """A refused sign-up or login; ``status`` is the HTTP status to answer with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def create_table(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def public(user: dict | sqlite3.Row) -> dict:
    """What the site may show about a user (never the password hash)."""
    return {"id": user["id"], "username": user["username"], "created_at": user["created_at"]}


class Accounts:
    """Users in the site's SQLite database and the signed login cookie."""

    def __init__(self, db_path, secret: str | bytes | None = None, clock=time.time):
        self.db_path = db_path
        secret = secret or os.environ.get(SECRET_ENV)
        if not secret:
            log.warning("%s is not set: logins end when the server restarts.", SECRET_ENV)
            secret = secrets.token_bytes(32)
        self._key = secret.encode("utf-8") if isinstance(secret, str) else secret
        self._clock = clock
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        with sqlite3.connect(db_path) as conn:
            create_table(conn)
        conn.close()

    def _db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, user_id: str) -> dict | None:
        conn = self._db()
        try:
            row = conn.execute(f"SELECT * FROM {USERS_TABLE} WHERE id = ?", (user_id,)).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def _by_name(self, username: str) -> dict | None:
        conn = self._db()
        try:
            row = conn.execute(f"SELECT * FROM {USERS_TABLE} WHERE username = ?",
                               (username,)).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Step 1. Add users
    # ------------------------------------------------------------------
    def add_user(self, username: str, password: str, strict: bool = True) -> dict:
        """Create a user; returns the full row (with the hash, for the backup).

        ``strict`` applies the password rules; the demo account skips them.
        """
        username = (username or "").strip()
        if not USERNAME_RE.fullmatch(username):
            raise AccountError(422, "Usernames are 3 to 30 letters, digits, dots, dashes or "
                                    "underscores, starting with a letter or digit.")
        if not 1 <= len(password or "") <= MAX_PASSWORD:
            raise AccountError(422, "A password is needed.")
        if strict and len(password) < MIN_PASSWORD:
            raise AccountError(422, f"Passwords are {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
        if strict and password.lower() == username.lower():
            raise AccountError(422, "The password cannot be the username.")
        row = {"id": uuid.uuid4().hex, "username": username,
               "password_hash": hash_password(password),
               "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        conn = self._db()
        try:
            conn.execute(f"INSERT INTO {USERS_TABLE} ({', '.join(USER_COLUMNS)}) "
                         f"VALUES (?, ?, ?, ?)", [row[c] for c in USER_COLUMNS])
            conn.commit()
        except sqlite3.IntegrityError:
            raise AccountError(409, "That username is taken. Please pick another.") from None
        finally:
            conn.close()
        return row

    def ensure_demo_user(self) -> dict | None:
        """Make the demo account from the environment if it does not exist yet."""
        username = os.environ.get(DEMO_USER_ENV, "demo").strip()
        if not username:
            return None
        user = self._by_name(username)
        if user is None:
            user = self.add_user(username, os.environ.get(DEMO_PASSWORD_ENV, "demo"),
                                 strict=False)
            log.info("Made the demo account %r.", username)
        return user

    # ------------------------------------------------------------------
    # Step 2. Log in (with a lock-out after wrong passwords)
    # ------------------------------------------------------------------
    def _recent_failures(self, key: str, now: float) -> list[float]:
        recent = [t for t in self._failures.get(key, []) if now - t < FAILURE_WINDOW]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def log_in(self, username: str, password: str) -> dict:
        """The user, if the password is right; otherwise AccountError (401, or 429 when locked)."""
        key, now = (username or "").strip().lower(), self._clock()
        # One login is checked at a time. Otherwise many guesses sent at the same
        # moment would all pass the "too many wrong passwords" check before any of
        # them was counted as a failure.
        with self._lock:
            if len(self._recent_failures(key, now)) >= MAX_FAILURES:
                raise AccountError(429, "Too many wrong passwords. Please wait 15 minutes "
                                        "and try again.")
            user = self._by_name(key) if key else None
            # An unknown username is checked against a dummy hash, so it takes as long.
            if user is not None:
                stored_hash = user["password_hash"]
            else:
                stored_hash = _DUMMY_HASH
            password_ok = verify_password(password or "", stored_hash)
            if user is None or not password_ok:
                self._failures.setdefault(key, []).append(now)
                raise AccountError(401, "That username and password do not match.")
            self._failures.pop(key, None)  # a good login clears the wrong guesses
        return user

    # ------------------------------------------------------------------
    # Step 3. The signed login cookie
    # ------------------------------------------------------------------
    def _sign(self, user_id: str, expires: int, password_hash: str) -> str:
        msg = f"{user_id}.{expires}.{password_hash[-16:]}".encode("utf-8")
        return _b64(hmac.new(self._key, msg, hashlib.sha256).digest())

    def token(self, user: dict) -> str:
        expires = int(self._clock()) + LOGIN_DAYS * 24 * 3600
        return f"{user['id']}.{expires}.{self._sign(user['id'], expires, user['password_hash'])}"

    def user_for(self, token: str | None) -> dict | None:
        """The user a cookie belongs to, or None if it is missing, forged or expired."""
        try:
            user_id, expires, sig = (token or "").split(".")
            expires = int(expires)
        except ValueError:
            return None
        if not re.fullmatch(r"[0-9a-f]{32}", user_id) or expires < self._clock():
            return None
        user = self.get(user_id)
        if user is None:
            return None
        good = self._sign(user_id, expires, user["password_hash"])
        return user if hmac.compare_digest(good, sig) else None


def restore_users(conn: sqlite3.Connection, rows: list[dict]) -> int:
    """Insert backed-up users that are missing (a known id or username is skipped)."""
    create_table(conn)
    added = 0
    for r in rows:
        if not all(r.get(c) for c in USER_COLUMNS):
            continue
        cur = conn.execute(f"INSERT OR IGNORE INTO {USERS_TABLE} ({', '.join(USER_COLUMNS)}) "
                           f"VALUES (?, ?, ?, ?)", [r[c] for c in USER_COLUMNS])
        added += cur.rowcount
    return added


def add_user_main() -> None:
    """``uv run optifit-add-user <username>``: add a login (the site has no sign-up).

    The password is asked for without echo (or read from stdin with
    ``--password-stdin``). With OPTIFIT_HF_DATASET and HF_TOKEN set, the account
    is also written to the dataset's backup, so the deployed site has it after
    its next restart.
    """
    import argparse
    import getpass
    import sys

    from optifit.data.load_raw import DEFAULT_DB

    parser = argparse.ArgumentParser(description="Add a user who can log in to OptiFit.")
    parser.add_argument("username")
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--password-stdin", action="store_true",
                        help="read the password from standard input")
    args = parser.parse_args()
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Again: ") != password:
            sys.exit("The passwords do not match.")
    try:
        user = Accounts(args.db, secret="unused").add_user(args.username, password)
    except AccountError as e:
        sys.exit(str(e))
    print(f"Added {user['username']} to {args.db}.")
    from optifit.hub import ReviewBackup

    backup = ReviewBackup.from_env()
    if backup is not None:
        backup._download_all()  # keep the accounts already backed up from this instance
        backup.save_account(user, wait=True)
        print(f"Backed up to {backup.repo_id}: the live site has it after its next restart.")
