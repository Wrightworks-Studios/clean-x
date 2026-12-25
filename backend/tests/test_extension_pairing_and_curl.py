"""Tests for v9 migration, browser extension pairing, cookie_sync token scoping, extension.zip, and cURL parsing."""

from __future__ import annotations

import io
import json
import sqlite3
import struct
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.auth import hash_token
from app.cookie_parser import parse_x_credentials_input
from app.db import MIGRATIONS, Database, utc_now_iso
from conftest import make_sample_tweet, setup_admin

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
EXTENSION_DIR = REPO_ROOT / "extension"


# =============================================================================
# 1. Schema Migration v8 -> v9
# =============================================================================


def test_schema_migration_v8_to_v9_preserves_existing_data(tmp_path: Path):
    db_path = tmp_path / "legacy_v8.db"
    now = utc_now_iso()

    # Build a genuine v8 database directly from MIGRATIONS[0..7]
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for version, sql in MIGRATIONS:
        if version <= 8:
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, now),
            )

    # Seed existing user, API token (pre-scope column), and filter
    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, is_active, created_at, updated_at)
        VALUES ('u1', 'alice', 'Alice', 'admin', 1, ?, ?)
        """,
        (now, now),
    )
    conn.execute(
        """
        INSERT INTO api_tokens (id, user_id, name, token_prefix, token_hash, created_at)
        VALUES ('tok1', 'u1', 'legacy-bot', 'cx_legacy00', ?, ?)
        """,
        (hash_token("cx_legacy00_secret"), now),
    )
    conn.execute(
        """
        INSERT INTO user_filters (
            id, user_id, name, prompt, threshold, color, enabled, rule_hash, sort_order, created_at, updated_at
        ) VALUES ('f1', 'u1', 'Spam', 'Is this spam?', 0.7, '#ef4444', 1, 'rh1', 0, ?, ?)
        """,
        (now, now),
    )
    conn.commit()
    conn.close()

    # Opening Database triggers v8 -> v9 migration
    db = Database(db_path)

    versions = {row["version"] for row in db.fetch_all("SELECT version FROM schema_migrations")}
    assert 8 in versions
    assert 9 in versions

    # Existing rows preserved and legacy token gets default scope='full'
    user = db.fetch_one("SELECT * FROM users WHERE id = 'u1'")
    assert user is not None and user["username"] == "alice"

    tok = db.fetch_one("SELECT id, name, scope FROM api_tokens WHERE id = 'tok1'")
    assert tok is not None
    assert tok["name"] == "legacy-bot"
    assert tok["scope"] == "full"

    flt = db.fetch_one("SELECT id, name FROM user_filters WHERE id = 'f1'")
    assert flt is not None and flt["name"] == "Spam"

    # x_pairing_codes table created with expected columns
    cols = {
        row["name"]
        for row in db.fetch_all("PRAGMA table_info(x_pairing_codes)")
    }
    assert {"id", "user_id", "code_hash", "expires_at", "used_at", "created_at"}.issubset(cols)


# =============================================================================
# 2. Pairing Lifecycle, Single-Use, Expiry, Invalid Code, Rate Limiting
# =============================================================================


def test_pairing_lifecycle_single_use_and_inprocess_invalidation(app_factory, monkeypatch):
    app = app_factory(app_public_url="https://clean-x.example.com")
    client = TestClient(app, base_url="https://clean-x.example.com")
    anon = TestClient(app, base_url="https://clean-x.example.com")

    # pair/start requires authentication
    assert anon.post("/api/twitter/pair/start").status_code == 401

    user = setup_admin(client, username="alice", password="StrongPassword123!")

    # Mock test_connection so pairing doesn't hit live X.com
    async def fake_test_connection(user_row):
        now = utc_now_iso()
        with app.state.db.write() as conn:
            conn.execute(
                "UPDATE users SET x_screen_name = ?, x_display_name = ?, x_connected_at = ? WHERE id = ?",
                ("alice_x", "Alice X", now, user_row["id"]),
            )
        return {
            "authenticated": True,
            "screenName": "alice_x",
            "name": "Alice X",
            "profileImageUrl": "",
            "followers": 420,
            "following": 100,
            "verified": True,
            "connectedAt": now,
        }

    monkeypatch.setattr(app.state.twitter, "test_connection", fake_test_connection)

    invalidated_users: list[str] = []
    orig_invalidate = app.state.twitter.invalidate_user_session

    def spy_invalidate(uid: str) -> None:
        invalidated_users.append(uid)
        orig_invalidate(uid)

    monkeypatch.setattr(app.state.twitter, "invalidate_user_session", spy_invalidate)

    # Start pairing #1, then start pairing #2 -> #1 must be revoked (at most 1 active code per user)
    start1 = client.post("/api/twitter/pair/start")
    assert start1.status_code == 200
    code1 = start1.json()["code"]
    assert len(code1) == 14 and code1[4] == "-" and code1[9] == "-"

    start2 = client.post("/api/twitter/pair/start")
    assert start2.status_code == 200
    p2 = start2.json()
    code2 = p2["code"]
    assert code2 != code1
    assert p2["server_url"] == "https://clean-x.example.com"
    assert p2["pair_bundle"] == f"cleanx-pair|https://clean-x.example.com|{code2}"

    # Verify DB only holds hash, never plaintext code, and only 1 unused code exists
    rows = app.state.db.fetch_all("SELECT * FROM x_pairing_codes WHERE user_id = ?", (user["id"],))
    assert len(rows) == 1
    assert code2.replace("-", "") not in rows[0]["code_hash"]

    # Superseded code1 is rejected with 401
    rej1 = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": code1, "auth_token": "tok_superseded", "ct0": "ct0_superseded"},
    )
    assert rej1.status_code == 401

    # Exchange valid code2 (testing lowercase + no hyphens normalization too) with request_sync_token=True
    ex = anon.post(
        "/api/twitter/pair/exchange",
        json={
            "code": code2.replace("-", "").lower(),
            "cookie_string": "guest_id=v1%3A999; auth_token=ext_tok_secret; ct0=ext_ct0_secret",
            "request_sync_token": True,
            "device_label": "Brave Extension",
        },
    )
    assert ex.status_code == 200, ex.text
    ex_data = ex.json()
    assert ex_data["ok"] is True
    assert ex_data["screen_name"] == "alice_x"
    assert ex_data["verified"] is True
    assert ex_data["sync_token"].startswith("cx_")
    assert "ext_tok_secret" not in ex.text
    assert "ext_ct0_secret" not in ex.text

    # In-process session cache was invalidated
    assert user["id"] in invalidated_users

    # Encrypted cookies stored in SQLite (no plaintext)
    u_row = app.state.db.fetch_one("SELECT x_cookies_enc, x_screen_name FROM users WHERE id = ?", (user["id"],))
    assert u_row["x_cookies_enc"] is not None
    assert "ext_tok_secret" not in u_row["x_cookies_enc"]
    decrypted = app.state.crypto.decrypt_json(u_row["x_cookies_enc"])
    assert decrypted["auth_token"] == "ext_tok_secret"
    assert decrypted["ct0"] == "ext_ct0_secret"
    assert "guest_id=v1%3A999" in decrypted["cookie_string"]

    # Minted token shows up in Settings -> API Tokens with scope='cookie_sync'
    toks = client.get("/api/auth/tokens").json()["tokens"]
    assert len(toks) == 1
    assert toks[0]["scope"] == "cookie_sync"
    assert "Brave Extension" in toks[0]["name"]

    # Single-use enforcement: 2nd exchange of code2 MUST fail with 401
    ex_again = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": code2, "auth_token": "tok_2", "ct0": "ct0_2"},
    )
    assert ex_again.status_code == 401


def test_pairing_exchange_without_sync_token_expired_invalid_and_rate_limit(app_factory, monkeypatch):
    app = app_factory()
    client = TestClient(app)
    anon = TestClient(app)
    user = setup_admin(client)

    monkeypatch.setattr(app.state.twitter, "test_connection", AsyncMock(return_value={
        "authenticated": True,
        "screenName": "alice_one_time",
        "name": "Alice",
    }))

    # One-time pairing (request_sync_token=False) mints zero API tokens
    code = client.post("/api/twitter/pair/start").json()["code"]
    ok = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": code, "auth_token": "tok_once", "ct0": "ct0_once", "request_sync_token": False},
    )
    assert ok.status_code == 200
    assert "sync_token" not in ok.json()
    assert client.get("/api/auth/tokens").json()["tokens"] == []

    # Expired code fails with 401
    exp_code = client.post("/api/twitter/pair/start").json()["code"]
    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    with app.state.db.write() as conn:
        conn.execute("UPDATE x_pairing_codes SET expires_at = ? WHERE user_id = ?", (past, user["id"]))
    exp_resp = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": exp_code, "auth_token": "tok_exp", "ct0": "ct0_exp"},
    )
    assert exp_resp.status_code == 401

    # Invalid / malformed codes fail with 401
    bad1 = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": "INVALID-CODE", "auth_token": "t", "ct0": "c"},
    )
    assert bad1.status_code == 401

    bad2 = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": "AAAA-BBBB-CCCC", "auth_token": "t", "ct0": "c"},
    )
    assert bad2.status_code == 401

    # 5th attempt in window still evaluated (401), 6th attempt triggers 429 rate limit
    bad3 = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": "DDDD-EEEE-FFFF", "auth_token": "t", "ct0": "c"},
    )
    assert bad3.status_code == 401

    limited = anon.post(
        "/api/twitter/pair/exchange",
        json={"code": "GGGG-HHHH-JJJJ", "auth_token": "t", "ct0": "c"},
    )
    assert limited.status_code == 429
    assert "retry-after" in {k.lower() for k in limited.headers.keys()}


# =============================================================================
# 3. Least-Privilege Enforcement for `cookie_sync` Tokens
# =============================================================================


def test_cookie_sync_token_least_privilege_enforced_across_all_routes(app_factory, monkeypatch):
    app = app_factory(allow_local_browser_cookies=True)
    client = TestClient(app)
    ext_client = TestClient(app)
    user = setup_admin(client)

    # Seed data so forbidden endpoints would otherwise return 200
    app.state.twitter.cache_tweets(user["id"], "for-you", [make_sample_tweet("1001", "Test post")])
    client.post("/api/filters", json={"name": "Spam", "prompt": "Is this spam?"})

    # Mint a cookie_sync token via pairing
    monkeypatch.setattr(app.state.twitter, "test_connection", AsyncMock(return_value={
        "authenticated": True,
        "screenName": "sync_user",
        "name": "Sync User",
    }))
    code = client.post("/api/twitter/pair/start").json()["code"]
    ex = ext_client.post(
        "/api/twitter/pair/exchange",
        json={"code": code, "auth_token": "tok_init", "ct0": "ct0_init", "request_sync_token": True},
    )
    assert ex.status_code == 200
    sync_token = ex.json()["sync_token"]
    headers = {"Authorization": f"Bearer {sync_token}"}

    # 1. ALLOWED: GET /api/twitter/status
    st = ext_client.get("/api/twitter/status", headers=headers)
    assert st.status_code == 200
    assert st.json()["x_connected"] is True

    # 2. ALLOWED: PUT /api/twitter/credentials (rotated cookies)
    put_ok = ext_client.put(
        "/api/twitter/credentials",
        headers=headers,
        json={"auth_token": "tok_rotated", "ct0": "ct0_rotated", "cookie_string": "auth_token=tok_rotated; ct0=ct0_rotated"},
    )
    assert put_ok.status_code == 200
    assert put_ok.json()["ok"] is True
    # Least-privilege response does not dump full user object/email/settings
    assert "user" not in put_ok.json()
    u_row = app.state.db.fetch_one("SELECT x_cookies_enc FROM users WHERE id = ?", (user["id"],))
    assert app.state.crypto.decrypt_json(u_row["x_cookies_enc"])["auth_token"] == "tok_rotated"

    # Even on PUT /api/twitter/credentials, cookie_sync cannot flip use_local_browser=True
    put_local = ext_client.put(
        "/api/twitter/credentials",
        headers=headers,
        json={"use_local_browser": True, "local_browser": "brave"},
    )
    assert put_local.status_code == 403

    # 3. FORBIDDEN (403) on EVERY other authenticated endpoint
    forbidden_calls = [
        ("GET", "/api/twitter/feed/for-you", None),
        ("POST", "/api/twitter/feed/for-you/refresh", {}),
        ("DELETE", "/api/twitter/credentials", None),
        ("POST", "/api/twitter/test", {}),
        ("POST", "/api/twitter/pair/start", None),
        ("GET", "/api/twitter/extension.zip", None),
        ("GET", "/api/twitter/tweet/1001", None),
        ("GET", "/api/twitter/user/alice", None),
        ("GET", "/api/twitter/search?q=ai", None),
        ("GET", "/api/filters", None),
        ("POST", "/api/filters", {"name": "Evil", "prompt": "test"}),
        ("GET", "/api/digest", None),
        ("GET", "/api/digest/profiles", None),
        ("GET", "/api/digest/latest", None),
        ("GET", "/api/settings", None),
        ("PATCH", "/api/settings", {"theme": "light"}),
        ("GET", "/api/admin/users", None),
        ("POST", "/api/translate/batch", {"tweet_ids": ["1001"]}),
        ("GET", "/api/events", None),
        ("GET", "/api/auth/status", None),
        ("GET", "/api/auth/tokens", None),
        ("POST", "/api/auth/tokens", {"name": "escalate"}),
        ("POST", "/api/auth/password", {"new_password": "NewPassword123!"}),
    ]
    for method, path, payload in forbidden_calls:
        resp = ext_client.request(method, path, headers=headers, json=payload)
        assert resp.status_code == 403, f"Expected 403 for {method} {path}, got {resp.status_code}: {resp.text}"

    # 4. Full-scope personal API token STILL works on normal endpoints AND lists scope='full'
    full_tok_resp = client.post("/api/auth/tokens", json={"name": "digest-bot"})
    assert full_tok_resp.status_code == 201
    assert full_tok_resp.json()["token_info"]["scope"] == "full"
    full_token = full_tok_resp.json()["token"]
    assert ext_client.get("/api/filters", headers={"Authorization": f"Bearer {full_token}"}).status_code == 200

    # 5. Revoking the cookie_sync token immediately revokes access
    tokens = client.get("/api/auth/tokens").json()["tokens"]
    sync_tok_id = next(t["id"] for t in tokens if t["scope"] == "cookie_sync")
    assert client.delete(f"/api/auth/tokens/{sync_tok_id}").status_code == 200
    assert ext_client.get("/api/twitter/status", headers=headers).status_code == 401
    assert ext_client.put("/api/twitter/credentials", headers=headers, json={"auth_token": "a", "ct0": "b"}).status_code == 401


# =============================================================================
# 4. GET /api/twitter/extension.zip
# =============================================================================


def test_extension_zip_download_requires_auth_is_deterministic_and_whitelisted(app_factory, tmp_path: Path):
    # Copy extension dir into tmp_path and drop an extra unwhitelisted file to confirm whitelist enforcement
    ext_copy = tmp_path / "ext_test"
    (ext_copy / "icons").mkdir(parents=True)
    for rel in [
        "manifest.json",
        "popup.html",
        "popup.css",
        "popup.js",
        "background.js",
        "icons/icon-16.png",
        "icons/icon-48.png",
        "icons/icon-128.png",
    ]:
        src = EXTENSION_DIR / rel
        assert src.is_file(), f"Missing real extension file: {src}"
        (ext_copy / rel).write_bytes(src.read_bytes())
    (ext_copy / "SHOULD_NOT_BE_INCLUDED.txt").write_text("secret", encoding="utf-8")

    app = app_factory(extension_dir=ext_copy)
    client = TestClient(app)
    anon = TestClient(app)

    # Unauthenticated blocked
    assert anon.get("/api/twitter/extension.zip").status_code == 401

    setup_admin(client)
    r1 = client.get("/api/twitter/extension.zip")
    r2 = client.get("/api/twitter/extension.zip")
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "application/zip"
    assert 'filename="clean-x-extension.zip"' in r1.headers.get("content-disposition", "")
    # Deterministic byte-for-byte archive
    assert r1.content == r2.content

    with zipfile.ZipFile(io.BytesIO(r1.content), "r") as zf:
        names = set(zf.namelist())
        assert {
            "manifest.json",
            "popup.html",
            "popup.css",
            "popup.js",
            "background.js",
            "icons/icon-16.png",
            "icons/icon-48.png",
            "icons/icon-128.png",
        } == names
        assert "SHOULD_NOT_BE_INCLUDED.txt" not in names

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["manifest_version"] == 3
        assert manifest["name"] == "Clean-X Session Sync"
        assert manifest["background"]["service_worker"] == "background.js"
        assert manifest["action"]["default_popup"] == "popup.html"
        assert set(manifest["permissions"]) == {"cookies", "storage"}

        for size in (16, 48, 128):
            png = zf.read(f"icons/icon-{size}.png")
            assert png[:8] == b"\x89PNG\r\n\x1a\n"
            w, h = struct.unpack(">II", png[16:24])
            assert (w, h) == (size, size)


# =============================================================================
# 5. Server-Side Paste-as-cURL & Cookie Header Parser
# =============================================================================


def test_cookie_parser_chrome_brave_bash_curl_header_and_b_flag():
    bash_h = """curl 'https://x.com/i/api/graphql/HomeTimeline' \\
      -H 'accept: */*' \\
      -H 'cookie: guest_id=v1%3A123; auth_token=tok_bash_h; ct0=ct0_bash_h; twid=u%3D42' \\
      -H 'user-agent: Mozilla/5.0'"""
    res = parse_x_credentials_input(bash_h)
    assert res.valid is True
    assert res.detected_format == "curl_bash"
    assert res.auth_token == "tok_bash_h"
    assert res.ct0 == "ct0_bash_h"
    assert res.cookie_string is not None and "guest_id=v1%3A123" in res.cookie_string

    bash_b = """curl 'https://x.com/i/api/graphql/HomeTimeline' \\
      -b 'guest_id=v1%3A456; auth_token="tok_bash_b"; ct0=ct0_bash_b' \\
      -H 'x-twitter-active-user: yes'"""
    res_b = parse_x_credentials_input(bash_b)
    assert res_b.valid is True
    assert res_b.detected_format == "curl_bash"
    assert res_b.auth_token == "tok_bash_b"
    assert res_b.ct0 == "ct0_bash_b"

    # ANSI-C $'...' quoting & --cookie=...
    bash_ansic = r"""curl 'https://x.com/i/api/2/notifications/all.json' \
      --cookie=$'guest_id=v1%3A789; note=\'ok\'; auth_token=tok_ansic; ct0=ct0_ansic'"""
    res_c = parse_x_credentials_input(bash_ansic)
    assert res_c.valid is True
    assert res_c.auth_token == "tok_ansic"
    assert res_c.ct0 == "ct0_ansic"


def test_cookie_parser_windows_cmd_curl_and_csrf_fallback():
    win_cmd = (
        'curl ^"https://x.com/i/api/graphql/HomeTimeline^" ^\r\n'
        '  -H ^"accept: */*^" ^\r\n'
        '  -H ^"cookie: guest_id=v1^%3A555; auth_token=tok_win_cmd; ct0=ct0_win_cmd^" ^\r\n'
        '  -H ^"user-agent: Chrome^"'
    )
    res = parse_x_credentials_input(win_cmd)
    assert res.valid is True
    assert res.detected_format == "curl_cmd"
    assert res.auth_token == "tok_win_cmd"
    assert res.ct0 == "ct0_win_cmd"
    assert res.cookie_string is not None and "guest_id=v1%3A555" in res.cookie_string

    # x-csrf-token fallback when ct0 is omitted from -b
    csrf_fallback = """curl 'https://x.com/i/api/graphql/HomeTimeline' \\
      -b 'guest_id=v1%3A111; auth_token=tok_only_cookie' \\
      -H 'x-csrf-token: csrf_from_header_999'"""
    res_csrf = parse_x_credentials_input(csrf_fallback)
    assert res_csrf.valid is True
    assert res_csrf.auth_token == "tok_only_cookie"
    assert res_csrf.ct0 == "csrf_from_header_999"
    assert res_csrf.ct0_from_csrf_header is True
    assert res_csrf.cookie_string is not None and "ct0=csrf_from_header_999" in res_csrf.cookie_string


def test_cookie_parser_raw_headers_and_rejection_cases():
    raw_hdr = 'Cookie: auth_token="tok_hdr"; ct0=ct0_hdr; lang=en'
    res = parse_x_credentials_input(raw_hdr)
    assert res.valid is True
    assert res.detected_format == "cookie_header"
    assert res.auth_token == "tok_hdr"
    assert res.ct0 == "ct0_hdr"

    multiline_hdrs = "accept: */*\ncookie: auth_token=tok_ml\nx-csrf-token: ct0_ml\n"
    res_ml = parse_x_credentials_input(multiline_hdrs)
    assert res_ml.valid is True
    assert res_ml.detected_format == "http_headers"
    assert res_ml.auth_token == "tok_ml"
    assert res_ml.ct0 == "ct0_ml"
    assert res_ml.ct0_from_csrf_header is True

    # Rejection cases
    assert parse_x_credentials_input("").valid is False
    assert parse_x_credentials_input("not a cookie at all").valid is False

    missing_auth = parse_x_credentials_input("curl 'https://x.com' -b 'ct0=only_ct0'")
    assert missing_auth.valid is False
    assert "auth_token" in missing_auth.missing

    missing_ct0 = parse_x_credentials_input("curl 'https://x.com' -b 'auth_token=only_auth'")
    assert missing_ct0.valid is False
    assert "ct0" in missing_ct0.missing


def test_put_credentials_accepts_raw_input_and_curl_in_cookie_string(app_factory):
    app = app_factory()
    client = TestClient(app)
    user = setup_admin(client)

    curl_cmd = """curl 'https://x.com/i/api/graphql/HomeTimeline' \\
      -H 'cookie: guest_id=v1%3A12; auth_token=tok_from_raw' \\
      -H 'x-csrf-token: ct0_from_raw'"""

    resp = client.put("/api/twitter/credentials", json={"raw_input": curl_cmd})
    assert resp.status_code == 200
    assert resp.json()["user"]["x_connected"] is True
    assert "tok_from_raw" not in resp.text

    u_row = app.state.db.fetch_one("SELECT x_cookies_enc FROM users WHERE id = ?", (user["id"],))
    creds = app.state.crypto.decrypt_json(u_row["x_cookies_enc"])
    assert creds["auth_token"] == "tok_from_raw"
    assert creds["ct0"] == "ct0_from_raw"
    assert "curl " not in creds["cookie_string"]
    assert "ct0=ct0_from_raw" in creds["cookie_string"]

    # Also works if user pastes cURL directly into cookie_string
    resp2 = client.put(
        "/api/twitter/credentials",
        json={"cookie_string": "curl 'https://x.com' -b 'auth_token=tok_via_cs; ct0=ct0_via_cs'"},
    )
    assert resp2.status_code == 200
    u_row2 = app.state.db.fetch_one("SELECT x_cookies_enc FROM users WHERE id = ?", (user["id"],))
    creds2 = app.state.crypto.decrypt_json(u_row2["x_cookies_enc"])
    assert creds2["auth_token"] == "tok_via_cs"
    assert creds2["ct0"] == "ct0_via_cs"
    assert "curl " not in creds2["cookie_string"]

    # Malformed raw_input fails cleanly with 400
    bad = client.put("/api/twitter/credentials", json={"raw_input": "curl 'https://x.com' -b 'guest_id=1'"})
    assert bad.status_code == 400
