"""Per-user settings, local fast-filter configuration, and Jev usage metrics."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import get_current_user, get_user_by_id, user_row_to_public
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database, utc_now_iso
from ..digest import describe_digest_llm_config
from ..digest_llm import normalize_provider, normalize_reasoning_effort, sanitize_api_key
from ..filtering import FilterEngine
from ..jev_client import JevAPIError, JevClient
from ..models import UserPreferencesUpdate
from ..translation import TRANSLATE_TARGET_LANGS, get_user_target_lang, normalize_target_lang
from ..url_safety import URLValidationError, validate_llm_base_url

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_user_settings(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    engine: FilterEngine = request.app.state.filter_engine

    api_key, model = engine.resolve_jev_config(user)
    has_household_key = bool(db.get_setting("typesafe_api_key_enc") or settings.typesafe_api_key)
    household_model = (db.get_setting("typesafe_model") or "").strip() or settings.typesafe_model
    digest_llm_meta = describe_digest_llm_config(settings, db, crypto, user)

    return {
        "user": user_row_to_public(user),
        "jev": {
            "configured": bool(api_key),
            "has_household_key": has_household_key,
            "has_personal_key": bool(user.get("typesafe_api_key_enc")),
            "effective_model": model,
            "household_model": household_model,
            "personal_model": user.get("typesafe_model"),
        },
        "digest_llm": digest_llm_meta,
        "translation": {
            "auto_translate": bool(user.get("auto_translate", 0)),
            "target_lang": get_user_target_lang(user),
            "llm_configured": bool(digest_llm_meta["configured"]),
            "effective_provider": digest_llm_meta["effective_provider"],
            "effective_model": digest_llm_meta["effective_model"],
            "supported_target_langs": list(TRANSLATE_TARGET_LANGS),
        },
        "usage": engine.get_usage_stats(user_id=user["id"]),
        "household_usage_summary": engine.get_usage_stats(user_id=None),
        "allow_local_browser_cookies": settings.allow_local_browser_cookies,
        "allow_background_refresh": settings.allow_background_refresh,
    }


@router.patch("")
def update_user_settings(
    body: UserPreferencesUpdate,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    updates = body.model_dump(exclude_unset=True)

    fields: list[str] = []
    values: list[object] = []

    if "display_name" in updates and updates["display_name"] is not None:
        clean = updates["display_name"].strip()
        if clean:
            fields.append("display_name = ?")
            values.append(clean)

    if "filter_promoted" in updates and updates["filter_promoted"] is not None:
        fields.append("filter_promoted = ?")
        values.append(1 if updates["filter_promoted"] else 0)

    if "excluded_langs" in updates and updates["excluded_langs"] is not None:
        langs = sorted({str(x).strip().lower() for x in updates["excluded_langs"] if str(x).strip()})
        fields.append("excluded_langs_json = ?")
        values.append(json.dumps(langs))

    if "muted_handles" in updates and updates["muted_handles"] is not None:
        handles = sorted({str(x).strip().lstrip("@").lower() for x in updates["muted_handles"] if str(x).strip()})
        fields.append("muted_handles_json = ?")
        values.append(json.dumps(handles))

    if "muted_keywords" in updates and updates["muted_keywords"] is not None:
        kws = [str(x).strip() for x in updates["muted_keywords"] if str(x).strip()]
        fields.append("muted_keywords_json = ?")
        values.append(json.dumps(kws, ensure_ascii=False))

    if "auto_refresh_minutes" in updates and updates["auto_refresh_minutes"] is not None:
        minutes_val = int(updates["auto_refresh_minutes"])
        fields.append("auto_refresh_minutes = ?")
        values.append(minutes_val)
        fields.append("last_active_at = ?")
        values.append(utc_now_iso())
        fields.append("bg_refresh_backoff_until = NULL")
        if minutes_val <= 0:
            fields.append("bg_refresh_status = NULL")
            fields.append("bg_refresh_note = NULL")
        elif user.get("bg_refresh_status") in {"paused_inactive", "rate_limited", "error"}:
            fields.append("bg_refresh_status = NULL")
            fields.append("bg_refresh_note = NULL")

    if "filter_comments" in updates and updates["filter_comments"] is not None:
        fields.append("filter_comments = ?")
        values.append(1 if updates["filter_comments"] else 0)

    if "infinite_scroll" in updates and updates["infinite_scroll"] is not None:
        fields.append("infinite_scroll = ?")
        values.append(1 if updates["infinite_scroll"] else 0)

    if "theme" in updates and updates["theme"] is not None:
        fields.append("theme = ?")
        values.append(updates["theme"])

    if "default_peek_mode" in updates and updates["default_peek_mode"] is not None:
        fields.append("default_peek_mode = ?")
        values.append(updates["default_peek_mode"])

    if updates.get("clear_typesafe_api_key"):
        fields.append("typesafe_api_key_enc = NULL")
    elif "typesafe_api_key" in updates and updates["typesafe_api_key"]:
        clean_key = str(updates["typesafe_api_key"]).strip()
        if clean_key.lower().startswith("bearer "):
            clean_key = clean_key[7:].strip()
        if clean_key:
            fields.append("typesafe_api_key_enc = ?")
            values.append(crypto.encrypt_str(clean_key))

    if "typesafe_model" in updates:
        clean_model = (updates["typesafe_model"] or "").strip()
        fields.append("typesafe_model = ?")
        values.append(clean_model or None)

    if "digest_llm_provider" in updates:
        clean_prov = normalize_provider(updates["digest_llm_provider"])
        fields.append("digest_llm_provider = ?")
        values.append(clean_prov or None)

    if updates.get("clear_digest_llm_api_key"):
        fields.append("digest_llm_api_key_enc = NULL")
    elif "digest_llm_api_key" in updates and updates["digest_llm_api_key"]:
        clean_llm_key = sanitize_api_key(updates["digest_llm_api_key"])
        if clean_llm_key:
            fields.append("digest_llm_api_key_enc = ?")
            values.append(crypto.encrypt_str(clean_llm_key))

    if "digest_llm_model" in updates:
        clean_llm_model = (updates["digest_llm_model"] or "").strip()
        fields.append("digest_llm_model = ?")
        values.append(clean_llm_model or None)

    if "digest_llm_base_url" in updates:
        clean_llm_base = (updates["digest_llm_base_url"] or "").strip().rstrip("/")
        if clean_llm_base:
            allow_private = bool(settings.allow_private_llm_base_urls and user.get("role") == "admin")
            try:
                clean_llm_base = validate_llm_base_url(clean_llm_base, allow_private=allow_private)
            except URLValidationError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        fields.append("digest_llm_base_url = ?")
        values.append(clean_llm_base or None)

    if "digest_llm_reasoning_effort" in updates and updates["digest_llm_reasoning_effort"] is not None:
        clean_effort = normalize_reasoning_effort(updates["digest_llm_reasoning_effort"])
        if not clean_effort:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid reasoning_effort value.")
        fields.append("digest_llm_reasoning_effort = ?")
        values.append(clean_effort)

    if "auto_translate" in updates and updates["auto_translate"] is not None:
        fields.append("auto_translate = ?")
        values.append(1 if updates["auto_translate"] else 0)

    if "translate_target_lang" in updates and updates["translate_target_lang"] is not None:
        clean_target_lang = normalize_target_lang(updates["translate_target_lang"])
        if not clean_target_lang:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported target language.")
        fields.append("translate_target_lang = ?")
        values.append(clean_target_lang)

    if fields:
        fields.append("updated_at = ?")
        values.append(utc_now_iso())
        values.append(user["id"])
        with db.write() as conn:
            conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", tuple(values))

    updated = get_user_by_id(db, user["id"])
    assert updated is not None
    return get_user_settings(request, updated)


@router.get("/jev-models")
async def list_typesafe_models(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    engine: FilterEngine = request.app.state.filter_engine
    jev: JevClient = request.app.state.jev_client
    api_key, _ = engine.resolve_jev_config(user)
    if not api_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="TypeSafe API key is not configured")
    try:
        models = await jev.list_models(api_key=api_key)
    except JevAPIError as exc:
        raise HTTPException(status_code=exc.status_code or status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {"models": models}
