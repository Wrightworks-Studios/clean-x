"""Shared pytest fixtures for Clean-X backend tests."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.main import create_app


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "port": 8080,
        "data_dir": tmp_path / "data",
        "static_dir": tmp_path / "nonexistent_static",
        "app_public_url": "",
        "app_secret_key": "",
        "session_cookie_name": "clean_x_session",
        "session_ttl_days": 30,
        "cookie_secure_override": "auto",
        "local_auth_enabled": True,
        "trusted_proxy_auth": False,
        "trusted_proxy_admin_group": "admins",
        "oidc_enabled": False,
        "oidc_issuer_url": "",
        "oidc_client_id": "",
        "oidc_client_secret": "",
        "oidc_scopes": "openid profile email groups",
        "oidc_display_name": "Authelia",
        "oidc_admin_group": "admins",
        "oidc_auto_register": True,
        "twitter_bin": "twitter",
        "allow_local_browser_cookies": False,
        "default_twitter_browser": "brave",
        "refresh_cooldown_seconds": 30,
        "default_fetch_count": 50,
        "typesafe_api_key": "",
        "typesafe_base_url": "https://api.typesafe.ai",
        "typesafe_model": "jev-latest",
        "jev_max_concurrency": 4,
        "allow_background_refresh": False,
        "allow_scheduled_digests": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def make_sample_tweet(
    tweet_id: str,
    text: str,
    *,
    handle: str = "alice",
    name: str = "Alice Dev",
    lang: str = "en",
    is_promoted: bool = False,
    likes: int = 120,
    retweets: int = 15,
    bookmarks: int = 20,
    created_iso: str | None = None,
    media: list[dict[str, Any]] | None = None,
    urls: list[str] | None = None,
    quoted_tweet: dict[str, Any] | None = None,
    is_retweet: bool = False,
    retweeted_by: str | None = None,
) -> dict[str, Any]:
    effective_iso = (
        created_iso
        if created_iso is not None
        else (datetime.now(timezone.utc) - timedelta(hours=1))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    return {
        "id": tweet_id,
        "text": text,
        "author": {
            "id": f"u_{handle}",
            "name": name,
            "screenName": handle,
            "profileImageUrl": f"https://pbs.twimg.com/profile_images/{handle}.jpg",
            "verified": True,
            "followers": 25000,
            "following": 400,
        },
        "metrics": {
            "likes": likes,
            "retweets": retweets,
            "replies": 8,
            "quotes": 3,
            "views": 15000,
            "bookmarks": bookmarks,
        },
        "createdAt": "Thu Dec 24 18:00:00 +0000 2026",
        "createdAtISO": effective_iso,
        "media": media or [],
        "urls": urls or [],
        "isRetweet": is_retweet,
        "retweetedBy": retweeted_by,
        "lang": lang,
        "isPromoted": is_promoted,
        "possiblySensitive": False,
        "conversationId": tweet_id,
        "quotedTweet": quoted_tweet,
    }


@pytest.fixture()
def app_factory(tmp_path: Path) -> Callable[..., Any]:
    def _build(
        *,
        jev_handler: Callable[[httpx.Request], httpx.Response] | None = None,
        media_handler: Callable[[httpx.Request], httpx.Response] | None = None,
        digest_llm_handler: Callable[[httpx.Request], httpx.Response] | None = None,
        oidc_handler: Callable[[httpx.Request], httpx.Response] | None = None,
        **setting_overrides: Any,
    ):
        cfg = make_settings(tmp_path, **setting_overrides)
        jev_client = (
            httpx.AsyncClient(transport=httpx.MockTransport(jev_handler))
            if jev_handler is not None
            else None
        )
        media_client = (
            httpx.AsyncClient(transport=httpx.MockTransport(media_handler))
            if media_handler is not None
            else None
        )
        digest_llm_client = (
            httpx.AsyncClient(transport=httpx.MockTransport(digest_llm_handler))
            if digest_llm_handler is not None
            else None
        )
        oidc_client = (
            httpx.AsyncClient(transport=httpx.MockTransport(oidc_handler))
            if oidc_handler is not None
            else None
        )
        return create_app(
            cfg,
            jev_http_client=jev_client,
            media_http_client=media_client,
            digest_llm_http_client=digest_llm_client,
            oidc_http_client=oidc_client,
        )

    return _build


@pytest.fixture()
def client_and_app(app_factory):
    app = app_factory()
    with TestClient(app) as client:
        yield client, app


def setup_admin(client: TestClient, username: str = "admin", password: str = "supersecret123") -> dict[str, Any]:
    resp = client.post(
        "/api/auth/setup",
        json={"username": username, "password": password, "display_name": "Alex"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["user"]


def dump_cli_envelope(data: Any, next_cursor: str | None = None) -> str:
    payload: dict[str, Any] = {"ok": True, "schema_version": "1", "data": data}
    if next_cursor:
        payload["pagination"] = {"nextCursor": next_cursor}
    return json.dumps(payload)
