"""Tests for AI-powered auto-translation, v6 -> v7 SQLite migration, caching, and B1/B2 security controls."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import url_safety
from app.db import MIGRATIONS, Database, utc_now_iso
from app.translation import MAX_TRANSLATE_TWEET_CHARS, TRANSLATE_TARGET_LANGS
from conftest import make_sample_tweet, setup_admin


def _stub_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(url_safety, "resolve_host_ips", lambda hostname, port: ["93.184.216.34"])


def test_sqlite_v6_to_v7_migration_preserves_existing_data(tmp_path: Path):
    """Upgrading an existing v6 SQLite DB to v7 adds auto_translate, translate_target_lang, and tweet_translations cleanly."""
    db_path = tmp_path / "legacy_v6.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for version, sql in MIGRATIONS:
        if version <= 6:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, utc_now_iso()))

    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, auto_refresh_minutes, excluded_langs_json, created_at, updated_at)
        VALUES ('u6', 'patrick', 'Patrick', 'admin', 30, '["es"]', '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z')
        """
    )
    conn.execute(
        """
        INSERT INTO tweets (id, data_json, author_handle, lang, is_promoted, created_at_iso, fetched_at, updated_at)
        VALUES ('1001', '{"id":"1001","text":"こんにちは"}', 'dev_jp', 'ja', 0, '2026-12-24T12:00:00Z', '2026-12-24T12:00:00Z', '2026-12-24T12:00:00Z')
        """
    )
    conn.commit()
    conn.close()

    # Opening Database triggers v6 -> v7 -> v8 automatically
    db = Database(db_path)
    versions = [r["version"] for r in db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")]
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9]

    user_row = db.fetch_one("SELECT * FROM users WHERE id = 'u6'")
    assert user_row is not None
    assert user_row["username"] == "patrick"
    assert user_row["auto_refresh_minutes"] == 30
    assert user_row["excluded_langs_json"] == '["es"]'
    assert user_row["auto_translate"] == 0
    assert user_row["translate_target_lang"] == "en"

    tweet_row = db.fetch_one("SELECT * FROM tweets WHERE id = '1001'")
    assert tweet_row is not None
    assert tweet_row["lang"] == "ja"

    assert db.fetch_all("SELECT * FROM tweet_translations") == []
    with db.write() as c:
        c.execute(
            """
            INSERT INTO tweet_translations (tweet_id, target_lang, source_lang, translated_text, provider, model, created_at)
            VALUES ('1001', 'en', 'ja', 'Hello', 'deepseek', 'deepseek-flash', ?)
            """,
            (utc_now_iso(),),
        )
    cached = db.fetch_one("SELECT * FROM tweet_translations WHERE tweet_id = '1001' AND target_lang = 'en'")
    assert cached is not None
    assert cached["translated_text"] == "Hello"


def test_settings_auto_translate_and_target_lang_validation(app_factory):
    """GET/PATCH /api/settings exposes auto_translate, translate_target_lang, and LLM readiness with allowlist validation."""
    app = app_factory()
    client = TestClient(app)
    setup_admin(client, username="alice", password="Password123!")

    initial = client.get("/api/settings")
    assert initial.status_code == 200
    body = initial.json()
    assert body["user"]["auto_translate"] is False
    assert body["user"]["translate_target_lang"] == "en"
    assert body["translation"]["auto_translate"] is False
    assert body["translation"]["target_lang"] == "en"
    assert body["translation"]["llm_configured"] is False
    assert body["translation"]["supported_target_langs"] == list(TRANSLATE_TARGET_LANGS)

    # Enable auto_translate and update target lang (uppercase normalized cleanly)
    updated = client.patch(
        "/api/settings",
        json={"auto_translate": True, "translate_target_lang": " JA "},
    )
    assert updated.status_code == 200, updated.text
    upd_body = updated.json()
    assert upd_body["user"]["auto_translate"] is True
    assert upd_body["user"]["translate_target_lang"] == "ja"
    assert upd_body["translation"]["auto_translate"] is True
    assert upd_body["translation"]["target_lang"] == "ja"

    # Invalid target language rejected
    assert client.patch("/api/settings", json={"translate_target_lang": "klingon"}).status_code == 422
    assert client.patch("/api/settings", json={"translate_target_lang": "und"}).status_code == 422

    # Once household AI Digest LLM key is configured, settings reports llm_configured=True
    llm_res = client.put(
        "/api/admin/digest-llm",
        json={"provider": "deepseek", "api_key": "sk-ds-test", "model": "deepseek-flash"},
    )
    assert llm_res.status_code == 200
    after_llm = client.get("/api/settings").json()
    assert after_llm["digest_llm"]["configured"] is True
    assert after_llm["translation"]["llm_configured"] is True
    assert after_llm["translation"]["effective_provider"] == "deepseek"
    assert after_llm["translation"]["effective_model"] == "deepseek-flash"


