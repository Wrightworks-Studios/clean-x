"""Tests for dynamic profile-driven digest API endpoint, ranking, filtering, and theme clustering."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.filtering import DIGEST_SIGNAL_HASH
from conftest import make_sample_tweet, setup_admin


def _seed_score(db, tweet_id: str, rule_hash: str, q_type: str, **kwargs):
    raw = {"type": q_type}
    if q_type == "noul":
        raw["noul"] = kwargs["probability"]
    elif q_type == "score":
        raw["score"] = kwargs["score_value"]
        raw["confidence"] = kwargs.get("confidence", 0.85)
        raw["legend"] = {"0": "0", "1": "1", "2": "2", "3": "3"}
        raw["probabilities"] = {"3": 0.8, "2": 0.2}

    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO jev_scores (
                tweet_id, rule_hash, requested_model, resolved_model,
                question_type, probability, score_value, choice_value,
                confidence, raw_answer_json, created_at
            ) VALUES (?, ?, 'jev-latest', 'jev-1.16.0', ?, ?, ?, ?, ?, ?, '2026-12-24T19:00:00Z')
            """,
            (
                tweet_id,
                rule_hash,
                q_type,
                kwargs.get("probability"),
                kwargs.get("score_value"),
                kwargs.get("choice_value"),
                kwargs.get("confidence"),
                json.dumps(raw),
            ),
        )


def test_digest_groups_ranks_excludes_filtered_and_detects_themes(app_factory):
    app = app_factory()
    client = TestClient(app)
    user = setup_admin(client)

    # User creates a rage-bait filter and enables 3 optional starter digest presets
    flt = client.post(
        "/api/filters",
        json={"name": "Rage Bait", "prompt": "Is this rage bait?", "threshold": 0.65},
    ).json()["filter"]

    ai_prof = client.post("/api/digest/presets/ai_ml").json()["profile"]
    tech_prof = client.post("/api/digest/presets/tech_engineering").json()["profile"]
    mkt_prof = client.post("/api/digest/presets/markets_investing").json()["profile"]

    # Seed tweets across AI, Tech, Markets + one filtered rage-bait AI tweet + one low-signal tweet
    tweets = [
        make_sample_tweet("d1", "OpenAI ships #DeepModel with 2x faster reasoning", handle="researcher1", likes=5000, retweets=800, bookmarks=1200),
        make_sample_tweet("d2", "Benchmarking #DeepModel on coding tasks — impressive results", handle="engineer2", likes=900, retweets=120, bookmarks=300),
        make_sample_tweet("d3", "Rust 2.0 compiler cuts incremental build times by 60%", handle="rustlang", likes=2200, retweets=400),
        make_sample_tweet("d4", "Fed signals 25bps rate cut as core PCE cools to 2.1%", handle="macrodesk", likes=3100, retweets=600),
        make_sample_tweet("d5", "These idiots at #DeepModel are ruining everything!!", handle="outragebot", likes=8000),
        make_sample_tweet("d6", "lol AI memes", handle="memer", likes=100),
    ]
    app.state.twitter.cache_tweets(user["id"], "for-you", tweets[:4])
    app.state.twitter.cache_tweets(user["id"], "following", tweets[4:])

    db = app.state.db
    # Seed dynamic digest Noul + shared signal scores
    _seed_score(db, "d1", ai_prof["digest_rule_hash"], "noul", probability=0.95)
    _seed_score(db, "d1", DIGEST_SIGNAL_HASH, "score", score_value=2.9, probability=0.967)
    _seed_score(db, "d2", ai_prof["digest_rule_hash"], "noul", probability=0.91)
    _seed_score(db, "d2", DIGEST_SIGNAL_HASH, "score", score_value=2.4, probability=0.80)
    _seed_score(db, "d3", tech_prof["digest_rule_hash"], "noul", probability=0.94)
    _seed_score(db, "d3", DIGEST_SIGNAL_HASH, "score", score_value=2.6, probability=0.867)
    _seed_score(db, "d4", mkt_prof["digest_rule_hash"], "noul", probability=0.97)
    _seed_score(db, "d4", DIGEST_SIGNAL_HASH, "score", score_value=2.8, probability=0.933)

    # d5 has high signal & AI match but gets caught by Rage Bait filter (0.93 >= 0.65)
    _seed_score(db, "d5", ai_prof["digest_rule_hash"], "noul", probability=0.88)
    _seed_score(db, "d5", DIGEST_SIGNAL_HASH, "score", score_value=2.5, probability=0.833)
    _seed_score(db, "d5", flt["rule_hash"], "noul", probability=0.93)

    # d6 is low signal (0.4 < 1.5)
    _seed_score(db, "d6", ai_prof["digest_rule_hash"], "noul", probability=0.75)
    _seed_score(db, "d6", DIGEST_SIGNAL_HASH, "score", score_value=0.4, probability=0.133)

    # Access /api/digest via personal Bearer token (simulating x-digest bot)
    token = client.post("/api/auth/tokens", json={"name": "x-digest-bot"}).json()["token"]
    bot_client = TestClient(app)
    resp = bot_client.get(
        "/api/digest?hours=48&min_signal=1.5",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    data = resp.json()

    # Filtered rage-bait tweet d5 and low-signal d6 are excluded
    ai_ids = [t["id"] for t in data["topics"]["AI & Machine Learning"]]
    assert ai_ids == ["d1", "d2"]
    assert [t["id"] for t in data["topics"]["Technology & Engineering"]] == ["d3"]
    assert [t["id"] for t in data["topics"]["Stock Market & Economy"]] == ["d4"]
    assert data["stats"]["excluded_by_filters"] == 1

    # Repeated theme #DeepModel across researcher1 & engineer2 is surfaced!
    theme_labels = [th["label"].lower() for th in data["themes"]]
    assert "#deepmodel" in theme_labels
    dm_theme = next(th for th in data["themes"] if th["label"].lower() == "#deepmodel")
    assert dm_theme["author_count"] == 2
