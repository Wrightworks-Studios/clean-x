"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass
class Settings:
    # Server & deployment
    port: int
    data_dir: Path
    static_dir: Path
    app_public_url: str
    app_secret_key: str
    session_cookie_name: str
    session_ttl_days: int
    cookie_secure_override: str  # "auto" | "true" | "false"

    # Auth modes
    local_auth_enabled: bool
    trusted_proxy_auth: bool
    trusted_proxy_admin_group: str

    # OIDC
    oidc_enabled: bool
    oidc_issuer_url: str
    oidc_client_id: str
    oidc_client_secret: str
    oidc_scopes: str
    oidc_display_name: str
    oidc_admin_group: str
    oidc_auto_register: bool

    # Twitter / twitter-cli
    twitter_bin: str
    allow_local_browser_cookies: bool
    default_twitter_browser: str
    refresh_cooldown_seconds: int
    default_fetch_count: int

    # TypeSafe Jev
    typesafe_api_key: str
    typesafe_base_url: str
    typesafe_model: str
    jev_max_concurrency: int

    # Optional BYO LLM for AI-generated Digests (OpenAI-compatible / DeepSeek / Anthropic / Gemini)
    digest_llm_provider: str = ""
    digest_llm_api_key: str = ""
    digest_llm_model: str = ""
    digest_llm_base_url: str = ""
    digest_llm_reasoning_effort: str = "default"
    allow_private_llm_base_urls: bool = False

    # Proxy & API docs hardening
    forwarded_allow_ips: str = "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
    enable_api_docs: bool = False

    # Performance & opt-in background auto-refresh
    allow_background_refresh: bool = True
    background_refresh_tick_seconds: int = 60
    background_refresh_inactive_days: int = 7
    background_refresh_batch_count: int = 25
    background_refresh_min_interval_minutes: int = 15
    allow_scheduled_digests: bool = True
    digest_scheduler_tick_seconds: int = 60
    digest_scheduler_inactive_days: int = 14
    thread_cache_ttl_seconds: int = 240
    profile_cache_ttl_seconds: int = 300
    twitter_in_process: bool = True
    extension_dir: Path = Path(__file__).resolve().parent.parent.parent / "extension"

    @property
    def db_path(self) -> Path:
        primary = self.data_dir / "clean_x.db"
        legacy = self.data_dir / "x_curator.db"
        if not primary.exists() and legacy.exists():
            return legacy
        return primary

    @property
    def secret_key_file(self) -> Path:
        return self.data_dir / ".secret_key"

    @property
    def oidc_configured(self) -> bool:
        return bool(
            self.oidc_enabled
            and self.oidc_issuer_url
            and self.oidc_client_id
        )


