"""Tests for speed improvements: in-process twitter_cli isolation, Jev HTTP/2 pooling & SSE batches,
short-TTL thread/profile caching, opt-in background auto-refresh, v5->v6 migration, and strict video CSP."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.background_refresh import BackgroundRefreshScheduler
from app.config import load_settings
from app.db import MIGRATIONS, Database, utc_now_iso
from app.filtering import (
    DIGEST_SIGNAL_QUESTION,
    build_digest_noul_question,
    build_noul_question,
    compute_filter_rule_hash,
)
from app.jev_client import JevClient, build_tweet_state
from app.twitter_inprocess import (
    InProcessTwitterPool,
    compute_credential_fingerprint,
    get_isolated_client_class,
)
from conftest import make_sample_tweet, setup_admin


# =============================================================================
# 1. In-Process twitter_cli Adapter: Isolation, Eviction, Read-Only Guardrails
# =============================================================================


class _FakeCffiResponse:
    def __init__(self, status_code: int = 200, text: str = "{}") -> None:
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")


class _FakeCffiSession:
    def __init__(self) -> None:
        self.closed = False
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.cookies: dict[str, str] = {}

    def get(self, url: str, headers: dict[str, str] | None = None, timeout: int = 30) -> _FakeCffiResponse:
        self.requests.append(("GET", url, dict(headers or {})))
        return _FakeCffiResponse(200, '{"data": {}}')

    def post(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        json: Any = None,
        timeout: int = 30,
    ) -> _FakeCffiResponse:
        self.requests.append(("POST", url, dict(headers or {})))
        return _FakeCffiResponse(200, '{"data": {}}')

    def close(self) -> None:
        self.closed = True


class _FakeCT:
    def generate_transaction_id(self, method: str, path: str) -> str:
        return f"ct-{method}-{path}"


def test_inprocess_twitter_per_user_isolation_and_credential_eviction():
    """Each user gets a strictly isolated session keyed by (user_id, fingerprint) with immediate eviction on cred update."""
    cls = get_isolated_client_class()
    created_sessions: list[_FakeCffiSession] = []

    def factory(creds: dict[str, str], rl_cfg: dict[str, Any]) -> Any:
        sess = _FakeCffiSession()
        created_sessions.append(sess)
        return cls(
            creds["auth_token"],
            creds["ct0"],
            rate_limit_config=rl_cfg,
            cookie_string=creds.get("cookie_string"),
            session_factory=lambda: sess,
            shared_ct_getter=lambda: _FakeCT(),
        )

    pool = InProcessTwitterPool(max_entries=2, idle_ttl_seconds=60.0, client_factory=factory)
    try:
        alice_creds_v1 = {"auth_token": "alice_tok_1", "ct0": "alice_ct0_1", "cookie_string": "auth_token=alice_tok_1; ct0=alice_ct0_1; k=alice"}
        bob_creds = {"auth_token": "bob_tok_1", "ct0": "bob_ct0_1", "cookie_string": "auth_token=bob_tok_1; ct0=bob_ct0_1; k=bob"}

        c_alice_1 = pool.get_client("user_alice", alice_creds_v1)
        c_alice_1_again = pool.get_client("user_alice", alice_creds_v1)
        c_bob = pool.get_client("user_bob", bob_creds)

        # Same user + same credentials reuses warm session
        assert c_alice_1 is c_alice_1_again
        # Different users NEVER share a client or curl_cffi Session
        assert c_alice_1 is not c_bob
        assert c_alice_1._cffi_session is not c_bob._cffi_session

        # Verify outgoing Cookie / X-Csrf-Token headers are completely isolated per user
        c_alice_1._api_request("https://x.com/i/api/1.1/account/multi/list.json", method="GET")
        c_bob._api_request("https://x.com/i/api/1.1/account/multi/list.json", method="GET")

        alice_hdrs = c_alice_1._cffi_session.requests[0][2]
        bob_hdrs = c_bob._cffi_session.requests[0][2]
        assert "alice_tok_1" in alice_hdrs["Cookie"]
        assert "bob_tok_1" not in alice_hdrs["Cookie"]
        assert alice_hdrs["X-Csrf-Token"] == "alice_ct0_1"
        assert "bob_tok_1" in bob_hdrs["Cookie"]
        assert "alice_tok_1" not in bob_hdrs["Cookie"]
        assert bob_hdrs["X-Csrf-Token"] == "bob_ct0_1"

        # Credential update for Alice IMMEDIATELY evicts & closes old session and builds a fresh one
        old_alice_sess = c_alice_1._cffi_session
        alice_creds_v2 = {"auth_token": "alice_tok_2", "ct0": "alice_ct0_2"}
        c_alice_2 = pool.get_client("user_alice", alice_creds_v2)
        assert c_alice_2 is not c_alice_1
        assert old_alice_sess.closed is True
        assert compute_credential_fingerprint(alice_creds_v1) != compute_credential_fingerprint(alice_creds_v2)
        assert len([k for k in pool.active_session_keys() if k[0] == "user_alice"]) == 1

        # LRU eviction when max_entries=2 is exceeded closes oldest user session cleanly
        charlie_creds = {"auth_token": "charlie_tok", "ct0": "charlie_ct0"}
        c_charlie = pool.get_client("user_charlie", charlie_creds)
        assert c_charlie is not c_alice_2
        assert c_bob._cffi_session.closed is True  # Bob was LRU
        assert len(pool.active_session_keys()) == 2

        # Explicit invalidate_user closes and removes sessions
        evicted = pool.invalidate_user("user_alice")
        assert evicted == 1
        assert c_alice_2._cffi_session.closed is True
    finally:
        pool.close()


def test_inprocess_twitter_strict_readonly_enforcement():
    """In-process client blocks ALL write methods and non-SearchTimeline POSTs at both method and transport layers."""
    cls = get_isolated_client_class()
    sess = _FakeCffiSession()
    client = cls(
        "tok",
        "ct0",
        session_factory=lambda: sess,
        shared_ct_getter=lambda: _FakeCT(),
    )
    try:
        for method_name, call_args in [
            ("create_tweet", ("hello",)),
            ("delete_tweet", ("12345",)),
            ("like_tweet", ("12345",)),
            ("unlike_tweet", ("12345",)),
            ("retweet", ("12345",)),
            ("unretweet", ("12345",)),
            ("bookmark_tweet", ("12345",)),
            ("unbookmark_tweet", ("12345",)),
            ("quote_tweet", ("12345", "quote")),
            ("follow_user", ("999",)),
            ("unfollow_user", ("999",)),
            ("upload_media", ("/tmp/pic.jpg",)),
            ("create_article", ("title", {})),
        ]:
            with pytest.raises(PermissionError):
                getattr(client, method_name)(*call_args)

        # GraphQL POST mutation blocked
        with pytest.raises(PermissionError):
            client._graphql_post("FavoriteTweet", {"tweet_id": "12345"})

        # Transport-level POST to arbitrary endpoint blocked
        with pytest.raises(PermissionError):
            client._api_request("https://x.com/i/api/1.1/friendships/create.json", method="POST", body={"user_id": "1"})

        # Zero outbound write requests ever reached curl_cffi
        assert sess.requests == []
    finally:
        client.close()


def test_twitter_service_invalidates_session_on_credential_update_and_clear(app_factory):
    """Saving or clearing X credentials invalidates the user's cached in-process session immediately."""
    app = app_factory()
    client = TestClient(app)
    user = setup_admin(client)

    fake_sess = _FakeCffiSession()
    cls = get_isolated_client_class()
    app.state.twitter.inprocess_pool._client_factory = lambda creds, rl: cls(
        creds["auth_token"],
        creds["ct0"],
        rate_limit_config=rl,
        session_factory=lambda: fake_sess,
        shared_ct_getter=lambda: None,
    )

    client.put("/api/twitter/credentials", json={"auth_token": "tok_a", "ct0": "ct0_a"})
    # Seed a warm session in the pool
    app.state.twitter.inprocess_pool.get_client(user["id"], {"auth_token": "tok_a", "ct0": "ct0_a"})
    assert len(app.state.twitter.inprocess_pool.active_session_keys()) == 1

    # Updating credentials closes and evicts the old session
    client.put("/api/twitter/credentials", json={"auth_token": "tok_b", "ct0": "ct0_b"})
    assert fake_sess.closed is True
    assert app.state.twitter.inprocess_pool.active_session_keys() == []


