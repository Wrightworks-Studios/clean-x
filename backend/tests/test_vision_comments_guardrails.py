"""Tests for per-filter Jev Vision, thread comment filtering, author-origin framing, and strict cost guardrails."""

from __future__ import annotations

import asyncio
import email
import json
import sqlite3
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.db import MIGRATIONS, Database, utc_now_iso
from app.filtering import (
    MAX_BACKFILL_TEXT_TWEETS,
    MAX_BACKFILL_VISION_TWEETS,
    PRESET_BY_KEY,
    build_noul_question,
    compute_filter_rule_hash,
)
from app.jev_client import (
    DANGER_ZONE_IMAGES_HEADER,
    MAX_QUOTED_TEXT_CHARS,
    MAX_TWEET_TEXT_CHARS,
    build_tweet_state,
)
from app.media_utils import (
    MAX_IMAGE_DIM,
    MAX_MEDIA_FILE_BYTES,
    MAX_VIDEO_THUMBNAILS_PER_TWEET,
    MAX_VISION_IMAGES_PER_TWEET,
    MIN_IMAGE_DIM,
    extract_tweet_media_candidates,
    prepare_image_bytes,
)
from conftest import make_sample_tweet, setup_admin


def _make_png_bytes(width: int = 400, height: int = 320, color: tuple[int, int, int] = (30, 120, 220)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _parse_multipart_request(request: httpx.Request) -> list[dict[str, Any]]:
    """Parse an outgoing multipart/form-data httpx.Request into ordered part descriptors."""
    ct = request.headers.get("content-type", "")
    assert ct.lower().startswith("multipart/form-data"), f"Expected multipart/form-data, got {ct!r}"
    raw_msg = f"Content-Type: {ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + request.content
    msg = email.message_from_bytes(raw_msg)
    parts: list[dict[str, Any]] = []
    for part in msg.get_payload():
        parts.append(
            {
                "name": part.get_param("name", header="content-disposition"),
                "filename": part.get_filename(),
                "content_type": part.get_content_type(),
                "payload": part.get_payload(decode=True),
            }
        )
    return parts


def test_v1_to_v2_sqlite_migration_preserves_existing_data(tmp_path: Path):
    """Existing v1 SQLite databases cleanly migrate to v2 with include_media, filter_comments, infinite_scroll."""
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    conn.executescript(MIGRATIONS[0][1])
    now = utc_now_iso()
    conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (1, ?)", (now,))
    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, is_active, created_at, updated_at)
        VALUES ('u1', 'alex', 'Alex', 'admin', 1, ?, ?)
        """,
        (now, now),
    )
    conn.execute(
        """
        INSERT INTO user_filters (id, user_id, name, prompt, rule_hash, created_at, updated_at)
        VALUES ('f1', 'u1', 'Legacy Rule', 'Is this rage bait?', 'legacy_hash_1', ?, ?)
        """,
        (now, now),
    )
    conn.commit()
    conn.close()

    # Initializing Database runs migrations 2..8 automatically
    db = Database(db_path)
    versions = [r["version"] for r in db.fetch_all("SELECT version FROM schema_migrations ORDER BY version")]
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9]

    user_row = db.fetch_one("SELECT * FROM users WHERE id = 'u1'")
    assert user_row is not None
    assert user_row["filter_comments"] == 1
    assert user_row["infinite_scroll"] == 1
    assert user_row["digest_llm_api_key_enc"] is None
    assert user_row["digest_llm_reasoning_effort"] == "default"

    # Verify new digest & per-user tweet visibility tables exist
    assert db.fetch_all("SELECT * FROM user_digest_settings") == []
    assert db.fetch_all("SELECT * FROM digest_profiles") == []
    assert db.fetch_all("SELECT * FROM user_digests") == []
    assert db.fetch_all("SELECT * FROM user_seen_tweets") == []

    flt_row = db.fetch_one("SELECT * FROM user_filters WHERE id = 'f1'")
    assert flt_row is not None
    assert flt_row["include_media"] == 0
    assert flt_row["rule_hash"] == "legacy_hash_1"


def test_author_origin_noul_framing_and_india_preset():
    """Noul questions explicitly direct Jev to evaluate author.name, author.handle, tweet.text, lang, quoted_tweet."""
    q_text = build_noul_question(prompt="Is this from an account in Brazil?")
    instr = q_text["instructions"]
    for field in ("`author.name`", "`author.handle`", "`tweet.text`", "`tweet.lang`", "`quoted_tweet`"):
        assert field in instr
    assert "`media`" not in instr

    q_vision = build_noul_question(prompt="Does this meme mock tech?", include_media=True)
    v_instr = q_vision["instructions"]
    assert "`media`" in v_instr
    assert "`author.handle`" in v_instr

    # include_media=True produces a distinct rule_hash so vision and text-only scores never collide
    h_text = compute_filter_rule_hash(prompt="Same rule", include_media=False)
    h_vision = compute_filter_rule_hash(prompt="Same rule", include_media=True)
    assert h_text != h_vision

    # Posts from India preset captures both topic AND author handle/display name origin while staying calibrated
    india = PRESET_BY_KEY["india_posts"]
    assert "author.handle" in india["prompt"]
    assert "author.name" in india["prompt"]
    assert "username" in india["description"].lower()
    assert any("non-indian" in ex.lower() for ex in india["exclusions"])


def test_long_text_truncation_in_jev_state():
    """Long posts and quoted tweets are truncated before sending to Jev to prevent token blowups."""
    long_text = "A" * 4000
    long_quoted = "B" * 2000
    tweet = make_sample_tweet(
        "t_long",
        long_text,
        quoted_tweet={
            "id": "q_long",
            "text": long_quoted,
            "author": {"screenName": "essayist", "name": "Essayist"},
        },
    )
    state = build_tweet_state(tweet)
    assert len(state["tweet"]["text"]) <= MAX_TWEET_TEXT_CHARS
    assert state["tweet"]["text"].endswith("…")
    assert len(state["quoted_tweet"]["text"]) <= MAX_QUOTED_TEXT_CHARS
    assert state["quoted_tweet"]["text"].endswith("…")


def test_media_extraction_caps_and_image_preparation():
    """Vision media extraction caps at 2 thumbnails (<=1 video poster), uses name=small, and prepares valid JPEGs."""
    tweet = make_sample_tweet(
        "t_media",
        "Check these photos and videos",
        media=[
            {"type": "photo", "url": "https://pbs.twimg.com/media/PhotoOne.jpg", "altText": "Chart A"},
            {
                "type": "video",
                "url": "https://video.twimg.com/amplify_video/1/vid/1080x1080/clip.mp4?tag=29",
                "posterUrl": "https://pbs.twimg.com/amplify_video_thumb/1/img/poster1.jpg",
            },
            {
                "type": "video",
                "url": "https://video.twimg.com/amplify_video/2/vid/clip2.mp4",
                "posterUrl": "https://pbs.twimg.com/amplify_video_thumb/2/img/poster2.jpg",
            },
            {"type": "photo", "url": "https://pbs.twimg.com/media/PhotoTwo.png"},
        ],
    )
    candidates = extract_tweet_media_candidates(tweet)
    assert len(candidates) == MAX_VISION_IMAGES_PER_TWEET == 2
    assert candidates[0].url == "https://pbs.twimg.com/media/PhotoOne?format=jpg&name=small"
    assert candidates[0].fallback_url == "https://pbs.twimg.com/media/PhotoOne.jpg"
    assert candidates[1].media_type == "video_thumbnail"
    assert candidates[1].url == "https://pbs.twimg.com/amplify_video_thumb/1/img/poster1.jpg"
    assert not any("video.twimg.com" in c.url or c.url.endswith(".mp4") for c in candidates)

    # Video-only tweet with 2 videos still caps at 1 video thumbnail
    two_videos = make_sample_tweet(
        "t_vids",
        "Two videos",
        media=[
            {"type": "video", "url": "https://video.twimg.com/a.mp4", "posterUrl": "https://pbs.twimg.com/thumb/a.jpg"},
            {"type": "animated_gif", "url": "https://video.twimg.com/b.mp4", "posterUrl": "https://pbs.twimg.com/thumb/b.jpg"},
        ],
    )
    vid_cands = extract_tweet_media_candidates(two_videos)
    assert len(vid_cands) == MAX_VIDEO_THUMBNAILS_PER_TWEET == 1

    # Undersized image (100x100) is scaled up to >= 280x280 baseline JPEG
    tiny_prepared = prepare_image_bytes(_make_png_bytes(100, 100))
    assert tiny_prepared is not None
    data, ct, ext = tiny_prepared
    assert ct == "image/jpeg" and ext == "jpg"
    with Image.open(BytesIO(data)) as im:
        assert MIN_IMAGE_DIM <= im.width <= MAX_IMAGE_DIM
        assert MIN_IMAGE_DIM <= im.height <= MAX_IMAGE_DIM

    # Oversized image (2400x1600) is shrunk to compact <= 680px while staying >= 280px
    huge_prepared = prepare_image_bytes(_make_png_bytes(2400, 1600))
    assert huge_prepared is not None
    with Image.open(BytesIO(huge_prepared[0])) as im:
        assert MIN_IMAGE_DIM <= im.width <= MAX_IMAGE_DIM
        assert MIN_IMAGE_DIM <= im.height <= MAX_IMAGE_DIM

    # Corrupt bytes and > 4 MiB files are rejected cleanly
    assert prepare_image_bytes(b"not-an-image") is None
    assert prepare_image_bytes(b"\x00" * (MAX_MEDIA_FILE_BYTES + 10)) is None


@pytest.mark.asyncio
async def test_jev_vision_multipart_splitting_fallback_and_bounded_backfill(app_factory):
    """Verify text vs Vision batch splitting, exact multipart Danger-Zone payload, fallbacks, and bounded backfill."""
    jev_requests: list[dict[str, Any]] = []
    media_png = _make_png_bytes(500, 360)

    def media_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "broken404" in url:
            return httpx.Response(404, text="not found")
        if "rejectme" in url:
            return httpx.Response(200, content=media_png, headers={"Content-Type": "image/png"})
        return httpx.Response(200, content=media_png, headers={"Content-Type": "image/png"})

    def jev_handler(request: httpx.Request) -> httpx.Response:
        ct = request.headers.get("content-type", "")
        has_vision_hdr = request.headers.get(DANGER_ZONE_IMAGES_HEADER) == "true"
        if ct.startswith("multipart/form-data"):
            parts = _parse_multipart_request(request)
            assert has_vision_hdr, "Multipart image request must send TypeSafe-Danger-Zone-Images: true"
            assert parts[0]["name"] == "request"
            assert parts[0]["content_type"] == "application/json"
            body = json.loads(parts[0]["payload"].decode("utf-8"))
            jev_requests.append({"multipart": True, "vision_header": has_vision_hdr, "body": body, "parts": parts})

            # Simulate TypeSafe rejecting an image on tweet containing "trigger_400_fallback"
            if "trigger_400_fallback" in body["state"]["tweet"]["text"]:
                return httpx.Response(400, json={"error": "image rejected"})

            # Validate TypeSafe asset reference contract
            assets = body["assets"]
            state_media = body["state"]["media"]
            assert len(assets) == len(parts) - 1 == len(state_media)
            for idx, entry in enumerate(state_media):
                ref = entry["image"]
                assert ref in assets
                assert assets[ref]["type"] == "image"
                part_name = assets[ref]["part"]
                assert parts[idx + 1]["name"] == part_name
                assert parts[idx + 1]["content_type"] == "image/jpeg"

            answers = {q_id: {"type": "noul", "noul": 0.93} for q_id in body["questions"]}
            return httpx.Response(
                200,
                json={"model": "jev-1.16.0", "answers": answers, "usage": {"input_tokens": 600, "output_tokens": 12}},
            )

        assert not has_vision_hdr, "Text-only request must NOT send TypeSafe-Danger-Zone-Images header"
        body = json.loads(request.content.decode("utf-8"))
        jev_requests.append({"multipart": False, "vision_header": has_vision_hdr, "body": body})
        answers = {}
        for q_id, q_def in body["questions"].items():
            if q_def["type"] == "noul":
                answers[q_id] = {"type": "noul", "noul": 0.22}
            elif q_def["type"] == "choice":
                answers[q_id] = {"type": "choice", "choice": "tech", "confidence": 0.9, "probabilities": {"tech": 0.9}}
            elif q_def["type"] == "score":
                answers[q_id] = {"type": "score", "score": 2.0, "confidence": 0.8, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}}
        return httpx.Response(
            200,
            json={"model": "jev-1.16.0", "answers": answers, "usage": {"input_tokens": 180, "output_tokens": 10}},
        )

    app = app_factory(
        jev_handler=jev_handler,
        media_handler=media_handler,
        typesafe_api_key="ts_vision_key",
        typesafe_model="jev-latest",
    )
    client = TestClient(app)
    user = setup_admin(client)

    # Create 1 text-only filter and 1 vision-enabled filter via API
    r_text = client.post(
        "/api/filters",
        json={"name": "Rage Bait", "prompt": "Is this rage bait?", "include_media": False},
    )
    assert r_text.status_code == 201
    assert r_text.json()["filter"]["include_media"] is False

    r_vis = client.post(
        "/api/filters",
        json={"name": "Meme Screenshots", "prompt": "Is this an outrage screenshot meme?", "include_media": True},
    )
    assert r_vis.status_code == 201
    vis_filter = r_vis.json()["filter"]
    assert vis_filter["include_media"] is True

    # Tweets: 1 text-only, 1 photo+video, 1 broken 404 image, 1 TypeSafe-400-rejected image
    t_no_media = make_sample_tweet("t_plain", "Pure text engineering update")
    t_with_media = make_sample_tweet(
        "t_pic",
        "Look at this screenshot",
        media=[
            {"type": "photo", "url": "https://pbs.twimg.com/media/GoodPic.jpg"},
            {
                "type": "video",
                "url": "https://video.twimg.com/vid/clip.mp4",
                "posterUrl": "https://pbs.twimg.com/amplify_video_thumb/1/img/poster.jpg",
            },
        ],
    )
    t_broken = make_sample_tweet(
        "t_404",
        "Image returns 404",
        media=[{"type": "photo", "url": "https://pbs.twimg.com/media/broken404.jpg"}],
    )
    t_reject = make_sample_tweet(
        "t_reject",
        "trigger_400_fallback on vision",
        media=[{"type": "photo", "url": "https://pbs.twimg.com/media/rejectme.jpg"}],
    )

    app.state.twitter.cache_tweets(user["id"], "for-you", [t_no_media, t_with_media, t_broken, t_reject])
    user_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (user["id"],))
    summary = await app.state.filter_engine.score_tweets_for_user(
        user_row,
        [t_no_media, t_with_media, t_broken, t_reject],
        include_digest=True,
        skip_local_filtered=False,
    )
    assert summary.scored_via_api == 4
    assert summary.failed == 0
    assert summary.vision_calls == 1  # only t_with_media succeeded via vision
    assert summary.vision_fallbacks == 2  # t_broken (404 fetch) + t_reject (HTTP 400 from TypeSafe)

    # Plain text tweet got ONE text-only call (no vision header, 2 filter questions; 0 digest questions with 0 profiles!)
    plain_calls = [r for r in jev_requests if r["body"]["state"]["tweet"]["text"] == "Pure text engineering update"]
    assert len(plain_calls) == 1
    assert plain_calls[0]["multipart"] is False
    assert len(plain_calls[0]["body"]["questions"]) == 2  # 2 filters only (0 digest profiles)

    # Media tweet got SPLIT: 1 text-only call (text filter only) + 1 multipart Vision call (vision filter only)
    pic_calls = [r for r in jev_requests if r["body"]["state"]["tweet"]["text"] == "Look at this screenshot"]
    assert len(pic_calls) == 2
    pic_text_call = next(r for r in pic_calls if not r["multipart"])
    pic_vis_call = next(r for r in pic_calls if r["multipart"])
    assert len(pic_text_call["body"]["questions"]) == 1  # text filter only (0 digest profiles)
    assert len(pic_vis_call["body"]["questions"]) == 1  # vision filter only
    assert len(pic_vis_call["parts"]) == 3  # request + 2 image thumbnails

    # Verify Vision score (0.93) stored on t_pic and fallback text score (0.22) stored on t_404 & t_reject
    feed_resp = client.get("/api/twitter/feed/for-you").json()
    by_id = {t["id"]: t for t in feed_resp["tweets"]}
    assert by_id["t_pic"]["scores"]["filters"][vis_filter["id"]] == 0.93
    assert by_id["t_404"]["scores"]["filters"][vis_filter["id"]] == 0.22
    assert by_id["t_reject"]["scores"]["filters"][vis_filter["id"]] == 0.22

    # Test bounded backfill: seed 70 cached tweets (40 with media, 30 text-only)
    many_tweets = [
        make_sample_tweet(
            f"m_{i}",
            f"Post number {i}",
            media=([{"type": "photo", "url": f"https://pbs.twimg.com/media/pic_{i}.jpg"}] if i < 40 else []),
        )
        for i in range(70)
    ]
    app.state.twitter.cache_tweets(user["id"], "for-you", many_tweets)

    # Creating a brand new text filter bounds backfill to at most MAX_BACKFILL_TEXT_TWEETS (50)
    r_new_txt = client.post("/api/filters", json={"name": "New Text Rule", "prompt": "Is this about sports?"})
    assert r_new_txt.status_code == 201
    assert r_new_txt.json()["backfill_job"]["total"] <= MAX_BACKFILL_TEXT_TWEETS
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)

    # Toggling Vision ON for an existing text filter bounds Vision backfill to at most MAX_BACKFILL_VISION_TWEETS (25) media tweets
    r_toggle_on = client.patch(
        f"/api/filters/{r_new_txt.json()['filter']['id']}",
        json={"include_media": True},
    )
    assert r_toggle_on.status_code == 200
    assert r_toggle_on.json()["filter"]["include_media"] is True
    assert r_toggle_on.json()["filter"]["rule_hash"] != r_new_txt.json()["filter"]["rule_hash"]
    vision_job = r_toggle_on.json()["backfill_job"]
    assert vision_job is not None
    assert vision_job["include_media"] is True
    assert vision_job["total"] <= MAX_BACKFILL_VISION_TWEETS
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)


@pytest.mark.asyncio
async def test_thread_comment_filtering_caps_cache_and_toggle(app_factory, monkeypatch):
    """Thread endpoint keeps focal visible, caps auto-scored replies to 20, skips local-filtered, caches, and respects toggle."""
    jev_scored_texts: list[str] = []

    def jev_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        text = body["state"]["tweet"]["text"]
        jev_scored_texts.append(text)
        prob = 0.91 if "toxic" in text.lower() else 0.08
        answers = {q_id: {"type": "noul", "noul": prob} for q_id in body["questions"]}
        return httpx.Response(
            200,
            json={"model": "jev-1.16.0", "answers": answers, "usage": {"input_tokens": 110, "output_tokens": 6}},
        )

    app = app_factory(jev_handler=jev_handler, typesafe_api_key="ts_thread_key", typesafe_model="jev-latest")
    client = TestClient(app)
    user = setup_admin(client)
    client.patch("/api/settings", json={"excluded_langs": ["es"], "filter_promoted": True})

    # Add active filter
    rf = client.post("/api/filters", json={"name": "Toxic Replies", "prompt": "Is this a toxic reply?"})
    assert rf.status_code == 201
    flt_id = rf.json()["filter"]["id"]

    # Build a thread: focal tweet (toxic itself!) + 26 replies (1 promoted, 1 Spanish, 24 normal/toxic)
    focal = make_sample_tweet("9000", "Focal post with toxic word that user opened")
    replies = [
        make_sample_tweet("9001", "Promoted ad reply", is_promoted=True),
        make_sample_tweet("9002", "Respuesta en español", lang="es"),
    ] + [
        make_sample_tweet(f"90{i:02d}", "Very toxic reply!" if i % 2 == 0 else f"Helpful reply #{i}")
        for i in range(3, 27)
    ]
    thread_tweets = [focal, *replies]

    async def fake_fetch_thread(_user, tweet_id, *, max_replies=25, cursor=None):
        app.state.twitter._upsert_standalone_tweets(thread_tweets)
        return thread_tweets, "NEXT_REPLY_CURSOR"

    monkeypatch.setattr(app.state.twitter, "fetch_thread", fake_fetch_thread)

    resp = client.get("/api/twitter/tweet/9000")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    # Wait for background SSE scoring of replies 7..20
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)

    assert data["focal_tweet_id"] == "9000"
    assert data["filter_comments"] is True
    assert data["tweets"][0]["id"] == "9000"  # Focal tweet always present at top

    # Strictly bounded: only first 20 replies considered, minus 2 local-filtered (promoted + es) = 18 Jev calls max!
    assert len(jev_scored_texts) == 18
    assert not any("Promoted ad reply" in t or "Respuesta en español" in t for t in jev_scored_texts)

    # Overflow replies (21..26 -> 6 replies) deferred to manual action rather than auto-scored
    assert data["reply_scoring"]["deferred_manual"] == 6
    assert len(data["reply_scoring"]["deferred_reply_ids"]) == 6

    # Re-opening the same thread hits shared SQLite cache -> ZERO new Jev calls for the first 20 replies!
    calls_before = len(jev_scored_texts)
    resp2 = client.get("/api/twitter/tweet/9000")
    assert resp2.status_code == 200
    assert len(jev_scored_texts) == calls_before
    t_by_id = {t["id"]: t for t in resp2.json()["tweets"]}
    assert t_by_id["9004"]["scores"]["filters"][flt_id] == 0.91
    assert any(m["filterId"] == flt_id for m in t_by_id["9004"]["matches"])
    assert any(m["kind"] == "promoted" for m in t_by_id["9001"]["matches"])
    assert any(m["kind"] == "lang" for m in t_by_id["9002"]["matches"])

    # Manual score-replies endpoint scores the 6 deferred overflow replies cleanly
    score_more = client.post(
        "/api/twitter/tweet/9000/score-replies",
        json={"tweet_ids": data["reply_scoring"]["deferred_reply_ids"]},
    )
    assert score_more.status_code == 200
    assert len(jev_scored_texts) == calls_before + 6

    # Toggle filter_comments OFF and infinite_scroll OFF -> persisted in settings, zero Jev calls on a new thread
    upd = client.patch("/api/settings", json={"filter_comments": False, "infinite_scroll": False})
    assert upd.status_code == 200
    assert upd.json()["user"]["filter_comments"] is False
    assert upd.json()["user"]["infinite_scroll"] is False

    new_thread = [make_sample_tweet("9500", "Another focal"), make_sample_tweet("9501", "Another toxic reply")]

    async def fake_fetch_thread2(_user, tweet_id, *, max_replies=25, cursor=None):
        app.state.twitter._upsert_standalone_tweets(new_thread)
        return new_thread, None

    monkeypatch.setattr(app.state.twitter, "fetch_thread", fake_fetch_thread2)
    calls_before_off = len(jev_scored_texts)
    resp_off = client.get("/api/twitter/tweet/9500")
    assert resp_off.status_code == 200
    assert resp_off.json()["filter_comments"] is False
    assert len(jev_scored_texts) == calls_before_off


def test_paginated_feed_refresh_caps_batch_size(app_factory, monkeypatch):
    """Cursor-paginated feed loads strictly cap batch size to 25 tweets per page."""
    captured_args: list[list[str]] = []

    app = app_factory()
    client = TestClient(app)
    setup_admin(client)
    client.put("/api/twitter/credentials", json={"auth_token": "tok", "ct0": "csrf"})

    async def fake_run_cli(_user, args, timeout=45.0):
        captured_args.append(list(args))
        return {"data": [make_sample_tweet("p1", "Paginated tweet")], "pagination": {"nextCursor": "CUR_3"}}

    monkeypatch.setattr(app.state.twitter, "_run_cli", fake_run_cli)

    res = client.post(
        "/api/twitter/feed/for-you/refresh",
        json={"count": 100, "cursor": "CUR_2", "force": True},
    )
    assert res.status_code == 200
    assert len(captured_args) == 1
    args = captured_args[0]
    n_idx = args.index("-n")
    assert int(args[n_idx + 1]) == 25
    assert "--cursor=CUR_2" in args
