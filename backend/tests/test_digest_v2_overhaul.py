"""Comprehensive tests for Clean-X Digest v2 Overhaul:
- SQLite v7 -> v8 migration preserving existing users/profiles/digests
- Zero auto-seeded hardcoded AI/Tech digest; optional Starter Digest Preset Library & 1-click creation
- Dynamic per-profile Jev sorting: 0 digest questions with 0 profiles, single-call bundling, 0 duplicate Jev calls
  across household users sharing a preset, bounded <= 60 non-filtered backfill, skipping locally filtered posts
- Scheduled digest runner: IANA timezone evaluation, duplicate-slot guard, 0-new-matching-posts skip, no-key skip, inactive skip
- Editorial briefing synthesis storing collected_count, matched_count, trigger_source, and numbered supporting_tweets
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import MIGRATIONS, Database, utc_now_iso
from app.digest import DIGEST_PRESET_BY_KEY, DIGEST_PRESETS
from app.digest_scheduler import DigestScheduler, compute_due_slot
from app.filtering import (
    DIGEST_SIGNAL_HASH,
    MAX_DIGEST_BACKFILL_TWEETS,
    compute_digest_rule_hash,
)
from conftest import make_sample_tweet, setup_admin


# =============================================================================
# 1. Schema Migration v7 -> v8
# =============================================================================


def test_schema_migration_v7_to_v8_preserves_existing_profiles_and_digests(tmp_path: Path):
    """Upgrading an existing v7 SQLite DB to v8 adds schedule/topic/hash/count columns while preserving all rows."""
    db_path = tmp_path / "legacy_v7.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    for version, sql in MIGRATIONS:
        if version <= 7:
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, "2026-12-24T00:00:00Z"),
            )

    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, created_at, updated_at)
        VALUES ('u-v7', 'patrick', 'Patrick', 'admin', '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z')
        """
    )
    conn.execute(
        """
        INSERT INTO digest_profiles (
            id, user_id, name, custom_instructions, style, window_hours,
            feed_sources, exclude_filtered, max_posts, reasoning_effort, sort_order, created_at, updated_at
        ) VALUES (
            'p-v7', 'u-v7', 'My Saved AI Brief', 'Focus on local AI agents and benchmarks.', 'executive', 24,
            'both', 1, 45, 'medium', 0, '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z'
        )
        """
    )
    conn.execute(
        """
        INSERT INTO user_digests (
            id, user_id, profile_id, profile_name, provider, model, reasoning_effort, prompt_summary,
            markdown, post_count, supporting_tweets_json, created_at
        ) VALUES (
            'd-v7', 'u-v7', 'p-v7', 'My Saved AI Brief', 'deepseek', 'deepseek-flash', 'medium', 'Summary',
            '## Existing Saved Briefing', 15, '[]', '2026-12-24T08:00:00Z'
        )
        """
    )
    conn.commit()
    conn.close()

    # Open Database -> migrates v7 -> v8 cleanly without deleting existing profile or digest!
    db = Database(db_path)
    versions = [r["version"] for r in db.fetch_all("SELECT version FROM schema_migrations ORDER BY version ASC")]
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9]

    prof_row = db.fetch_one("SELECT * FROM digest_profiles WHERE id = 'p-v7'")
    assert prof_row is not None
    assert prof_row["name"] == "My Saved AI Brief"
    assert prof_row["enabled"] == 1
    assert prof_row["schedule_mode"] == "manual"
    assert prof_row["schedule_time"] == "07:30"
    assert prof_row["schedule_second_time"] == "18:00"
    assert prof_row["schedule_timezone"] == "UTC"

    # Reading via list_digest_profiles derives a valid digest_rule_hash from existing saved instructions
    from app.digest import list_digest_profiles

    profiles = list_digest_profiles(db, "u-v7")
    assert len(profiles) == 1
    assert profiles[0]["id"] == "p-v7"
    assert profiles[0]["name"] == "My Saved AI Brief"
    assert profiles[0]["digest_rule_hash"].startswith("digest_noul_")

    dig_row = db.fetch_one("SELECT * FROM user_digests WHERE id = 'd-v7'")
    assert dig_row is not None
    assert dig_row["markdown"] == "## Existing Saved Briefing"
    assert dig_row["collected_count"] == 0
    assert dig_row["matched_count"] == 0
    assert dig_row["trigger_source"] == "manual"


