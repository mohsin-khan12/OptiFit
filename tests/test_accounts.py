"""User accounts: password hashing, the signed login cookie, and the /api/auth endpoints."""

from __future__ import annotations

import sqlite3

import pytest

from optifit.accounts import (MAX_FAILURES, AccountError, Accounts, hash_password,
                              verify_password)
from tests.conftest import PASSWORD, sign_up


def test_password_hash_is_salted_and_verifies():
    a, b = hash_password("hunter22!"), hash_password("hunter22!")
    assert a != b and a.startswith("scrypt$") and "hunter22" not in a
    assert verify_password("hunter22!", a) and not verify_password("hunter22?", a)
    assert not verify_password("x", "not-a-hash") and not verify_password("x", "md5$1$2$3$4$5")


def test_sign_up_rules(db):
    acc = Accounts(db, secret="k")
    for name, pw in [("ab", PASSWORD), ("-dash", PASSWORD), ("has space", PASSWORD),
                     ("ok_name", "short"), ("ok_name", "x" * 129), ("SameAsPw", "sameaspw")]:
        with pytest.raises(AccountError) as e:
            acc.sign_up(name, pw)
        assert e.value.status == 422
    acc.sign_up("Ragdoll", PASSWORD)
    with pytest.raises(AccountError) as e:
        acc.sign_up("ragdoll", PASSWORD)  # usernames ignore case
    assert e.value.status == 409
    stored = sqlite3.connect(db).execute("SELECT password_hash FROM users").fetchone()[0]
    assert PASSWORD not in stored


def test_cookie_is_signed_and_expires(db):
    now = [1_000_000.0]
    acc = Accounts(db, secret="k", clock=lambda: now[0])
    user = acc.sign_up("Ragdoll", PASSWORD)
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
    user = acc.sign_up("Ragdoll", PASSWORD)
    token = acc.token(user)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE users SET password_hash = ?", (hash_password("a new password"),))
    conn.close()
    assert acc.user_for(token) is None


def test_wrong_passwords_lock_the_username(db):
    now = [0.0]
    acc = Accounts(db, secret="k", clock=lambda: now[0])
    acc.sign_up("Ragdoll", PASSWORD)
    for _ in range(MAX_FAILURES):
        with pytest.raises(AccountError) as e:
            acc.log_in("Ragdoll", "wrong password")
        assert e.value.status == 401
    with pytest.raises(AccountError) as e:
        acc.log_in("ragdoll", PASSWORD)  # even the right password waits
    assert e.value.status == 429
    now[0] += 15 * 60 + 1
    assert acc.log_in("RAGDOLL", PASSWORD)["username"] == "Ragdoll"


def test_auth_endpoints(client):
    assert client.get("/api/auth/me").json() == {"user": None}
    user = sign_up(client, "Ragdoll")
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
    assert client.get("/api/auth/me").json()["user"]["id"] == user["id"]

    client.cookies.clear()
    taken = client.post("/api/auth/signup", json={"username": "RAGDOLL", "password": PASSWORD})
    assert taken.status_code == 409
    weak = client.post("/api/auth/signup", json={"username": "Another", "password": "short"})
    assert weak.status_code == 422


def test_login_cookie_is_http_only(client):
    r = client.post("/api/auth/signup", json={"username": "Ragdoll", "password": PASSWORD})
    header = r.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=lax" in header
    https = client.post("/api/auth/login", json={"username": "Ragdoll", "password": PASSWORD},
                        headers={"x-forwarded-proto": "https"})
    assert "secure" in https.headers["set-cookie"].lower()
