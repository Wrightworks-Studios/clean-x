"""Digest API routes (Jev-ranked digest + multi-profile BYO-LLM AI digests, history & settings)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..auth import get_current_user
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database
from ..digest import (
    DEFAULT_DIGEST_INSTRUCTIONS,
    build_user_digest,
    create_digest_profile,
    delete_digest_profile,
    delete_user_digest,
    describe_digest_llm_config,
    generate_user_ai_digest,
    get_digest_profile,
    get_latest_user_digest,
    get_user_digest_settings,
    list_digest_profiles,
    list_user_digests,
    save_user_digest_settings,
    update_digest_profile,
)
from ..digest_llm import DigestLLMClient, DigestLLMError
from ..filtering import FilterEngine
from ..models import (
    DigestGenerateRequest,
    DigestProfileCreateRequest,
    DigestProfileUpdateRequest,
    DigestSettingsUpdate,
)
from ..translation import get_cached_translations, get_user_target_lang
from ..twitter_service import TwitterService

router = APIRouter(prefix="/api/digest", tags=["digest"])


@router.get("")
def get_digest(
    request: Request,
    hours: int = Query(default=24, ge=1, le=168),
    min_signal: float = Query(default=1.5, ge=0.0, le=3.0),
    topics: str = Query(default="ai,tech,markets"),
    feeds: str = Query(default="for-you,following"),
    limit: int = Query(default=40, ge=1, le=150),
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    engine: FilterEngine = request.app.state.filter_engine
    topic_list = [t.strip().lower() for t in topics.split(",") if t.strip()]
    feed_list = [f.strip().lower() for f in feeds.split(",") if f.strip()]
    digest = build_user_digest(
        db,
        engine,
        user,
        hours=hours,
        min_signal=min_signal,
        topics=topic_list,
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
        "default_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "llm": describe_digest_llm_config(settings, db, crypto, user),
    }


@router.post("/profiles", status_code=status.HTTP_201_CREATED)
def create_profile(
    body: DigestProfileCreateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    created = create_digest_profile(
        db,
        user["id"],
        name=body.name,
        custom_instructions=body.custom_instructions,
        style=body.style,
        window_hours=body.window_hours,
        feed_sources=body.feed_sources,
        exclude_filtered=body.exclude_filtered,
        max_posts=body.max_posts,
        reasoning_effort=body.reasoning_effort,
    )
    return {
        "profile": created,
        "profiles": list_digest_profiles(db, user["id"]),
    }


@router.patch("/profiles/{profile_id}")
def patch_profile(
    profile_id: str,
    body: DigestProfileUpdateRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    updated = update_digest_profile(
        db,
        user["id"],
        profile_id,
        body.model_dump(exclude_unset=True),
    )
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")
    return {
        "profile": updated,
        "profiles": list_digest_profiles(db, user["id"]),
    }


@router.delete("/profiles/{profile_id}")
def remove_profile(
    profile_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    deleted, reason = delete_digest_profile(db, user["id"], profile_id)
    if not deleted:
        if reason == "last_profile":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You must keep at least one Digest profile.",
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Digest profile not found")
    return {
        "ok": True,
        "profiles": list_digest_profiles(db, user["id"]),
    }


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
    else:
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


@router.post("/score")
async def score_digest_tweets(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    twitter: TwitterService = request.app.state.twitter
    engine: FilterEngine = request.app.state.filter_engine
    tweets = twitter.get_all_user_cached_tweets(user["id"], limit=250)
    summary = await engine.score_tweets_for_user(
        user,
        tweets,
        include_digest=True,
        skip_local_filtered=True,
        source="digest",
    )
    return {
        "jev_configured": summary.jev_configured,
        "total_tweets": summary.total_tweets,
        "scored_via_api": summary.scored_via_api,
        "cache_hits": summary.cache_hits,
        "failed": summary.failed,
        "resolved_model": summary.resolved_model,
    }
