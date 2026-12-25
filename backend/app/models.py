"""Pydantic models for API requests and responses."""

from __future__ import annotations

from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

from pydantic import BaseModel, Field, field_validator

from .filtering import DEFAULT_THRESHOLD

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _validate_hhmm(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not _HHMM_RE.match(cleaned):
        raise ValueError("Time must be formatted as 24-hour HH:MM (e.g. 07:30 or 18:00)")
    return cleaned


def _validate_iana_timezone(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("Timezone must be a valid IANA timezone name (e.g. America/Denver or UTC)")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValueError(f"Unknown IANA timezone: '{cleaned}'") from exc
    return cleaned


class UserPublic(BaseModel):
    id: str
    username: str
    display_name: str
    email: str | None = None
    role: Literal["admin", "member"]
    is_active: bool
    has_oidc: bool = False
    has_password: bool = False
    x_connected: bool = False
    x_screen_name: str | None = None
    x_display_name: str | None = None
    x_profile_image_url: str | None = None
    x_use_local_browser: bool = False
    x_local_browser: str | None = None
    x_connected_at: str | None = None
    has_personal_typesafe_key: bool = False
    typesafe_model: str | None = None
    has_personal_digest_llm_key: bool = False
    digest_llm_provider: str | None = None
    digest_llm_model: str | None = None
    digest_llm_base_url: str | None = None
    digest_llm_reasoning_effort: str = "default"
    filter_promoted: bool = True
    excluded_langs: list[str] = Field(default_factory=list)
    muted_handles: list[str] = Field(default_factory=list)
    muted_keywords: list[str] = Field(default_factory=list)
    auto_refresh_minutes: int = 0
    last_active_at: str | None = None
    bg_refresh_last_run_at: str | None = None
    bg_refresh_status: str | None = None
    bg_refresh_note: str | None = None
    bg_refresh_backoff_until: str | None = None
    filter_comments: bool = True
    infinite_scroll: bool = True
    auto_translate: bool = False
    translate_target_lang: str = "en"
    theme: str = "lights-out"
    default_peek_mode: str = "clean"
    created_at: str


class AuthStatusResponse(BaseModel):
    authenticated: bool
    needs_setup: bool
    local_auth_enabled: bool
    oidc_enabled: bool
    oidc_display_name: str
    trusted_proxy_auth: bool
    allow_local_browser_cookies: bool
    user: UserPublic | None = None


class SetupRequest(BaseModel):
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=80)
    email: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=128)


class RegisterInviteRequest(BaseModel):
    invite_code: str = Field(min_length=6, max_length=128)
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=80)
    email: str | None = Field(default=None, max_length=120)


class PasswordChangeRequest(BaseModel):
    current_password: str | None = None
    new_password: str = Field(min_length=8, max_length=128)


class AdminCreateUserRequest(BaseModel):
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=80)
    email: str | None = Field(default=None, max_length=120)
    role: Literal["admin", "member"] = "member"


class AdminUpdateUserRequest(BaseModel):
    is_active: bool | None = None
    role: Literal["admin", "member"] | None = None
    display_name: str | None = Field(default=None, max_length=80)


class CreateInviteRequest(BaseModel):
    role: Literal["admin", "member"] = "member"
    expires_hours: int = Field(default=72, ge=1, le=720)


class CreateApiTokenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class XCredentialsRequest(BaseModel):
    auth_token: str | None = None
    ct0: str | None = None
    cookie_string: str | None = None
    raw_input: str | None = None
    use_local_browser: bool = False
    local_browser: str | None = None


class XPairExchangeRequest(BaseModel):
    code: str = Field(min_length=4, max_length=64)
    cookie_string: str | None = None
    auth_token: str | None = None
    ct0: str | None = None
    raw_input: str | None = None
    request_sync_token: bool = False
    device_label: str | None = Field(default=None, max_length=64)
    verify: bool = True


class UserPreferencesUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    filter_promoted: bool | None = None
    excluded_langs: list[str] | None = None
    muted_handles: list[str] | None = None
    muted_keywords: list[str] | None = None
    auto_refresh_minutes: int | None = Field(default=None, ge=0, le=1440)
    filter_comments: bool | None = None
    infinite_scroll: bool | None = None
    theme: Literal["lights-out", "dim", "light"] | None = None
    default_peek_mode: Literal["clean", "peek", "only"] | None = None
    typesafe_api_key: str | None = None
    clear_typesafe_api_key: bool = False
    typesafe_model: str | None = None
    digest_llm_provider: Literal["", "openai", "deepseek", "anthropic", "gemini"] | None = None
    digest_llm_api_key: str | None = None
    clear_digest_llm_api_key: bool = False
    digest_llm_model: str | None = Field(default=None, max_length=120)
    digest_llm_base_url: str | None = Field(default=None, max_length=300)
    digest_llm_reasoning_effort: Literal["default", "none", "low", "medium", "high", "max"] | None = None
    auto_translate: bool | None = None
    translate_target_lang: Literal["en", "es", "fr", "de", "ja", "ko", "zh", "pt", "it", "ru", "ar", "hi"] | None = None

    @field_validator("translate_target_lang", mode="before")
    @classmethod
    def _normalize_target_lang(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower()
        return v


class TranslateBatchRequest(BaseModel):
    tweet_ids: list[str] = Field(default_factory=list, max_length=20)
    target_lang: Literal["en", "es", "fr", "de", "ja", "ko", "zh", "pt", "it", "ru", "ar", "hi"] | None = None
    force_single: bool = False

    @field_validator("target_lang", mode="before")
    @classmethod
    def _normalize_batch_target_lang(cls, v: Any) -> Any:
        if isinstance(v, str):
            cleaned = v.strip().lower()
            return cleaned or None
        return v


class AdminJevSettingsUpdate(BaseModel):
    typesafe_api_key: str | None = None
    clear_typesafe_api_key: bool = False
    typesafe_model: str | None = None
    refresh_cooldown_seconds: int | None = Field(default=None, ge=0, le=3600)


class AdminDigestLLMSettingsUpdate(BaseModel):
    provider: Literal["", "openai", "deepseek", "anthropic", "gemini"] | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    model: str | None = Field(default=None, max_length=120)
    base_url: str | None = Field(default=None, max_length=300)
    reasoning_effort: Literal["default", "none", "low", "medium", "high", "max"] | None = None


class DigestSettingsUpdate(BaseModel):
    custom_instructions: str | None = Field(default=None, max_length=2000)
    style: Literal["brief", "executive", "detailed"] | None = None
    window_hours: int | None = Field(default=None, ge=1, le=168)
    feed_sources: Literal["both", "for-you", "following"] | None = None
    exclude_filtered: bool | None = None
    max_posts: int | None = Field(default=None, ge=5, le=80)
    reasoning_effort: Literal["inherit", "default", "none", "low", "medium", "high", "max"] | None = None


class DigestProfileCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    topic_rule: str = Field(default="", max_length=1000)
    custom_instructions: str = Field(default="", max_length=2000)
    style: Literal["brief", "executive", "detailed"] = "executive"
    window_hours: int = Field(default=24, ge=1, le=168)
    feed_sources: Literal["both", "for-you", "following"] = "both"
    exclude_filtered: bool = True
    max_posts: int = Field(default=45, ge=5, le=80)
    reasoning_effort: Literal["inherit", "default", "none", "low", "medium", "high", "max"] = "inherit"
    enabled: bool = True
    schedule_mode: Literal["manual", "every_6h", "daily", "twice_daily"] = "manual"
    schedule_time: str = Field(default="07:30", max_length=5)
    schedule_second_time: str = Field(default="18:00", max_length=5)
    schedule_timezone: str = Field(default="UTC", max_length=64)
    preset_key: str | None = Field(default=None, max_length=64)

    @field_validator("schedule_time", "schedule_second_time")
    @classmethod
    def _check_hhmm(cls, v: str) -> str:
        res = _validate_hhmm(v)
        assert res is not None
        return res

    @field_validator("schedule_timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        res = _validate_iana_timezone(v)
        assert res is not None
        return res


class DigestProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    topic_rule: str | None = Field(default=None, max_length=1000)
    custom_instructions: str | None = Field(default=None, max_length=2000)
    style: Literal["brief", "executive", "detailed"] | None = None
    window_hours: int | None = Field(default=None, ge=1, le=168)
    feed_sources: Literal["both", "for-you", "following"] | None = None
    exclude_filtered: bool | None = None
    max_posts: int | None = Field(default=None, ge=5, le=80)
    reasoning_effort: Literal["inherit", "default", "none", "low", "medium", "high", "max"] | None = None
    enabled: bool | None = None
    schedule_mode: Literal["manual", "every_6h", "daily", "twice_daily"] | None = None
    schedule_time: str | None = Field(default=None, max_length=5)
    schedule_second_time: str | None = Field(default=None, max_length=5)
    schedule_timezone: str | None = Field(default=None, max_length=64)
    sort_order: int | None = Field(default=None, ge=0, le=1000)

    @field_validator("schedule_time", "schedule_second_time")
    @classmethod
    def _check_opt_hhmm(cls, v: str | None) -> str | None:
        return _validate_hhmm(v)

    @field_validator("schedule_timezone")
    @classmethod
    def _check_opt_tz(cls, v: str | None) -> str | None:
        return _validate_iana_timezone(v)


class DigestPresetAddRequest(BaseModel):
    schedule_mode: Literal["manual", "every_6h", "daily", "twice_daily"] | None = None
    schedule_time: str | None = Field(default=None, max_length=5)
    schedule_second_time: str | None = Field(default=None, max_length=5)
    schedule_timezone: str | None = Field(default=None, max_length=64)

    @field_validator("schedule_time", "schedule_second_time")
    @classmethod
    def _check_preset_hhmm(cls, v: str | None) -> str | None:
        return _validate_hhmm(v)

    @field_validator("schedule_timezone")
    @classmethod
    def _check_preset_tz(cls, v: str | None) -> str | None:
        return _validate_iana_timezone(v)


class DigestGenerateRequest(BaseModel):
    profile_id: str | None = None
    custom_instructions: str | None = Field(default=None, max_length=2000)
    style: Literal["brief", "executive", "detailed"] | None = None
    window_hours: int | None = Field(default=None, ge=1, le=168)
    feed_sources: Literal["both", "for-you", "following"] | None = None
    exclude_filtered: bool | None = None
    max_posts: int | None = Field(default=None, ge=5, le=80)
    reasoning_effort: Literal["inherit", "default", "none", "low", "medium", "high", "max"] | None = None


class FilterCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    prompt: str = Field(min_length=3, max_length=1200)
    examples: list[str] = Field(default_factory=list, max_length=12)
    exclusions: list[str] = Field(default_factory=list, max_length=12)
    threshold: float = Field(default=DEFAULT_THRESHOLD, ge=0.05, le=0.95)
    color: str = Field(default="#ef4444", max_length=24)
    enabled: bool = True
    include_media: bool = False
    preset_key: str | None = None

    @field_validator("threshold")
    @classmethod
    def _round_threshold(cls, v: float) -> float:
        return round(float(v), 2)


class FilterQuickCreateRequest(BaseModel):
    text: str = Field(min_length=3, max_length=600)
    threshold: float = Field(default=DEFAULT_THRESHOLD, ge=0.05, le=0.95)
    include_media: bool = False


class FilterUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    prompt: str | None = Field(default=None, min_length=3, max_length=1200)
    examples: list[str] | None = Field(default=None, max_length=12)
    exclusions: list[str] | None = Field(default=None, max_length=12)
    threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    color: str | None = Field(default=None, max_length=24)
    enabled: bool | None = None
    include_media: bool | None = None

    @field_validator("threshold")
    @classmethod
    def _round_threshold(cls, v: float | None) -> float | None:
        return round(float(v), 2) if v is not None else None


class FilterRuleOut(BaseModel):
    id: str
    preset_key: str | None = None
    name: str
    prompt: str
    examples: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    threshold: float
    color: str
    enabled: bool
    include_media: bool = False
    rule_hash: str
    sort_order: int = 0
    created_at: str
    updated_at: str


class RefreshFeedRequest(BaseModel):
    count: int = Field(default=50, ge=10, le=200)
    cursor: str | None = None
    force: bool = False


class TweetScoreBundle(BaseModel):
    filters: dict[str, float] = Field(default_factory=dict)  # filter_id -> noul probability
    rule_hashes: dict[str, float] = Field(default_factory=dict)  # rule_hash -> noul probability
    digests: dict[str, float] = Field(default_factory=dict)  # digest_profile_id -> noul probability
    digest_hashes: dict[str, float] = Field(default_factory=dict)  # digest_rule_hash -> noul probability
    topic: str | None = None
    topic_confidence: float | None = None
    topic_probabilities: dict[str, float] = Field(default_factory=dict)
    signal: float | None = None
    signal_normalized: float | None = None
    signal_confidence: float | None = None
    model: str | None = None


class CuratedTweet(BaseModel):
    id: str
    text: str
    author: dict[str, Any]
    metrics: dict[str, Any]
    createdAt: str = ""
    createdAtISO: str = ""
    media: list[dict[str, Any]] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    isRetweet: bool = False
    retweetedBy: str | None = None
    lang: str = ""
    isPromoted: bool = False
    possiblySensitive: bool = False
    conversationId: str | None = None
    inReplyToStatusId: str | None = None
    inReplyToScreenName: str | None = None
    articleTitle: str | None = None
    quotedTweet: dict[str, Any] | None = None
    scores: TweetScoreBundle = Field(default_factory=TweetScoreBundle)
    local_reasons: list[dict[str, str]] = Field(default_factory=list)
