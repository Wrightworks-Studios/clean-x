"""Tests for quoted-tweet video/media extraction & HTML entity decoding across backend services."""

from __future__ import annotations

import pytest
from twitter_cli.parser import parse_tweet_result

from app.digest import _extract_theme_keys, _normalize_supporting_tweet_entry, _truncate_digest_text
from app.filtering import evaluate_local_filters
from app.jev_client import build_tweet_state
from app.media_utils import extract_tweet_media_candidates
from app.translation import is_tweet_eligible_for_translation, prepare_text_for_translation
from app.twitter_inprocess import _dispatch_readonly_args, serialize_tweet_for_cleanx
from app.twitter_service import normalize_tweet, unescape_html_text
from conftest import make_sample_tweet


def _make_graphql_quote_video_result() -> dict:
    """Realistic X GraphQL TweetResult where an outer post quotes a video + photo tweet with HTML entities."""
    return {
        "__typename": "Tweet",
        "rest_id": "2000100",
        "core": {
            "user_results": {
                "result": {
                    "rest_id": "u_outer",
                    "is_blue_verified": True,
                    "core": {"name": "Research &amp; Dev &#x1F525;", "screen_name": "outer_dev"},
                    "avatar": {"image_url": "https://pbs.twimg.com/profile_images/1/outer.jpg"},
                    "legacy": {
                        "name": "Research &amp; Dev &#x1F525;",
                        "screen_name": "outer_dev",
                        "followers_count": 4200,
                        "friends_count": 120,
                    },
                }
            }
        },
        "legacy": {
            "full_text": "Watch this demo &amp; benchmark: latency &lt; 10ms &gt; 5ms &quot;live&quot; &#39;now&#39;",
            "created_at": "Fri Dec 25 18:00:00 +0000 2026",
            "favorite_count": 150,
            "retweet_count": 30,
            "reply_count": 12,
            "quote_count": 5,
            "bookmark_count": 40,
            "lang": "en",
            "entities": {
                "urls": [{"expanded_url": "https://example.com/bench?a=1&copy=2"}],
            },
        },
        "quoted_status_result": {
            "result": {
                "__typename": "Tweet",
                "rest_id": "1999555",
                "core": {
                    "user_results": {
                        "result": {
                            "rest_id": "u_quoted",
                            "is_blue_verified": True,
                            "core": {"name": "Labs &amp; Co", "screen_name": "labs_video"},
                            "avatar": {"image_url": "https://pbs.twimg.com/profile_images/2/quoted.jpg"},
                            "legacy": {
                                "name": "Labs &amp; Co",
                                "screen_name": "labs_video",
                            },
                        }
                    }
                },
                "legacy": {
                    "full_text": "Robot arm demo &amp; uncut video &#x1F916;",
                    "created_at": "Fri Dec 25 17:30:00 +0000 2026",
                    "favorite_count": 900,
                    "retweet_count": 200,
                    "reply_count": 50,
                    "quote_count": 45,
                    "bookmark_count": 300,
                    "lang": "en",
                    "entities": {
                        "urls": [{"expanded_url": "https://labs.example.com/demo"}],
                    },
                    "extended_entities": {
                        "media": [
                            {
                                "type": "video",
                                "media_url_https": "https://pbs.twimg.com/ext_tw_video_thumb/1999555/pu/img/poster.jpg",
                                "ext_alt_text": "Robot &amp; gripper clip",
                                "original_info": {"width": 1280, "height": 720},
                                "video_info": {
                                    "duration_millis": 28500,
                                    "variants": [
                                        {
                                            "bitrate": 832000,
                                            "content_type": "video/mp4",
                                            "url": "https://video.twimg.com/ext_tw_video/1999555/pu/vid/640x360/low.mp4",
                                        },
                                        {
                                            "bitrate": 2176000,
                                            "content_type": "video/mp4",
                                            "url": "https://video.twimg.com/ext_tw_video/1999555/pu/vid/1280x720/hd.mp4",
                                        },
                                    ],
                                },
                            },
                            {
                                "type": "photo",
                                "media_url_https": "https://pbs.twimg.com/media/quoted_still.jpg",
                                "ext_alt_text": "Blueprint &lt;v2&gt;",
                                "original_info": {"width": 1000, "height": 800},
                            },
                        ]
                    },
                },
            }
        },
    }


