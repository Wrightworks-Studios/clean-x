"""Tests for twitter-cli JSON parsing, read-only guardrails, and zero-cost local filters."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.filtering import evaluate_local_filters
from app.twitter_service import normalize_tweet, normalize_x_credentials, parse_twitter_cli_json
from conftest import dump_cli_envelope, make_sample_tweet, setup_admin


def test_parse_twitter_cli_envelope_and_fields():
    raw_tweet = make_sample_tweet(
        "1900123456",
        "Big launch today! Check https://example.com/release",
        handle="techfounder",
        name="Tech Founder",
        lang="en",
        created_iso="2026-12-24T18:00:00Z",
        urls=["https://example.com/release"],
        quoted_tweet={
            "id": "1899999",
            "text": "Teaser for #AvengersDoomsday drops tomorrow!",
            "author": {"screenName": "marvelnews", "name": "Marvel News"},
            "possiblySensitive": False,
        },
    )
    stdout = dump_cli_envelope([raw_tweet], next_cursor="CURSOR_PAGE_2")
    parsed = parse_twitter_cli_json(stdout)
    assert parsed["pagination"]["nextCursor"] == "CURSOR_PAGE_2"
    assert len(parsed["data"]) == 1

    norm = normalize_tweet(parsed["data"][0])
    assert norm["id"] == "1900123456"
    assert norm["author"]["screenName"] == "techfounder"
    assert norm["quotedTweet"]["author"]["screenName"] == "marvelnews"
    assert norm["createdAtISO"] == "2026-12-24T18:00:00Z"


def test_cookie_header_parsing_and_normalization():
    creds = normalize_x_credentials(
        auth_token=None,
        ct0=None,
        cookie_string='Cookie: guest_id=v1%3A123; auth_token="tok_abc"; ct0=csrf_xyz; twid=u%3D1',
    )
    assert creds["auth_token"] == "tok_abc"
    assert creds["ct0"] == "csrf_xyz"
    assert "guest_id=v1%3A123" in creds["cookie_string"]


@pytest.mark.asyncio
async def test_readonly_cli_guardrail_blocks_writes(app_factory):
    app = app_factory()
    user = {"id": "u1", "x_cookies_enc": app.state.crypto.encrypt_json({"auth_token": "a", "ct0": "b"})}
    with pytest.raises(HTTPException) as exc:
        await app.state.twitter._run_cli(user, ["like", "123456"])
    assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as exc2:
        await app.state.twitter._run_cli(user, ["post", "hello"])
    assert exc2.value.status_code == 403


def test_zero_cost_local_filters_promoted_lang_handles_keywords(app_factory):
    app = app_factory()
    client = TestClient(app)
    user = setup_admin(client)

    # Configure local filters
    upd = client.patch(
        "/api/settings",
        json={
            "filter_promoted": True,
            "excluded_langs": ["es", "pt"],
            "muted_handles": ["@spammer"],
            "muted_keywords": ["airdrop"],
        },
    )
    assert upd.status_code == 200
    user_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (user["id"],))

    promoted = make_sample_tweet("1", "Buy our mattress", is_promoted=True)
    spanish = make_sample_tweet("2", "Hola mundo esto es español", lang="es")
    muted_user = make_sample_tweet("3", "Normal text", handle="Spammer")
    muted_kw = make_sample_tweet("4", "Claim your free AIRDROP right now!")
    clean = make_sample_tweet("5", "New SQLite WAL benchmark results", lang="en")

    assert any(r["kind"] == "promoted" for r in evaluate_local_filters(promoted, user_row))
    assert any(r["kind"] == "lang" and "es" in r["label"] for r in evaluate_local_filters(spanish, user_row))
    assert any(r["kind"] == "muted_handle" for r in evaluate_local_filters(muted_user, user_row))
    assert any(r["kind"] == "muted_keyword" for r in evaluate_local_filters(muted_kw, user_row))
    assert evaluate_local_filters(clean, user_row) == []
