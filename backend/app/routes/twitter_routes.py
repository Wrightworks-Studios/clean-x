"""Read-only X.com routes powered by twitter-cli + TypeSafe Jev scoring."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from ..auth import get_current_user, get_user_by_id, user_row_to_public
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database
from ..events import EventBus
from ..filtering import FilterEngine
from ..models import RefreshFeedRequest, XCredentialsRequest
from ..translation import (
    get_cached_translations,
    get_user_target_lang,
    is_translation_llm_configured,
)
from ..twitter_service import TwitterService, _TWEET_ID_RE

router = APIRouter(prefix="/api/twitter", tags=["twitter"])

# Strict reply & pagination cost guardrails
MAX_PAGINATED_FETCH_COUNT = 25
MAX_THREAD_REPLIES_PER_BATCH = 20
THREAD_INLINE_REPLY_BATCH = 6
THREAD_INLINE_DEADLINE_SECONDS = 3.5


class ScoreThreadRepliesRequest(BaseModel):
    tweet_ids: list[str] = Field(default_factory=list, max_length=120)


async def _score_thread_replies_hybrid(
    *,
    engine: FilterEngine,
    user: dict,
    tweet_id: str,
    replies: list[dict],
    filters: list[dict],
) -> dict:
    """Score thread replies using shared cache + fast inline batch + async SSE background remainder."""
    active_filters = [f for f in filters if f.get("enabled", True)]
    api_key, _ = engine.resolve_jev_config(user)
    filter_comments_enabled = bool(user.get("filter_comments", 1))

    result = {
        "enabled": filter_comments_enabled,
        "jev_configured": bool(api_key),
        "total_replies": len(replies),
        "scored_inline": 0,
        "cache_hits": 0,
        "pending_async": 0,
        "deferred_manual": 0,
        "deferred_reply_ids": [],
        "job_id": None,
    }

    if not filter_comments_enabled or not api_key or not active_filters or not replies:
        return result

    # Strictly bound automatic reply scoring to the first MAX_THREAD_REPLIES_PER_BATCH (20) replies
    bounded_replies = replies[:MAX_THREAD_REPLIES_PER_BATCH]
    overflow_replies = replies[MAX_THREAD_REPLIES_PER_BATCH:]
    if overflow_replies:
        overflow_unscored, overflow_hits = engine.find_unscored_tweets(
            user,
            overflow_replies,
            filters_subset=active_filters,
            skip_local_filtered=True,
        )
        result["cache_hits"] += overflow_hits
        result["deferred_manual"] = len(overflow_unscored)
        result["deferred_reply_ids"] = [t["id"] for t in overflow_unscored]

    unscored, initial_hits = engine.find_unscored_tweets(
        user,
        bounded_replies,
        filters_subset=active_filters,
        skip_local_filtered=True,
    )
    result["cache_hits"] += initial_hits
    if not unscored:
        return result

    inline_batch = unscored[:THREAD_INLINE_REPLY_BATCH]
    remaining_batch = unscored[THREAD_INLINE_REPLY_BATCH:]

    # Score fast initial batch inline with a strict deadline so opening a thread stays snappy
    inline_task = asyncio.create_task(
        engine.score_tweets_for_user(
            user,
            inline_batch,
            filters_subset=active_filters,
            include_digest=False,
            skip_local_filtered=True,
            source="thread_replies",
            event_prefix="",
        )
    )
    done, _ = await asyncio.wait({inline_task}, timeout=THREAD_INLINE_DEADLINE_SECONDS)
    if inline_task in done:
        try:
            inline_summary = inline_task.result()
            result["scored_inline"] = inline_summary.scored_via_api
        except Exception:
            pass
    else:
        # Inline batch is taking longer than the deadline; let it finish & publish SSE updates
        task_key = f"thread_inline_{tweet_id}_{id(inline_task)}"

        async def _finish_inline_and_publish() -> None:
            try:
                await inline_task
            except Exception:
                return
            finally:
                engine._tasks.pop(task_key, None)
            enriched_done = engine.attach_scores_to_tweets(
                user, inline_batch, filters, include_matches=True
            )
            updates = {
                item["id"]: {
                    "scores": item["scores"],
                    "local_reasons": item["local_reasons"],
                    "matches": item.get("matches", []),
                }
                for item in enriched_done
            }
            await engine.events.publish(
                user["id"],
                "thread_scores_update",
                {
                    "tweet_id": tweet_id,
                    "completed": len(inline_batch),
                    "total": len(unscored),
                    "updates": updates,
                },
            )
            if not remaining_batch:
                await engine.events.publish(
                    user["id"],
                    "thread_scoring_complete",
                    {"tweet_id": tweet_id, "updates": updates},
                )

        bg_inline = asyncio.create_task(_finish_inline_and_publish())
        engine._tasks[task_key] = bg_inline
        result["pending_async"] += len(inline_batch)

    if remaining_batch:
        job = engine.start_thread_reply_scoring(user, tweet_id, remaining_batch, filters)
        if job:
            result["pending_async"] += len(remaining_batch)
            result["job_id"] = job["job_id"]

    return result


@router.put("/credentials")
def save_x_credentials(
    body: XCredentialsRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    db: Database = request.app.state.db
    twitter.save_user_credentials(
        user["id"],
        auth_token=body.auth_token,
        ct0=body.ct0,
        cookie_string=body.cookie_string,
        use_local_browser=body.use_local_browser,
        local_browser=body.local_browser,
    )
    updated = get_user_by_id(db, user["id"])
    assert updated is not None
    return {"ok": True, "user": user_row_to_public(updated)}


@router.delete("/credentials")
def delete_x_credentials(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    db: Database = request.app.state.db
    twitter.clear_user_credentials(user["id"])
    updated = get_user_by_id(db, user["id"])
    assert updated is not None
    return {"ok": True, "user": user_row_to_public(updated)}


@router.post("/test")
async def test_x_connection(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    db: Database = request.app.state.db
    status_info = await twitter.test_connection(user)
    updated = get_user_by_id(db, user["id"])
    assert updated is not None
    return {"status": status_info, "user": user_row_to_public(updated)}


def _cached_translation_meta(request: Request, user: dict, tweets: list[dict]) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    target_lang = get_user_target_lang(user)
    tweet_ids = [str(t["id"]) for t in tweets if isinstance(t, dict) and t.get("id")]
    return {
        "translations": get_cached_translations(db, tweet_ids, target_lang),
        "translate_target_lang": target_lang,
        "translation_configured": is_translation_llm_configured(settings, db, crypto, user),
    }


@router.get("/feed/{feed_type}")
def get_feed(
    feed_type: str,
    request: Request,
    limit: int = Query(default=250, ge=1, le=1000),
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine
    tweets, meta = twitter.get_cached_feed(user["id"], feed_type, limit=limit)
    filters = engine.list_user_filters(user["id"])
    enriched = engine.attach_scores_to_tweets(user, tweets, filters)
    api_key, model = engine.resolve_jev_config(user)
    return {
        "feed_type": feed_type,
        "tweets": enriched,
        "filters": filters,
        "meta": meta,
        "jev_configured": bool(api_key),
        "jev_model": model,
        **_cached_translation_meta(request, user, enriched),
    }


@router.post("/feed/{feed_type}/refresh")
async def refresh_feed(
    feed_type: str,
    body: RefreshFeedRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine
    events: EventBus = request.app.state.events

    await events.publish(
        user["id"],
        "refresh_start",
        {"feed_type": feed_type, "is_pagination": bool(body.cursor)},
    )
    effective_count = min(body.count, MAX_PAGINATED_FETCH_COUNT) if body.cursor else body.count
    fetched, next_cursor = await twitter.fetch_feed(
        user,
        feed_type,
        count=effective_count,
        cursor=body.cursor,
        force=body.force,
    )
    await events.publish(
        user["id"],
        "refresh_fetched",
        {"feed_type": feed_type, "fetched_count": len(fetched)},
    )

    summary = await engine.score_tweets_for_user(
        user,
        fetched,
        include_digest=(feed_type in {"for-you", "following"}),
        skip_local_filtered=True,
        source="load_more" if body.cursor else "refresh",
        event_prefix="scoring",
        feed_type=feed_type,
    )

    await events.publish(
        user["id"],
        "refresh_complete",
        {
            "feed_type": feed_type,
            "fetched_count": len(fetched),
            "scored_via_api": summary.scored_via_api,
            "vision_calls": summary.vision_calls,
            "cache_hits": summary.cache_hits,
            "skipped_local": summary.skipped_local,
            "model": summary.resolved_model,
        },
    )

    feed_limit = 600 if body.cursor else 300
    tweets, meta = twitter.get_cached_feed(user["id"], feed_type, limit=feed_limit)
    filters = engine.list_user_filters(user["id"])
    enriched = engine.attach_scores_to_tweets(user, tweets, filters)
    return {
        "feed_type": feed_type,
        "fetched_count": len(fetched),
        "next_cursor": next_cursor,
        "tweets": enriched,
        "filters": filters,
        "meta": meta,
        "scoring": {
            "jev_configured": summary.jev_configured,
            "scored_via_api": summary.scored_via_api,
            "vision_calls": summary.vision_calls,
            "cache_hits": summary.cache_hits,
            "skipped_local": summary.skipped_local,
            "failed": summary.failed,
            "input_tokens": summary.input_tokens,
            "output_tokens": summary.output_tokens,
            "resolved_model": summary.resolved_model,
        },
        **_cached_translation_meta(request, user, enriched),
    }


@router.get("/tweet/{tweet_id}")
async def get_tweet_thread(
    tweet_id: str,
    request: Request,
    max_replies: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None),
    force: bool = Query(default=False),
    user: dict = Depends(get_current_user),
) -> dict:
    clean_id = tweet_id.strip()
    if not _TWEET_ID_RE.match(clean_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid tweet ID")
    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine

    from_cache = False
    cached_at: str | None = None
    if not cursor and not force:
        cached_hit = twitter.get_cached_thread(user["id"], clean_id, min_replies=max_replies)
        if cached_hit is not None:
            tweets, next_cursor, cached_at = cached_hit
            from_cache = True

    if not from_cache:
        tweets, next_cursor = await twitter.fetch_thread(user, clean_id, max_replies=max_replies, cursor=cursor)
        twitter.record_user_seen_tweets(user["id"], tweets, parent_tweet_id=clean_id, source="thread")
        if not cursor and tweets:
            twitter.save_cached_thread(
                user["id"],
                clean_id,
                tweets,
                max_replies=max_replies,
                next_cursor=next_cursor,
            )

    filters = engine.list_user_filters(user["id"])

    focal_tweet = next((t for t in tweets if t["id"] == clean_id), None)
    if focal_tweet is None and not cursor and tweets:
        focal_tweet = tweets[0]
    focal_id = focal_tweet["id"] if focal_tweet else clean_id
    replies = [t for t in tweets if t["id"] != focal_id]

    is_cross_site = request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site"
    if is_cross_site:
        user_for_scoring = dict(user)
        user_for_scoring["filter_comments"] = 0
    else:
        user_for_scoring = user

    reply_scoring = await _score_thread_replies_hybrid(
        engine=engine,
        user=user_for_scoring,
        tweet_id=clean_id,
        replies=replies,
        filters=filters,
    )

    enriched = engine.attach_scores_to_tweets(user, tweets, filters, include_matches=True)
    return {
        "tweet_id": clean_id,
        "focal_tweet_id": focal_id,
        "tweets": enriched,
        "filters": filters,
        "next_cursor": next_cursor,
        "filter_comments": bool(user.get("filter_comments", 1)),
        "reply_scoring": reply_scoring,
        "cached": from_cache,
        "cached_at": cached_at,
        **_cached_translation_meta(request, user, enriched),
    }


@router.post("/tweet/{tweet_id}/score-replies")
async def score_thread_replies(
    tweet_id: str,
    body: ScoreThreadRepliesRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Score already-cached replies for a thread strictly scoped to tweets seen by this user."""
    clean_id = tweet_id.strip()
    if not _TWEET_ID_RE.match(clean_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid tweet ID")

    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine
    filters = engine.list_user_filters(user["id"])

    reply_ids = [
        tid.strip()
        for tid in dict.fromkeys(body.tweet_ids)
        if isinstance(tid, str) and _TWEET_ID_RE.match(tid.strip()) and tid.strip() != clean_id
    ][:MAX_THREAD_REPLIES_PER_BATCH]
    replies = twitter.get_user_thread_replies_by_ids(user["id"], clean_id, reply_ids)

    # Respect explicit request to score even if user preference was toggled moments ago
    user_for_scoring = dict(user)
    user_for_scoring["filter_comments"] = 1
    reply_scoring = await _score_thread_replies_hybrid(
        engine=engine,
        user=user_for_scoring,
        tweet_id=clean_id,
        replies=replies,
        filters=filters,
    )
    enriched = engine.attach_scores_to_tweets(user, replies, filters, include_matches=True)
    return {
        "tweet_id": clean_id,
        "tweets": enriched,
        "reply_scoring": reply_scoring,
    }


@router.get("/user/{handle}")
async def get_author_profile(
    handle: str,
    request: Request,
    count: int = Query(default=30, ge=5, le=100),
    cursor: str | None = Query(default=None),
    score: bool = Query(default=True),
    force: bool = Query(default=False),
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine
    effective_count = min(count, MAX_PAGINATED_FETCH_COUNT) if cursor else count

    from_cache = False
    cached_at: str | None = None
    profile = None
    posts: list[dict] = []
    next_cursor: str | None = None

    if not cursor and not force:
        cached_prof = twitter.get_cached_profile(user["id"], handle, min_count=effective_count)
        if cached_prof is not None:
            profile, posts, next_cursor, cached_at = cached_prof
            from_cache = True

    if not from_cache:
        profile = await twitter.fetch_user_profile(user, handle) if not cursor else None
        posts, next_cursor = await twitter.fetch_user_posts(user, handle, count=effective_count, cursor=cursor)
        if not cursor and profile is not None:
            twitter.save_cached_profile(user["id"], handle, profile, posts, next_cursor=next_cursor)

    is_cross_site = request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site"
    if score and posts and not is_cross_site:
        await engine.score_tweets_for_user(
            user,
            posts,
            include_digest=False,
            skip_local_filtered=True,
            source="profile",
            event_prefix="",
        )
    filters = engine.list_user_filters(user["id"])
    enriched = engine.attach_scores_to_tweets(user, posts, filters)
    return {
        "profile": profile,
        "tweets": enriched,
        "filters": filters,
        "next_cursor": next_cursor,
        "cached": from_cache,
        "cached_at": cached_at,
        **_cached_translation_meta(request, user, enriched),
    }


@router.get("/search")
async def search_x(
    request: Request,
    q: str = Query(min_length=1, max_length=256),
    type: str = Query(default="top"),
    count: int = Query(default=30, ge=5, le=100),
    lang: str | None = Query(default=None),
    score: bool = Query(default=True),
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine
    tweets = await twitter.search_tweets(user, q, search_type=type, count=count, lang=lang)
    scoring = None
    is_cross_site = request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site"
    if score and tweets and not is_cross_site:
        summary = await engine.score_tweets_for_user(
            user,
            tweets,
            include_digest=False,
            skip_local_filtered=True,
            source="search",
        )
        scoring = {
            "jev_configured": summary.jev_configured,
            "scored_via_api": summary.scored_via_api,
            "vision_calls": summary.vision_calls,
            "cache_hits": summary.cache_hits,
            "resolved_model": summary.resolved_model,
        }
    filters = engine.list_user_filters(user["id"])
    enriched = engine.attach_scores_to_tweets(user, tweets, filters)
    return {
        "query": q,
        "type": type,
        "tweets": enriched,
        "filters": filters,
        "scoring": scoring,
        **_cached_translation_meta(request, user, enriched),
    }