# =============================================================================
# 2. Persistent Jev HTTP/2 Pool, Tighter Prompts & Progressive SSE Batches
# =============================================================================


@pytest.mark.asyncio
async def test_jev_client_persistent_http2_pool_and_aclose(monkeypatch):
    """JevClient reuses a single persistent AsyncClient with HTTP/2 + limits and closes cleanly on aclose()."""
    jev = JevClient(base_url="https://api.typesafe.ai")
    c1, close1 = jev._get_client()
    c2, close2 = jev._get_client()
    assert c1 is c2
    assert close1 is False and close2 is False
    assert c1.is_closed is False

    await jev.aclose()
    assert c1.is_closed is True
    assert jev._owned_client is None

    # Default JEV_CONCURRENCY rises to 14 and respects env override
    monkeypatch.delenv("JEV_CONCURRENCY", raising=False)
    monkeypatch.delenv("JEV_MAX_CONCURRENCY", raising=False)
    assert load_settings().jev_max_concurrency == 14
    monkeypatch.setenv("JEV_CONCURRENCY", "16")
    assert load_settings().jev_max_concurrency == 16


def test_jev_tighter_state_and_prompt_payload_token_savings():
    """Compact state omits empty/default keys while keeping author origin, quoted_tweet, and >=25% smaller payloads."""
    plain_tweet = make_sample_tweet("t_compact", "Released SQLite WAL optimizer today", handle="dev_eng", name="Dev Eng")
    plain_tweet["author"]["verified"] = False
    plain_tweet["author"]["followers"] = 0
    plain_tweet["urls"] = []
    plain_tweet["isRetweet"] = False
    plain_tweet["retweetedBy"] = None

    state = build_tweet_state(plain_tweet)
    assert state["tweet"]["text"] == "Released SQLite WAL optimizer today"
    assert state["tweet"]["lang"] == "en"
    assert state["author"]["handle"] == "dev_eng"
    assert state["author"]["name"] == "Dev Eng"
    # Empty/default keys omitted
    assert "is_retweet" not in state["tweet"]
    assert "retweeted_by" not in state["tweet"]
    assert "urls" not in state["tweet"]
    assert "verified" not in state["author"]
    assert "followers" not in state["author"]

    q = build_noul_question(
        prompt="Is this post rage bait?",
        examples=["Can you believe these idiots?!"],
        exclusions=["Calm technical critique"],
    )
    assert "matches" not in q["criteria"]["true"]
    assert "does_not_match" not in q["criteria"]["false"]
    assert q["criteria"]["true"]["examples"] == ["Can you believe these idiots?!"]
    assert q["criteria"]["false"]["exclusions"] == ["Calm technical critique"]

    # Deterministic rule_hash across repeated invocations
    h1 = compute_filter_rule_hash(prompt="Is this rage bait?", examples=["x"], exclusions=["y"])
    h2 = compute_filter_rule_hash(prompt="Is this rage bait?", examples=["x"], exclusions=["y"])
    assert h1 == h2

    # Measure total compact payload vs legacy verbose boilerplate (>25% reduction)
    compact_payload = json.dumps(
        {
            "state": state,
            "questions": {
                "q0": q,
                "q1": build_digest_noul_question("AI models, software engineering, and markets"),
                "q2": DIGEST_SIGNAL_QUESTION,
            },
        },
        separators=(",", ":"),
    )
    legacy_verbose_payload = json.dumps(
        {
            "state": {
                "tweet": {
                    "text": plain_tweet["text"],
                    "lang": "en",
                    "is_retweet": False,
                    "retweeted_by": None,
                    "urls": [],
                },
                "author": {
                    "name": "Dev Eng",
                    "handle": "dev_eng",
                    "verified": False,
                    "followers": 0,
                },
            },
            "questions": {
                "q0": {
                    "type": "noul",
                    "instructions": (
                        "Is this post rage bait? Evaluate all relevant fields in state: `author.name`, "
                        "`author.handle`, `tweet.text`, `tweet.lang`, and `quoted_tweet` (when present). "
                        "Whenever the rule concerns the poster's identity, username, origin, language, or style, "
                        "weigh `author.name` and `author.handle` alongside the post content."
                    ),
                    "criteria": {
                        "true": {"matches": "Is this post rage bait?", "examples": ["Can you believe these idiots?!"]},
                        "false": {
                            "does_not_match": "Posts that do not meet the rule or match these exclusions",
                            "exclusions": ["Calm technical critique"],
                        },
                    },
                },
                "q1": {
                    "type": "choice",
                    "instructions": "Which primary domain does this tweet (including `quoted_tweet` if present) belong to?",
                    "criteria": {
                        "ai": "Artificial intelligence, LLMs, machine learning models, AI research, AI agents, inference hardware/GPUs, or AI companies and launches",
                        "tech": "Software engineering, developer tools, operating systems, cloud infrastructure, cybersecurity, consumer tech, robotics, or startups (non-AI primary focus)",
                        "markets": "Financial markets, stocks, equities, macroeconomics, interest rates, earnings, venture capital, M&A, commodities, or economic policy",
                        "other": "Personal updates, entertainment, sports, politics, memes, lifestyle, or anything outside AI, tech, and financial markets",
                    },
                },
                "q2": {
                    "type": "score",
                    "instructions": "Rate the informational signal value of this tweet (considering `tweet.text`, `author`, and `quoted_tweet`) for a busy reader tracking meaningful AI, tech, and market developments.",
                    "criteria": [
                        "Noise, meme, joke, casual banter, self-promo fluff, outrage bait, or vague reaction with no concrete information",
                        "Mildly interesting opinion, brief reaction, or minor commentary without primary facts, data, or broad significance",
                        "Substantive technical insight, useful tool or repo, concrete benchmark/data point, or notable product/company update",
                        "Major product or model release, significant research paper/breakthrough, breaking industry news, major earnings/macro development, or authoritative primary-source announcement",
                    ],
                },
            },
        },
        separators=(",", ":"),
    )
    reduction_ratio = 1.0 - (len(compact_payload) / len(legacy_verbose_payload))
    assert reduction_ratio >= 0.25, f"Expected >=25% payload reduction, got {reduction_ratio:.1%}"


