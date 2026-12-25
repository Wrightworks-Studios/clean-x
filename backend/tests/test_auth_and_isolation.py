"""Tests for multi-user local auth, invites, bearer tokens, cookie encryption, and data isolation."""

from __future__ import annotations

from fastapi.testclient import TestClient

from conftest import make_sample_tweet, setup_admin


def test_first_run_setup_login_and_isolation(app_factory):
    app = app_factory()
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    # Initially needs setup
    st = alice_client.get("/api/auth/status").json()
    assert st["authenticated"] is False
    assert st["needs_setup"] is True

    # Setup admin user Alice
    admin_user = setup_admin(alice_client, username="alice", password="Password123!")
    assert admin_user["role"] == "admin"

    # Second setup attempt is rejected
    dup = bob_client.post(
        "/api/auth/setup",
        json={"username": "hacker", "password": "Password123!"},
    )
    assert dup.status_code == 409

    # Admin generates single-use invite for Bob
    inv_resp = alice_client.post("/api/admin/invites", json={"role": "member", "expires_hours": 24})
    assert inv_resp.status_code == 201
    invite_code = inv_resp.json()["invite"]["code"]

    # Bob validates and registers with invite
    val_resp = bob_client.get(f"/api/auth/invite/{invite_code}")
    assert val_resp.status_code == 200
    reg_resp = bob_client.post(
        "/api/auth/register",
        json={
            "invite_code": invite_code,
            "username": "bob",
            "password": "BobPassword99!",
            "display_name": "Bob Household",
        },
    )
    assert reg_resp.status_code == 200
    assert reg_resp.json()["user"]["role"] == "member"

    # Invite cannot be reused
    reuse = bob_client.post(
        "/api/auth/register",
        json={"invite_code": invite_code, "username": "charlie", "password": "Password123!"},
    )
    assert reuse.status_code == 400

    # Non-admin Bob cannot hit admin routes
    assert bob_client.get("/api/admin/users").status_code == 403

    # Save encrypted X credentials for Alice and verify isolation & non-exposure
    cred_resp = alice_client.put(
        "/api/twitter/credentials",
        json={"auth_token": "alice_secret_token", "ct0": "alice_csrf_ct0"},
    )
    assert cred_resp.status_code == 200
    assert cred_resp.json()["user"]["x_connected"] is True
    assert "alice_secret_token" not in cred_resp.text
    assert "alice_csrf_ct0" not in cred_resp.text

    # Verify DB stores ciphertext, not plaintext
    raw_row = app.state.db.fetch_one("SELECT x_cookies_enc FROM users WHERE username = 'alice'")
    assert raw_row["x_cookies_enc"] is not None
    assert "alice_secret_token" not in raw_row["x_cookies_enc"]
    decrypted = app.state.crypto.decrypt_json(raw_row["x_cookies_enc"])
    assert decrypted["auth_token"] == "alice_secret_token"
    assert decrypted["ct0"] == "alice_csrf_ct0"

    # Auto-generated secret key file exists in DATA_DIR
    assert app.state.settings.secret_key_file.exists()

    # Seed tweets into Alice's feed only, and create filter for Alice only
    app.state.twitter.cache_tweets(
        admin_user["id"],
        "for-you",
        [make_sample_tweet("1001", "Alice timeline tweet")],
    )
    f_resp = alice_client.post(
        "/api/filters",
        json={"name": "Alice Rule", "prompt": "Is this spam?", "threshold": 0.75},
    )
    assert f_resp.status_code == 201
    alice_filter_id = f_resp.json()["filter"]["id"]

    # Bob sees zero tweets and zero filters, and cannot delete Alice's filter
    assert bob_client.get("/api/twitter/feed/for-you").json()["tweets"] == []
    assert bob_client.get("/api/filters").json()["filters"] == []
    assert bob_client.delete(f"/api/filters/{alice_filter_id}").status_code == 404

    # Personal API token works for Bearer auth and stops working after revoke
    tok_resp = alice_client.post("/api/auth/tokens", json={"name": "brave-sync"})
    assert tok_resp.status_code == 201
    raw_bearer = tok_resp.json()["token"]
    tok_id = tok_resp.json()["token_info"]["id"]

    anon = TestClient(app)
    assert anon.get("/api/filters").status_code == 401
    bearer_ok = anon.get("/api/filters", headers={"Authorization": f"Bearer {raw_bearer}"})
    assert bearer_ok.status_code == 200
    assert len(bearer_ok.json()["filters"]) == 1

    # Revoke token
    assert alice_client.delete(f"/api/auth/tokens/{tok_id}").status_code == 200
    assert anon.get("/api/filters", headers={"Authorization": f"Bearer {raw_bearer}"}).status_code == 401

    # Admin can deactivate Bob and terminate his session
    bob_id = reg_resp.json()["user"]["id"]
    deact = alice_client.patch(f"/api/admin/users/{bob_id}", json={"is_active": False})
    assert deact.status_code == 200
    assert bob_client.get("/api/filters").status_code == 401


def test_secure_cookie_respects_forwarded_https(app_factory):
    app = app_factory()
    client = TestClient(app)
    resp = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "x.example.com"},
    )
    assert resp.status_code == 200
    set_cookie = resp.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "samesite=lax" in set_cookie.lower()
