"""Read-only X.com routes powered by twitter-cli + TypeSafe Jev scoring."""

from __future__ import annotations

import asyncio
import io
import re
import secrets
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from ..auth import (
    AuthRateLimiter,
    create_api_token,
    get_client_ip,
    get_cookie_sync_user,
    get_current_user,
    get_public_base_url,
    get_user_by_id,
    hash_token,
    user_row_to_public,
)
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database, utc_now_iso
from ..events import EventBus
from ..filtering import FilterEngine
from ..models import RefreshFeedRequest, XCredentialsRequest, XPairExchangeRequest
from ..translation import (
    get_cached_translations,
    get_user_target_lang,
    is_translation_llm_configured,
)
from ..twitter_service import TwitterService, _TWEET_ID_RE, normalize_x_credentials

router = APIRouter(prefix="/api/twitter", tags=["twitter"])

# Strict reply & pagination cost guardrails
MAX_PAGINATED_FETCH_COUNT = 25
MAX_THREAD_REPLIES_PER_BATCH = 20
THREAD_INLINE_REPLY_BATCH = 6
THREAD_INLINE_DEADLINE_SECONDS = 3.5

# Companion browser extension pairing & deterministic archive constants
_CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CROCKFORD_SET = frozenset(_CROCKFORD_ALPHABET)
_PAIRING_CODE_LENGTH = 12  # 60 bits of entropy
_PAIRING_TTL_SECONDS = 300  # 5 minutes
_DEVICE_LABEL_SAFE_RE = re.compile(r"[^A-Za-z0-9 ._\-()/]+")
ALLOWED_EXTENSION_FILES: tuple[str, ...] = (
    "background.js",
    "icons/icon-128.png",
    "icons/icon-16.png",
    "icons/icon-48.png",
    "manifest.json",
    "popup.css",
    "popup.html",
    "popup.js",
)


def _generate_pairing_code() -> tuple[str, str]:
    """Generate a 12-char Crockford Base32 pairing code (60 bits entropy).

    Returns (normalized_12_chars, formatted_XXXX-XXXX-XXXX).
    """
    raw = "".join(secrets.choice(_CROCKFORD_ALPHABET) for _ in range(_PAIRING_CODE_LENGTH))
    formatted = f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"
    return raw, formatted


def _normalize_pairing_code(raw: str) -> str | None:
    cleaned = re.sub(r"[\s\-]+", "", (raw or "").strip()).upper()
    cleaned = cleaned.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(cleaned) != _PAIRING_CODE_LENGTH:
        return None
    if any(ch not in _CROCKFORD_SET for ch in cleaned):
        return None
    return cleaned


def _build_extension_zip(settings: Settings) -> bytes:
    """Deterministically package strictly whitelisted extension files into an in-memory ZIP."""
    base = settings.extension_dir.resolve()
    if not base.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Companion browser extension assets are not available on this server.",
        )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel_path in ALLOWED_EXTENSION_FILES:
            raw_candidate = base / rel_path
            if raw_candidate.is_symlink():
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Invalid extension asset configuration.",
                )
            candidate = raw_candidate.resolve()
            try:
                candidate.relative_to(base)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Invalid extension asset path.",
                ) from exc
            if not candidate.is_file():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Missing extension asset: {rel_path}",
                )
            zinfo = zipfile.ZipInfo(filename=rel_path, date_time=(2026, 1, 1, 0, 0, 0))
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = 0o644 << 16
            zf.writestr(zinfo, candidate.read_bytes())

    return buf.getvalue()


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


@router.get("/status")
def get_x_status(
    user: dict = Depends(get_cookie_sync_user),
) -> dict:
    connected = bool(user.get("x_cookies_enc")) or bool(user.get("x_use_local_browser"))
    return {
        "connected": connected,
        "x_connected": connected,
        "screen_name": user.get("x_screen_name"),
        "x_screen_name": user.get("x_screen_name"),
        "x_display_name": user.get("x_display_name"),
        "x_profile_image_url": user.get("x_profile_image_url"),
        "x_connected_at": user.get("x_connected_at"),
        "x_use_local_browser": bool(user.get("x_use_local_browser", 0)),
        "x_local_browser": user.get("x_local_browser"),
    }


@router.put("/credentials")
async def save_x_credentials(
    body: XCredentialsRequest,
    request: Request,
    user: dict = Depends(get_cookie_sync_user),
) -> dict:
    token_scope = getattr(request.state, "auth_token_scope", "full")
    if token_scope == "cookie_sync" and body.use_local_browser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cookie sync tokens cannot modify local browser settings.",
        )
    twitter: TwitterService = request.app.state.twitter
    db: Database = request.app.state.db
    events: EventBus = request.app.state.events
    twitter.save_user_credentials(
        user["id"],
        auth_token=body.auth_token,
        ct0=body.ct0,
        cookie_string=body.cookie_string,
        raw_input=body.raw_input,
        use_local_browser=body.use_local_browser,
        local_browser=body.local_browser,
    )
    updated = get_user_by_id(db, user["id"])
    assert updated is not None
    await events.publish(
        user["id"],
        "x_credentials_updated",
        {
            "x_connected": bool(updated.get("x_cookies_enc")) or bool(updated.get("x_use_local_browser")),
            "screen_name": updated.get("x_screen_name"),
            "x_connected_at": updated.get("x_connected_at"),
            "source": "cookie_sync" if token_scope == "cookie_sync" else "settings",
        },
    )
    if token_scope == "cookie_sync":
        return {
            "ok": True,
            "x_connected": True,
            "screen_name": updated.get("x_screen_name"),
            "x_connected_at": updated.get("x_connected_at"),
        }
    return {"ok": True, "user": user_row_to_public(updated)}


