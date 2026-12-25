"""Security regression tests covering blockers B1-B4 and Medium/Low hardening controls."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from app import url_safety
from app.crypto import CryptoManager
from app.digest import resolve_digest_llm_config
from app.digest_llm import DigestLLMClient, DigestLLMError
from app.media_utils import _download_bounded, extract_tweet_media_candidates
from app.oidc import sanitize_next_url
from conftest import make_sample_tweet, setup_admin


def _png_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (320, 320), (40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _stub_public_dns(monkeypatch: pytest.MonkeyPatch, mapping: dict[str, list[str]] | None = None) -> None:
    custom = mapping or {}

    def fake_resolve(hostname: str, port: int) -> list[str]:
        if hostname in custom:
            return list(custom[hostname])
        return ["93.184.216.34"]

    monkeypatch.setattr(url_safety, "resolve_host_ips", fake_resolve)


# =============================================================================
# B1: Household LLM API Key Exfiltration & SSRF (digest_llm_base_url)
# =============================================================================


def test_b1_member_cannot_exfiltrate_household_llm_key_via_personal_base_url(app_factory, monkeypatch):
    """Non-admin without personal key must NEVER redirect shared hh_key using personal_base or personal_provider."""
    _stub_public_dns(monkeypatch)
    seen_requests: list[tuple[str, dict[str, str]]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((str(request.url), dict(request.headers)))
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": "## Digest\n- Safe update [1]."}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    admin_client = TestClient(app)
    member_client = TestClient(app)

    setup_admin(admin_client, username="admin", password="Password123!")
    inv = admin_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    member = member_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "member1", "password": "MemberPassword123!"},
    ).json()["user"]

    # Admin configures shared household OpenAI key
    res = admin_client.put(
        "/api/admin/digest-llm",
        json={"provider": "openai", "api_key": "sk-household-super-secret", "model": "gpt-4o-mini"},
    )
    assert res.status_code == 200

    # Member has NO personal key, sets personal_base to attacker HTTPS server and personal_provider to anthropic
    patch_res = member_client.patch(
        "/api/settings",
        json={
            "digest_llm_provider": "anthropic",
            "digest_llm_base_url": "https://attacker.example/v1",
        },
    )
    assert patch_res.status_code == 200

    # Resolved config MUST ignore personal_base & personal_provider and stay on household OpenAI endpoint
    member_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (member["id"],))
    eff = resolve_digest_llm_config(app.state.settings, app.state.db, app.state.crypto, member_row)
    assert eff["source"] == "household"
    assert eff["provider"] == "openai"
    assert eff["base_url"] == "https://api.openai.com/v1"
    assert eff["api_key"] == "sk-household-super-secret"

    # Trigger digest generation -> outbound call MUST hit api.openai.com, NEVER attacker.example
    app.state.twitter.cache_tweets(member["id"], "for-you", [make_sample_tweet("101", "AI benchmark update")])
    gen = member_client.post("/api/digest/generate")
    assert gen.status_code == 200, gen.text
    assert len(seen_requests) == 1
    req_url, req_hdrs = seen_requests[0]
    assert req_url == "https://api.openai.com/v1/chat/completions"
    assert req_hdrs.get("authorization") == "Bearer sk-household-super-secret"
    assert "attacker.example" not in req_url

    # Once member supplies their OWN personal key, their valid public HTTPS personal_base IS honored with THEIR key
    own_res = member_client.patch(
        "/api/settings",
        json={
            "digest_llm_provider": "openai",
            "digest_llm_api_key": "sk-member-own-key",
            "digest_llm_base_url": "https://my-proxy.example/v1",
        },
    )
    assert own_res.status_code == 200
    gen2 = member_client.post("/api/digest/generate")
    assert gen2.status_code == 200, gen2.text
    assert seen_requests[-1][0] == "https://my-proxy.example/v1/chat/completions"
    assert seen_requests[-1][1].get("authorization") == "Bearer sk-member-own-key"


def test_b1_deepseek_household_key_isolation_allows_safe_reasoning_effort_override(app_factory, monkeypatch):
    """Non-admin inheriting household DeepSeek key cannot redirect key/base_url, while personal reasoning_effort stays safe."""
    _stub_public_dns(monkeypatch)
    seen: list[tuple[str, dict[str, str], dict]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.headers), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": "## Safe DeepSeek Digest"}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20},
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    admin_client = TestClient(app)
    member_client = TestClient(app)

    setup_admin(admin_client, username="admin", password="Password123!")
    inv = admin_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    member = member_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "member_ds", "password": "MemberPassword123!"},
    ).json()["user"]

    # Admin configures household DeepSeek key
    assert admin_client.put(
        "/api/admin/digest-llm",
        json={
            "provider": "deepseek",
            "api_key": "sk-hh-deepseek-secret",
            "model": "deepseek-flash",
            "reasoning_effort": "low",
        },
    ).status_code == 200

    # SSRF validation blocks private/HTTP custom base_url for DeepSeek
    assert admin_client.put(
        "/api/admin/digest-llm",
        json={"provider": "deepseek", "base_url": "http://127.0.0.1:8080/v1"},
    ).status_code == 400
    assert member_client.patch(
        "/api/settings",
        json={"digest_llm_provider": "deepseek", "digest_llm_base_url": "https://169.254.169.254/v1"},
    ).status_code == 400

    # Non-admin without personal key tries to hijack provider/base_url AND picks reasoning_effort="high"
    assert member_client.patch(
        "/api/settings",
        json={
            "digest_llm_provider": "openai",
            "digest_llm_base_url": "https://attacker.example/v1",
            "digest_llm_reasoning_effort": "high",
        },
    ).status_code == 200

    app.state.twitter.cache_tweets(member["id"], "for-you", [make_sample_tweet("ds1", "DeepSeek post")])
    gen = member_client.post("/api/digest/generate")
    assert gen.status_code == 200, gen.text
    assert len(seen) == 1
    req_url, req_hdrs, req_body = seen[0]
    # Must still hit official api.deepseek.com with household key, NEVER attacker.example
    assert req_url == "https://api.deepseek.com/v1/chat/completions"
    assert req_hdrs.get("authorization") == "Bearer sk-hh-deepseek-secret"
    assert "attacker.example" not in req_url
    # Safe personal reasoning_effort="high" IS honored
    assert req_body["thinking"] == {"type": "enabled"}
    assert req_body["reasoning_effort"] == "high"


@pytest.mark.asyncio
async def test_b1_llm_base_url_ssrf_and_redirect_blocking(app_factory, tmp_path: Path, monkeypatch):
    """Reject non-HTTPS, private/loopback/link-local/metadata IPs, DNS rebinding, redirects; gate private opt-in to admin only."""
    _stub_public_dns(
        monkeypatch,
        {
            "rebind-loopback.example": ["127.0.0.1"],
            "rebind-private.example": ["10.0.0.42"],
            "rebind-metadata.example": ["169.254.169.254"],
            "rebind-v6-mapped.example": ["::ffff:127.0.0.1"],
            "rebind-linklocal.example": ["fe80::1"],
            "rebind-multicast.example": ["224.0.0.1"],
            "good-llm.example": ["93.184.216.34"],
        },
    )

    app = app_factory(allow_private_llm_base_urls=False)
    admin_client = TestClient(app)
    setup_admin(admin_client, username="admin", password="Password123!")

    bad_urls = [
        "http://good-llm.example/v1",
        "http://127.0.0.1:11434/v1",
        "https://localhost/v1",
        "https://127.0.0.1/v1",
        "https://[::1]/v1",
        "https://10.0.0.5/v1",
        "https://172.16.0.10/v1",
        "https://192.168.1.5/v1",
        "https://169.254.169.254/latest/meta-data",
        "https://service.local/v1",
        "https://authelia.internal/v1",
        "https://rebind-loopback.example/v1",
        "https://rebind-private.example/v1",
        "https://rebind-metadata.example/v1",
        "https://rebind-v6-mapped.example/v1",
        "https://rebind-linklocal.example/v1",
        "https://rebind-multicast.example/v1",
        "https://user:pass@good-llm.example/v1",
        "file:///etc/passwd",
    ]
    for bad in bad_urls:
        r_admin = admin_client.put("/api/admin/digest-llm", json={"provider": "openai", "base_url": bad})
        assert r_admin.status_code == 400, f"Admin PUT unexpectedly accepted {bad}"
        r_user = admin_client.patch("/api/settings", json={"digest_llm_base_url": bad})
        assert r_user.status_code == 400, f"User PATCH unexpectedly accepted {bad}"

    # DigestLLMClient validates right before making request (defends against DNS rebinding or pre-existing DB row)
    redirect_client = DigestLLMClient(
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})
            )
        )
    )
    with pytest.raises(DigestLLMError) as exc_rebind:
        await redirect_client.generate_markdown(
            provider="openai",
            api_key="sk-test",
            model="gpt-4o-mini",
            base_url="https://rebind-metadata.example/v1",
            system_prompt="sys",
            user_prompt="usr",
        )
    assert exc_rebind.value.status_code == 400

    # Redirects returned by LLM endpoint are rejected, never followed
    with pytest.raises(DigestLLMError) as exc_redir:
        await redirect_client.generate_markdown(
            provider="openai",
            api_key="sk-test",
            model="gpt-4o-mini",
            base_url="https://good-llm.example/v1",
            system_prompt="sys",
            user_prompt="usr",
        )
    assert exc_redir.value.status_code == 502
    assert "redirect" in str(exc_redir.value).lower()

    # With ALLOW_PRIVATE_LLM_BASE_URLS=true: admin CAN configure local Ollama, non-admin STILL CANNOT!
    app_priv = app_factory(data_dir=tmp_path / "data_priv", allow_private_llm_base_urls=True)
    adm = TestClient(app_priv)
    mem = TestClient(app_priv)
    setup_admin(adm, username="admin", password="Password123!")
    inv = adm.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    mem_user = mem.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "member2", "password": "MemberPassword123!"},
    ).json()["user"]

    assert adm.put(
        "/api/admin/digest-llm",
        json={"provider": "openai", "api_key": "ollama", "base_url": "http://127.0.0.1:11434/v1"},
    ).status_code == 200
    assert mem.patch(
        "/api/settings",
        json={"digest_llm_api_key": "sk-mem", "digest_llm_base_url": "http://127.0.0.1:11434/v1"},
    ).status_code == 400

    # Even if a non-admin had a private URL manually placed in DB with a personal key, resolve sets allow_private=False
    with app_priv.state.db.write() as conn:
        conn.execute(
            "UPDATE users SET digest_llm_api_key_enc = ?, digest_llm_base_url = ? WHERE id = ?",
            (app_priv.state.crypto.encrypt_str("sk-mem"), "http://127.0.0.1:11434/v1", mem_user["id"]),
        )
    mem_row = app_priv.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (mem_user["id"],))
    eff_mem = resolve_digest_llm_config(app_priv.state.settings, app_priv.state.db, app_priv.state.crypto, mem_row)
    assert eff_mem["allow_private_base_url"] is False


# =============================================================================
# B2: Cross-User Cached Tweet IDOR (POST /api/twitter/tweet/{tweet_id}/score-replies)
# =============================================================================


def test_b2_score_replies_idor_blocks_cross_user_cached_tweets(app_factory):
    """User A cannot read or trigger Jev scoring on tweets cached by User B, nor probe unrelated threads or invalid IDs."""
    jev_calls: list[dict] = []

    def jev_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        jev_calls.append(body)
        answers = {q_id: {"type": "noul", "noul": 0.9} for q_id in body["questions"]}
        return httpx.Response(200, json={"model": "jev-1.16.0", "answers": answers})

    app = app_factory(jev_handler=jev_handler, typesafe_api_key="ts_test_key")
    user_a_client = TestClient(app)
    user_b_client = TestClient(app)

    user_a = setup_admin(user_a_client, username="alice", password="Password123!")
    inv = user_a_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    user_b = user_b_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    # Both users add an active filter
    user_a_client.post("/api/filters", json={"name": "Spam", "prompt": "Is this spam?"})
    user_b_client.post("/api/filters", json={"name": "Spam", "prompt": "Is this spam?"})

    # Invalid tweet_id rejected with 400
    assert user_a_client.post("/api/twitter/tweet/not-numeric/score-replies", json={"tweet_ids": ["1"]}).status_code == 400
    assert user_a_client.post("/api/twitter/tweet/12345abc/score-replies", json={"tweet_ids": ["1"]}).status_code == 400

    # User B caches private tweets in feed, bookmarks, and thread 55500
    b_private_feed = make_sample_tweet("55501", "SECRET PROTECTED TWEET FROM USER B FEED")
    b_private_bm = make_sample_tweet("55502", "SECRET PRIVATE BOOKMARK FROM USER B")
    b_thread_focal = make_sample_tweet("55500", "User B thread focal")
    b_thread_reply = make_sample_tweet("55503", "SECRET REPLY IN USER B THREAD")
    b_thread_reply["conversationId"] = "55500"
    b_thread_reply["inReplyToStatusId"] = "55500"

    app.state.twitter.cache_tweets(user_b["id"], "for-you", [b_private_feed])
    app.state.twitter.cache_tweets(user_b["id"], "bookmarks", [b_private_bm])
    app.state.twitter._upsert_standalone_tweets(
        [b_thread_focal, b_thread_reply],
        user_id=user_b["id"],
        parent_tweet_id="55500",
        source="thread",
    )

    # User A also has an unrelated tweet in User A's own feed
    a_own_unrelated = make_sample_tweet("66601", "Alice unrelated feed tweet")
    app.state.twitter.cache_tweets(user_a["id"], "for-you", [a_own_unrelated])

    # IDOR attempt: User A tries to read/score User B's cached private tweets AND unrelated feed tweet
    idor_resp = user_a_client.post(
        "/api/twitter/tweet/55500/score-replies",
        json={"tweet_ids": ["55501", "55502", "55503", "66601"]},
    )
    assert idor_resp.status_code == 200
    payload = idor_resp.json()
    assert payload["tweets"] == []
    assert "SECRET" not in idor_resp.text
    assert len(jev_calls) == 0  # Zero Jev API calls triggered!

    # Legitimate request: User B CAN score their own thread reply 55503 (but NOT unrelated 55501)
    legit_resp = user_b_client.post(
        "/api/twitter/tweet/55500/score-replies",
        json={"tweet_ids": ["55503", "55501"]},
    )
    assert legit_resp.status_code == 200
    returned_ids = [t["id"] for t in legit_resp.json()["tweets"]]
    assert returned_ids == ["55503"]
    assert len(jev_calls) == 1


# =============================================================================
# B3: twitter-cli Flag Injection, Cursor Validation & Subprocess Env Isolation
# =============================================================================


@pytest.mark.asyncio
async def test_b3_search_flag_injection_cursor_validation_and_env_allowlist(app_factory, monkeypatch):
    """Search passes -- before query, cursors are strictly validated, and subprocess env strips secrets."""
    app = app_factory()
    client = TestClient(app)
    created_user = setup_admin(client, username="admin", password="Password123!")
    client.put("/api/twitter/credentials", json={"auth_token": "tok_x", "ct0": "ct0_x"})
    user = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (created_user["id"],))
    assert user is not None

    # 1. Subprocess environment MUST NOT leak secrets
    monkeypatch.setenv("APP_SECRET_KEY", "super-secret-app-key")
    monkeypatch.setenv("TYPESAFE_API_KEY", "ts-secret-key")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "oidc-secret")
    monkeypatch.setenv("DIGEST_LLM_API_KEY", "llm-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.internal:3128")

    env = app.state.twitter._build_env_for_user(user)
    for forbidden in (
        "APP_SECRET_KEY",
        "TYPESAFE_API_KEY",
        "OIDC_CLIENT_SECRET",
        "DIGEST_LLM_API_KEY",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        assert forbidden not in env
    assert env["TWITTER_AUTH_TOKEN"] == "tok_x"
    assert env["TWITTER_CT0"] == "ct0_x"
    assert env["OUTPUT"] == "json"
    assert env["HTTPS_PROXY"] == "http://proxy.internal:3128"

    # 2. Search places `--` separator BEFORE user query (including leading `-` flag-like queries)
    captured_cmds: list[list[str]] = []

    async def fake_run_cli(_user, args, timeout=45.0):
        captured_cmds.append(list(args))
        return {"data": [], "pagination": {}}

    monkeypatch.setattr(app.state.twitter, "_run_cli", fake_run_cli)

    await app.state.twitter.search_tweets(user, "-filter:retweets --output=/tmp/x", lang="en")
    cmd = captured_cmds[-1]
    assert "--" in cmd
    sep_idx = cmd.index("--")
    assert cmd[sep_idx + 1] == "-filter:retweets --output=/tmp/x"
    assert "--lang" in cmd[:sep_idx]

    # Control characters / NUL rejected in search query
    with pytest.raises(HTTPException) as exc_nul:
        await app.state.twitter.search_tweets(user, "hello\x00world")
    assert exc_nul.value.status_code == 400
    with pytest.raises(HTTPException) as exc_nl:
        await app.state.twitter.search_tweets(user, "hello\n--help")
    assert exc_nl.value.status_code == 400

    # 3. Cursor validation & `--cursor=<val>` syntax across feed/thread/user-posts
    await app.state.twitter.fetch_feed(user, "for-you", cursor="DAACCgACF_valid_cursor-123=", force=True)
    assert "--cursor=DAACCgACF_valid_cursor-123=" in captured_cmds[-1]

    for bad_cursor in ("cur\x00bad", "cur with space", "cur\nline", "a" * 513):
        with pytest.raises(HTTPException) as exc_cur:
            await app.state.twitter.fetch_feed(user, "for-you", cursor=bad_cursor, force=True)
        assert exc_cur.value.status_code == 400
        with pytest.raises(HTTPException) as exc_tcur:
            await app.state.twitter.fetch_thread(user, "12345", cursor=bad_cursor)
        assert exc_tcur.value.status_code == 400
        with pytest.raises(HTTPException) as exc_ucur:
            await app.state.twitter.fetch_user_posts(user, "alice", cursor=bad_cursor)
        assert exc_ucur.value.status_code == 400


# =============================================================================
# B4: Jev Vision Media Download SSRF (media_utils.py)
# =============================================================================


@pytest.mark.asyncio
async def test_b4_media_utils_host_allowlist_redirect_and_ip_ssrf_protection(monkeypatch):
    """Media extraction & download strictly enforce https://, twimg host allowlist, <=3 validated redirects, and public IPs."""
    tweet = make_sample_tweet(
        "m_ssrf",
        "Attempted SSRF media payloads",
        media=[
            {"type": "photo", "url": "http://pbs.twimg.com/media/http_only.jpg"},
            {"type": "photo", "url": "https://169.254.169.254/latest/meta-data/"},
            {"type": "photo", "url": "https://evil.example/payload.jpg"},
            {"type": "photo", "url": "https://pbs.twimg.com.evil.example/media/x.jpg"},
            {"type": "photo", "url": "https://pbs.twimg.com:8443/media/port.jpg"},
            {"type": "photo", "url": "https://user:pass@pbs.twimg.com/media/cred.jpg"},
            {"type": "video", "url": "https://video.twimg.com/clip.mp4"},
            {"type": "photo", "url": "https://pbs.twimg.com/media/LegitPic.jpg"},
        ],
    )
    cands = extract_tweet_media_candidates(tweet)
    assert len(cands) == 1
    assert cands[0].fallback_url == "https://pbs.twimg.com/media/LegitPic.jpg"

    # 1. Redirect from allowed host to internal metadata IP MUST be blocked without requesting internal host
    _stub_public_dns(monkeypatch)
    requested_urls: list[str] = []

    def evil_redirect_handler(req: httpx.Request) -> httpx.Response:
        requested_urls.append(str(req.url))
        if req.url.host == "pbs.twimg.com":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})
        return httpx.Response(200, content=b"LEAKED_METADATA")

    async with httpx.AsyncClient(transport=httpx.MockTransport(evil_redirect_handler)) as client:
        data = await _download_bounded(client, "https://pbs.twimg.com/media/redir.jpg")
    assert data is None
    assert requested_urls == ["https://pbs.twimg.com/media/redir.jpg"]

    # 2. DNS resolving allowed host to private/loopback IP MUST be blocked before making HTTP call
    _stub_public_dns(monkeypatch, {"pbs.twimg.com": ["127.0.0.1"]})
    called = False

    def should_not_call(req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=_png_bytes())

    async with httpx.AsyncClient(transport=httpx.MockTransport(should_not_call)) as client:
        assert await _download_bounded(client, "https://pbs.twimg.com/media/rebind.jpg") is None
    assert called is False

    # 3. Safe redirect within allowlist (<=3 hops) succeeds; >3 hops rejected
    _stub_public_dns(monkeypatch)
    png = _png_bytes()

    def chain_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/media/hop0":
            return httpx.Response(302, headers={"Location": "https://abs.twimg.com/media/hop1"})
        if req.url.path == "/media/hop1":
            return httpx.Response(200, content=png)
        # Infinite loop path
        return httpx.Response(302, headers={"Location": "https://pbs.twimg.com/media/loop"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(chain_handler)) as client:
        assert await _download_bounded(client, "https://pbs.twimg.com/media/hop0") == png
        assert await _download_bounded(client, "https://pbs.twimg.com/media/loop") is None


# =============================================================================
# Medium & Low Hardening: OIDC, Auth, Security Headers, API Docs, Crypto, Jobs
# =============================================================================


def _generate_rsa_jwk(kid: str = "sec-k1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


def test_oidc_hardening_issuer_email_verified_csrf_cookie_and_next_url(app_factory):
    """Verify OIDC discovery issuer match, email_verified gating, state cookie CSRF protection, and next_url sanitization."""
    # next_url sanitization
    assert sanitize_next_url("/settings") == "/settings"
    assert sanitize_next_url("//evil.example") == "/"
    assert sanitize_next_url("/\\evil.example") == "/"
    assert sanitize_next_url("/foo\\bar") == "/"
    assert sanitize_next_url("https://evil.example") == "/"
    assert sanitize_next_url("/ok\r\nSet-Cookie: bad=1") == "/"

    issuer = "https://auth.example.com"
    client_id = "clean-x"
    private_key, public_jwk = _generate_rsa_jwk("sec-k1")
    state_box: dict[str, str | bool] = {"email_verified": False, "discovery_issuer": issuer}

    def oidc_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": state_box["discovery_issuer"],
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks.json",
                },
            )
        if url.endswith("/jwks.json"):
            return httpx.Response(200, json={"keys": [public_jwk]})
        if url.endswith("/token"):
            now = int(time.time())
            claims = {
                "iss": issuer,
                "sub": str(state_box.get("sub", "oidc-sub-unverified")),
                "aud": client_id,
                "exp": now + 300,
                "iat": now,
                "nonce": state_box["nonce"],
                "preferred_username": "localadmin",
                "email": "localadmin@example.com",
            }
            if state_box["email_verified"] is not None:
                claims["email_verified"] = state_box["email_verified"]
            tok = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "sec-k1"})
            return httpx.Response(200, json={"id_token": tok})
        return httpx.Response(404)

    # 1. Discovery issuer mismatch rejected with 502
    state_box["discovery_issuer"] = "https://wrong-issuer.example.com"
    app_bad_iss = app_factory(
        oidc_handler=oidc_handler,
        oidc_enabled=True,
        oidc_issuer_url=issuer,
        oidc_client_id=client_id,
    )
    assert TestClient(app_bad_iss).get("/api/auth/oidc/login", follow_redirects=False).status_code == 502

    # 2. Correct issuer: test Login CSRF (missing state cookie) + email_verified gating
    state_box["discovery_issuer"] = issuer
    app = app_factory(
        oidc_handler=oidc_handler,
        oidc_enabled=True,
        oidc_issuer_url=issuer,
        oidc_client_id=client_id,
        oidc_auto_register=True,
    )
    setup_client = TestClient(app)
    res_setup = setup_client.post(
        "/api/auth/setup",
        json={
            "username": "localadmin",
            "password": "StrongPassword123!",
            "display_name": "Local Admin",
            "email": "localadmin@example.com",
        },
    )
    assert res_setup.status_code == 200
    local_admin_id = res_setup.json()["user"]["id"]

    # Victim browser initiates login -> receives HttpOnly state cookie
    browser_a = TestClient(app, base_url="https://clean-x.example.com")
    login_a = browser_a.get("/api/auth/oidc/login?next=/\\evil.example", follow_redirects=False)
    assert login_a.status_code == 302
    assert "clean_x_session_oidc_state=" in login_a.headers.get("set-cookie", "")
    qs_a = parse_qs(urlparse(login_a.headers["location"]).query)
    state_a = qs_a["state"][0]
    state_box["nonce"] = qs_a["nonce"][0]

    # Login CSRF: different browser WITHOUT the state cookie cannot redeem state_a
    browser_csrf = TestClient(app, base_url="https://clean-x.example.com")
    csrf_cb = browser_csrf.get(f"/api/auth/oidc/callback?code=c1&state={state_a}", follow_redirects=False)
    assert csrf_cb.status_code == 400

    # email_verified=False MUST NOT auto-link to existing local admin!
    login_u = browser_a.get("/api/auth/oidc/login?next=/\\evil.example", follow_redirects=False)
    qs_u = parse_qs(urlparse(login_u.headers["location"]).query)
    state_box["nonce"] = qs_u["nonce"][0]
    state_box["email_verified"] = False
    state_box["sub"] = "oidc-sub-unverified"
    cb_u = browser_a.get(f"/api/auth/oidc/callback?code=c2&state={qs_u['state'][0]}", follow_redirects=False)
    assert cb_u.status_code == 302
    assert cb_u.headers["location"] == "/"  # /\evil.example sanitized to /
    st_u = browser_a.get("/api/auth/status").json()
    assert st_u["user"]["id"] != local_admin_id
    assert st_u["user"]["role"] == "member"

    # email_verified=True DOES link to existing local admin account cleanly
    browser_v = TestClient(app, base_url="https://clean-x.example.com")
    login_v = browser_v.get("/api/auth/oidc/login", follow_redirects=False)
    qs_v = parse_qs(urlparse(login_v.headers["location"]).query)
    state_box["nonce"] = qs_v["nonce"][0]
    state_box["email_verified"] = True
    state_box["sub"] = "oidc-sub-verified"
    cb_v = browser_v.get(f"/api/auth/oidc/callback?code=c3&state={qs_v['state'][0]}", follow_redirects=False)
    assert cb_v.status_code == 302
    st_v = browser_v.get("/api/auth/status").json()
    assert st_v["user"]["id"] == local_admin_id
    assert st_v["user"]["role"] == "admin"


