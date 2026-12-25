"""Tests for customizable BYO-LLM AI Digests (OpenAI-compatible, Anthropic, Gemini), Fernet key encryption, and history."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import url_safety
from app.config import load_settings
from app.db import MIGRATIONS, Database
from app.digest import MAX_DIGEST_TWEET_CHARS, resolve_digest_llm_config
from app.digest_llm import DigestLLMClient, DigestLLMError
from app.filtering import DIGEST_SIGNAL_HASH
from conftest import make_sample_tweet, setup_admin


def _stub_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(url_safety, "resolve_host_ips", lambda hostname, port: ["93.184.216.34"])


def test_env_digest_llm_inheritance_requires_explicit_provider(monkeypatch):
    """Provider-specific env keys are inherited ONLY when DIGEST_LLM_PROVIDER is explicitly set."""
    for k in (
        "DIGEST_LLM_PROVIDER",
        "DIGEST_LLM_API_KEY",
        "DIGEST_LLM_MODEL",
        "DIGEST_LLM_BASE_URL",
        "DIGEST_LLM_REASONING_EFFORT",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)

    # Without DIGEST_LLM_PROVIDER, ambient OPENAI_API_KEY & DEEPSEEK_API_KEY must NOT be silently inherited
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient-openai")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ambient-deepseek")
    cfg_unset = load_settings()
    assert cfg_unset.digest_llm_provider == ""
    assert cfg_unset.digest_llm_api_key == ""
    assert cfg_unset.digest_llm_reasoning_effort == "default"

    # With DIGEST_LLM_PROVIDER=deepseek, inherit DEEPSEEK_API_KEY
    monkeypatch.setenv("DIGEST_LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DIGEST_LLM_REASONING_EFFORT", "high")
    cfg_ds = load_settings()
    assert cfg_ds.digest_llm_provider == "deepseek"
    assert cfg_ds.digest_llm_api_key == "sk-ambient-deepseek"
    assert cfg_ds.digest_llm_reasoning_effort == "high"

    # Invalid DIGEST_LLM_REASONING_EFFORT falls back safely to "default"
    monkeypatch.setenv("DIGEST_LLM_REASONING_EFFORT", "turbo-invalid")
    assert load_settings().digest_llm_reasoning_effort == "default"

    # With DIGEST_LLM_PROVIDER=anthropic, inherit ANTHROPIC_API_KEY (not OPENAI_API_KEY)
    monkeypatch.setenv("DIGEST_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-inherited")
    cfg_ant = load_settings()
    assert cfg_ant.digest_llm_provider == "anthropic"
    assert cfg_ant.digest_llm_api_key == "sk-ant-inherited"

    # Explicit DIGEST_LLM_API_KEY takes precedence
    monkeypatch.setenv("DIGEST_LLM_API_KEY", "sk-explicit-override")
    cfg_exp = load_settings()
    assert cfg_exp.digest_llm_api_key == "sk-explicit-override"


def test_fernet_encrypted_digest_llm_keys_admin_and_personal_override(app_factory):
    """Admin household & personal BYO LLM keys are encrypted at rest, sanitized, never echoed, and resolve with proper precedence."""
    app = app_factory()
    admin_client = TestClient(app)
    member_client = TestClient(app)

    admin = setup_admin(admin_client, username="alice", password="Password123!")
    inv = admin_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    member = member_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    # Non-admin blocked from admin digest-llm endpoints
    assert member_client.get("/api/admin/digest-llm").status_code == 403
    assert member_client.put("/api/admin/digest-llm", json={"provider": "openai", "api_key": "sk-nope"}).status_code == 403

    # Admin configures shared OpenAI-compatible provider (e.g. OpenRouter) with Bearer prefix & whitespace
    hh_resp = admin_client.put(
        "/api/admin/digest-llm",
        json={
            "provider": "openai",
            "api_key": "  Bearer sk-or-shared-household-key  ",
            "model": "openai/gpt-4o-mini",
            "base_url": "https://openrouter.ai/api/v1/",
        },
    )
    assert hh_resp.status_code == 200, hh_resp.text
    hh = hh_resp.json()
    assert hh["configured"] is True
    assert hh["has_db_api_key"] is True
    assert hh["provider"] == "openai"
    assert hh["model"] == "openai/gpt-4o-mini"
    assert hh["base_url"] == "https://openrouter.ai/api/v1"
    assert "sk-or-shared-household-key" not in hh_resp.text

    # Stored encrypted in SQLite app_settings
    enc_hh = app.state.db.get_setting("digest_llm_api_key_enc")
    assert enc_hh is not None
    assert "sk-or-shared-household-key" not in enc_hh
    assert app.state.crypto.decrypt_str(enc_hh) == "sk-or-shared-household-key"

    # Member inherits household LLM config
    m_settings = member_client.get("/api/settings").json()
    assert m_settings["digest_llm"]["configured"] is True
    assert m_settings["digest_llm"]["has_household_key"] is True
    assert m_settings["digest_llm"]["has_personal_key"] is False
    assert m_settings["digest_llm"]["effective_provider"] == "openai"
    assert m_settings["digest_llm"]["effective_model"] == "openai/gpt-4o-mini"
    assert "sk-or-shared-household-key" not in json.dumps(m_settings)

    # Member sets personal Anthropic override
    pers_resp = member_client.patch(
        "/api/settings",
        json={
            "digest_llm_provider": "anthropic",
            "digest_llm_api_key": " Bearer sk-ant-member-secret ",
            "digest_llm_model": "claude-3-5-haiku-latest",
        },
    )
    assert pers_resp.status_code == 200, pers_resp.text
    assert "sk-ant-member-secret" not in pers_resp.text
    p_llm = pers_resp.json()["digest_llm"]
    assert p_llm["has_personal_key"] is True
    assert p_llm["effective_provider"] == "anthropic"
    assert p_llm["effective_model"] == "claude-3-5-haiku-latest"

    member_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (member["id"],))
    admin_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (admin["id"],))
    assert member_row["digest_llm_api_key_enc"] is not None
    assert "sk-ant-member-secret" not in member_row["digest_llm_api_key_enc"]

    resolved_member = resolve_digest_llm_config(app.state.settings, app.state.db, app.state.crypto, member_row)
    resolved_admin = resolve_digest_llm_config(app.state.settings, app.state.db, app.state.crypto, admin_row)
    assert resolved_member["provider"] == "anthropic"
    assert resolved_member["api_key"] == "sk-ant-member-secret"
    assert resolved_admin["provider"] == "openai"
    assert resolved_admin["api_key"] == "sk-or-shared-household-key"

    # Member clears personal key -> falls back cleanly to household OpenAI-compatible config
    clr_m = member_client.patch(
        "/api/settings",
        json={"clear_digest_llm_api_key": True, "digest_llm_provider": "", "digest_llm_model": ""},
    )
    assert clr_m.status_code == 200
    assert clr_m.json()["digest_llm"]["has_personal_key"] is False
    assert clr_m.json()["digest_llm"]["effective_provider"] == "openai"

    # Admin clears household key -> unconfigured
    clr_hh = admin_client.put("/api/admin/digest-llm", json={"clear_api_key": True})
    assert clr_hh.status_code == 200
    assert clr_hh.json()["configured"] is False
    assert member_client.get("/api/settings").json()["digest_llm"]["configured"] is False


def test_ai_digest_generation_providers_filters_caps_history_and_bearer_token(app_factory):
    """End-to-end tests for OpenAI-compatible, Anthropic, and Gemini calls, max_posts, exclude_filtered, and history caching."""
    llm_calls: list[dict[str, Any]] = []

    def digest_llm_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append({"url": url, "headers": dict(request.headers), "body": body})

        if url.endswith("/chat/completions"):
            assert request.headers["authorization"] == "Bearer sk-openai-test"
            return httpx.Response(
                200,
                json={
                    "model": body["model"],
                    "choices": [
                        {
                            "message": {
                                "content": "## AI & Markets Briefing\n- **Open-weights leap:** Multiple accounts highlighted the new benchmark [1].",
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 420, "completion_tokens": 90},
                },
            )
        if url.endswith("/v1/messages"):
            assert request.headers["x-api-key"] == "sk-ant-test"
            assert request.headers["anthropic-version"] == "2023-06-01"
            return httpx.Response(
                200,
                json={
                    "model": body["model"],
                    "content": [{"type": "text", "text": "## Anthropic Executive Summary\n- **Chip roadmap:** Supply chain updates [1]."}],
                    "usage": {"input_tokens": 380, "output_tokens": 80},
                },
            )
        if ":generateContent" in url:
            assert request.headers["x-goog-api-key"] == "AIza-gemini-test"
            assert "AIza-gemini-test" not in url  # Never leak API key in query string
            return httpx.Response(
                200,
                json={
                    "modelVersion": "gemini-2.5-flash",
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "## Gemini Briefing\n- **AI Agents:** Convergence on local evals [1]."}
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 350, "candidatesTokenCount": 70},
                },
            )
        return httpx.Response(404, text="unexpected llm endpoint")

    app = app_factory(digest_llm_handler=digest_llm_handler)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    )

    # Create a Jev filter for rage bait
    flt = alice_client.post(
        "/api/filters",
        json={"name": "Rage Bait", "prompt": "Is this rage bait?", "threshold": 0.70},
    ).json()["filter"]

    # Seed 60 tweets: 1 promoted, 2 Jev-filtered rage bait, 1 huge essay, 56 clean AI/tech posts
    tweets = [
        make_sample_tweet("ad_1", "Sponsored mattress ad", is_promoted=True),
        make_sample_tweet("rage_1", "Outrage bait post 1"),
        make_sample_tweet("rage_2", "Outrage bait post 2"),
        make_sample_tweet("essay_1", "Deep AI analysis: " + ("X" * 2000), likes=5000),
    ] + [
        make_sample_tweet(f"clean_{i}", f"AI model release insight #{i} about OpenAI & GPUs", likes=200 + i)
        for i in range(56)
    ]
    app.state.twitter.cache_tweets(alice["id"], "for-you", tweets)

    # Store Jev scores in SQLite (rage_1 & rage_2 caught at 0.94; essay_1 & clean_* high-signal)
    for tid in ("rage_1", "rage_2"):
        app.state.filter_engine._store_scores(
            tweet_id=tid,
            requested_model="jev-latest",
            resolved_model="jev-1.16.0",
            key_to_hash={"q0": flt["rule_hash"], "s": DIGEST_SIGNAL_HASH},
            answers={
                "q0": {"type": "noul", "noul": 0.94},
                "s": {"type": "score", "score": 2.9, "confidence": 0.9, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
            },
        )
    for tid in ["essay_1", *(f"clean_{i}" for i in range(56))]:
        app.state.filter_engine._store_scores(
            tweet_id=tid,
            requested_model="jev-latest",
            resolved_model="jev-1.16.0",
            key_to_hash={"q0": flt["rule_hash"], "s": DIGEST_SIGNAL_HASH},
            answers={
                "q0": {"type": "noul", "noul": 0.05},
                "s": {"type": "score", "score": 2.6, "confidence": 0.85, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
            },
        )

    # Generating before configuring any LLM returns clean HTTP 400
    no_key = alice_client.post("/api/digest/generate")
    assert no_key.status_code == 400

    # Save customizable digest settings (cap max_posts=12, exclude_filtered=True, style=brief)
    pref_res = alice_client.put(
        "/api/digest/settings",
        json={
            "custom_instructions": "Summarize AI model launches and GPU news by theme.",
            "style": "brief",
            "window_hours": 24,
            "feed_sources": "both",
            "exclude_filtered": True,
            "max_posts": 12,
        },
    )
    assert pref_res.status_code == 200
    assert pref_res.json()["settings"]["max_posts"] == 12
    assert pref_res.json()["settings"]["style"] == "brief"

    # 1) Test OpenAI-compatible provider (custom public HTTPS base URL)
    alice_client.put(
        "/api/admin/digest-llm",
        json={
            "provider": "openai",
            "api_key": "sk-openai-test",
            "model": "gpt-4o-mini",
            "base_url": "https://openrouter.ai/api/v1",
        },
    )
    gen_openai = alice_client.post("/api/digest/generate")
    assert gen_openai.status_code == 200, gen_openai.text
    d1 = gen_openai.json()["digest"]
    assert d1["provider"] == "openai"
    assert d1["model"] == "gpt-4o-mini"
    assert d1["post_count"] == 12
    assert len(d1["supporting_tweets"]) == 12
    supporting_ids = {t["id"] for t in d1["supporting_tweets"]}
    # Promoted & Jev-filtered rage bait MUST be excluded
    assert "ad_1" not in supporting_ids
    assert "rage_1" not in supporting_ids
    assert "rage_2" not in supporting_ids
    # Long essay text was truncated <= MAX_DIGEST_TWEET_CHARS
    essay_ref = next(t for t in d1["supporting_tweets"] if t["id"] == "essay_1")
    assert len(essay_ref["text"]) <= MAX_DIGEST_TWEET_CHARS
    assert llm_calls[-1]["url"] == "https://openrouter.ai/api/v1/chat/completions"

    # 2) Test Anthropic provider via personal override + exclude_filtered=False override
    alice_client.patch(
        "/api/settings",
        json={
            "digest_llm_provider": "anthropic",
            "digest_llm_api_key": "sk-ant-test",
            "digest_llm_model": "claude-3-5-haiku-latest",
        },
    )
    gen_ant = alice_client.post("/api/digest/generate", json={"exclude_filtered": False, "max_posts": 10})
    assert gen_ant.status_code == 200, gen_ant.text
    d2 = gen_ant.json()["digest"]
    assert d2["provider"] == "anthropic"
    assert d2["post_count"] == 10
    assert llm_calls[-1]["url"] == "https://api.anthropic.com/v1/messages"
    # With exclude_filtered=False, high-signal rage_1 (score 2.9) is now eligible!
    assert "rage_1" in {t["id"] for t in d2["supporting_tweets"]}

    # 3) Test Google Gemini provider
    alice_client.patch(
        "/api/settings",
        json={
            "digest_llm_provider": "gemini",
            "digest_llm_api_key": "AIza-gemini-test",
            "digest_llm_model": "gemini-2.5-flash",
            "digest_llm_base_url": "",
        },
    )
    gen_gem = alice_client.post("/api/digest/generate")
    assert gen_gem.status_code == 200, gen_gem.text
    d3 = gen_gem.json()["digest"]
    assert d3["provider"] == "gemini"
    assert d3["model"] == "gemini-2.5-flash"
    assert ":generateContent" in llm_calls[-1]["url"]

    # 4) History & latest endpoints return cached digests with ZERO new LLM calls & work via Bearer API token
    calls_before_read = len(llm_calls)
    token = alice_client.post("/api/auth/tokens", json={"name": "x-digest-bot"}).json()["token"]
    bot_headers = {"Authorization": f"Bearer {token}"}

    bot_client = TestClient(app)
    latest_res = bot_client.get("/api/digest/latest", headers=bot_headers)
    assert latest_res.status_code == 200
    assert latest_res.json()["digest"]["id"] == d3["id"]

    hist_res = bot_client.get("/api/digest/history", headers=bot_headers)
    assert hist_res.status_code == 200
    assert len(hist_res.json()["digests"]) == 3
    assert len(llm_calls) == calls_before_read  # Zero LLM calls on reload/read!

    # 5) Multi-user isolation: Bob has empty history and cannot delete Alice's digest
    assert bob_client.get("/api/digest/history").json()["digests"] == []
    assert bob_client.delete(f"/api/digest/{d1['id']}").status_code == 404
    assert alice_client.delete(f"/api/digest/{d1['id']}").status_code == 200
    assert len(alice_client.get("/api/digest/history").json()["digests"]) == 2


def test_multiple_named_digest_profiles_crud_generation_and_history_isolation(app_factory):
    """Users can create/manage multiple named Digest profiles with isolated per-profile generation & history."""
    seen_prompts: list[str] = []

    def digest_llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][1]["content"]
        seen_prompts.append(user_msg)
        heading = "Homelab Briefing" if "homelab" in user_msg.lower() else "AI Markets Briefing"
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"message": {"content": f"## {heading}\n- Synthesized update [1]."}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 40},
            },
        )

    app = app_factory(digest_llm_handler=digest_llm_handler)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    )

    alice_client.put(
        "/api/admin/digest-llm",
        json={"provider": "openai", "api_key": "sk-multi-prof", "model": "gpt-4o-mini"},
    )
    app.state.twitter.cache_tweets(
        alice["id"],
        "for-you",
        [make_sample_tweet(f"p_{i}", f"Self-hosted Docker & AI post #{i}") for i in range(15)],
    )

    # Brand-new users start with 0 digest profiles (NO hardcoded auto-seeded AI/Tech profile!)
    init_res = alice_client.get("/api/digest/profiles")
    assert init_res.status_code == 200
    assert init_res.json()["profiles"] == []
    assert len(init_res.json()["presets"]) == 8

    # Add optional starter preset ("AI & Machine Learning")
    preset_res = alice_client.post("/api/digest/presets/ai_ml")
    assert preset_res.status_code == 201, preset_res.text
    default_prof = preset_res.json()["profile"]
    assert default_prof["name"] == "AI & Machine Learning"
    assert default_prof["preset_key"] == "ai_ml"

    # Create a second custom named profile ("Homelab & Dev Tools")
    create_res = alice_client.post(
        "/api/digest/profiles",
        json={
            "name": "Homelab & Dev Tools",
            "topic_rule": "Homelab, Docker, self-hosting, and developer tools",
            "custom_instructions": "Focus on homelab, Docker, self-hosting, and developer tools.",
            "style": "brief",
            "window_hours": 48,
            "feed_sources": "both",
            "exclude_filtered": True,
            "max_posts": 10,
        },
    )
    assert create_res.status_code == 201, create_res.text
    homelab_prof = create_res.json()["profile"]
    assert homelab_prof["name"] == "Homelab & Dev Tools"
    assert homelab_prof["max_posts"] == 10
    assert len(create_res.json()["profiles"]) == 2

    # Update the custom profile
    patch_res = alice_client.patch(
        f"/api/digest/profiles/{homelab_prof['id']}",
        json={"name": "Homelab & Self-Hosting", "style": "detailed"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["profile"]["name"] == "Homelab & Self-Hosting"
    assert patch_res.json()["profile"]["style"] == "detailed"

    # Cross-user isolation: Bob cannot edit, delete, read latest for, or generate using Alice's profile
    assert bob_client.patch(f"/api/digest/profiles/{homelab_prof['id']}", json={"name": "Hacked"}).status_code == 404
    assert bob_client.delete(f"/api/digest/profiles/{homelab_prof['id']}").status_code == 404
    assert bob_client.get(f"/api/digest/latest?profile_id={homelab_prof['id']}").status_code == 404
    assert bob_client.post("/api/digest/generate", json={"profile_id": homelab_prof["id"]}).status_code == 404

    # Generate for first profile (omitting profile_id defaults to primary enabled profile)
    g_default = alice_client.post("/api/digest/generate")
    assert g_default.status_code == 200
    d_default = g_default.json()["digest"]
    assert d_default["profile_id"] == default_prof["id"]
    assert d_default["profile_name"] == "AI & Machine Learning"
    assert "AI Markets Briefing" in d_default["markdown"]

    # Generate for Homelab profile (uses Homelab instructions & max_posts=10)
    g_homelab = alice_client.post("/api/digest/generate", json={"profile_id": homelab_prof["id"]})
    assert g_homelab.status_code == 200
    d_homelab = g_homelab.json()["digest"]
    assert d_homelab["profile_id"] == homelab_prof["id"]
    assert d_homelab["profile_name"] == "Homelab & Self-Hosting"
    assert d_homelab["post_count"] == 10
    assert "Homelab Briefing" in d_homelab["markdown"]
    assert "homelab" in seen_prompts[-1].lower()

    # Per-profile history & latest isolation (also verified with personal Bearer token)
    tok = alice_client.post("/api/auth/tokens", json={"name": "digest-bot"}).json()["token"]
    bot_headers = {"Authorization": f"Bearer {tok}"}
    bot_client = TestClient(app)

    hist_default = bot_client.get(f"/api/digest/history?profile_id={default_prof['id']}", headers=bot_headers).json()["digests"]
    hist_homelab = bot_client.get(f"/api/digest/history?profile_id={homelab_prof['id']}", headers=bot_headers).json()["digests"]
    assert [d["id"] for d in hist_default] == [d_default["id"]]
    assert [d["id"] for d in hist_homelab] == [d_homelab["id"]]

    latest_default = bot_client.get(f"/api/digest/latest?profile_id={default_prof['id']}", headers=bot_headers).json()["digest"]
    latest_homelab = bot_client.get(f"/api/digest/latest?profile_id={homelab_prof['id']}", headers=bot_headers).json()["digest"]
    assert latest_default["id"] == d_default["id"]
    assert latest_homelab["id"] == d_homelab["id"]

    # Deleting both profiles returns user cleanly to 0 profiles
    del_res = alice_client.delete(f"/api/digest/profiles/{homelab_prof['id']}")
    assert del_res.status_code == 200
    assert [p["id"] for p in del_res.json()["profiles"]] == [default_prof["id"]]
    del_last = alice_client.delete(f"/api/digest/profiles/{default_prof['id']}")
    assert del_last.status_code == 200
    assert del_last.json()["profiles"] == []


def test_schema_migration_v4_to_v5_preserves_existing_data(tmp_path: Path):
    """Upgrading an existing v4 SQLite DB to v5 preserves all users, profiles, and digests with safe defaults."""
    db_path = tmp_path / "legacy_v4.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for version, sql in MIGRATIONS:
        if version <= 4:
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, "2026-12-24T00:00:00Z"),
            )

    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, created_at, updated_at)
        VALUES ('u-v4', 'alice', 'Alice', 'admin', '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z')
        """
    )
    conn.execute(
        """
        INSERT INTO digest_profiles (
            id, user_id, name, custom_instructions, style, window_hours,
            feed_sources, exclude_filtered, max_posts, sort_order, created_at, updated_at
        ) VALUES (
            'p-v4', 'u-v4', 'Morning Brief', 'Summarize AI news.', 'brief', 24,
            'both', 1, 30, 0, '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z'
        )
        """
    )
    conn.execute(
        """
        INSERT INTO user_digests (
            id, user_id, profile_id, profile_name, provider, model, prompt_summary,
            markdown, post_count, supporting_tweets_json, created_at
        ) VALUES (
            'd-v4', 'u-v4', 'p-v4', 'Morning Brief', 'openai', 'gpt-4o-mini', 'Summary',
            '## Existing Digest', 12, '[]', '2026-12-24T01:00:00Z'
        )
        """
    )
    conn.commit()
    conn.close()

    # Opening Database triggers migration v4 -> v5 -> v6 -> v7 -> v8 automatically
    db = Database(db_path)
    versions = [r["version"] for r in db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")]
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9]

    user_row = db.fetch_one("SELECT * FROM users WHERE id = 'u-v4'")
    assert user_row is not None
    assert user_row["username"] == "alice"
    assert user_row["digest_llm_reasoning_effort"] == "default"

    profile_row = db.fetch_one("SELECT * FROM digest_profiles WHERE id = 'p-v4'")
    assert profile_row is not None
    assert profile_row["name"] == "Morning Brief"
    assert profile_row["reasoning_effort"] == "inherit"

    digest_row = db.fetch_one("SELECT * FROM user_digests WHERE id = 'd-v4'")
    assert digest_row is not None
    assert digest_row["markdown"] == "## Existing Digest"
    assert digest_row["reasoning_effort"] == "default"