@pytest.mark.asyncio
async def test_progressive_sse_scores_batch_emissions(app_factory):
    """Scoring tweets streams incremental `scores_batch` SSE events every ~4 tweets with scores & matches."""

    def jev_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        text = body["state"]["tweet"]["text"]
        answers = {}
        for q_id, q_def in body["questions"].items():
            if q_def["type"] == "noul":
                answers[q_id] = {"type": "noul", "noul": 0.92 if "rage" in text.lower() else 0.05}
            elif q_def["type"] == "choice":
                answers[q_id] = {"type": "choice", "choice": "tech", "confidence": 0.9, "probabilities": {"tech": 0.9}}
            elif q_def["type"] == "score":
                answers[q_id] = {"type": "score", "score": 2.4, "confidence": 0.85, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}}
        return httpx.Response(200, json={"model": "jev-1.16.0", "answers": answers, "usage": {"input_tokens": 90, "output_tokens": 8}})

    app = app_factory(jev_handler=jev_handler, typesafe_api_key="ts_sse_key")
    client = TestClient(app)
    user = setup_admin(client)
    flt = client.post("/api/filters", json={"name": "Rage", "prompt": "Is this rage bait?"}).json()["filter"]

    tweets = [make_sample_tweet(f"sb_{i}", "Pure rage bait!" if i % 2 == 0 else f"Normal post {i}") for i in range(9)]
    app.state.twitter.cache_tweets(user["id"], "for-you", tweets)
    user_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (user["id"],))

    received: list[tuple[str, dict[str, Any]]] = []
    sub_gen = app.state.events.subscribe(user["id"])
    # Consume initial `connected` event
    first_chunk = await sub_gen.__anext__()
    assert "event: connected" in first_chunk

    async def _collect() -> None:
        async for chunk in sub_gen:
            if chunk.startswith("event: "):
                lines = chunk.strip().splitlines()
                ev_type = lines[0].split("event: ", 1)[1].strip()
                ev_data = json.loads(lines[1].split("data: ", 1)[1])
                received.append((ev_type, ev_data))

    collector = asyncio.create_task(_collect())
    try:
        summary = await app.state.filter_engine.score_tweets_for_user(
            user_row,
            tweets,
            include_digest=True,
            source="refresh",
            feed_type="for-you",
        )
        await asyncio.sleep(0.05)
    finally:
        collector.cancel()
        try:
            await collector
        except asyncio.CancelledError:
            pass
        await sub_gen.aclose()

    assert summary.scored_via_api == 9
    batch_events = [data for ev_type, data in received if ev_type == "scores_batch"]
    # 9 tweets flushed in batches of 4 -> at least 2 incremental batches (e.g. 4, 4, 1)
    assert len(batch_events) >= 2
    all_updated_ids: set[str] = set()
    for ev in batch_events:
        assert ev["feed_type"] == "for-you"
        for tid, entry in ev["updates"].items():
            all_updated_ids.add(tid)
            assert flt["id"] in entry["scores"]["filters"]
    assert all_updated_ids == {f"sb_{i}" for i in range(9)}