# =============================================================================
# 2. Zero Auto-Seeded Hardcoded Digest + Optional 8-Preset Library
# =============================================================================


def test_new_user_starts_with_zero_digests_and_optional_presets_work(app_factory):
    """New users start with 0 digest profiles; all 8 starter presets are exposed and 1-click creatable."""
    app = app_factory()
    client = TestClient(app)
    setup_admin(client)

    # Brand-new user has 0 profiles
    prof_res = client.get("/api/digest/profiles")
    assert prof_res.status_code == 200
    assert prof_res.json()["profiles"] == []

    latest_res = client.get("/api/digest/latest")
    assert latest_res.status_code == 200
    assert latest_res.json()["profile"] is None
    assert latest_res.json()["profiles"] == []
    assert latest_res.json()["digest"] is None

    # GET /api/digest/presets exposes all 8 expected optional starter presets
    presets_res = client.get("/api/digest/presets")
    assert presets_res.status_code == 200
    presets = presets_res.json()["presets"]
    expected_keys = {
        "ai_ml",
        "tech_engineering",
        "markets_investing",
        "world_news",
        "startups_business",
        "science_space",
        "sports",
        "gaming_entertainment",
    }
    assert {p["preset_key"] for p in presets} == expected_keys
    assert len(DIGEST_PRESETS) == 8
    for p in presets:
        assert p["digest_rule_hash"].startswith("digest_noul_")
        assert len(p["topic_rule"]) > 15

    # Unknown preset returns 404
    assert client.post("/api/digest/presets/nonexistent_topic").status_code == 404

    # 1-click preset creation with timezone validation
    bad_tz = client.post("/api/digest/presets/world_news", json={"schedule_timezone": "Mars/Olympus"})
    assert bad_tz.status_code == 422

    r_world = client.post(
        "/api/digest/presets/world_news",
        json={
            "schedule_mode": "daily",
            "schedule_time": "07:30",
            "schedule_timezone": "America/Denver",
        },
    )
    assert r_world.status_code == 201, r_world.text
    world_prof = r_world.json()["profile"]
    assert r_world.json()["already_existed"] is False
    assert world_prof["preset_key"] == "world_news"
    assert world_prof["name"] == "World News & Geopolitics"
    assert world_prof["schedule_mode"] == "daily"
    assert world_prof["schedule_time"] == "07:30"
    assert world_prof["schedule_timezone"] == "America/Denver"
    assert world_prof["digest_rule_hash"] == DIGEST_PRESET_BY_KEY["world_news"]["digest_rule_hash"]

    # Calling preset endpoint again reuses existing profile instead of duplicating
    r_world_dup = client.post("/api/digest/presets/world_news")
    assert r_world_dup.status_code == 201
    assert r_world_dup.json()["already_existed"] is True
    assert r_world_dup.json()["profile"]["id"] == world_prof["id"]
    assert len(r_world_dup.json()["profiles"]) == 1


# =============================================================================
# 3. Dynamic Per-Profile Jev Sorting & Strict Caching (Zero Unnecessary Spend!)
# =============================================================================