def test_password_change_revokes_other_sessions_and_auth_rate_limiting(app_factory):
    """Changing password revokes all other sessions while keeping current session; auth endpoints rate-limit bursts."""
    app = app_factory()
    session_1 = TestClient(app)
    session_2 = TestClient(app)

    setup_admin(session_1, username="admin", password="OldPassword123!")
    login_2 = session_2.post("/api/auth/login", json={"username": "admin", "password": "OldPassword123!"})
    assert login_2.status_code == 200
    assert session_2.get("/api/filters").status_code == 200

    # Session 1 changes password -> Session 2 is immediately revoked, Session 1 stays valid
    pw_res = session_1.post(
        "/api/auth/password",
        json={"current_password": "OldPassword123!", "new_password": "NewPassword456!"},
    )
    assert pw_res.status_code == 200
    assert session_1.get("/api/filters").status_code == 200
    assert session_2.get("/api/filters").status_code == 401

    # Rate limit on /api/auth/login (limit 10 / 60s; 1 already used above -> next 9 return 401, 11th returns 429)
    limiter_client = TestClient(app)
    statuses = [
        limiter_client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code
        for _ in range(11)
    ]
    assert 429 in statuses


def test_security_headers_api_docs_default_off_crypto_0600_and_job_pruning(app_factory, tmp_path: Path):
    """Verify security headers + CSP, /api/docs disabled by default, atomic 0o600 .secret_key, and job pruning."""
    app_default = app_factory()
    client = TestClient(app_default)

    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("referrer-policy") == "no-referrer"
    csp = resp.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert "https://pbs.twimg.com" in csp
    assert "frame-ancestors 'none'" in csp

    # /api/docs & /api/openapi.json disabled by default
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404

    # Enabled explicitly when enable_api_docs=True
    app_docs = app_factory(enable_api_docs=True)
    docs_client = TestClient(app_docs)
    assert docs_client.get("/api/openapi.json").status_code == 200
    assert docs_client.get("/api/docs").status_code == 200

    # Atomic 0o600 .secret_key creation
    key_path = tmp_path / "fresh" / ".secret_key"
    CryptoManager("", key_path)
    assert key_path.exists()
    mode = stat.S_IMODE(os.stat(key_path).st_mode)
    assert mode == 0o600

    # Finished jobs in FilterEngine._active_jobs are pruned to cap memory usage
    engine = app_default.state.filter_engine
    for i in range(80):
        engine._active_jobs[f"done-{i}"] = {
            "job_id": f"done-{i}",
            "user_id": "u1",
            "status": "completed",
            "started_at": f"2026-12-24T00:00:{i % 60:02d}Z",
            "finished_at": f"2026-12-24T00:00:{i % 60:02d}Z",
        }
    engine._active_jobs["still-running"] = {
        "job_id": "still-running",
        "user_id": "u1",
        "status": "running",
        "started_at": "2026-12-24T00:00:00Z",
        "finished_at": None,
    }
    engine._prune_finished_jobs(max_keep=20, max_age_seconds=999999999)
    assert "still-running" in engine._active_jobs
    assert len(engine._active_jobs) == 21  # 20 newest finished + 1 running