# =============================================================================
# 3. Short-TTL Thread & Profile Caching (with Strict Per-User Isolation & Force Bypass)
# =============================================================================


def test_short_ttl_thread_and_profile_cache_hit_force_bypass_and_isolation(app_factory, monkeypatch):
    """Thread & profile caches skip X fetch on repeat opens, bypass on ?force=true, and isolate across users."""
    app = app_factory(thread_cache_ttl_seconds=240, profile_cache_ttl_seconds=300)
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob_client.post("/api/auth/register", json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"})

    thread_fetch_calls: list[str] = []

    async def fake_fetch_thread(user, tweet_id, *, max_replies=25, cursor=None):
        thread_fetch_calls.append(f"{user['username']}:{tweet_id}")
        items = [
            make_sample_tweet(tweet_id, f"Focal post for {user['username']} (fetch #{len(thread_fetch_calls)})"),
            make_sample_tweet(f"{tweet_id}01", "Reply one"),
        ]
        app.state.twitter._upsert_standalone_tweets(items, user_id=user["id"], parent_tweet_id=tweet_id, source="thread")
        return items, "CUR_NEXT"

    monkeypatch.setattr(app.state.twitter, "fetch_thread", fake_fetch_thread)

    # 1. Alice opens thread -> cache miss -> fetches from X
    r1 = alice_client.get("/api/twitter/tweet/88001")
    assert r1.status_code == 200
    assert r1.json()["cached"] is False
    assert len(thread_fetch_calls) == 1

    # 2. Alice goes Back and re-opens thread -> instant cache hit, ZERO X fetch!
    r2 = alice_client.get("/api/twitter/tweet/88001")
    assert r2.status_code == 200
    assert r2.json()["cached"] is True
    assert len(thread_fetch_calls) == 1
    assert [t["id"] for t in r2.json()["tweets"]] == ["88001", "8800101"]

    # 3. Bob opens the SAME tweet_id -> MUST NOT read Alice's per-user thread_cache (B2 isolation!)
    r_bob = bob_client.get("/api/twitter/tweet/88001")
    assert r_bob.status_code == 200
    assert r_bob.json()["cached"] is False
    assert len(thread_fetch_calls) == 2
    assert "bob" in r_bob.json()["tweets"][0]["text"]

    # 4. Alice clicks Force Refresh (?force=true) -> bypasses cache and hits X!
    r3 = alice_client.get("/api/twitter/tweet/88001?force=true")
    assert r3.status_code == 200
    assert r3.json()["cached"] is False
    assert len(thread_fetch_calls) == 3

    # 5. Short-TTL profile cache hit + ?force=true bypass
    prof_calls: list[str] = []

    async def fake_fetch_profile(user, handle):
        prof_calls.append(f"profile:{handle}")
        return {
            "id": "u_karpathy",
            "name": "Andrej Karpathy",
            "screenName": "karpathy",
            "bio": "AI educator",
            "location": "",
            "url": "",
            "followers": 1000000,
            "following": 100,
            "tweets": 5000,
            "likes": 1000,
            "verified": True,
            "profileImageUrl": "",
            "createdAt": "",
        }

    async def fake_fetch_posts(user, handle, *, count=30, cursor=None):
        prof_calls.append(f"posts:{handle}")
        posts = [make_sample_tweet("p_901", "Micrograd tutorial")]
        app.state.twitter._upsert_standalone_tweets(posts, user_id=user["id"], source="profile")
        return posts, None

    monkeypatch.setattr(app.state.twitter, "fetch_user_profile", fake_fetch_profile)
    monkeypatch.setattr(app.state.twitter, "fetch_user_posts", fake_fetch_posts)

    p1 = alice_client.get("/api/twitter/user/karpathy?score=false")
    assert p1.status_code == 200
    assert p1.json()["cached"] is False
    assert len(prof_calls) == 2

    p2 = alice_client.get("/api/twitter/user/karpathy?score=false")
    assert p2.status_code == 200
    assert p2.json()["cached"] is True
    assert len(prof_calls) == 2  # Zero upstream calls!

    p3 = alice_client.get("/api/twitter/user/karpathy?score=false&force=true")
    assert p3.status_code == 200
    assert p3.json()["cached"] is False
    assert len(prof_calls) == 4


# =============================================================================
# 4. Opt-In Background Auto-Refresh Scheduler
# =============================================================================


@pytest.mark.asyncio
async def test_background_auto_refresh_scheduler_intervals_inactivity_and_backoff(app_factory, monkeypatch):
    """Scheduler refreshes opted-in active users, skips Off/inactive/recent users, and backs off cleanly on 429 & 401."""

    def jev_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        answers = {}
        for q_id, q_def in body["questions"].items():
            if q_def["type"] == "noul":
                answers[q_id] = {"type": "noul", "noul": 0.1}
            elif q_def["type"] == "choice":
                answers[q_id] = {"type": "choice", "choice": "ai", "confidence": 0.9, "probabilities": {"ai": 0.9}}
            elif q_def["type"] == "score":
                answers[q_id] = {"type": "score", "score": 2.5, "confidence": 0.9, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}}
        return httpx.Response(200, json={"model": "jev-1.16.0", "answers": answers})

    app = app_factory(
        jev_handler=jev_handler,
        typesafe_api_key="ts_bg_key",
        allow_background_refresh=True,
        background_refresh_min_interval_minutes=15,
        background_refresh_inactive_days=7,
        background_refresh_batch_count=25,
    )
    c_alice = TestClient(app)
    c_bob = TestClient(app)
    c_carol = TestClient(app)

    alice = setup_admin(c_alice, username="alice", password="Password123!")
    inv1 = c_alice.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob = c_bob.post("/api/auth/register", json={"invite_code": inv1, "username": "bob", "password": "BobPassword123!"}).json()["user"]
    inv2 = c_alice.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    carol = c_carol.post("/api/auth/register", json={"invite_code": inv2, "username": "carol", "password": "CarolPassword123!"}).json()["user"]

    # Alice: opted into 15 min, connected, active
    c_alice.put("/api/twitter/credentials", json={"auth_token": "at_a", "ct0": "ct_a"})
    c_alice.patch("/api/settings", json={"auto_refresh_minutes": 15})
    c_alice.post("/api/filters", json={"name": "Spam", "prompt": "Is this spam?"})

    # Bob: opted into 30 min, connected, but INACTIVE for 10 days!
    c_bob.put("/api/twitter/credentials", json={"auth_token": "at_b", "ct0": "ct_b"})
    c_bob.patch("/api/settings", json={"auto_refresh_minutes": 30})
    ten_days_ago = (datetime.now(timezone.utc) - timedelta(days=10)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    with app.state.db.write() as conn:
        conn.execute("UPDATE users SET last_active_at = ? WHERE id = ?", (ten_days_ago, bob["id"]))
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE user_id = ?", (ten_days_ago, bob["id"]))

    # Carol: default Off (0) even though connected
    c_carol.put("/api/twitter/credentials", json={"auth_token": "at_c", "ct0": "ct_c"})

    fetch_log: list[tuple[str, str, int, bool]] = []
    error_mode: dict[str, int] = {}

    async def fake_fetch_feed(user, feed_type, *, count=None, cursor=None, force=False, background=False):
        fetch_log.append((user["username"], feed_type, int(count or 0), background))
        if user["username"] in error_mode:
            code = error_mode[user["username"]]
            raise HTTPException(status_code=code, detail=f"Simulated HTTP {code}")
        tw = [make_sample_tweet(f"bg_{user['username']}_{feed_type}_1", f"Fresh {feed_type} post")]
        app.state.twitter.cache_tweets(user["id"], feed_type, tw)
        return tw, None

    monkeypatch.setattr(app.state.twitter, "fetch_feed", fake_fetch_feed)

    scheduler = BackgroundRefreshScheduler(
        app.state.settings,
        app.state.db,
        app.state.twitter,
        app.state.filter_engine,
        app.state.events,
        inter_feed_delay_seconds=0.0,
        startup_delay_seconds=0.0,
    )

    # Pass 1: Alice refreshes (for-you + following, bounded count=25), Bob skipped (inactive), Carol not queried (Off)
    res1 = await scheduler.run_once()
    assert res1["refreshed"] == 1
    assert res1["skipped_inactive"] == 1
    assert fetch_log == [
        ("alice", "for-you", 25, True),
        ("alice", "following", 25, True),
    ]
    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    assert alice_row["bg_refresh_status"] == "ok"
    assert "Pre-warmed 2 posts" in alice_row["bg_refresh_note"]
    bob_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (bob["id"],))
    assert bob_row["bg_refresh_status"] == "paused_inactive"

    # Pass 2 immediately after: Alice skipped because interval hasn't elapsed
    fetch_log.clear()
    res2 = await scheduler.run_once()
    assert res2["refreshed"] == 0
    assert res2["skipped_interval"] == 1
    assert fetch_log == []

    # Pass 3 (20 minutes later) with X 429 rate limit -> backs off cleanly without hitting `following`
    error_mode["alice"] = 429
    res3 = await scheduler.run_once(now=datetime.now(timezone.utc) + timedelta(minutes=20))
    assert res3["errors"] == 1
    assert len(fetch_log) == 1  # Stopped after for-you 429, never hammered following!
    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    assert alice_row["bg_refresh_status"] == "rate_limited"
    assert alice_row["bg_refresh_backoff_until"] is not None

    # Pass 4 (30 minutes later, still within 60m backoff window) -> skipped cleanly!
    fetch_log.clear()
    res4 = await scheduler.run_once(now=datetime.now(timezone.utc) + timedelta(minutes=30))
    assert res4["skipped_backoff"] == 1
    assert fetch_log == []

    # Pass 5 (after backoff expires) with 401 auth expiry -> stops polling until user updates cookies
    error_mode["alice"] = 401
    res5 = await scheduler.run_once(now=datetime.now(timezone.utc) + timedelta(minutes=90))
    assert res5["errors"] == 1
    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    assert alice_row["bg_refresh_status"] == "auth_error"

    fetch_log.clear()
    res6 = await scheduler.run_once(now=datetime.now(timezone.utc) + timedelta(minutes=180))
    assert res6["skipped_auth"] == 1
    assert fetch_log == []

    # Updating X cookies clears auth_error so scheduler can resume!
    c_alice.put("/api/twitter/credentials", json={"auth_token": "at_new", "ct0": "ct_new"})
    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    assert alice_row["bg_refresh_status"] is None


