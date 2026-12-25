"""Tests for customizable BYO-LLM AI Digests (OpenAI-compatible, Anthropic, Gemini), Fernet key encryption, and history."""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import load_settings
from app.digest import MAX_DIGEST_TWEET_CHARS, resolve_digest_llm_config
from app.filtering import DIGEST_SIGNAL_HASH, DIGEST_TOPIC_HASH
from conftest import make_sample_tweet, setup_admin


def test_env_digest_llm_inheritance_requires_explicit_provider(monkeypatch):
    """Provider-specific env keys are inherited ONLY when DIGEST_LLM_PROVIDER is explicitly set."""
    for k in (
        "DIGEST_LLM_PROVIDER",
        "DIGEST_LLM_API_KEY",
        "DIGEST_LLM_MODEL",
        "DIGEST_LLM_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)

    # Without DIGEST_LLM_PROVIDER, ambient OPENAI_API_KEY must NOT be silently inherited
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient-openai")
    cfg_unset = load_settings()
    assert cfg_unset.digest_llm_provider == ""
    assert cfg_unset.digest_llm_api_key == ""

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

    # Store Jev scores in SQLite (rage_1 & rage_2 caught at 0.94; essay_1 & clean_* high-signal AI)
    for tid in ("rage_1", "rage_2"):
        app.state.filter_engine._store_scores(
            tweet_id=tid,
            requested_model="jev-latest",
            resolved_model="jev-1.16.0",
            key_to_hash={"q0": flt["rule_hash"], "t": DIGEST_TOPIC_HASH, "s": DIGEST_SIGNAL_HASH},
            answers={
                "q0": {"type": "noul", "noul": 0.94},
                "t": {"type": "choice", "choice": "ai", "confidence": 0.9, "probabilities": {"ai": 0.9}},
                "s": {"type": "score", "score": 2.9, "confidence": 0.9, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
            },
        )
    for tid in ["essay_1", *(f"clean_{i}" for i in range(56))]:
        app.state.filter_engine._store_scores(
            tweet_id=tid,
            requested_model="jev-latest",
            resolved_model="jev-1.16.0",
            key_to_hash={"q0": flt["rule_hash"], "t": DIGEST_TOPIC_HASH, "s": DIGEST_SIGNAL_HASH},
            answers={
                "q0": {"type": "noul", "noul": 0.05},
                "t": {"type": "choice", "choice": "ai", "confidence": 0.9, "probabilities": {"ai": 0.9}},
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

    # Auto-seeds default "AI, Tech & Markets" profile on first read
    init_res = alice_client.get("/api/digest/profiles")
    assert init_res.status_code == 200
    init_profiles = init_res.json()["profiles"]
    assert len(init_profiles) == 1
    default_prof = init_profiles[0]
    assert default_prof["name"] == "AI, Tech & Markets"

    # Cannot delete the sole remaining profile
    assert alice_client.delete(f"/api/digest/profiles/{default_prof['id']}").status_code == 400

    # Create a second named profile ("Homelab & Dev Tools")
    create_res = alice_client.post(
        "/api/digest/profiles",
        json={
            "name": "Homelab & Dev Tools",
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

    # Generate for default profile (omitting profile_id defaults to primary profile)
    g_default = alice_client.post("/api/digest/generate")
    assert g_default.status_code == 200
    d_default = g_default.json()["digest"]
    assert d_default["profile_id"] == default_prof["id"]
    assert d_default["profile_name"] == "AI, Tech & Markets"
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

    # Deleting the custom profile succeeds cleanly and leaves the default profile intact
    del_res = alice_client.delete(f"/api/digest/profiles/{homelab_prof['id']}")
    assert del_res.status_code == 200
    assert [p["id"] for p in del_res.json()["profiles"]] == [default_prof["id"]]