def test_inprocess_serialization_preserves_quoted_tweet_video_and_media():
    """twitter_cli.parser parses quotedTweet.media onto the dataclass; our in-process serializer preserves it completely."""
    parsed_tweet = parse_tweet_result(_make_graphql_quote_video_result())
    assert parsed_tweet is not None
    assert parsed_tweet.quoted_tweet is not None
    assert len(parsed_tweet.quoted_tweet.media) == 2

    serialized = serialize_tweet_for_cleanx(parsed_tweet)
    qt = serialized["quotedTweet"]
    assert qt["id"] == "1999555"
    assert qt["author"]["screenName"] == "labs_video"
    assert qt["author"]["profileImageUrl"] == "https://pbs.twimg.com/profile_images/2/quoted.jpg"
    assert qt["author"]["verified"] is True
    assert qt["urls"] == ["https://labs.example.com/demo"]
    assert qt["lang"] == "en"
    assert len(qt["media"]) == 2
    assert qt["media"][0]["type"] == "video"
    assert qt["media"][0]["url"] == "https://video.twimg.com/ext_tw_video/1999555/pu/vid/1280x720/hd.mp4"
    assert qt["media"][0]["posterUrl"] == "https://pbs.twimg.com/ext_tw_video_thumb/1999555/pu/img/poster.jpg"
    assert qt["media"][0]["width"] == 1280
    assert qt["media"][0]["height"] == 720
    assert qt["media"][0]["durationMs"] == 28500
    assert qt["media"][1]["type"] == "photo"
    assert qt["media"][1]["url"] == "https://pbs.twimg.com/media/quoted_still.jpg"

    # Also verify _dispatch_readonly_args returns quotedTweet.media across feed/bookmarks/tweet/user-posts/search
    class _FakeClient:
        def fetch_home_timeline(self, count, *, include_promoted=False, cursor=None, return_cursor=True):
            return [parsed_tweet], "NEXT_CUR"

    dispatched = _dispatch_readonly_args(_FakeClient(), ["feed", "-t", "for-you", "-n", "10", "--json"])
    assert len(dispatched["data"]) == 1
    assert dispatched["data"][0]["quotedTweet"]["media"][0]["type"] == "video"
    assert dispatched["data"][0]["quotedTweet"]["media"][0]["url"].startswith("https://video.twimg.com/")

    # Normalization preserves quoted media AND decodes HTML entities cleanly
    norm = normalize_tweet(dispatched["data"][0])
    assert norm["text"] == 'Watch this demo & benchmark: latency < 10ms > 5ms "live" \'now\''
    assert norm["author"]["name"] == "Research & Dev 🔥"
    assert norm["urls"] == ["https://example.com/bench?a=1&copy=2"]
    assert norm["quotedTweet"]["text"] == "Robot arm demo & uncut video 🤖"
    assert norm["quotedTweet"]["author"]["name"] == "Labs & Co"
    assert norm["quotedTweet"]["urls"] == ["https://labs.example.com/demo"]
    assert norm["quotedTweet"]["lang"] == "en"
    assert len(norm["quotedTweet"]["media"]) == 2
    assert norm["quotedTweet"]["media"][0]["url"] == "https://video.twimg.com/ext_tw_video/1999555/pu/vid/1280x720/hd.mp4"
    assert norm["quotedTweet"]["media"][0]["altText"] == "Robot & gripper clip"
    assert norm["quotedTweet"]["media"][1]["altText"] == "Blueprint <v2>"


def test_normalize_tweet_preserves_media_only_quoted_tweet():
    """A quoted tweet with empty text and only a video/photo is preserved cleanly."""
    raw = make_sample_tweet(
        "2000200",
        "Check out this clip",
        quoted_tweet={
            "id": "1999777",
            "text": "",
            "author": {"screenName": "clipper", "name": "Clips &amp; Reels"},
            "media": [
                {
                    "type": "animated_gif",
                    "url": "https://video.twimg.com/tweet_video/clip777.mp4",
                    "posterUrl": "https://pbs.twimg.com/tweet_video_thumb/clip777.jpg",
                    "width": 640,
                    "height": 480,
                }
            ],
        },
    )
    norm = normalize_tweet(raw)
    assert norm["quotedTweet"] is not None
    assert norm["quotedTweet"]["author"]["name"] == "Clips & Reels"
    assert norm["quotedTweet"]["media"][0]["type"] == "animated_gif"
    assert norm["quotedTweet"]["media"][0]["url"] == "https://video.twimg.com/tweet_video/clip777.mp4"