# =============================================================================
# 5. Strict Video CSP Header & SQLite v5 -> v6 Migration
# =============================================================================


def test_csp_includes_strict_media_src_video_twimg(app_factory):
    """CSP header strictly allows media-src 'self' https://video.twimg.com and no wildcards/http."""
    app = app_factory()
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    csp = resp.headers.get("content-security-policy", "")
    assert "media-src 'self' https://video.twimg.com;" in csp
    assert "media-src *" not in csp
    assert "http://video.twimg.com" not in csp


def test_sqlite_v5_to_v6_migration_preserves_existing_data(tmp_path: Path):
    """Upgrading an existing v5 DB to v6 adds bg_refresh columns + thread_cache/profile_cache tables cleanly."""
    db_path = tmp_path / "legacy_v5.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for version, sql in MIGRATIONS:
        if version <= 5:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, utc_now_iso()))
    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, auto_refresh_minutes, created_at, updated_at)
        VALUES ('u5', 'patrick', 'Patrick', 'admin', 15, '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z')
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    versions = [r["version"] for r in db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")]
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9]

    row = db.fetch_one("SELECT * FROM users WHERE id = 'u5'")
    assert row is not None
    assert row["auto_refresh_minutes"] == 15
    assert row["bg_refresh_status"] is None
    assert db.fetch_all("SELECT * FROM thread_cache") == []
    assert db.fetch_all("SELECT * FROM profile_cache") == []