@router.post("/pair/start")
def start_x_pairing(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    normalized, formatted = _generate_pairing_code()
    code_hash = hash_token(normalized)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires = now + timedelta(seconds=_PAIRING_TTL_SECONDS)
    now_iso = now.isoformat().replace("+00:00", "Z")
    expires_iso = expires.isoformat().replace("+00:00", "Z")
    pair_id = str(uuid.uuid4())

    with db.write() as conn:
        # Keep at most 1 active unused pairing code per user and prune expired entries
        conn.execute("DELETE FROM x_pairing_codes WHERE expires_at <= ?", (now_iso,))
        conn.execute("DELETE FROM x_pairing_codes WHERE user_id = ? AND used_at IS NULL", (user["id"],))
        conn.execute(
            """
            INSERT INTO x_pairing_codes (id, user_id, code_hash, expires_at, used_at, created_at)
            VALUES (?, ?, ?, ?, NULL, ?)
            """,
            (pair_id, user["id"], code_hash, expires_iso, now_iso),
        )

    server_url = get_public_base_url(request, settings)
    pair_bundle = f"cleanx-pair|{server_url}|{formatted}"
    return {
        "code": formatted,
        "expires_at": expires_iso,
        "expires_in_seconds": _PAIRING_TTL_SECONDS,
        "server_url": server_url,
        "pair_bundle": pair_bundle,
    }


@router.post("/pair/exchange")
async def exchange_x_pairing(
    body: XPairExchangeRequest,
    request: Request,
) -> dict:
    limiter: AuthRateLimiter | None = getattr(request.app.state, "auth_rate_limiter", None)
    if limiter is not None:
        limiter.check("twitter_pair_exchange", get_client_ip(request), limit=5, window_seconds=60)

    # Validate credentials shape before touching/consuming the pairing code (never logs raw values)
    creds = normalize_x_credentials(
        auth_token=body.auth_token,
        ct0=body.ct0,
        cookie_string=body.cookie_string,
        raw_input=body.raw_input,
    )

    normalized_code = _normalize_pairing_code(body.code)
    if not normalized_code:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Pairing code is invalid, expired, or already used.",
        )

    db: Database = request.app.state.db
    twitter: TwitterService = request.app.state.twitter
    events: EventBus = request.app.state.events
    code_hash = hash_token(normalized_code)
    now_iso = utc_now_iso()

    with db.write() as conn:
        cur = conn.execute(
            """
            UPDATE x_pairing_codes
            SET used_at = ?
            WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?
            """,
            (now_iso, code_hash, now_iso),
        )
        if cur.rowcount != 1:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Pairing code is invalid, expired, or already used.",
            )
        row = conn.execute(
            "SELECT user_id FROM x_pairing_codes WHERE code_hash = ?",
            (code_hash,),
        ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Pairing code is invalid, expired, or already used.",
        )

    user_id = str(row["user_id"])
    user = get_user_by_id(db, user_id)
    if not user or not user.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is unavailable or deactivated.",
        )

    twitter.save_user_credentials(
        user_id,
        auth_token=creds["auth_token"],
        ct0=creds["ct0"],
        cookie_string=creds.get("cookie_string"),
    )

    updated = get_user_by_id(db, user_id)
    assert updated is not None

    verified = False
    verify_warning: str | None = None
    screen_name: str | None = updated.get("x_screen_name")
    display_name: str | None = updated.get("x_display_name")

    if body.verify:
        try:
            status_info = await twitter.test_connection(updated)
            verified = bool(status_info.get("authenticated", True))
            screen_name = status_info.get("screenName") or screen_name
            display_name = status_info.get("name") or display_name
            updated = get_user_by_id(db, user_id) or updated
        except HTTPException as exc:
            verify_warning = str(exc.detail)
        except Exception:
            verify_warning = "Credentials saved, but live X verification did not complete."

    sync_token: str | None = None
    if body.request_sync_token:
        clean_label = _DEVICE_LABEL_SAFE_RE.sub("", (body.device_label or "").strip()).strip()[:40]
        if clean_label:
            token_name = (
                clean_label
                if clean_label.lower().startswith("browser extension")
                else f"Browser Extension ({clean_label})"
            )
        else:
            token_name = "Browser Extension (Auto-Sync)"
        _, sync_token = create_api_token(db, user_id, token_name, scope="cookie_sync")

    await events.publish(
        user_id,
        "x_credentials_updated",
        {
            "x_connected": True,
            "screen_name": screen_name,
            "x_connected_at": updated.get("x_connected_at"),
            "source": "extension_pair",
        },
    )

    resp_payload: dict = {
        "ok": True,
        "screen_name": screen_name,
        "display_name": display_name,
        "verified": verified,
        "x_connected_at": updated.get("x_connected_at"),
    }
    if sync_token:
        resp_payload["sync_token"] = sync_token
    if verify_warning:
        resp_payload["verify_warning"] = verify_warning
    return resp_payload


@router.get("/extension.zip")
def download_extension_zip(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> Response:
    settings: Settings = request.app.state.settings
    zip_bytes = _build_extension_zip(settings)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="clean-x-extension.zip"',
            "Cache-Control": "no-store",
        },
    )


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
