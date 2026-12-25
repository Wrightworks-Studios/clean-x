"""Admin routes for household user management, invites, and shared Jev settings/usage."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import (
    create_user,
    get_public_base_url,
    get_user_by_id,
    get_user_by_username,
    normalize_username,
    require_admin,
    user_row_to_public,
)
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database, utc_now_iso
from ..digest_llm import (
    default_base_url_for,
    default_model_for,
    normalize_provider,
    normalize_reasoning_effort,
    sanitize_api_key,
)
from ..filtering import FilterEngine
from ..models import (
    AdminCreateUserRequest,
    AdminDigestLLMSettingsUpdate,
    AdminJevSettingsUpdate,
    AdminUpdateUserRequest,
    CreateInviteRequest,
)
from ..url_safety import URLValidationError, validate_llm_base_url

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users")
def list_household_users(
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    users = db.fetch_all("SELECT * FROM users ORDER BY created_at ASC")
    usage_rows = db.fetch_all(
        """
        SELECT user_id,
               COUNT(*) AS api_calls,
               COALESCE(SUM(input_tokens), 0) AS input_tokens,
               COALESCE(SUM(cache_hits), 0) AS cache_hits
        FROM jev_usage_log
        GROUP BY user_id
        """
    )
    usage_by_user = {r["user_id"]: r for r in usage_rows}

    filter_counts = {
        r["user_id"]: int(r["cnt"])
        for r in db.fetch_all("SELECT user_id, COUNT(*) AS cnt FROM user_filters GROUP BY user_id")
    }
    tweet_counts = {
        r["user_id"]: int(r["cnt"])
        for r in db.fetch_all("SELECT user_id, COUNT(DISTINCT tweet_id) AS cnt FROM user_feed_items GROUP BY user_id")
    }

    items = []
    for row in users:
        pub = user_row_to_public(row).model_dump()
        u_usage = usage_by_user.get(row["id"]) or {}
        pub["stats"] = {
            "filters_count": filter_counts.get(row["id"], 0),
            "cached_tweets_count": tweet_counts.get(row["id"], 0),
            "jev_api_calls": int(u_usage.get("api_calls") or 0),
            "jev_input_tokens": int(u_usage.get("input_tokens") or 0),
            "jev_cache_hits": int(u_usage.get("cache_hits") or 0),
        }
        items.append(pub)
    return {"users": items}


@router.post("/users", status_code=status.HTTP_201_CREATED)
def admin_create_user(
    body: AdminCreateUserRequest,
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    username = normalize_username(body.username)
    if get_user_by_username(db, username):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already exists")

    user = create_user(
        db,
        username=username,
        display_name=body.display_name or username,
        email=body.email,
        password=body.password,
        role=body.role,
    )
    return {"user": user_row_to_public(user)}


@router.patch("/users/{user_id}")
def admin_update_user(
    user_id: str,
    body: AdminUpdateUserRequest,
    request: Request,
    admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    target = get_user_by_id(db, user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if target["id"] == admin["id"]:
        if body.is_active is False:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot deactivate your own account")
        if body.role == "member":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot demote yourself")

    is_active = int(body.is_active) if body.is_active is not None else int(target["is_active"])
    role = body.role or target["role"]
    display_name = body.display_name.strip() if body.display_name is not None else target["display_name"]

    with db.write() as conn:
        conn.execute(
            "UPDATE users SET is_active = ?, role = ?, display_name = ?, updated_at = ? WHERE id = ?",
            (is_active, role, display_name or target["username"], utc_now_iso(), user_id),
        )
        if is_active == 0:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    updated = get_user_by_id(db, user_id)
    assert updated is not None
    return {"user": user_row_to_public(updated)}


@router.get("/invites")
def list_invites(
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    base_url = get_public_base_url(request, settings)
    rows = db.fetch_all("SELECT * FROM invites ORDER BY created_at DESC LIMIT 50")
    invites = []
    for r in rows:
        item = dict(r)
        item["invite_url"] = f"{base_url}/?invite={r['code']}"
        invites.append(item)
    return {"invites": invites}


@router.post("/invites", status_code=status.HTTP_201_CREATED)
def create_invite(
    body: CreateInviteRequest,
    request: Request,
    admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    invite_id = str(uuid.uuid4())
    code = secrets.token_urlsafe(18)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires = now + timedelta(hours=body.expires_hours)
    now_iso = now.isoformat().replace("+00:00", "Z")
    expires_iso = expires.isoformat().replace("+00:00", "Z")

    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO invites (id, code, role, created_by, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (invite_id, code, body.role, admin["id"], expires_iso, now_iso),
        )

    base_url = get_public_base_url(request, settings)
    return {
        "invite": {
            "id": invite_id,
            "code": code,
            "role": body.role,
            "expires_at": expires_iso,
            "created_at": now_iso,
            "invite_url": f"{base_url}/?invite={code}",
        }
    }


@router.delete("/invites/{invite_id}")
def delete_invite(
    invite_id: str,
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    with db.write() as conn:
        cur = conn.execute("DELETE FROM invites WHERE id = ? AND used_by IS NULL", (invite_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unused invite not found")
    return {"ok": True}


@router.get("/jev")
def get_household_jev_settings(
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    engine: FilterEngine = request.app.state.filter_engine

    has_db_key = bool(db.get_setting("typesafe_api_key_enc"))
    has_env_key = bool(settings.typesafe_api_key)
    effective_model = (db.get_setting("typesafe_model") or "").strip() or settings.typesafe_model
    cooldown_str = db.get_setting("refresh_cooldown_seconds")
    cooldown = int(cooldown_str) if cooldown_str is not None else settings.refresh_cooldown_seconds

    return {
        "has_db_api_key": has_db_key,
        "has_env_api_key": has_env_key,
        "jev_configured": has_db_key or has_env_key,
        "typesafe_model": effective_model,
        "refresh_cooldown_seconds": cooldown,
        "household_usage": engine.get_usage_stats(user_id=None),
    }


@router.put("/jev")
def update_household_jev_settings(
    body: AdminJevSettingsUpdate,
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    crypto: CryptoManager = request.app.state.crypto

    if body.clear_typesafe_api_key:
        db.delete_setting("typesafe_api_key_enc")
    elif body.typesafe_api_key is not None and body.typesafe_api_key.strip():
        clean_key = body.typesafe_api_key.strip()
        if clean_key.lower().startswith("bearer "):
            clean_key = clean_key[7:].strip()
        if clean_key:
            db.set_setting("typesafe_api_key_enc", crypto.encrypt_str(clean_key))

    if body.typesafe_model is not None:
        clean_model = body.typesafe_model.strip()
        if clean_model:
            db.set_setting("typesafe_model", clean_model)
        else:
            db.delete_setting("typesafe_model")

    if body.refresh_cooldown_seconds is not None:
        db.set_setting("refresh_cooldown_seconds", str(body.refresh_cooldown_seconds))

    return get_household_jev_settings(request, _admin)


@router.get("/digest-llm")
def get_household_digest_llm_settings(
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings

    has_db_key = bool(db.get_setting("digest_llm_api_key_enc"))
    has_env_key = bool(settings.digest_llm_api_key)
    provider = normalize_provider(db.get_setting("digest_llm_provider")) or normalize_provider(
        settings.digest_llm_provider
    )
    if not provider and (has_db_key or has_env_key):
        provider = "openai"
    model = (
        (db.get_setting("digest_llm_model") or "").strip()
        or settings.digest_llm_model
        or (default_model_for(provider) if provider else "")
    )
    base_url = (
        (db.get_setting("digest_llm_base_url") or "").strip().rstrip("/")
        or settings.digest_llm_base_url
        or (default_base_url_for(provider) if provider else "")
    )
    reasoning_effort = (
        normalize_reasoning_effort(db.get_setting("digest_llm_reasoning_effort"))
        or normalize_reasoning_effort(settings.digest_llm_reasoning_effort)
        or "default"
    )
    return {
        "has_db_api_key": has_db_key,
        "has_env_api_key": has_env_key,
        "configured": bool(provider and (has_db_key or has_env_key)),
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "reasoning_effort": reasoning_effort,
    }


@router.put("/digest-llm")
def update_household_digest_llm_settings(
    body: AdminDigestLLMSettingsUpdate,
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto

    if body.provider is not None:
        clean_prov = normalize_provider(body.provider)
        if clean_prov:
            db.set_setting("digest_llm_provider", clean_prov)
        else:
            db.delete_setting("digest_llm_provider")

    if body.clear_api_key:
        db.delete_setting("digest_llm_api_key_enc")
    elif body.api_key is not None and body.api_key.strip():
        clean_key = sanitize_api_key(body.api_key)
        if clean_key:
            db.set_setting("digest_llm_api_key_enc", crypto.encrypt_str(clean_key))

    if body.model is not None:
        clean_model = body.model.strip()
        if clean_model:
            db.set_setting("digest_llm_model", clean_model)
        else:
            db.delete_setting("digest_llm_model")

    if body.base_url is not None:
        clean_base = body.base_url.strip().rstrip("/")
        if clean_base:
            try:
                clean_base = validate_llm_base_url(
                    clean_base,
                    allow_private=settings.allow_private_llm_base_urls,
                )
            except URLValidationError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            db.set_setting("digest_llm_base_url", clean_base)
        else:
            db.delete_setting("digest_llm_base_url")

    if body.reasoning_effort is not None:
        clean_effort = normalize_reasoning_effort(body.reasoning_effort)
        if not clean_effort:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid reasoning_effort value.")
        db.set_setting("digest_llm_reasoning_effort", clean_effort)

    return get_household_digest_llm_settings(request, _admin)