def load_settings() -> Settings:
    project_root = Path(__file__).resolve().parent.parent.parent
    default_static = project_root / "frontend" / "dist"
    raw_data_dir = os.getenv("DATA_DIR", "").strip()
    if raw_data_dir:
        data_dir = Path(raw_data_dir).expanduser()
    elif Path("/.dockerenv").exists():
        data_dir = Path("/data")
    else:
        data_dir = project_root / "data"
    static_dir = Path(os.getenv("STATIC_DIR", str(default_static))).expanduser()
    default_extension_dir = project_root / "extension"
    extension_dir = Path(os.getenv("EXTENSION_DIR", str(default_extension_dir))).expanduser()

    return Settings(
        port=_env_int("PORT", 8080),
        data_dir=data_dir,
        static_dir=static_dir,
        app_public_url=os.getenv("APP_PUBLIC_URL", "").strip().rstrip("/"),
        app_secret_key=os.getenv("APP_SECRET_KEY", "").strip(),
        session_cookie_name=os.getenv("SESSION_COOKIE_NAME", "clean_x_session").strip() or "clean_x_session",
        session_ttl_days=max(1, _env_int("SESSION_TTL_DAYS", 30)),
        cookie_secure_override=os.getenv("COOKIE_SECURE", "auto").strip().lower(),
        local_auth_enabled=_env_bool("LOCAL_AUTH_ENABLED", True),
        trusted_proxy_auth=_env_bool("TRUSTED_PROXY_AUTH", False),
        trusted_proxy_admin_group=os.getenv("TRUSTED_PROXY_ADMIN_GROUP", "").strip(),
        oidc_enabled=_env_bool("OIDC_ENABLED", False),
        oidc_issuer_url=os.getenv("OIDC_ISSUER_URL", "").strip().rstrip("/"),
        oidc_client_id=os.getenv("OIDC_CLIENT_ID", "").strip(),
        oidc_client_secret=os.getenv("OIDC_CLIENT_SECRET", "").strip(),
        oidc_scopes=os.getenv("OIDC_SCOPES", "openid profile email groups").strip() or "openid profile email groups",
        oidc_display_name=os.getenv("OIDC_DISPLAY_NAME", "Authelia").strip() or "Authelia",
        oidc_admin_group=os.getenv("OIDC_ADMIN_GROUP", "").strip(),
        oidc_auto_register=_env_bool("OIDC_AUTO_REGISTER", True),
        twitter_bin=os.getenv("TWITTER_CLI_BIN", "twitter").strip() or "twitter",
        allow_local_browser_cookies=_env_bool("ALLOW_LOCAL_BROWSER_COOKIES", False),
        default_twitter_browser=os.getenv("TWITTER_BROWSER", "brave").strip().lower(),
        refresh_cooldown_seconds=max(0, _env_int("REFRESH_COOLDOWN_SECONDS", 30)),
        default_fetch_count=max(10, min(200, _env_int("DEFAULT_FETCH_COUNT", 50))),
        typesafe_api_key=os.getenv("TYPESAFE_API_KEY", "").strip(),
        typesafe_base_url=os.getenv("TYPESAFE_BASE_URL", "https://api.typesafe.ai").strip().rstrip("/"),
        typesafe_model=os.getenv("TYPESAFE_MODEL", "jev-latest").strip() or "jev-latest",
        jev_max_concurrency=max(
            1,
            min(
                32,
                _env_int(
                    "JEV_CONCURRENCY",
                    _env_int("JEV_MAX_CONCURRENCY", 14),
                ),
            ),
        ),
        digest_llm_provider=_resolve_env_digest_provider(),
        digest_llm_api_key=_resolve_env_digest_api_key(),
        digest_llm_model=os.getenv("DIGEST_LLM_MODEL", "").strip(),
        digest_llm_base_url=os.getenv("DIGEST_LLM_BASE_URL", "").strip().rstrip("/"),
        digest_llm_reasoning_effort=_resolve_env_digest_reasoning_effort(),
        allow_private_llm_base_urls=_env_bool("ALLOW_PRIVATE_LLM_BASE_URLS", False),
        forwarded_allow_ips=(
            os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16").strip()
            or "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
        ),
        enable_api_docs=_env_bool("ENABLE_API_DOCS", False),
        allow_background_refresh=_env_bool("ALLOW_BACKGROUND_REFRESH", True),
        background_refresh_tick_seconds=max(5, _env_int("BACKGROUND_REFRESH_TICK_SECONDS", 60)),
        background_refresh_inactive_days=max(1, _env_int("BACKGROUND_REFRESH_INACTIVE_DAYS", 7)),
        background_refresh_batch_count=max(10, min(50, _env_int("BACKGROUND_REFRESH_BATCH_COUNT", 25))),
        background_refresh_min_interval_minutes=max(5, _env_int("BACKGROUND_REFRESH_MIN_INTERVAL_MINUTES", 15)),
        allow_scheduled_digests=_env_bool("ALLOW_SCHEDULED_DIGESTS", True),
        digest_scheduler_tick_seconds=max(5, _env_int("DIGEST_SCHEDULER_TICK_SECONDS", 60)),
        digest_scheduler_inactive_days=max(1, _env_int("DIGEST_SCHEDULER_INACTIVE_DAYS", 14)),
        thread_cache_ttl_seconds=max(0, min(1800, _env_int("THREAD_CACHE_TTL_SECONDS", 240))),
        profile_cache_ttl_seconds=max(0, min(1800, _env_int("PROFILE_CACHE_TTL_SECONDS", 300))),
        twitter_in_process=_env_bool("TWITTER_IN_PROCESS", True),
        extension_dir=extension_dir,
    )


def _resolve_env_digest_provider() -> str:
    raw = os.getenv("DIGEST_LLM_PROVIDER", "").strip().lower()
    if raw in {"openai", "deepseek", "anthropic", "gemini"}:
        return raw
    return ""


def _resolve_env_digest_reasoning_effort() -> str:
    raw = os.getenv("DIGEST_LLM_REASONING_EFFORT", "default").strip().lower()
    if raw in {"default", "none", "low", "medium", "high", "max"}:
        return raw
    return "default"


def _resolve_env_digest_api_key() -> str:
    explicit = os.getenv("DIGEST_LLM_API_KEY", "").strip()
    if explicit:
        return explicit
    # Only inherit provider-specific env keys when DIGEST_LLM_PROVIDER is explicitly configured
    provider = _resolve_env_digest_provider()
    if provider == "openai":
        return os.getenv("OPENAI_API_KEY", "").strip()
    if provider == "deepseek":
        return os.getenv("DEEPSEEK_API_KEY", "").strip()
    if provider == "anthropic":
        return os.getenv("ANTHROPIC_API_KEY", "").strip()
    if provider == "gemini":
        return os.getenv("GEMINI_API_KEY", "").strip()
    return ""
