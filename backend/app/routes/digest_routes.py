"""Digest API routes (Optional starter presets, Jev-sorted source posts, scheduled & on-demand AI briefings)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..auth import get_current_user
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database
from ..digest import (
    DEFAULT_DIGEST_INSTRUCTIONS,
    DIGEST_PRESETS,
    build_profile_posts_view,
    build_user_digest,
    create_digest_profile,
    create_digest_profile_from_preset,
    delete_digest_profile,
    delete_user_digest,
    describe_digest_llm_config,
    generate_user_ai_digest,
    get_digest_profile,
    get_latest_user_digest,
    get_user_digest_settings,
    get_user_recent_feed_tweets,
    list_digest_profiles,
    list_user_digests,
    save_user_digest_settings,
    update_digest_profile,
)
from ..digest_llm import DigestLLMClient, DigestLLMError
from ..filtering import MAX_DIGEST_BACKFILL_TWEETS, FilterEngine
from ..models import (
    DigestGenerateRequest,
    DigestPresetAddRequest,
    DigestProfileCreateRequest,
    DigestProfileUpdateRequest,
    DigestSettingsUpdate,
)
from ..translation import get_cached_translations, get_user_target_lang

router = APIRouter(prefix="/api/digest", tags=["digest"])


@router.get("")
def get_digest(
    request: Request,
    hours: int = Query(default=24, ge=1, le=168),
    min_signal: float = Query(default=1.5, ge=0.0, le=3.0),
    profile_id: str | None = Query(default=None),
    topics: str | None = Query(default=None),  # Kept for legacy Bot API query-param compatibility
    feeds: str = Query(default="for-you,following"),
    limit: int = Query(default=40, ge=1, le=150),
    user: dict = Depends(get_current_user),
) -> dict:
    del topics  # Topic matching is now driven dynamically by the user's Digest profiles
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    feed_list = [f.strip().lower() for f in feeds.split(",") if f.strip()]
    digest = build_user_digest(
        db,
        engine,
        user,
        hours=hours,
        min_signal=min_signal,
        profile_id=profile_id,
        feeds=feed_list,
        limit=limit,
    )
    tweet_ids = [
        str(t["id"])
        for items in (digest.get("topics") or {}).values()
        for t in items
        if isinstance(t, dict) and t.get("id")
    ]
    target_lang = get_user_target_lang(user)
    digest["translations"] = get_cached_translations(db, tweet_ids, target_lang)
    digest["translate_target_lang"] = target_lang
    return digest


@router.get("/presets")
def list_digest_presets(_user: dict = Depends(get_current_user)) -> dict:
    return {"presets": DIGEST_PRESETS}


@router.post("/presets/{preset_key}", status_code=status.HTTP_201_CREATED)
async def add_digest_preset(
    preset_key: str,
    request: Request,
    body: DigestPresetAddRequest | None = None,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    try:
        profile, already_existed = create_digest_profile_from_preset(
            db,
            user["id"],
            preset_key,
            schedule_mode=body.schedule_mode if body else None,
            schedule_time=body.schedule_time if body else None,
            schedule_second_time=body.schedule_second_time if body else None,
            schedule_timezone=body.schedule_timezone if body else None,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Unknown digest preset",
        ) from exc

    recent_feed_tweets = get_user_recent_feed_tweets(db, user["id"], limit=200)
    backfill_job = (
        engine.start_digest_profile_backfill(user, profile, recent_feed_tweets)
        if profile.get("enabled", True)
        else None
    )
    return {
        "profile": profile,
        "profiles": list_digest_profiles(db, user["id"]),
        "backfill_job": backfill_job,
        "already_existed": already_existed,
    }


@router.get("/profiles")
def get_digest_profiles(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    return {
        "profiles": list_digest_profiles(db, user["id"]),
        "presets": DIGEST_PRESETS,
        "default_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "llm": describe_digest_llm_config(settings, db, crypto, user),
        "allow_background_refresh": settings.allow_background_refresh,
        "allow_scheduled_digests": settings.allow_scheduled_digests,
    }


@router.post("/profiles", status_code=status.HTTP_201_CREATED)
async def create_profile(
    body: DigestProfileCreateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    created = create_digest_profile(
        db,
        user["id"],
        name=body.name,
        topic_rule=body.topic_rule,
        custom_instructions=body.custom_instructions,
        style=body.style,
        window_hours=body.window_hours,
        feed_sources=body.feed_sources,
        exclude_filtered=body.exclude_filtered,
        max_posts=body.max_posts,
        reasoning_effort=body.reasoning_effort,
        enabled=body.enabled,
        schedule_mode=body.schedule_mode,
        schedule_time=body.schedule_time,
        schedule_second_time=body.schedule_second_time,
        schedule_timezone=body.schedule_timezone,
        preset_key=body.preset_key,
    )
    backfill_job = None
    if created.get("enabled", True):
        recent_feed_tweets = get_user_recent_feed_tweets(db, user["id"], limit=200)
        backfill_job = engine.start_digest_profile_backfill(user, created, recent_feed_tweets)
    return {
        "profile": created,
        "profiles": list_digest_profiles(db, user["id"]),
        "backfill_job": backfill_job,
    }


@router.patch("/profiles/{profile_id}")
async def patch_profile(
    profile_id: str,
    body: DigestProfileUpdateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    updated, needs_backfill = update_digest_profile(
        db,
        user["id"],
        profile_id,
        body.model_dump(exclude_unset=True),
    )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")

    backfill_job = None
    if needs_backfill:
        recent_feed_tweets = get_user_recent_feed_tweets(db, user["id"], limit=200)
        backfill_job = engine.start_digest_profile_backfill(user, updated, recent_feed_tweets)

    return {
        "profile": updated,
        "profiles": list_digest_profiles(db, user["id"]),
        "backfill_job": backfill_job,
    }


@router.delete("/profiles/{profile_id}")
def remove_profile(
    profile_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    deleted = delete_digest_profile(db, user["id"], profile_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")
    return {
        "ok": True,
        "profiles": list_digest_profiles(db, user["id"]),
    }


@router.get("/profiles/{profile_id}/posts")
def get_profile_posts(
    profile_id: str,
    request: Request,
    limit: int = Query(default=60, ge=1, le=120),
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    profile = get_digest_profile(db, user["id"], profile_id)
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")

    view = build_profile_posts_view(db, engine, user, profile, limit=limit)
    tweet_ids = [str(t["id"]) for t in view["posts"] if isinstance(t, dict) and t.get("id")]
    target_lang = get_user_target_lang(user)
    view["translations"] = get_cached_translations(db, tweet_ids, target_lang)
    view["translate_target_lang"] = target_lang
    return view


@router.get("/settings")
def get_digest_preferences(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    return {
        "settings": get_user_digest_settings(db, user["id"]),
        "profiles": list_digest_profiles(db, user["id"]),
        "presets": DIGEST_PRESETS,
        "default_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "llm": describe_digest_llm_config(settings, db, crypto, user),
    }


@router.put("/settings")
def update_digest_preferences(
    body: DigestSettingsUpdate,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    saved = save_user_digest_settings(db, user["id"], body.model_dump(exclude_unset=True))
    return {
        "settings": saved,
        "profiles": list_digest_profiles(db, user["id"]),
        "default_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "llm": describe_digest_llm_config(settings, db, crypto, user),
    }


@router.get("/latest")
def get_latest_ai_digest(
    request: Request,
    profile_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    profiles = list_digest_profiles(db, user["id"])
    selected_profile = None
    if profile_id:
        selected_profile = get_digest_profile(db, user["id"], profile_id)
        if not selected_profile:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")
    elif profiles:
        selected_profile = profiles[0]
    return {
        "digest": get_latest_user_digest(db, user["id"], profile_id=profile_id),
        "profile": selected_profile,
        "profiles": profiles,
        "settings": get_user_digest_settings(db, user["id"]),
        "llm": describe_digest_llm_config(settings, db, crypto, user),
    }


@router.get("/history")
def get_ai_digest_history(
    request: Request,
    profile_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    return {
        "digests": list_user_digests(db, user["id"], profile_id=profile_id, limit=limit),
    }


@router.post("/generate")
async def generate_ai_digest(
    request: Request,
    body: DigestGenerateRequest | None = None,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    engine: FilterEngine = request.app.state.filter_engine
    llm_client: DigestLLMClient = request.app.state.digest_llm

    raw_overrides = body.model_dump(exclude_unset=True) if body is not None else {}
    target_profile_id = raw_overrides.pop("profile_id", None)
    try:
        digest = await generate_user_ai_digest(
            settings=settings,
            db=db,
            crypto=crypto,
            filter_engine=engine,
            llm_client=llm_client,
            user=user,
            profile_id=target_profile_id,
            overrides=raw_overrides or None,
            trigger_source="manual",
        )
    except DigestLLMError as exc:
        raise HTTPException(
            status_code=exc.status_code or status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return {
        "digest": digest,
        "llm": describe_digest_llm_config(settings, db, crypto, user),
    }


@router.post("/score")
async def score_digest_tweets(
    request: Request,
    profile_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    recent_tweets = get_user_recent_feed_tweets(db, user["id"], limit=200)

    # Strictly bound to MAX_DIGEST_BACKFILL_TWEETS (60) non-filtered feed tweets to protect Jev spend
    user_filters = engine.list_user_filters(user["id"])
    enriched = engine.attach_scores_to_tweets(user, recent_tweets, user_filters, digest_profiles=[], include_matches=True)
    clean_tweets = [
        raw_t
        for raw_t, enr_t in zip(recent_tweets, enriched)
        if not enr_t.get("local_reasons") and not enr_t.get("matches")
    ][:MAX_DIGEST_BACKFILL_TWEETS]

    digest_subset: list[dict] | None = None
    if profile_id:
        prof = get_digest_profile(db, user["id"], profile_id)
        if not prof:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")
        digest_subset = [prof]

    summary = await engine.score_tweets_for_user(
        user,
        clean_tweets,
        filters_subset=[],
        digest_profiles_subset=digest_subset,
        include_digest=True,
        skip_local_filtered=True,
        source="digest",
        emit_scores_batch=False,
    )
    return {
        "jev_configured": summary.jev_configured,
        "total_tweets": summary.total_tweets,
        "scored_via_api": summary.scored_via_api,
        "cache_hits": summary.cache_hits,
        "failed": summary.failed,
        "resolved_model": summary.resolved_model,
    }


@router.delete("/{digest_id}")
def remove_ai_digest(
    digest_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    deleted = delete_user_digest(db, user["id"], digest_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest not found")
    return {"ok": True}
