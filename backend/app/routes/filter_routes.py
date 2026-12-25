"""Custom Jev filter management, 1-click presets, quick natural-language entry, Vision toggles, and backfill triggers."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import get_current_user
from ..filtering import (
    MAX_BACKFILL_TEXT_TWEETS,
    MAX_BACKFILL_VISION_TWEETS,
    PRESET_BY_KEY,
    STARTER_PRESETS,
    FilterEngine,
    parse_quick_filter_text,
)
from ..media_utils import tweet_has_media
from ..models import FilterCreateRequest, FilterQuickCreateRequest, FilterUpdateRequest
from ..twitter_service import TwitterService

router = APIRouter(prefix="/api/filters", tags=["filters"])


@router.get("")
def list_filters(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    return {
        "filters": engine.list_user_filters(user["id"]),
        "presets": STARTER_PRESETS,
        "jobs": engine.get_user_jobs(user["id"]),
    }


@router.get("/presets")
def list_presets(_user: dict = Depends(get_current_user)) -> dict:
    return {"presets": STARTER_PRESETS}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_custom_filter(
    body: FilterCreateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    twitter: TwitterService = request.app.state.twitter

    created = engine.create_filter(
        user["id"],
        name=body.name,
        prompt=body.prompt,
        examples=body.examples,
        exclusions=body.exclusions,
        threshold=body.threshold,
        color=body.color,
        enabled=body.enabled,
        include_media=body.include_media,
        preset_key=body.preset_key,
    )
    cached_tweets = twitter.get_all_user_cached_tweets(user["id"], limit=MAX_BACKFILL_TEXT_TWEETS)
    job = engine.start_filter_backfill(user, created, cached_tweets) if created["enabled"] else None
    return {"filter": created, "backfill_job": job}


@router.post("/quick", status_code=status.HTTP_201_CREATED)
async def create_quick_filter(
    body: FilterQuickCreateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    twitter: TwitterService = request.app.state.twitter

    name, prompt = parse_quick_filter_text(body.text)
    created = engine.create_filter(
        user["id"],
        name=name,
        prompt=prompt,
        threshold=body.threshold,
        enabled=True,
        include_media=body.include_media,
    )
    cached_tweets = twitter.get_all_user_cached_tweets(user["id"], limit=MAX_BACKFILL_TEXT_TWEETS)
    job = engine.start_filter_backfill(user, created, cached_tweets)
    return {"filter": created, "backfill_job": job}


@router.post("/preset/{preset_key}", status_code=status.HTTP_201_CREATED)
async def add_preset_filter(
    preset_key: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    preset = PRESET_BY_KEY.get(preset_key)
    if not preset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown filter preset")

    engine: FilterEngine = request.app.state.filter_engine
    twitter: TwitterService = request.app.state.twitter

    # If the user already added this preset, simply enable it and backfill if needed
    existing = next(
        (f for f in engine.list_user_filters(user["id"]) if f.get("preset_key") == preset_key),
        None,
    )
    if existing:
        updated, _ = engine.update_filter(user["id"], existing["id"], {"enabled": True})
        assert updated is not None
        cached_tweets = twitter.get_all_user_cached_tweets(user["id"], limit=MAX_BACKFILL_TEXT_TWEETS)
        job = engine.start_filter_backfill(user, updated, cached_tweets)
        return {"filter": updated, "backfill_job": job, "already_existed": True}

    created = engine.create_filter(
        user["id"],
        name=preset["name"],
        prompt=preset["prompt"],
        examples=preset["examples"],
        exclusions=preset["exclusions"],
        threshold=preset["threshold"],
        color=preset["color"],
        enabled=True,
        include_media=bool(preset.get("include_media", False)),
        preset_key=preset_key,
    )
    cached_tweets = twitter.get_all_user_cached_tweets(user["id"], limit=MAX_BACKFILL_TEXT_TWEETS)
    job = engine.start_filter_backfill(user, created, cached_tweets)
    return {"filter": created, "backfill_job": job, "already_existed": False}


@router.patch("/{filter_id}")
async def update_filter(
    filter_id: str,
    body: FilterUpdateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    twitter: TwitterService = request.app.state.twitter

    previous = engine.get_user_filter(user["id"], filter_id)
    if not previous:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Filter not found")

    updates = body.model_dump(exclude_unset=True)
    updated, rule_changed = engine.update_filter(user["id"], filter_id, updates)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Filter not found")

    job = None
    if (rule_changed or updates.get("enabled") is True) and updated["enabled"]:
        cached_tweets = twitter.get_all_user_cached_tweets(user["id"], limit=MAX_BACKFILL_TEXT_TWEETS)
        only_vision_turned_on = (
            not previous["include_media"]
            and updated["include_media"]
            and previous["prompt"] == updated["prompt"]
            and previous["examples"] == updated["examples"]
            and previous["exclusions"] == updated["exclusions"]
        )
        if only_vision_turned_on and cached_tweets:
            # Preserve existing text-only cached scores for recent non-media tweets at $0 cost,
            # and bound Vision backfill to at most the latest 25 cached media tweets.
            media_tweets = [t for t in cached_tweets if tweet_has_media(t)][:MAX_BACKFILL_VISION_TWEETS]
            non_media_tweets = [t for t in cached_tweets if not tweet_has_media(t)]
            _, model = engine.resolve_jev_config(user)
            if non_media_tweets:
                engine.copy_cached_scores_for_hash(
                    [t["id"] for t in non_media_tweets],
                    from_hash=previous["rule_hash"],
                    to_hash=updated["rule_hash"],
                    model=model,
                )
            job = engine.start_filter_backfill(user, updated, media_tweets)
        else:
            job = engine.start_filter_backfill(user, updated, cached_tweets)

    return {"filter": updated, "backfill_job": job}


@router.delete("/{filter_id}")
def delete_filter(
    filter_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    deleted = engine.delete_filter(user["id"], filter_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Filter not found")
    return {"ok": True}


@router.post("/rescore")
async def rescore_cached_tweets(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    twitter: TwitterService = request.app.state.twitter
    cached_tweets = twitter.get_all_user_cached_tweets(user["id"], limit=MAX_BACKFILL_TEXT_TWEETS)
    summary = await engine.score_tweets_for_user(
        user,
        cached_tweets,
        include_digest=True,
        skip_local_filtered=True,
        source="manual",
    )
    return {
        "total_tweets": summary.total_tweets,
        "jev_configured": summary.jev_configured,
        "scored_via_api": summary.scored_via_api,
        "vision_calls": summary.vision_calls,
        "cache_hits": summary.cache_hits,
        "failed": summary.failed,
        "input_tokens": summary.input_tokens,
        "resolved_model": summary.resolved_model,
    }


@router.get("/jobs")
def list_backfill_jobs(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    return {"jobs": engine.get_user_jobs(user["id"])}