@pytest.mark.parametrize(
    "provider,model,expected_check",
    [
        ("deepseek", "deepseek-flash", "deepseek"),
        ("openai", "gpt-4o-mini", "openai"),
        ("anthropic", "claude-3-5-haiku-latest", "anthropic"),
        ("gemini", "gemini-2.5-flash", "gemini"),
    ],
)
def test_translate_batch_forces_reasoning_off_across_all_providers(
    app_factory,
    monkeypatch,
    provider: str,
    model: str,
    expected_check: str,
):
    """Translation calls ALWAYS force reasoning_effort='none' even when account reasoning_effort is 'high'."""
    _stub_public_dns(monkeypatch)
    captured_payloads: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(payload)
        translated_json = json.dumps({"9001": "New AI model launch today! @dev #AI https://example.com"})
        if provider in ("deepseek", "openai"):
            return httpx.Response(
                200,
                json={
                    "model": model,
                    "choices": [{"message": {"content": translated_json}}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 30},
                },
            )
        if provider == "anthropic":
            return httpx.Response(
                200,
                json={
                    "model": model,
                    "content": [{"type": "text", "text": translated_json}],
                    "usage": {"input_tokens": 80, "output_tokens": 30},
                },
            )
        return httpx.Response(
            200,
            json={
                "modelVersion": model,
                "candidates": [{"content": {"parts": [{"text": translated_json}]}}],
                "usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 30},
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    client = TestClient(app)
    user = setup_admin(client, username="alice", password="Password123!")

    # Configure provider with reasoning_effort="high" for digests
    assert (
        client.put(
            "/api/admin/digest-llm",
            json={
                "provider": provider,
                "api_key": "sk-test-provider-key",
                "model": model,
                "reasoning_effort": "high",
            },
        ).status_code
        == 200
    )

    app.state.twitter.cache_tweets(
        user["id"],
        "for-you",
        [make_sample_tweet("9001", "新しいAIモデルが今日リリースされました！ @dev #AI https://example.com", lang="ja")],
    )

    resp = client.post("/api/translate/batch", json={"tweet_ids": ["9001"]})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["translated_count"] == 1
    assert data["cache_hits"] == 0
    assert data["skipped_count"] == 0
    assert data["translations"]["9001"]["translated_text"] == "New AI model launch today! @dev #AI https://example.com"
    assert data["translations"]["9001"]["source_lang"] == "ja"
    assert data["translations"]["9001"]["target_lang"] == "en"
    assert data["translations"]["9001"]["provider"] == provider

    assert len(captured_payloads) == 1
    sent = captured_payloads[0]
    if expected_check == "deepseek":
        assert sent.get("thinking") == {"type": "disabled"}
        assert "reasoning_effort" not in sent
    elif expected_check == "openai":
        assert sent.get("reasoning_effort") == "none"
    elif expected_check == "anthropic":
        assert "thinking" not in sent
    elif expected_check == "gemini":
        assert sent["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}


def test_translate_batch_fences_filtering_truncation_and_shared_household_cache(app_factory, monkeypatch):
    """Single batched call strips ```json fences, skips ineligible posts, truncates >1200 chars, and shares SQLite cache across users."""
    _stub_public_dns(monkeypatch)
    llm_calls: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append(body)
        # Wrap response in ```json fences AND include an extra unrequested key to test strict filtering
        fenced = (
            "```json\n"
            + json.dumps(
                {
                    "10001": "Tokyo tech meetup was awesome!",
                    "10002": "Translated long post cleanly.",
                    "99999": "Hallucinated extra tweet ID must be ignored",
                },
                ensure_ascii=False,
            )
            + "\n```"
        )
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": fenced}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 40},
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob = bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    assert (
        alice_client.put(
            "/api/admin/digest-llm",
            json={"provider": "deepseek", "api_key": "sk-household-ds", "model": "deepseek-flash"},
        ).status_code
        == 200
    )

    very_long_es = "Actualización importante sobre IA: " + ("á" * 1600)
    shared_tweets = [
        make_sample_tweet("10001", "東京のテックミートアップ最高だった！", lang="ja"),
        make_sample_tweet("10002", very_long_es, lang="es"),
        make_sample_tweet("10003", "Already in English so skip me completely.", lang="en"),
        make_sample_tweet("10004", "Unknown language tag post should be skipped in batch", lang="und"),
        make_sample_tweet("10005", "@alice @bob https://t.co/xyz123   ", lang="ja"),  # URL/mention only (<4 chars)
        make_sample_tweet("10006", "はい!", lang="ja"),  # 3 chars (<4 chars)
    ]
    app.state.twitter.cache_tweets(alice["id"], "for-you", shared_tweets)
    # Bob also sees tweets 10001 and 10002 in his own feed
    app.state.twitter.cache_tweets(bob["id"], "for-you", shared_tweets[:2])

    # 1. Alice requests batch containing eligible + ineligible tweets -> ONE single LLM call for 10001 & 10002 only!
    res_alice = alice_client.post(
        "/api/translate/batch",
        json={"tweet_ids": ["10001", "10002", "10003", "10004", "10005", "10006"]},
    )
    assert res_alice.status_code == 200, res_alice.text
    body_a = res_alice.json()
    assert len(llm_calls) == 1
    assert body_a["translated_count"] == 2
    assert body_a["cache_hits"] == 0
    assert body_a["skipped_count"] == 4
    assert set(body_a["translations"].keys()) == {"10001", "10002"}
    assert "99999" not in body_a["translations"]
    assert body_a["translations"]["10001"]["translated_text"] == "Tokyo tech meetup was awesome!"

    # Verify prompt sent to LLM truncated tweet 10002 at <= 1,200 chars and excluded 10003..10006
    sent_user_msg = llm_calls[0]["messages"][1]["content"]
    json_start = sent_user_msg.index("{")
    sent_items = json.loads(sent_user_msg[json_start:])
    assert set(sent_items.keys()) == {"10001", "10002"}
    assert len(sent_items["10002"]) <= MAX_TRANSLATE_TWEET_CHARS
    assert sent_items["10002"].endswith("…")

    # 2. Bob requests the same tweets -> 100% shared household SQLite cache hit with ZERO LLM calls!
    res_bob = bob_client.post("/api/translate/batch", json={"tweet_ids": ["10001", "10002"]})
    assert res_bob.status_code == 200, res_bob.text
    body_b = res_bob.json()
    assert len(llm_calls) == 1  # Still 1 total LLM call!
    assert body_b["cache_hits"] == 2
    assert body_b["translated_count"] == 0
    assert body_b["skipped_count"] == 0
    assert body_b["translations"]["10001"]["translated_text"] == "Tokyo tech meetup was awesome!"

    # 3. On-demand single translate with force_single=True DOES allow 'und' tweet when it has >=4 text chars
    def single_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append(body)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": json.dumps({"10004": "Translated unknown-lang post"})}}],
            },
        )

    app.state.digest_llm._external_client = httpx.AsyncClient(transport=httpx.MockTransport(single_handler))
    res_single = alice_client.post(
        "/api/translate/batch",
        json={"tweet_ids": ["10004"], "force_single": True},
    )
    assert res_single.status_code == 200, res_single.text
    assert res_single.json()["translated_count"] == 1
    assert res_single.json()["translations"]["10004"]["translated_text"] == "Translated unknown-lang post"
    assert len(llm_calls) == 2

    # URL-only tweet 10005 is STILL skipped even with force_single=True (zero wasted tokens)
    res_url_only = alice_client.post(
        "/api/translate/batch",
        json={"tweet_ids": ["10005"], "force_single": True},
    )
    assert res_url_only.status_code == 200
    assert res_url_only.json()["skipped_count"] == 1
    assert res_url_only.json()["translations"] == {}
    assert len(llm_calls) == 2


def test_b2_translate_batch_blocks_cross_user_idor_and_b1_key_isolation(app_factory, monkeypatch):
    """B2: User A cannot translate or read cached translations for User B's unseen tweets; B1: non-admin cannot redirect hh_key."""
    _stub_public_dns(monkeypatch)
    seen_requests: list[tuple[str, dict[str, str]]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((str(request.url), dict(request.headers)))
        req_body = json.loads(request.content.decode("utf-8"))
        user_msg = req_body["messages"][1]["content"]
        items = json.loads(user_msg[user_msg.index("{") :])
        out = {tid: f"EN:{text}" for tid, text in items.items()}
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": json.dumps(out)}}],
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob = bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    assert (
        alice_client.put(
            "/api/admin/digest-llm",
            json={"provider": "openai", "api_key": "sk-hh-openai-secret", "model": "gpt-4o-mini"},
        ).status_code
        == 200
    )

    # Bob caches a private tweet; Alice caches her own tweet
    bob_private = make_sample_tweet("77701", "秘密のプライベート投稿です SECRET_BOB_TEXT", lang="ja")
    alice_own = make_sample_tweet("88801", "アリスの公開投稿です", lang="ja")
    app.state.twitter.cache_tweets(bob["id"], "bookmarks", [bob_private])
    app.state.twitter.cache_tweets(alice["id"], "for-you", [alice_own])

    # B2 check 1: Alice tries to translate Bob's unseen private tweet BEFORE Bob translates it -> 403, 0 LLM calls
    r1 = alice_client.post("/api/translate/batch", json={"tweet_ids": ["77701"]})
    assert r1.status_code == 403
    assert "SECRET_BOB_TEXT" not in r1.text
    assert len(seen_requests) == 0

    # B2 check 2: Alice tries to smuggle Bob's unseen tweet inside a mixed batch with Alice's own tweet -> 403, 0 LLM calls
    r2 = alice_client.post("/api/translate/batch", json={"tweet_ids": ["88801", "77701"]})
    assert r2.status_code == 403
    assert "SECRET_BOB_TEXT" not in r2.text
    assert len(seen_requests) == 0

    # B1 check: Bob (non-admin, no personal key) sets personal base_url to attacker.example and translates his OWN tweet
    assert (
        bob_client.patch(
            "/api/settings",
            json={
                "digest_llm_provider": "anthropic",
                "digest_llm_base_url": "https://attacker.example/v1",
            },
        ).status_code
        == 200
    )
    r_bob = bob_client.post("/api/translate/batch", json={"tweet_ids": ["77701"]})
    assert r_bob.status_code == 200, r_bob.text
    assert len(seen_requests) == 1
    assert seen_requests[0][0] == "https://api.openai.com/v1/chat/completions"
    assert seen_requests[0][1].get("authorization") == "Bearer sk-hh-openai-secret"
    assert "attacker.example" not in seen_requests[0][0]

    # B2 check 3: NOW Bob's private tweet IS cached in tweet_translations — Alice STILL MUST BE BLOCKED (403, no cache leak!)
    r3 = alice_client.post("/api/translate/batch", json={"tweet_ids": ["77701"]})
    assert r3.status_code == 403
    assert "SECRET_BOB_TEXT" not in r3.text
    assert len(seen_requests) == 1  # Zero extra LLM calls


def test_cached_translations_attached_to_feed_bookmarks_thread_profile_and_search(app_factory, monkeypatch):
    """Feed, bookmarks, thread, profile, and search endpoints immediately return cached translations for the user's target_lang."""
    _stub_public_dns(monkeypatch)

    def llm_handler(request: httpx.Request) -> httpx.Response:
        req_body = json.loads(request.content.decode("utf-8"))
        user_msg = req_body["messages"][1]["content"]
        items = json.loads(user_msg[user_msg.index("{") :])
        out = {tid: f"Translated({tid})" for tid in items}
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": json.dumps(out)}}],
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    client = TestClient(app)
    user = setup_admin(client, username="alice", password="Password123!")

    assert (
        client.put(
            "/api/admin/digest-llm",
            json={"provider": "deepseek", "api_key": "sk-ds-key", "model": "deepseek-flash"},
        ).status_code
        == 200
    )

    t_feed = make_sample_tweet("50001", "フィードの日本語ツイート", lang="ja")
    t_bm = make_sample_tweet("50002", "ブックマークの日本語ツイート", lang="ja")
    t_reply = make_sample_tweet("50003", "スレッドの返信ツイート", lang="ja")
    t_reply["conversationId"] = "50001"
    t_reply["inReplyToStatusId"] = "50001"

    app.state.twitter.cache_tweets(user["id"], "for-you", [t_feed])
    app.state.twitter.cache_tweets(user["id"], "bookmarks", [t_bm])
    app.state.twitter._upsert_standalone_tweets(
        [t_feed, t_reply],
        user_id=user["id"],
        parent_tweet_id="50001",
        source="thread",
    )

    # Translate all three tweets into English (cached in SQLite)
    tr_resp = client.post("/api/translate/batch", json={"tweet_ids": ["50001", "50002", "50003"]})
    assert tr_resp.status_code == 200, tr_resp.text
    assert tr_resp.json()["translated_count"] == 3

    # 1. GET /api/twitter/feed/for-you includes cached translation for 50001
    feed_resp = client.get("/api/twitter/feed/for-you")
    assert feed_resp.status_code == 200
    feed_data = feed_resp.json()
    assert feed_data["translation_configured"] is True
    assert feed_data["translate_target_lang"] == "en"
    assert feed_data["translations"]["50001"]["translated_text"] == "Translated(50001)"

    # 2. GET /api/twitter/feed/bookmarks includes cached translation for 50002
    bm_resp = client.get("/api/twitter/feed/bookmarks")
    assert bm_resp.status_code == 200
    assert bm_resp.json()["translations"]["50002"]["translated_text"] == "Translated(50002)"

    # 3. GET /api/twitter/tweet/50001 (thread) includes cached translations for focal + reply
    async def fake_fetch_thread(_user, tweet_id, max_replies=25, cursor=None):
        return [t_feed, t_reply], None

    monkeypatch.setattr(app.state.twitter, "fetch_thread", fake_fetch_thread)
    thread_resp = client.get("/api/twitter/tweet/50001")
    assert thread_resp.status_code == 200, thread_resp.text
    thread_data = thread_resp.json()
    assert thread_data["translations"]["50001"]["translated_text"] == "Translated(50001)"
    assert thread_data["translations"]["50003"]["translated_text"] == "Translated(50003)"

    # 4. GET /api/twitter/user/alice (profile) includes cached translation
    async def fake_fetch_profile(_user, handle):
        return {"id": "u_alice", "name": "Alice", "screenName": "alice", "tweets": 10}

    async def fake_fetch_posts(_user, handle, count=30, cursor=None):
        return [t_feed], None

    monkeypatch.setattr(app.state.twitter, "fetch_user_profile", fake_fetch_profile)
    monkeypatch.setattr(app.state.twitter, "fetch_user_posts", fake_fetch_posts)
    prof_resp = client.get("/api/twitter/user/alice?score=false")
    assert prof_resp.status_code == 200, prof_resp.text
    assert prof_resp.json()["translations"]["50001"]["translated_text"] == "Translated(50001)"

    # 5. GET /api/twitter/search includes cached translation
    async def fake_search(_user, query, search_type="top", count=30, lang=None):
        return [t_feed]

    monkeypatch.setattr(app.state.twitter, "search_tweets", fake_search)
    search_resp = client.get("/api/twitter/search?q=test&score=false")
    assert search_resp.status_code == 200, search_resp.text
    assert search_resp.json()["translations"]["50001"]["translated_text"] == "Translated(50001)"

    # 6. Changing user's translate_target_lang to 'fr' does NOT return 'en' cached translations!
    assert client.patch("/api/settings", json={"translate_target_lang": "fr"}).status_code == 200
    feed_fr = client.get("/api/twitter/feed/for-you").json()
    assert feed_fr["translate_target_lang"] == "fr"
    assert feed_fr["translations"] == {}