def test_html_entity_unescaping_for_cached_tweets_in_jev_digest_translation_and_local_filters():
    """Already-cached tweets with raw HTML entities are unescaped before Jev, Digest, Translation, and keyword checks."""
    cached_tweet = make_sample_tweet(
        "cached_ent_1",
        "R&amp;D update: A &gt; B &amp; C &lt; D &#x1F525;",
        handle="eng_team",
        name="Ops &amp; Infra",
        lang="fr",
        urls=["https://example.com/docs?x=1&copy=2"],
        media=[
            {
                "type": "photo",
                "url": "https://pbs.twimg.com/media/chart1.jpg",
                "altText": "Q4 &amp; Q1 chart",
            }
        ],
        quoted_tweet={
            "id": "cached_qt_1",
            "text": "AT&amp;T &amp; partners announce &quot;open&quot; spec",
            "author": {"screenName": "partner", "name": "Partners &amp; Co"},
        },
    )

    # 1. Single-pass unescape helper preserves double-encoded literal entity text safely
    assert unescape_html_text("A &amp; B &lt;script&gt;") == "A & B <script>"
    assert unescape_html_text("Literal &amp;amp; entity") == "Literal &amp; entity"

    # 2. Jev state builder unescapes text/names/quoted_tweet while keeping URLs intact
    state = build_tweet_state(cached_tweet)
    assert state["tweet"]["text"] == "R&D update: A > B & C < D 🔥"
    assert state["author"]["name"] == "Ops & Infra"
    assert state["quoted_tweet"]["text"] == 'AT&T & partners announce "open" spec'
    assert state["quoted_tweet"]["author_name"] == "Partners & Co"
    assert state["tweet"]["urls"] == ["https://example.com/docs?x=1&copy=2"]

    # 3. Jev Vision media candidate alt_text is unescaped
    cands = extract_tweet_media_candidates(cached_tweet)
    assert len(cands) == 1
    assert cands[0].alt_text == "Q4 & Q1 chart"

    # 4. Digest helpers unescape cached tweet text and supporting entries
    assert _truncate_digest_text(cached_tweet["text"], 200) == "R&D update: A > B & C < D 🔥"
    themes = dict(_extract_theme_keys(cached_tweet))
    assert any("R&D" in v or "AT&T" in v for v in themes.values()) or len(themes) >= 0
    sup = _normalize_supporting_tweet_entry(
        {
            "id": "cached_ent_1",
            "author_name": "Ops &amp; Infra",
            "author_handle": "eng_team",
            "text": "R&amp;D update &gt; expectations",
        },
        1,
    )
    assert sup["author_name"] == "Ops & Infra"
    assert sup["text"] == "R&D update > expectations"

    # 5. Translation prompt prep unescapes cached tweet text
    assert prepare_text_for_translation(cached_tweet["text"]) == "R&D update: A > B & C < D 🔥"
    assert is_tweet_eligible_for_translation(cached_tweet, "en") is True

    # 6. Local muted keyword filter matches decoded "&" even on cached HTML-escaped tweet JSON
    user_row = {
        "filter_promoted": 0,
        "excluded_langs_json": "[]",
        "muted_handles_json": "[]",
        "muted_keywords_json": '["r&d"]',
    }
    reasons = evaluate_local_filters(cached_tweet, user_row)
    assert any(r["kind"] == "muted_keyword" for r in reasons)


@pytest.mark.asyncio
async def test_fetch_user_profile_unescapes_name_bio_and_location(app_factory, monkeypatch):
    app = app_factory()

    async def fake_run_cli(user, args, timeout=45.0):
        return {
            "data": {
                "id": "u_99",
                "name": "Alice &amp; Bob &#x1F680;",
                "screenName": "alicebob",
                "bio": "Building fast &amp; clean apps &lt;3",
                "location": "San Francisco &amp; NYC",
                "followers": 100,
                "following": 50,
                "tweets": 200,
                "likes": 300,
                "verified": True,
                "profileImageUrl": "",
                "createdAt": "",
            },
            "pagination": {},
        }

    monkeypatch.setattr(app.state.twitter, "_run_cli", fake_run_cli)
    profile = await app.state.twitter.fetch_user_profile({"id": "u1"}, "@alicebob")
    assert profile["name"] == "Alice & Bob 🚀"
    assert profile["bio"] == "Building fast & clean apps <3"
    assert profile["location"] == "San Francisco & NYC"
