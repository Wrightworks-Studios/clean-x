"""Tests for TypeSafe Jev v1 /v1/systemone integration, shared household cache, and live backfill."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import make_sample_tweet, setup_admin


@pytest.mark.asyncio
async def test_jev_bundled_payload_shared_household_cache_and_backfill(app_factory):
    api_calls: list[dict] = []

    def jev_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/systemone"
        assert request.headers["authorization"] == "Bearer ts_test_key_123"
        body = json.loads(request.content.decode("utf-8"))
        api_calls.append(body)

        state = body["state"]
        assert "tweet" in state and "author" in state
        tweet_text = (state["tweet"]["text"] + " " + (state.get("quoted_tweet") or {}).get("text", "")).lower()

        answers = {}
        for q_id, q_def in body["questions"].items():
            q_type = q_def["type"]
            if q_type == "noul":
                instr = str(q_def.get("instructions", "")).lower()
                if "superhero" in instr or "marvel" in instr:
                    prob = 0.96 if ("avengers" in tweet_text or "batman" in tweet_text) else 0.04
                elif "rage bait" in instr:
                    prob = 0.91 if "wake up idiots" in tweet_text else 0.08
                elif "frontier ai models" in instr or "digest topic" in instr:
                    prob = 0.94 if "llm" in tweet_text else 0.07
                else:
                    prob = 0.85 if "cooking" in tweet_text else 0.12
                answers[q_id] = {"type": "noul", "noul": prob}
            elif q_type == "score":
                sig = 2.75 if ("llm" in tweet_text or "fed" in tweet_text) else 0.6
                answers[q_id] = {
                    "type": "score",
                    "score": sig,
                    "confidence": 0.82,
                    "legend": {"0": "Noise", "1": "Low", "2": "Good", "3": "Major"},
                    "probabilities": {"0": 0.05, "1": 0.1, "2": 0.25, "3": 0.6},
                }

        return httpx.Response(
            200,
            json={
                "model": "jev-1.16.0",
                "answers": answers,
                "usage": {"input_tokens": 240, "output_tokens": 18},
            },
        )

    app = app_factory(jev_handler=jev_handler, typesafe_api_key="ts_test_key_123", typesafe_model="jev-latest")
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob = bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    # Both users enable the exact same starter filter preset AND the same starter digest preset
    r1 = alice_client.post("/api/filters/preset/superhero_mcu")
    assert r1.status_code == 201
    alice_superhero_id = r1.json()["filter"]["id"]

    r2 = bob_client.post("/api/filters/preset/superhero_mcu")
    assert r2.status_code == 201
    bob_superhero_id = r2.json()["filter"]["id"]

    # Same preset produces identical canonical rule_hash across users!
    assert r1.json()["filter"]["rule_hash"] == r2.json()["filter"]["rule_hash"]

    # Both enable the optional AI & Machine Learning digest preset (shared digest_rule_hash!)
    dp1 = alice_client.post("/api/digest/presets/ai_ml")
    assert dp1.status_code == 201
    dp2 = bob_client.post("/api/digest/presets/ai_ml")
    assert dp2.status_code == 201
    assert dp1.json()["profile"]["digest_rule_hash"] == dp2.json()["profile"]["digest_rule_hash"]

    # Sample tweets (including a vague quote-tweet of #AvengersDoomsday + Spanish local-filtered tweet)
    t_quote_mcu = make_sample_tweet(
        "t1",
        "No way they actually did this!!",
        quoted_tweet={
            "id": "q1",
            "text": "First teaser for #AvengersDoomsday just leaked",
            "author": {"screenName": "mcu_updates", "name": "MCU Updates"},
        },
    )
    t_ai = make_sample_tweet("t2", "Open-weights LLM hits 94% on SWE-bench with new architecture")
    t_spanish = make_sample_tweet("t3", "Qué partido tan increíble hoy", lang="es")

    # Alice excludes Spanish locally
    alice_client.patch("/api/settings", json={"excluded_langs": ["es"]})
    app.state.twitter.cache_tweets(alice["id"], "for-you", [t_quote_mcu, t_ai, t_spanish])
    app.state.twitter.cache_tweets(bob["id"], "for-you", [t_quote_mcu, t_ai])

    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    bob_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (bob["id"],))

    # Score for Alice: t_spanish is skipped locally ($0!), t1 & t2 get ONE bundled call each (filter noul + digest noul + signal score = 3 questions!)
    sum_alice = await app.state.filter_engine.score_tweets_for_user(
        alice_row, [t_quote_mcu, t_ai, t_spanish], include_digest=True, skip_local_filtered=True
    )
    assert sum_alice.skipped_local == 1
    assert sum_alice.scored_via_api == 2
    assert sum_alice.resolved_model == "jev-1.16.0"
    assert len(api_calls) == 2

    # Verify bundled request sent filter Noul + digest Noul + signal Score together (NO hardcoded Choice!) AND included quoted_tweet in state
    call_for_t1 = next(c for c in api_calls if c["state"]["tweet"]["text"].startswith("No way"))
    assert call_for_t1["state"]["quoted_tweet"]["text"].startswith("First teaser for #AvengersDoomsday")
    q_types = sorted(q["type"] for q in call_for_t1["questions"].values())
    assert q_types == ["noul", "noul", "score"]

    # Now score the exact same tweets for Bob -> 100% SHARED HOUSEHOLD CACHE HIT (0 new Jev calls!)
    sum_bob = await app.state.filter_engine.score_tweets_for_user(
        bob_row, [t_quote_mcu, t_ai], include_digest=True, skip_local_filtered=True
    )
    assert sum_bob.scored_via_api == 0
    assert sum_bob.cache_hits == 6  # 2 tweets * (1 filter noul + 1 digest noul + 1 signal)
    assert len(api_calls) == 2

    # Verify Bob's enriched feed shows the cached superhero score (0.96) for the quote-tweet!
    bob_feed = bob_client.get("/api/twitter/feed/for-you").json()
    bob_t1 = next(t for t in bob_feed["tweets"] if t["id"] == "t1")
    assert bob_t1["scores"]["filters"][bob_superhero_id] == 0.96
    assert bob_t1["scores"]["model"] == "jev-1.16.0"

    # Now Alice creates a brand-new quick filter -> triggers background backfill for ONLY that new Noul!
    t_cooking = make_sample_tweet("t4", "Best cast iron cooking tips for sourdough")
    app.state.twitter.cache_tweets(alice["id"], "for-you", [t_quote_mcu, t_ai, t_cooking])
    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    new_filter = app.state.filter_engine.create_filter(
        alice["id"], name="Cooking Posts", prompt="Is this post about cooking?"
    )
    job = app.state.filter_engine.start_filter_backfill(
        alice_row, new_filter, [t_quote_mcu, t_ai, t_cooking]
    )
    assert job["status"] == "running"

    # Wait for async backfill task to complete
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)

    # Backfill sent ONLY 1 Noul question per tweet (no redundant digest or superhero calls!)
    backfill_calls = api_calls[2:]
    assert len(backfill_calls) == 3
    for bc in backfill_calls:
        assert len(bc["questions"]) == 1
        assert next(iter(bc["questions"].values()))["type"] == "noul"

    # Check Alice's feed now has the backfilled score for the new cooking filter
    alice_feed = alice_client.get("/api/twitter/feed/for-you").json()
    alice_t4 = next(t for t in alice_feed["tweets"] if t["id"] == "t4")
    assert alice_t4["scores"]["filters"][new_filter["id"]] == 0.85
    # And Alice still has the original superhero score on t1
    alice_t1 = next(t for t in alice_feed["tweets"] if t["id"] == "t1")
    assert alice_t1["scores"]["filters"][alice_superhero_id] == 0.96

    # Usage stats log resolved model & cache hits
    usage = alice_client.get("/api/settings").json()["household_usage_summary"]
    assert usage["api_calls"] >= 5
    assert usage["cache_hits"] >= 6
    assert any(m["model"] == "jev-1.16.0" for m in usage["models"])


@pytest.mark.asyncio
async def test_jev_client_retries_on_429_and_503():
    from app.jev_client import JevClient

    attempts = 0

    def flaky_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0.05"}, text="rate limited")
        if attempts == 2:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(
            200,
            json={
                "model": "jev-1.14.0",
                "answers": {"q1": {"type": "noul", "noul": 0.88}},
                "usage": {"input_tokens": 90, "output_tokens": 6},
            },
        )

    client = JevClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(flaky_handler)))
    res = await client.system_one(
        api_key="test_key",
        model="jev-latest",
        state={"tweet": {"text": "test"}},
        questions={"q1": {"type": "noul", "instructions": "Is this a test?"}},
    )
    assert attempts == 3
    assert res.resolved_model == "jev-1.14.0"
    assert res.answers["q1"]["noul"] == 0.88


def test_jev_settings_household_and_personal_key_updates_and_resolution(app_factory):
    app = app_factory(typesafe_api_key="", typesafe_model="jev-latest")
    admin_client = TestClient(app)
    member_client = TestClient(app)

    admin = setup_admin(admin_client, username="alice", password="Password123!")
    inv = admin_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    member = member_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    # Initially unconfigured for both users
    init_admin = admin_client.get("/api/settings").json()
    assert init_admin["jev"]["configured"] is False
    assert init_admin["jev"]["has_household_key"] is False
    assert init_admin["jev"]["has_personal_key"] is False
    assert init_admin["jev"]["effective_model"] == "jev-latest"

    # Non-admin member cannot read or update household Jev settings
    assert member_client.get("/api/admin/jev").status_code == 403
    assert member_client.put("/api/admin/jev", json={"typesafe_api_key": "ts_nope"}).status_code == 403

    # Admin configures shared household key (with accidental Bearer prefix & spaces), model, and cooldown
    hh_resp = admin_client.put(
        "/api/admin/jev",
        json={
            "typesafe_api_key": "  Bearer ts_household_secret_key  ",
            "typesafe_model": "jev-1.16.0",
            "refresh_cooldown_seconds": 45,
        },
    )
    assert hh_resp.status_code == 200, hh_resp.text
    hh_data = hh_resp.json()
    assert hh_data["has_db_api_key"] is True
    assert hh_data["jev_configured"] is True
    assert hh_data["typesafe_model"] == "jev-1.16.0"
    assert hh_data["refresh_cooldown_seconds"] == 45
    assert "ts_household_secret_key" not in hh_resp.text

    # Stored encrypted in DB (never plaintext)
    raw_hh = app.state.db.get_setting("typesafe_api_key_enc")
    assert raw_hh is not None
    assert "ts_household_secret_key" not in raw_hh
    assert app.state.crypto.decrypt_str(raw_hh) == "ts_household_secret_key"

    # Member inherits household key & model
    member_settings = member_client.get("/api/settings").json()
    assert member_settings["jev"]["configured"] is True
    assert member_settings["jev"]["has_household_key"] is True
    assert member_settings["jev"]["has_personal_key"] is False
    assert member_settings["jev"]["effective_model"] == "jev-1.16.0"

    # Member sets personal API key override, personal model, and auto-refresh interval
    pers_resp = member_client.patch(
        "/api/settings",
        json={
            "typesafe_api_key": " Bearer ts_personal_member_key ",
            "typesafe_model": "jev-1.15.0",
            "auto_refresh_minutes": 15,
        },
    )
    assert pers_resp.status_code == 200, pers_resp.text
    pers_data = pers_resp.json()
    assert pers_data["jev"]["configured"] is True
    assert pers_data["jev"]["has_personal_key"] is True
    assert pers_data["jev"]["effective_model"] == "jev-1.15.0"
    assert pers_data["jev"]["personal_model"] == "jev-1.15.0"
    assert pers_data["user"]["has_personal_typesafe_key"] is True
    assert pers_data["user"]["auto_refresh_minutes"] == 15
    assert "ts_personal_member_key" not in pers_resp.text

    # Verify DB encryption and effective key/model precedence (personal > household)
    member_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (member["id"],))
    admin_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (admin["id"],))
    assert member_row["typesafe_api_key_enc"] is not None
    assert "ts_personal_member_key" not in member_row["typesafe_api_key_enc"]
    assert app.state.filter_engine.resolve_jev_config(member_row) == ("ts_personal_member_key", "jev-1.15.0")
    assert app.state.filter_engine.resolve_jev_config(admin_row) == ("ts_household_secret_key", "jev-1.16.0")

    # Member clears personal key and personal model -> falls back to household config
    clear_pers = member_client.patch(
        "/api/settings",
        json={"clear_typesafe_api_key": True, "typesafe_model": ""},
    )
    assert clear_pers.status_code == 200
    assert clear_pers.json()["jev"]["has_personal_key"] is False
    assert clear_pers.json()["jev"]["configured"] is True
    assert clear_pers.json()["jev"]["effective_model"] == "jev-1.16.0"

    # Admin clears household key and resets model -> unconfigured, default jev-latest
    clear_hh = admin_client.put(
        "/api/admin/jev",
        json={"clear_typesafe_api_key": True, "typesafe_model": ""},
    )
    assert clear_hh.status_code == 200
    assert clear_hh.json()["has_db_api_key"] is False
    assert clear_hh.json()["jev_configured"] is False
    assert clear_hh.json()["typesafe_model"] == "jev-latest"
    assert member_client.get("/api/settings").json()["jev"]["configured"] is False


def test_legacy_x_curator_session_cookie_db_and_crypto_compat(tmp_path):
    from cryptography.fernet import Fernet
    from app.config import Settings
    from app.crypto import CryptoManager
    from app.db import Database
    from app.main import create_app
    from conftest import make_settings

    # Pre-seed a legacy x_curator.db in data_dir so Settings.db_path reuses it transparently
    data_dir = tmp_path / "legacy_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    legacy_db_path = data_dir / "x_curator.db"
    Database(legacy_db_path)

    cfg: Settings = make_settings(tmp_path, data_dir=data_dir, app_secret_key="shared-secret-passphrase")
    assert cfg.db_path == legacy_db_path

    # Encrypt a secret using legacy x-curator salt and confirm CryptoManager decrypts it
    legacy_fernet = Fernet(CryptoManager._derive_fernet_key("shared-secret-passphrase", namespace="x-curator"))
    legacy_ciphertext = legacy_fernet.encrypt(b"ts_legacy_encrypted_key").decode("utf-8")

    app = create_app(cfg)
    assert app.state.crypto.decrypt_str(legacy_ciphertext) == "ts_legacy_encrypted_key"

    # Create admin via normal setup (issues clean_x_session), then test authenticating via legacy x_curator_session cookie
    client = TestClient(app)
    setup_admin(client, username="alex", password="Password123!")
    raw_session_token = client.cookies.get("clean_x_session")
    assert raw_session_token

    legacy_cookie_client = TestClient(app)
    legacy_cookie_client.cookies.set("x_curator_session", raw_session_token)
    upd = legacy_cookie_client.patch(
        "/api/settings",
        json={"typesafe_api_key": "ts_via_legacy_cookie", "typesafe_model": "jev-latest"},
    )
    assert upd.status_code == 200
    assert upd.json()["jev"]["configured"] is True
    assert upd.json()["jev"]["has_personal_key"] is True

    # Logout via legacy cookie revokes session cleanly
    out = legacy_cookie_client.post("/api/auth/logout")
    assert out.status_code == 200
    assert legacy_cookie_client.get("/api/settings").status_code == 401


def test_pure_on_off_default_threshold_consistency(app_factory):
    """New filters, quick filters, and all presets default to 0.65, and server matching evaluates consistently at 0.65."""
    from app.digest import _is_tweet_filtered_for_user
    from app.filtering import DEFAULT_THRESHOLD, STARTER_PRESETS, compute_tweet_matches

    assert DEFAULT_THRESHOLD == 0.65
    assert all(p["threshold"] == 0.65 for p in STARTER_PRESETS)

    app = app_factory()
    client = TestClient(app)
    setup_admin(client)

    # Custom filter without threshold -> defaults to 0.65
    r_custom = client.post(
        "/api/filters",
        json={"name": "Sports Spoilers", "prompt": "Is this a sports spoiler?"},
    )
    assert r_custom.status_code == 201
    f_custom = r_custom.json()["filter"]
    assert f_custom["threshold"] == 0.65

    # Quick filter without threshold -> defaults to 0.65
    r_quick = client.post("/api/filters/quick", json={"text": "hide crypto scams"})
    assert r_quick.status_code == 201
    assert r_quick.json()["filter"]["threshold"] == 0.65

    # Starter preset -> 0.65
    r_preset = client.post("/api/filters/preset/spanish_semantic")
    assert r_preset.status_code == 201
    assert r_preset.json()["filter"]["threshold"] == 0.65

    # Backward compatibility: explicit legacy threshold still accepted without 422
    r_legacy = client.post(
        "/api/filters",
        json={"name": "Legacy Rule", "prompt": "Is this legacy?", "threshold": 0.85},
    )
    assert r_legacy.status_code == 201
    f_legacy = r_legacy.json()["filter"]

    # Consistent pure On/Off evaluation at DEFAULT_THRESHOLD (0.65) even with stale legacy threshold 0.85
    tweet_caught = {
        "id": "t_caught",
        "local_reasons": [],
        "scores": {"filters": {f_legacy["id"]: 0.66}, "rule_hashes": {f_legacy["rule_hash"]: 0.66}},
    }
    tweet_clean = {
        "id": "t_clean",
        "local_reasons": [],
        "scores": {"filters": {f_legacy["id"]: 0.64}, "rule_hashes": {f_legacy["rule_hash"]: 0.64}},
    }

    matches_caught = compute_tweet_matches(tweet_caught, [f_legacy])
    assert len(matches_caught) == 1
    assert matches_caught[0]["threshold"] == 0.65
    assert _is_tweet_filtered_for_user(tweet_caught, [f_legacy]) is True

    assert compute_tweet_matches(tweet_clean, [f_legacy]) == []
    assert _is_tweet_filtered_for_user(tweet_clean, [f_legacy]) is False

    # Turning filter Off immediately stops matching
    r_off = client.patch(f"/api/filters/{f_legacy['id']}", json={"enabled": False})
    assert r_off.status_code == 200
    f_off = r_off.json()["filter"]
    assert compute_tweet_matches(tweet_caught, [f_off]) == []
    assert _is_tweet_filtered_for_user(tweet_caught, [f_off]) is False