@pytest.mark.asyncio
async def test_dynamic_jev_sorting_zero_spend_when_empty_shared_cache_and_bounded_backfill(app_factory):
    """Verify:
    - 0 digest Jev questions when user has 0 enabled profiles
    - Bundled single-call Jev scoring (filter Nouls + digest profile Nouls + single signal Score; NO hardcoded choice)
    - 0 duplicate Jev calls when a second household user enables the same preset
    - Strictly bounded backfill (<= 60 non-filtered tweets), skipping locally filtered & Jev-filtered posts
    - Disabling a profile stops Jev from scoring its Noul; editing non-topic fields triggers 0 backfill
    """
    jev_calls: list[dict[str, Any]] = []

    def jev_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        jev_calls.append(body)
        text = body["state"]["tweet"]["text"].lower()
        answers: dict[str, Any] = {}
        for q_id, q_def in body["questions"].items():
            assert q_def["type"] != "choice", "Hardcoded Choice topic question must NOT be sent to Jev!"
            if q_def["type"] == "noul":
                instr = str(q_def.get("instructions", "")).lower()
                if "rage bait" in instr:
                    prob = 0.92 if "outrage" in text else 0.04
                elif "geopolitics" in instr or "international" in instr:
                    prob = 0.91 if "treaty" in text or "summit" in text else 0.08
                elif "stock market" in instr or "equities" in instr:
                    prob = 0.89 if "earnings" in text or "fed" in text else 0.07
                else:
                    prob = 0.84 if "homelab" in text else 0.11
                answers[q_id] = {"type": "noul", "noul": prob}
            elif q_def["type"] == "score":
                sig = 2.7 if any(w in text for w in ("treaty", "summit", "earnings", "fed", "homelab")) else 0.8
                answers[q_id] = {
                    "type": "score",
                    "score": sig,
                    "confidence": 0.86,
                    "legend": {"0": "0", "1": "1", "2": "2", "3": "3"},
                }
        return httpx.Response(
            200,
            json={"model": "jev-1.16.0", "answers": answers, "usage": {"input_tokens": 180, "output_tokens": 12}},
        )

    app = app_factory(jev_handler=jev_handler, typesafe_api_key="ts_digest_v2", typesafe_model="jev-latest")
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob = bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    # Alice excludes Spanish locally and creates 1 text filter (Rage Bait) — STILL 0 digest profiles!
    alice_client.patch("/api/settings", json={"excluded_langs": ["es"]})
    alice_client.post("/api/filters", json={"name": "Rage Bait", "prompt": "Is this rage bait?"})

    t_world = make_sample_tweet("w1", "Global diplomatic summit signs landmark trade treaty")
    t_mkt = make_sample_tweet("m1", "Fed holds rates steady as tech earnings beat forecasts")
    t_promo = make_sample_tweet("ad1", "Sponsored summit ad", is_promoted=True)
    t_es = make_sample_tweet("es1", "Cumbre internacional hoy", lang="es")

    app.state.twitter.cache_tweets(alice["id"], "for-you", [t_world, t_mkt, t_promo, t_es])
    app.state.twitter.cache_tweets(bob["id"], "for-you", [t_world, t_mkt])
    alice_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (alice["id"],))
    bob_row = app.state.db.fetch_one("SELECT * FROM users WHERE id = ?", (bob["id"],))

    # 1) User has 0 digest profiles -> 0 digest questions sent! Locally filtered (promo, es) skipped at $0!
    sum0 = await app.state.filter_engine.score_tweets_for_user(
        alice_row, [t_world, t_mkt, t_promo, t_es], include_digest=True, skip_local_filtered=True
    )
    assert sum0.skipped_local == 2
    assert sum0.scored_via_api == 2
    assert len(jev_calls) == 2
    for c in jev_calls:
        assert len(c["questions"]) == 1  # ONLY the Rage Bait filter Noul — zero digest Noul, zero signal!
        assert next(iter(c["questions"].values()))["type"] == "noul"

    # 2) Alice adds World News & Stock Market presets -> bundled scoring on a brand-new tweet sends
    #    1 filter Noul + 2 digest Nouls + 1 shared signal Score in a SINGLE POST /v1/systemone call!
    r_wn = alice_client.post("/api/digest/presets/world_news")
    r_mk = alice_client.post("/api/digest/presets/markets_investing")
    assert r_wn.status_code == 201 and r_mk.status_code == 201
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)

    # Check backfill sent ONLY digest Noul (+ signal if uncached) for w1 & m1, NOT filter Noul!
    calls_before_bundled = len(jev_calls)
    t_fresh = make_sample_tweet("fresh_1", "G7 summit reacts to Fed rate guidance")
    app.state.twitter.cache_tweets(alice["id"], "for-you", [t_fresh])
    app.state.twitter.cache_tweets(bob["id"], "for-you", [t_fresh])

    sum_bundled = await app.state.filter_engine.score_tweets_for_user(
        alice_row, [t_fresh], include_digest=True, skip_local_filtered=True
    )
    assert sum_bundled.scored_via_api == 1
    assert len(jev_calls) == calls_before_bundled + 1
    bundled_q = jev_calls[-1]["questions"]
    assert len(bundled_q) == 4  # 1 filter Noul + 2 digest Nouls + 1 signal Score in ONE call!
    assert sorted(q["type"] for q in bundled_q.values()) == ["noul", "noul", "noul", "score"]

    # Re-scoring same tweet for Alice -> 100% cache hit, 0 Jev calls!
    calls_before_repeat = len(jev_calls)
    sum_repeat = await app.state.filter_engine.score_tweets_for_user(
        alice_row, [t_fresh], include_digest=True, skip_local_filtered=True
    )
    assert sum_repeat.scored_via_api == 0
    assert sum_repeat.cache_hits == 4
    assert len(jev_calls) == calls_before_repeat

    # 3) SHARED HOUSEHOLD CACHE: Bob adds the exact same World News preset -> 0 new Jev calls!
    calls_before_bob = len(jev_calls)
    bob_wn = bob_client.post("/api/digest/presets/world_news")
    assert bob_wn.status_code == 201
    assert bob_wn.json()["profile"]["digest_rule_hash"] == r_wn.json()["profile"]["digest_rule_hash"]
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)
    assert len(jev_calls) == calls_before_bob  # ZERO Jev calls — 100% shared jev_scores cache hit!

    # Scoring Bob's tweets directly also hits cache with 0 Jev calls
    sum_bob = await app.state.filter_engine.score_tweets_for_user(
        bob_row, [t_world, t_mkt, t_fresh], include_digest=True, skip_local_filtered=True
    )
    assert sum_bob.scored_via_api == 0
    assert sum_bob.cache_hits == 6  # 3 tweets * (world_news Noul + shared signal Score)
    assert len(jev_calls) == calls_before_bob

    # 4) Disabling a profile stops Jev from scoring its Noul, and editing non-topic fields triggers 0 backfill!
    wn_id = r_wn.json()["profile"]["id"]
    patch_sched = alice_client.patch(
        f"/api/digest/profiles/{wn_id}",
        json={"schedule_mode": "daily", "schedule_time": "08:00", "style": "brief"},
    )
    assert patch_sched.status_code == 200
    assert patch_sched.json()["backfill_job"] is None  # Schedule/style change -> 0 backfill!

    alice_client.patch(f"/api/digest/profiles/{wn_id}", json={"enabled": False})
    t_after_disable = make_sample_tweet("after_dis_1", "Another international summit update")
    calls_before_dis = len(jev_calls)
    await app.state.filter_engine.score_tweets_for_user(
        alice_row, [t_after_disable], include_digest=True, skip_local_filtered=True
    )
    assert len(jev_calls) == calls_before_dis + 1
    # Only 3 questions now: 1 filter Noul + 1 remaining enabled digest (Stock Market) + 1 signal Score!
    assert len(jev_calls[-1]["questions"]) == 3

    # 5) Strictly bounded backfill (<= 60 non-filtered feed tweets) when adding a custom digest profile!
    many_tweets = [
        make_sample_tweet(f"bulk_{i}", f"Homelab Docker update #{i}")
        for i in range(85)
    ] + [
        make_sample_tweet("bulk_promo", "Sponsored homelab promo", is_promoted=True),
        make_sample_tweet("bulk_es", "Servidor homelab en español", lang="es"),
    ]
    app.state.twitter.cache_tweets(alice["id"], "for-you", many_tweets)

    calls_before_bulk = len(jev_calls)
    r_custom = alice_client.post(
        "/api/digest/profiles",
        json={
            "name": "Homelab Weekly",
            "topic_rule": "Self-hosted homelab servers, Docker, and NAS builds",
        },
    )
    assert r_custom.status_code == 201
    job = r_custom.json()["backfill_job"]
    assert job is not None
    assert job["total"] == MAX_DIGEST_BACKFILL_TWEETS == 60
    tasks = list(app.state.filter_engine._tasks.values())
    if tasks:
        await asyncio.gather(*tasks)

    bulk_calls = jev_calls[calls_before_bulk:]
    assert len(bulk_calls) <= MAX_DIGEST_BACKFILL_TWEETS
    # Neither the promoted ad nor the excluded-lang tweet was sent to Jev
    sent_texts = [c["state"]["tweet"]["text"] for c in bulk_calls]
    assert not any("Sponsored homelab" in t or "español" in t for t in sent_texts)
    # Every call sent ONLY digest Noul (+ signal if uncached), NEVER the Rage Bait filter!
    for c in bulk_calls:
        for q_def in c["questions"].values():
            assert "rage bait" not in str(q_def.get("instructions", "")).lower()