@pytest.mark.asyncio
async def test_deepseek_native_provider_and_auto_detection_payloads_and_cot_isolation(monkeypatch):
    """Verify DeepSeek default endpoint/model, all reasoning_effort payloads, reasoning_content stripping, and openai+api.deepseek.com auto-detection."""
    _stub_public_dns(monkeypatch)
    captured: list[dict[str, Any]] = []
    mode: dict[str, Any] = {"empty_content_with_cot": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append({"url": str(request.url), "headers": dict(request.headers), "body": body})
        if mode["empty_content_with_cot"]:
            return httpx.Response(
                200,
                json={
                    "model": body["model"],
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "Internal chain-of-thought that used up all tokens...",
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 4096},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "## DeepSeek Briefing\n- Clean synthesized point [1].",
                            "reasoning_content": "PRIVATE_COT_MUST_NEVER_LEAK",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 410, "completion_tokens": 210},
            },
        )

    client = DigestLLMClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    # 1) default -> omits thinking & reasoning_effort, uses default https://api.deepseek.com/v1 & deepseek-flash
    res_def = await client.generate_markdown(
        provider="deepseek",
        api_key="sk-ds-test",
        model="",
        system_prompt="sys",
        user_prompt="usr",
        max_tokens=1600,
        reasoning_effort="default",
    )
    assert res_def.provider == "deepseek"
    assert res_def.model == "deepseek-flash"
    assert res_def.reasoning_effort == "default"
    assert "PRIVATE_COT_MUST_NEVER_LEAK" not in res_def.markdown
    assert res_def.markdown == "## DeepSeek Briefing\n- Clean synthesized point [1]."
    call_def = captured[-1]
    assert call_def["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert call_def["headers"]["authorization"] == "Bearer sk-ds-test"
    assert call_def["body"]["model"] == "deepseek-flash"
    assert call_def["body"]["temperature"] == 0.3
    assert call_def["body"]["max_tokens"] == 1600
    assert "thinking" not in call_def["body"]
    assert "reasoning_effort" not in call_def["body"]

    # 2) none -> thinking disabled, omits reasoning_effort, keeps temperature
    await client.generate_markdown(
        provider="deepseek",
        api_key="sk-ds-test",
        model="deepseek-flash",
        system_prompt="sys",
        user_prompt="usr",
        max_tokens=1600,
        reasoning_effort="none",
    )
    body_none = captured[-1]["body"]
    assert body_none["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body_none
    assert body_none["temperature"] == 0.3
    assert body_none["max_tokens"] == 1600

    # 3) low / medium / high / max -> thinking enabled + reasoning_effort + omit temperature + raised max_tokens
    expected_caps = {"low": 4096, "medium": 4096, "high": 6144, "max": 8192}
    for level, expected_max in expected_caps.items():
        res = await client.generate_markdown(
            provider="deepseek",
            api_key="sk-ds-test",
            model="deepseek-v4-pro",
            system_prompt="sys",
            user_prompt="usr",
            max_tokens=1600,
            reasoning_effort=level,
        )
        assert res.provider == "deepseek"
        assert res.model == "deepseek-v4-pro"
        assert res.reasoning_effort == level
        assert "PRIVATE_COT_MUST_NEVER_LEAK" not in res.markdown
        b = captured[-1]["body"]
        assert b["thinking"] == {"type": "enabled"}
        assert b["reasoning_effort"] == level
        assert "temperature" not in b
        assert b["max_tokens"] == expected_max

    # 4) Auto-detect DeepSeek when provider="openai" targets https://api.deepseek.com/v1
    res_auto = await client.generate_markdown(
        provider="openai",
        api_key="sk-ds-test",
        model="deepseek-v4-pro",
        base_url="https://api.deepseek.com/v1",
        system_prompt="sys",
        user_prompt="usr",
        max_tokens=1600,
        reasoning_effort="high",
    )
    assert res_auto.provider == "openai"
    assert res_auto.reasoning_effort == "high"
    b_auto = captured[-1]["body"]
    assert b_auto["thinking"] == {"type": "enabled"}
    assert b_auto["reasoning_effort"] == "high"
    assert "temperature" not in b_auto
    assert b_auto["max_tokens"] == 6144

    # 5) Empty content when reasoning exhausted max_tokens returns clear error
    mode["empty_content_with_cot"] = True
    with pytest.raises(DigestLLMError) as exc_empty:
        await client.generate_markdown(
            provider="deepseek",
            api_key="sk-ds-test",
            model="deepseek-v4-pro",
            system_prompt="sys",
            user_prompt="usr",
            max_tokens=1600,
            reasoning_effort="max",
        )
    assert exc_empty.value.status_code == 502
    assert "max_tokens" in str(exc_empty.value).lower()
    assert "reasoning" in str(exc_empty.value).lower()


@pytest.mark.asyncio
async def test_openai_anthropic_gemini_reasoning_effort_payloads_and_thought_filtering(monkeypatch):
    """Verify exact reasoning payload mapping and thought-block filtering across OpenAI, Anthropic, and Gemini."""
    _stub_public_dns(monkeypatch)
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        captured.append({"url": url, "body": body})
        if url.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "model": body["model"],
                    "choices": [
                        {
                            "message": {
                                "content": "## OpenAI Clean Digest",
                                "reasoning_content": "OPENAI_HIDDEN_COT",
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )
        if url.endswith("/v1/messages"):
            return httpx.Response(
                200,
                json={
                    "model": body["model"],
                    "content": [
                        {"type": "thinking", "thinking": "ANTHROPIC_INTERNAL_THOUGHT_DO_NOT_LEAK"},
                        {"type": "text", "text": "## Anthropic Clean Digest"},
                    ],
                    "usage": {"input_tokens": 100, "output_tokens": 50},
                },
            )
        if ":generateContent" in url:
            return httpx.Response(
                200,
                json={
                    "modelVersion": "gemini-2.5-flash",
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "GEMINI_INTERNAL_THOUGHT_DO_NOT_LEAK", "thought": True},
                                    {"text": "## Gemini Clean Digest"},
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 50},
                },
            )
        return httpx.Response(404)

    client = DigestLLMClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    # --- OpenAI (official api.openai.com & OpenRouter) ---
    await client.generate_markdown(
        provider="openai", api_key="sk-oa", model="o4-mini", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort="default"
    )
    assert "reasoning_effort" not in captured[-1]["body"]
    assert captured[-1]["body"]["temperature"] == 0.3
    assert captured[-1]["body"]["max_tokens"] == 1600

    await client.generate_markdown(
        provider="openai", api_key="sk-oa", model="gpt-5.1", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort="none"
    )
    assert captured[-1]["body"]["reasoning_effort"] == "none"
    assert captured[-1]["body"]["temperature"] == 0.3
    assert captured[-1]["body"]["max_completion_tokens"] == 1600

    for lvl, expected_wire, expected_cap in [
        ("low", "low", 4096),
        ("medium", "medium", 4096),
        ("high", "high", 6144),
        ("max", "high", 8192),
    ]:
        res_oa = await client.generate_markdown(
            provider="openai", api_key="sk-oa", model="o4-mini", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort=lvl
        )
        assert res_oa.markdown == "## OpenAI Clean Digest"
        assert "OPENAI_HIDDEN_COT" not in res_oa.markdown
        b = captured[-1]["body"]
        assert b["reasoning_effort"] == expected_wire
        assert "temperature" not in b
        assert b["max_completion_tokens"] == expected_cap
        assert "max_tokens" not in b

    # OpenRouter / compatible endpoint uses bumped max_tokens
    await client.generate_markdown(
        provider="openai",
        api_key="sk-or",
        model="openai/o4-mini",
        base_url="https://openrouter.ai/api/v1",
        system_prompt="s",
        user_prompt="u",
        max_tokens=1600,
        reasoning_effort="max",
    )
    assert captured[-1]["body"]["reasoning_effort"] == "high"
    assert "temperature" not in captured[-1]["body"]
    assert captured[-1]["body"]["max_tokens"] == 8192

    # --- Anthropic ---
    for lvl in ("default", "none"):
        res_ant = await client.generate_markdown(
            provider="anthropic", api_key="sk-ant", model="claude-sonnet-4-5", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort=lvl
        )
        assert res_ant.markdown == "## Anthropic Clean Digest"
        assert "ANTHROPIC_INTERNAL_THOUGHT_DO_NOT_LEAK" not in res_ant.markdown
        b = captured[-1]["body"]
        assert "thinking" not in b
        assert b["temperature"] == 0.3
        assert b["max_tokens"] == 1600

    for lvl, budget in [("low", 1024), ("medium", 2048), ("high", 4096), ("max", 8192)]:
        res_ant = await client.generate_markdown(
            provider="anthropic", api_key="sk-ant", model="claude-sonnet-4-5", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort=lvl
        )
        assert res_ant.markdown == "## Anthropic Clean Digest"
        assert "ANTHROPIC_INTERNAL_THOUGHT_DO_NOT_LEAK" not in res_ant.markdown
        b = captured[-1]["body"]
        assert b["thinking"] == {"type": "enabled", "budget_tokens": budget}
        assert "temperature" not in b
        assert b["max_tokens"] >= budget + 2048

    # --- Gemini ---
    res_g_def = await client.generate_markdown(
        provider="gemini", api_key="AIza-g", model="gemini-2.5-flash", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort="default"
    )
    assert res_g_def.markdown == "## Gemini Clean Digest"
    assert "GEMINI_INTERNAL_THOUGHT_DO_NOT_LEAK" not in res_g_def.markdown
    assert "thinkingConfig" not in captured[-1]["body"]["generationConfig"]

    await client.generate_markdown(
        provider="gemini", api_key="AIza-g", model="gemini-2.5-flash", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort="none"
    )
    assert captured[-1]["body"]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert captured[-1]["body"]["generationConfig"]["maxOutputTokens"] == 1600

    for lvl, budget in [("low", 1024), ("medium", 2048), ("high", 4096), ("max", 8192)]:
        res_g = await client.generate_markdown(
            provider="gemini", api_key="AIza-g", model="gemini-2.5-flash", system_prompt="s", user_prompt="u", max_tokens=1600, reasoning_effort=lvl
        )
        assert res_g.markdown == "## Gemini Clean Digest"
        assert "GEMINI_INTERNAL_THOUGHT_DO_NOT_LEAK" not in res_g.markdown
        gc = captured[-1]["body"]["generationConfig"]
        assert gc["thinkingConfig"] == {"thinkingBudget": budget}
        assert gc["maxOutputTokens"] >= budget + 2048


def test_reasoning_effort_hierarchy_profile_overrides_and_strict_validation(app_factory, monkeypatch):
    """Verify household -> personal -> per-profile -> one-off reasoning_effort precedence and strict allowlist validation."""
    _stub_public_dns(monkeypatch)
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"message": {"content": "## Synthesized Digest\n- Item [1].", "reasoning_content": "hidden"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 40},
            },
        )

    app = app_factory(digest_llm_handler=handler)
    admin_client = TestClient(app)
    member_client = TestClient(app)

    setup_admin(admin_client, username="alice", password="Password123!")
    inv = admin_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    member = member_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]
    app.state.twitter.cache_tweets(member["id"], "for-you", [make_sample_tweet("t1", "DeepSeek V4 benchmark update")])

    # Strict validation rejects invalid reasoning_effort & provider values across all endpoints
    assert admin_client.put("/api/admin/digest-llm", json={"reasoning_effort": "ultra"}).status_code == 422
    assert admin_client.put("/api/admin/digest-llm", json={"reasoning_effort": "inherit"}).status_code == 422
    assert admin_client.put("/api/admin/digest-llm", json={"provider": "unknown"}).status_code == 422
    assert member_client.patch("/api/settings", json={"digest_llm_reasoning_effort": "ultra"}).status_code == 422
    assert member_client.patch("/api/settings", json={"digest_llm_reasoning_effort": "inherit"}).status_code == 422
    assert member_client.post("/api/digest/profiles", json={"name": "Bad", "reasoning_effort": "turbo"}).status_code == 422
    assert member_client.put("/api/digest/settings", json={"reasoning_effort": "turbo"}).status_code == 422
    assert member_client.post("/api/digest/generate", json={"reasoning_effort": "turbo"}).status_code == 422

    # 1) Admin configures shared household DeepSeek provider with household reasoning_effort="medium"
    hh_res = admin_client.put(
        "/api/admin/digest-llm",
        json={
            "provider": "deepseek",
            "api_key": "sk-hh-deepseek",
            "model": "deepseek-flash",
            "reasoning_effort": "medium",
        },
    )
    assert hh_res.status_code == 200, hh_res.text
    hh_data = hh_res.json()
    assert hh_data["provider"] == "deepseek"
    assert hh_data["model"] == "deepseek-flash"
    assert hh_data["base_url"] == "https://api.deepseek.com/v1"
    assert hh_data["reasoning_effort"] == "medium"

    # Member inherits household reasoning_effort="medium" when personal is "default" and profile is "inherit"
    m_set = member_client.get("/api/settings").json()["digest_llm"]
    assert m_set["effective_provider"] == "deepseek"
    assert m_set["effective_reasoning_effort"] == "medium"
    assert m_set["household_reasoning_effort"] == "medium"
    assert m_set["personal_reasoning_effort"] == "default"

    g1 = member_client.post("/api/digest/generate")
    assert g1.status_code == 200, g1.text
    assert g1.json()["digest"]["provider"] == "deepseek"
    assert g1.json()["digest"]["model"] == "deepseek-flash"
    assert g1.json()["digest"]["reasoning_effort"] == "medium"
    assert seen_bodies[-1]["thinking"] == {"type": "enabled"}
    assert seen_bodies[-1]["reasoning_effort"] == "medium"
    assert "temperature" not in seen_bodies[-1]

    # 2) Member sets personal reasoning_effort="low" (safely allowed even while inheriting household key!)
    p_res = member_client.patch("/api/settings", json={"digest_llm_reasoning_effort": "low"})
    assert p_res.status_code == 200
    assert p_res.json()["digest_llm"]["effective_reasoning_effort"] == "low"
    assert p_res.json()["user"]["digest_llm_reasoning_effort"] == "low"

    g2 = member_client.post("/api/digest/generate")
    assert g2.status_code == 200
    assert g2.json()["digest"]["reasoning_effort"] == "low"
    assert seen_bodies[-1]["reasoning_effort"] == "low"

    # 3) Per-profile overrides: quick morning at "none", deep weekly at "max"
    quick_prof = member_client.post(
        "/api/digest/profiles",
        json={"name": "Quick Morning", "style": "brief", "reasoning_effort": "none"},
    ).json()["profile"]
    weekly_prof = member_client.post(
        "/api/digest/profiles",
        json={"name": "Deep Weekly", "style": "detailed", "reasoning_effort": "max"},
    ).json()["profile"]
    assert quick_prof["reasoning_effort"] == "none"
    assert weekly_prof["reasoning_effort"] == "max"

    # Invalid patch on profile rejected with 422
    assert member_client.patch(
        f"/api/digest/profiles/{quick_prof['id']}", json={"reasoning_effort": "nope"}
    ).status_code == 422

    g_quick = member_client.post("/api/digest/generate", json={"profile_id": quick_prof["id"]})
    assert g_quick.status_code == 200
    assert g_quick.json()["digest"]["reasoning_effort"] == "none"
    assert seen_bodies[-1]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in seen_bodies[-1]
    assert seen_bodies[-1]["temperature"] == 0.3

    g_weekly = member_client.post("/api/digest/generate", json={"profile_id": weekly_prof["id"]})
    assert g_weekly.status_code == 200
    assert g_weekly.json()["digest"]["reasoning_effort"] == "max"
    assert seen_bodies[-1]["thinking"] == {"type": "enabled"}
    assert seen_bodies[-1]["reasoning_effort"] == "max"
    assert seen_bodies[-1]["max_tokens"] == 8192
    assert "temperature" not in seen_bodies[-1]

    # 4) One-off generate override supersedes profile setting
    g_override = member_client.post(
        "/api/digest/generate",
        json={"profile_id": quick_prof["id"], "reasoning_effort": "high"},
    )
    assert g_override.status_code == 200
    assert g_override.json()["digest"]["reasoning_effort"] == "high"
    assert seen_bodies[-1]["reasoning_effort"] == "high"
    assert seen_bodies[-1]["max_tokens"] == 6144