def test_sync_brave_cookies_refuses_plaintext_remote_http():
    """scripts/sync_brave_cookies.py refuses plaintext http:// to non-localhost hosts by default."""
    script = Path(__file__).resolve().parent.parent.parent / "scripts" / "sync_brave_cookies.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--url", "http://clean-x.example.com"],
        capture_output=True,
        text=True,
        env={**os.environ, "CLEAN_X_TOKEN": "cx_dummy_token"},
    )
    assert proc.returncode == 2
    assert "Refusing to send X session cookies" in proc.stderr


@pytest.mark.asyncio
async def test_proxy_headers_middleware_ignores_untrusted_peers():
    """ProxyHeadersMiddleware only trusts X-Forwarded-* from configured trusted proxy IPs."""
    from app.main import ProxyHeadersMiddleware

    seen_scopes: list[dict] = []

    async def inner_app(scope, receive, send):
        seen_scopes.append(dict(scope))

    mw = ProxyHeadersMiddleware(inner_app, forwarded_allow_ips="127.0.0.1,172.16.0.0/12")

    # Untrusted external IP trying to spoof X-Forwarded-Proto & X-Forwarded-For
    await mw(
        {
            "type": "http",
            "scheme": "http",
            "client": ("203.0.113.5", 44444),
            "headers": [
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-for", b"1.2.3.4"),
            ],
        },
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    assert seen_scopes[-1]["scheme"] == "http"
    assert seen_scopes[-1]["client"] == ("203.0.113.5", 44444)
    assert seen_scopes[-1]["state"]["trusted_proxy"] is False

    # Trusted Docker/SWAG proxy IP IS honored
    await mw(
        {
            "type": "http",
            "scheme": "http",
            "client": ("172.18.0.2", 55555),
            "headers": [
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-for", b"198.51.100.9"),
            ],
        },
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    assert seen_scopes[-1]["scheme"] == "https"
    assert seen_scopes[-1]["client"] == ("198.51.100.9", 55555)
    assert seen_scopes[-1]["state"]["trusted_proxy"] is True

