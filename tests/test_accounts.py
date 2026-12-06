"""User accounts: hashing, the signed cookie, the demo account, the login wall and the endpoints."""

from __future__ import annotations

import sqlite3
import subprocess
import sys

import pytest

from optifit.accounts import (MAX_FAILURES, AccountError, Accounts, hash_password,
                              verify_password)
from tests.conftest import PASSWORD, log_in, log_in_as


def test_password_hash_is_salted_and_verifies():
    a, b = hash_password("hunter22!"), hash_password("hunter22!")
    assert a != b and a.startswith("scrypt$") and "hunter22" not in a
    assert verify_password("hunter22!", a) and not verify_password("hunter22?", a)
    assert not verify_password("x", "not-a-hash") and not verify_password("x", "md5$1$2$3$4$5")


def test_add_user_rules(db):
    acc = Accounts(db, secret="k")
    for name, pw in [("ab", PASSWORD), ("-dash", PASSWORD), ("has space", PASSWORD),
                     ("ok_name", "short"), ("ok_name", "x" * 129), ("SameAsPw", "sameaspw")]:
        with pytest.raises(AccountError) as e:
            acc.add_user(name, pw)
        assert e.value.status == 422
    acc.add_user("Ragdoll", PASSWORD)
    with pytest.raises(AccountError) as e:
        acc.add_user("ragdoll", PASSWORD)  # usernames ignore case
    assert e.value.status == 409
    stored = sqlite3.connect(db).execute(
        "SELECT password_hash FROM users WHERE username = 'Ragdoll'").fetchone()[0]
    assert PASSWORD not in stored


def test_demo_account_from_the_environment(db, monkeypatch):
    acc = Accounts(db, secret="k")
    monkeypatch.setenv("OPTIFIT_DEMO_USER", "guest")
    monkeypatch.setenv("OPTIFIT_DEMO_PASSWORD", "glasses")
    user = acc.ensure_demo_user()
    assert user["username"] == "guest" and acc.log_in("guest", "glasses")["id"] == user["id"]
    assert acc.ensure_demo_user()["id"] == user["id"]  # made once
    monkeypatch.setenv("OPTIFIT_DEMO_USER", "")
    assert acc.ensure_demo_user() is None


def test_cookie_is_signed_and_expires(db):
    now = [1_000_000.0]
    acc = Accounts(db, secret="k", clock=lambda: now[0])
    user = acc.add_user("Ragdoll", PASSWORD)
    token = acc.token(user)
    assert acc.user_for(token)["id"] == user["id"]
    uid, exp, sig = token.split(".")
    assert acc.user_for(f"{uid}.{int(exp) + 999}.{sig}") is None  # a longer expiry is forged
    assert Accounts(db, secret="other").user_for(token) is None    # another key
    for junk in (None, "", "a.b", "a.b.c", "../../x.1.y"):
        assert acc.user_for(junk) is None
    now[0] += 31 * 24 * 3600
    assert acc.user_for(token) is None  # 30 days later


def test_new_password_ends_old_logins(db):
    acc = Accounts(db, secret="k")
    user = acc.add_user("Ragdoll", PASSWORD)
    token = acc.token(user)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                     (hash_password("a new password"), user["id"]))
    conn.close()
    assert acc.user_for(token) is None


def test_wrong_passwords_lock_the_username(db):
    now = [0.0]
    acc = Accounts(db, secret="k", clock=lambda: now[0])
    acc.add_user("Ragdoll", PASSWORD)
    for _ in range(MAX_FAILURES):
        with pytest.raises(AccountError) as e:
            acc.log_in("Ragdoll", "wrong password")
        assert e.value.status == 401
    with pytest.raises(AccountError) as e:
        acc.log_in("ragdoll", PASSWORD)  # even the right password waits
    assert e.value.status == 429
    now[0] += 15 * 60 + 1
    assert acc.log_in("RAGDOLL", PASSWORD)["username"] == "Ragdoll"


def test_everything_is_behind_the_login(client):
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert client.get("/api/health").status_code == 200  # Render's health check
    assert client.get("/api/auth/me").json() == {"user": None}
    for path in ("/api/products", "/api/products/1", "/api/search?q=round", "/api/facets",
                 "/api/favorites", "/images/Oakley/OX8156-1-1.png",
                 "/thumbs/160/Oakley/OX8156-1-1.png"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/products/3/reviews", json={}).status_code == 401
    log_in(client)
    assert client.get("/api/products").status_code == 200


def test_there_is_no_sign_up(client):
    r = client.post("/api/auth/signup", json={"username": "Stranger", "password": PASSWORD})
    assert r.status_code in (404, 405)


def test_auth_endpoints(client):
    assert client.get("/api/auth/me").json()["user"]["username"] == "demo"
    user = log_in_as(client, "Ragdoll")
    assert set(user) == {"id", "username", "created_at"}  # never the hash
    cookie = client.cookies.get("optifit_auth")
    assert cookie and user["id"] in cookie
    assert client.get("/api/auth/me").json()["user"]["username"] == "Ragdoll"

    assert client.post("/api/auth/logout").json() == {"user": None}
    assert client.get("/api/auth/me").json() == {"user": None}

    bad = client.post("/api/auth/login", json={"username": "Ragdoll", "password": "nope nope"})
    assert bad.status_code == 401
    nobody = client.post("/api/auth/login", json={"username": "Nobody", "password": PASSWORD})
    assert nobody.status_code == 401 and nobody.json()["detail"] == bad.json()["detail"]
    ok = client.post("/api/auth/login", json={"username": "ragdoll", "password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["user"]["id"] == user["id"]


def test_login_cookie_is_http_only(client):
    r = client.post("/api/auth/login", json={"username": "demo", "password": "demo"})
    header = r.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=lax" in header
    https = client.post("/api/auth/login", json={"username": "demo", "password": "demo"},
                        headers={"x-forwarded-proto": "https"})
    assert "secure" in https.headers["set-cookie"].lower()


def test_add_user_command(db, monkeypatch):
    monkeypatch.delenv("OPTIFIT_HF_DATASET", raising=False)
    run = subprocess.run([sys.executable, "-c", "from optifit.accounts import add_user_main; "
                          "add_user_main()", "Mittens", "--db", str(db), "--password-stdin"],
                         input="purrfect-glasses\n", capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert Accounts(db, secret="k").log_in("mittens", "purrfect-glasses")["username"] == "Mittens"
    again = subprocess.run([sys.executable, "-c", "from optifit.accounts import add_user_main; "
                            "add_user_main()", "Mittens", "--db", str(db), "--password-stdin"],
                           input="purrfect-glasses\n", capture_output=True, text=True)
    assert again.returncode != 0 and "taken" in again.stderr