# =============================================================================
# 4. Scheduled Digest Runner: Timezone, Duplicate-Slot, Zero-New-Posts, No-Key, Inactive Guards
# =============================================================================


@pytest.mark.asyncio
async def test_scheduled_digest_runner_timezone_and_spend_guards(app_factory, monkeypatch):
    """Verify IANA timezone due-slot evaluation, duplicate-slot guard, 0-new-posts skip, no-key skip, and >14d inactive skip."""
    from app import url_safety

    monkeypatch.setattr(url_safety, "resolve_host_ips", lambda hostname, port: ["93.184.216.34"])
    llm_calls: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        llm_calls.append(body)
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [
                    {
                        "message": {
                            "content": "## TL;DR\nMajor global developments broke overnight [1].\n\n## Top Stories & Themes\n### Trade Summit\nLeaders finalized the agreement [1].\n\n## Worth Reading\n- Landmark treaty details [1].",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 300, "completion_tokens": 90},
            },
        )

    # Pure unit test of compute_due_slot across DST/timezone and schedule modes
    # 2026-12-25 14:29 UTC == 07:29 MST (America/Denver, UTC-7) -> NOT due for 07:30 daily!
    assert (
        compute_due_slot(
            schedule_mode="daily",
            schedule_time="07:30",
            schedule_second_time="18:00",
            schedule_timezone="America/Denver",
            now_utc=datetime(2026, 12, 25, 14, 29, tzinfo=timezone.utc),
        )
        is None
    )
    # 2026-12-25 14:30 UTC == 07:30 MST -> DUE!
    due_morning = compute_due_slot(
        schedule_mode="daily",
        schedule_time="07:30",
        schedule_second_time="18:00",
        schedule_timezone="America/Denver",
        now_utc=datetime(2026, 12, 25, 14, 30, tzinfo=timezone.utc),
    )
    assert due_morning == datetime(2026, 12, 25, 14, 30, tzinfo=timezone.utc)
    # Duplicate-slot guard: already ran at 14:31 UTC -> NOT due at 14:35 UTC!
    assert (
        compute_due_slot(
            schedule_mode="daily",
            schedule_time="07:30",
            schedule_second_time="18:00",
            schedule_timezone="America/Denver",
            now_utc=datetime(2026, 12, 25, 14, 35, tzinfo=timezone.utc),
            last_scheduled_run_at="2026-12-25T14:31:00Z",
        )
        is None
    )
    # Twice-daily second slot: 18:00 MST == 01:00 UTC next day -> DUE even after morning run!
    due_evening = compute_due_slot(
        schedule_mode="twice_daily",
        schedule_time="07:30",
        schedule_second_time="18:00",
        schedule_timezone="America/Denver",
        now_utc=datetime(2026, 12, 26, 1, 5, tzinfo=timezone.utc),
        last_scheduled_run_at="2026-12-25T14:31:00Z",
    )
    assert due_evening == datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)
    # Every 6h anchored to 06:00 UTC -> due at 12:05 UTC after 06:01 UTC run
    due_6h = compute_due_slot(
        schedule_mode="every_6h",
        schedule_time="06:00",
        schedule_second_time="18:00",
        schedule_timezone="UTC",
        now_utc=datetime(2026, 12, 25, 12, 5, tzinfo=timezone.utc),
        last_scheduled_run_at="2026-12-25T06:01:00Z",
    )
    assert due_6h == datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)

    # Full DigestScheduler integration test
    app = app_factory(
        digest_llm_handler=llm_handler,
        allow_scheduled_digests=True,
        digest_scheduler_inactive_days=14,
    )
    alice_client = TestClient(app)
    bob_client = TestClient(app)

    alice = setup_admin(alice_client, username="alice", password="Password123!")
    inv = alice_client.post("/api/admin/invites", json={"role": "member"}).json()["invite"]["code"]
    bob = bob_client.post(
        "/api/auth/register",
        json={"invite_code": inv, "username": "bob", "password": "BobPassword123!"},
    ).json()["user"]

    # Both users add World News scheduled twice daily (07:30 & 18:00 America/Denver)
    alice_prof = alice_client.post(
        "/api/digest/presets/world_news",
        json={
            "schedule_mode": "twice_daily",
            "schedule_time": "07:30",
            "schedule_second_time": "18:00",
            "schedule_timezone": "America/Denver",
        },
    ).json()["profile"]
    bob_prof = bob_client.post(
        "/api/digest/presets/world_news",
        json={
            "schedule_mode": "daily",
            "schedule_time": "07:30",
            "schedule_timezone": "America/Denver",
        },
    ).json()["profile"]

    # Seed matching tweet for both users
    t1 = make_sample_tweet("sched_1", "Global climate treaty signed in Geneva", created_iso="2026-12-25T13:00:00Z")
    app.state.twitter.cache_tweets(alice["id"], "for-you", [t1])
    app.state.twitter.cache_tweets(bob["id"], "for-you", [t1])
    app.state.filter_engine._store_scores(
        tweet_id="sched_1",
        requested_model="jev-latest",
        resolved_model="jev-1.16.0",
        key_to_hash={"d": alice_prof["digest_rule_hash"], "s": DIGEST_SIGNAL_HASH},
        answers={
            "d": {"type": "noul", "noul": 0.94},
            "s": {"type": "score", "score": 2.8, "confidence": 0.9, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
        },
    )

    scheduler = DigestScheduler(
        app.state.settings,
        app.state.db,
        app.state.crypto,
        app.state.filter_engine,
        app.state.digest_llm,
        app.state.events,
        startup_delay_seconds=0.0,
    )

    # Guard 1: No AI LLM key configured yet -> skips cleanly with 0 LLM calls!
    morning_due = datetime(2026, 12, 25, 14, 32, tzinfo=timezone.utc)
    res_nokey = await scheduler.run_once(now=morning_due)
    assert res_nokey["skipped_no_key"] == 2
    assert res_nokey["generated"] == 0
    assert len(llm_calls) == 0

    # Reset last_scheduled_run_at so we can test with key configured; also make Bob inactive > 14 days!
    with app.state.db.write() as conn:
        conn.execute("UPDATE digest_profiles SET last_scheduled_run_at = NULL")
        twenty_days_ago = (morning_due - timedelta(days=20)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        conn.execute("UPDATE users SET last_active_at = ? WHERE id = ?", (twenty_days_ago, bob["id"]))
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE user_id = ?", (twenty_days_ago, bob["id"]))
        conn.execute("UPDATE users SET last_active_at = ? WHERE id = ?", ("2026-12-25T12:00:00Z", alice["id"]))

    alice_client.put(
        "/api/admin/digest-llm",
        json={"provider": "deepseek", "api_key": "sk-sched-ds", "model": "deepseek-flash"},
    )

    # Pass at 14:25 UTC (07:25 MST): NOT due yet -> 0 LLM calls
    res_early = await scheduler.run_once(now=datetime(2026, 12, 25, 14, 25, tzinfo=timezone.utc))
    assert res_early["skipped_not_due"] == 2
    assert len(llm_calls) == 0

    # Pass at 14:32 UTC (07:32 MST): Alice generates scheduled briefing; Bob skipped (inactive > 14d)!
    res_run = await scheduler.run_once(now=morning_due)
    assert res_run["generated"] == 1
    assert res_run["skipped_inactive"] == 1
    assert len(llm_calls) == 1

    latest_alice = alice_client.get(f"/api/digest/latest?profile_id={alice_prof['id']}").json()["digest"]
    assert latest_alice is not None
    assert latest_alice["trigger_source"] == "scheduled"
    assert latest_alice["matched_count"] == 1
    assert latest_alice["collected_count"] == 1
    assert latest_alice["supporting_tweets"][0]["citation_index"] == 1
    assert latest_alice["supporting_tweets"][0]["id"] == "sched_1"
    assert latest_alice["supporting_tweets"][0]["url"] == "https://x.com/alice/status/sched_1"

    # Guard 2: Duplicate-slot guard 5 minutes later -> 0 LLM calls!
    res_dup = await scheduler.run_once(now=datetime(2026, 12, 25, 14, 37, tzinfo=timezone.utc))
    assert res_dup["generated"] == 0
    assert res_dup["skipped_not_due"] >= 1
    assert len(llm_calls) == 1

    # Guard 3: Evening slot (18:05 MST = 2026-12-26 01:05 UTC) with ZERO NEW matching posts -> skips cleanly, 0 LLM calls!
    evening_due = datetime(2026, 12, 26, 1, 5, tzinfo=timezone.utc)
    # Keep sched_1 fetched_at older than the morning digest
    with app.state.db.write() as conn:
        conn.execute(
            "UPDATE user_feed_items SET fetched_at = '2026-12-25T13:05:00Z' WHERE user_id = ? AND tweet_id = 'sched_1'",
            (alice["id"],),
        )
    res_no_new = await scheduler.run_once(now=evening_due)
    assert res_no_new["generated"] == 0
    assert res_no_new["skipped_no_new_posts"] == 1
    assert len(llm_calls) == 1  # Still 1 total LLM call — zero wasted tokens!

    # Previous digest preserved untouched, and profile records clean skipped status
    prof_after = alice_client.get("/api/digest/profiles").json()["profiles"][0]
    assert prof_after["last_scheduled_status"] == "skipped_no_new_posts"
    assert alice_client.get(f"/api/digest/latest?profile_id={alice_prof['id']}").json()["digest"]["id"] == latest_alice["id"]


# =============================================================================
# 5. Editorial Briefing Synthesis: Ranking, Counts, Prompt & Numbered Citations
# =============================================================================


def test_editorial_briefing_stores_counts_ranking_and_numbered_citations(app_factory, monkeypatch):
    """Verify editorial briefing prompt (TL;DR, themes, [1] citations), ranking order, collected/matched counts, and citation payloads."""
    from app import url_safety

    monkeypatch.setattr(url_safety, "resolve_host_ips", lambda hostname, port: ["93.184.216.34"])
    seen_calls: list[dict[str, Any]] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_calls.append(body)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [
                    {
                        "message": {
                            "content": (
                                "## TL;DR\nMarkets rallied on cooling inflation and strong chip earnings [1] [2].\n\n"
                                "## Top Stories & Themes\n### Macro & Fed\nCore PCE cooled [1].\n\n"
                                "## Worth Reading\n- Earnings breakdown [2]."
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 500, "completion_tokens": 140},
            },
        )

    app = app_factory(digest_llm_handler=llm_handler)
    client = TestClient(app)
    user = setup_admin(client)

    client.put(
        "/api/admin/digest-llm",
        json={"provider": "deepseek", "api_key": "sk-edit-ds", "model": "deepseek-flash"},
    )
    mkt_prof = client.post("/api/digest/presets/markets_investing").json()["profile"]

    tweets = [
        make_sample_tweet("m_top", "Fed signals easing as core PCE hits 2.1%", handle="macro_wire", name="Macro Wire", likes=4500, retweets=900),
        make_sample_tweet("m_mid", "Semiconductor earnings beat guidance by 18%", handle="chip_desk", name="Chip Desk", likes=1200, retweets=250),
        make_sample_tweet("m_offtopic", "Just had great tacos for lunch!", handle="foodie", name="Foodie", likes=5000),
        make_sample_tweet("m_promo", "Buy our stock picks newsletter!", is_promoted=True),
    ]
    app.state.twitter.cache_tweets(user["id"], "for-you", tweets)

    drh = mkt_prof["digest_rule_hash"]
    # m_top: 0.96 match, 2.9 signal; m_mid: 0.80 match, 2.3 signal; m_offtopic: 0.05 match (below 0.60!)
    app.state.filter_engine._store_scores(
        tweet_id="m_top",
        requested_model="jev-latest",
        resolved_model="jev-1.16.0",
        key_to_hash={"d": drh, "s": DIGEST_SIGNAL_HASH},
        answers={
            "d": {"type": "noul", "noul": 0.96},
            "s": {"type": "score", "score": 2.9, "confidence": 0.92, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
        },
    )
    app.state.filter_engine._store_scores(
        tweet_id="m_mid",
        requested_model="jev-latest",
        resolved_model="jev-1.16.0",
        key_to_hash={"d": drh, "s": DIGEST_SIGNAL_HASH},
        answers={
            "d": {"type": "noul", "noul": 0.80},
            "s": {"type": "score", "score": 2.3, "confidence": 0.85, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
        },
    )
    app.state.filter_engine._store_scores(
        tweet_id="m_offtopic",
        requested_model="jev-latest",
        resolved_model="jev-1.16.0",
        key_to_hash={"d": drh, "s": DIGEST_SIGNAL_HASH},
        answers={
            "d": {"type": "noul", "noul": 0.05},
            "s": {"type": "score", "score": 0.4, "confidence": 0.9, "legend": {"0": "0", "1": "1", "2": "2", "3": "3"}},
        },
    )

    # Check profile posts preview endpoint first
    posts_view = client.get(f"/api/digest/profiles/{mkt_prof['id']}/posts").json()
    assert posts_view["stats"]["collected_count"] == 4
    assert posts_view["stats"]["matched_count"] == 2
    assert posts_view["stats"]["excluded_by_filters"] == 1
    assert [p["id"] for p in posts_view["posts"]] == ["m_top", "m_mid"]

    # Generate editorial briefing
    gen_res = client.post("/api/digest/generate", json={"profile_id": mkt_prof["id"]})
    assert gen_res.status_code == 200, gen_res.text
    dig = gen_res.json()["digest"]
    assert dig["collected_count"] == 4
    assert dig["matched_count"] == 2
    assert dig["post_count"] == 2
    assert dig["trigger_source"] == "manual"
    assert dig["provider"] == "deepseek"
    assert dig["model"] == "deepseek-flash"

    # Supporting tweets stored in rank order with citation_index 1..N, author, url, metrics, digest_prob, signal_score
    sup = dig["supporting_tweets"]
    assert [s["citation_index"] for s in sup] == [1, 2]
    assert [s["id"] for s in sup] == ["m_top", "m_mid"]
    assert sup[0]["author"]["handle"] == "macro_wire"
    assert sup[0]["url"] == "https://x.com/macro_wire/status/m_top"
    assert sup[0]["metrics"]["likes"] == 4500
    assert sup[0]["digest_prob"] == 0.96
    assert sup[0]["signal_score"] == 2.9

    # Editorial system prompt instructs TL;DR, Top Stories & Themes, Worth Reading, and [1] citations
    sys_prompt = seen_calls[0]["messages"][0]["content"]
    user_prompt = seen_calls[0]["messages"][1]["content"]
    assert "TL;DR" in sys_prompt
    assert "Top Stories" in sys_prompt
    assert "Worth Reading" in sys_prompt
    assert "[1]" in sys_prompt
    assert "[1] (id=m_top)" in user_prompt
    assert "[2] (id=m_mid)" in user_prompt
    assert "m_offtopic" not in user_prompt
    assert "m_promo" not in user_prompt
