"""Authentication, session management, bearer tokens, and optional ForwardAuth."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import secrets
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException, Request, Response, status

from .config import Settings
from .db import Database, utc_now_iso
from .digest_llm import normalize_reasoning_effort
from .models import UserPublic
from .translation import get_user_target_lang

_ph = PasswordHasher()
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,47}$")
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,255}$")
_LEGACY_SESSION_COOKIE_NAMES = ("x_curator_session",)
VALID_API_TOKEN_SCOPES = frozenset({"full", "cookie_sync"})
ALLOWED_COOKIE_SYNC_ENDPOINTS = frozenset(
    {
        ("PUT", "/api/twitter/credentials"),
        ("GET", "/api/twitter/status"),
    }
)
_ACTIVITY_TOUCH_INTERVAL_SECONDS = 300.0
_activity_touch_lock = threading.Lock()
_activity_last_touched: dict[tuple[str, str], float] = {}


def touch_user_activity(db: Database, user_id: str, *, force: bool = False) -> None:
    """Throttled update of users.last_active_at so background refresh skips abandoned accounts."""
    now_mono = time.monotonic()
    cache_key = (str(db.db_path), user_id)
    with _activity_touch_lock:
        prev = _activity_last_touched.get(cache_key)
        if not force and prev is not None and (now_mono - prev) < _ACTIVITY_TOUCH_INTERVAL_SECONDS:
            return
        if len(_activity_last_touched) > 4096:
            _activity_last_touched.clear()
        _activity_last_touched[cache_key] = now_mono
    try:
        with db.write() as conn:
            conn.execute(
                "UPDATE users SET last_active_at = ? WHERE id = ?",
                (utc_now_iso(), user_id),
            )
    except Exception:
        pass


def is_trusted_proxy_peer(peer_host: str | None, forwarded_allow_ips: str) -> bool:
    """Return True if `peer_host` is allowed to supply X-Forwarded-* headers."""
    if not peer_host:
        return False
    host = peer_host.strip()
    if host == "testclient":
        return True
    entries = [e.strip() for e in (forwarded_allow_ips or "").split(",") if e.strip()]
    if "*" in entries:
        return True
    try:
        peer_ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return host in entries
    for entry in entries:
        try:
            if "/" in entry:
                if peer_ip in ipaddress.ip_network(entry, strict=False):
                    return True
            else:
                if peer_ip == ipaddress.ip_address(entry):
                    return True
        except ValueError:
            continue
    return False


class AuthRateLimiter:
    """Lightweight thread-safe in-memory sliding-window rate limiter for auth endpoints."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}

    def check(self, bucket: str, key: str, *, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket_key = (bucket, key or "unknown")
        with self._lock:
            if len(self._buckets) > 4096:
                stale_keys = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for sk in stale_keys:
                    self._buckets.pop(sk, None)
            dq = self._buckets.setdefault(bucket_key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many authentication attempts. Please try again shortly.",
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def normalize_username(raw: str) -> str:
    cleaned = raw.strip().lower()
    if not _USERNAME_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username must be 2-48 characters using letters, numbers, '.', '_', or '-'.",
        )
    return cleaned


def sanitize_username_for_provisioning(raw: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw.strip().lower()).strip("._-")
    if len(base) < 2:
        base = f"user_{secrets.token_hex(3)}"
    return base[:44]


def get_public_base_url(request: Request, settings: Settings) -> str:
    """Return the canonical public base URL.

    Strongly prefers `APP_PUBLIC_URL` (recommended behind SWAG/reverse proxies for OIDC
    callbacks and invite links). Falls back to trusted proxy headers / Host header only
    when `APP_PUBLIC_URL` is unset.
    """
    if settings.app_public_url:
        return settings.app_public_url.rstrip("/")

    proxy_trusted = bool(getattr(request.state, "trusted_proxy", False))
    if not proxy_trusted and request.client:
        proxy_trusted = is_trusted_proxy_peer(request.client.host, settings.forwarded_allow_ips)

    forwarded_proto = (
        request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if proxy_trusted
        else ""
    )
    scheme = forwarded_proto if forwarded_proto in {"http", "https"} else request.url.scheme

    forwarded_host = (
        request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        if proxy_trusted
        else ""
    )
    raw_host = forwarded_host or request.headers.get("host", "").strip() or request.url.netloc
    if not _SAFE_HOST_RE.match(raw_host):
        raw_host = request.url.netloc or "localhost"
    return f"{scheme}://{raw_host}".rstrip("/")


def is_https_request(request: Request, settings: Settings) -> bool:
    if settings.cookie_secure_override == "true":
        return True
    if settings.cookie_secure_override == "false":
        return False
    return get_public_base_url(request, settings).startswith("https://")


def get_client_ip(request: Request) -> str:
    if request.client:
        return request.client.host
    return ""


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except json.JSONDecodeError:
        pass
    return []


def user_row_to_public(row: dict[str, Any]) -> UserPublic:
    return UserPublic(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        email=row.get("email"),
        role="admin" if row.get("role") == "admin" else "member",
        is_active=bool(row.get("is_active", 1)),
        has_oidc=bool(row.get("oidc_sub")),
        has_password=bool(row.get("password_hash")),
        x_connected=bool(row.get("x_cookies_enc")) or bool(row.get("x_use_local_browser")),
        x_screen_name=row.get("x_screen_name"),
        x_display_name=row.get("x_display_name"),
        x_profile_image_url=row.get("x_profile_image_url"),
        x_use_local_browser=bool(row.get("x_use_local_browser", 0)),
        x_local_browser=row.get("x_local_browser"),
        x_connected_at=row.get("x_connected_at"),
        has_personal_typesafe_key=bool(row.get("typesafe_api_key_enc")),
        typesafe_model=row.get("typesafe_model"),
        has_personal_digest_llm_key=bool(row.get("digest_llm_api_key_enc")),
        digest_llm_provider=row.get("digest_llm_provider"),
        digest_llm_model=row.get("digest_llm_model"),
        digest_llm_base_url=row.get("digest_llm_base_url"),
        digest_llm_reasoning_effort=normalize_reasoning_effort(row.get("digest_llm_reasoning_effort")) or "default",
        filter_promoted=bool(row.get("filter_promoted", 1)),
        excluded_langs=_parse_json_list(row.get("excluded_langs_json")),
        muted_handles=_parse_json_list(row.get("muted_handles_json")),
        muted_keywords=_parse_json_list(row.get("muted_keywords_json")),
        auto_refresh_minutes=int(row.get("auto_refresh_minutes") or 0),
        last_active_at=row.get("last_active_at"),
        bg_refresh_last_run_at=row.get("bg_refresh_last_run_at"),
        bg_refresh_status=row.get("bg_refresh_status"),
        bg_refresh_note=row.get("bg_refresh_note"),
        bg_refresh_backoff_until=row.get("bg_refresh_backoff_until"),
        filter_comments=bool(row.get("filter_comments", 1)),
        infinite_scroll=bool(row.get("infinite_scroll", 1)),
        auto_translate=bool(row.get("auto_translate", 0)),
        translate_target_lang=get_user_target_lang(row),
        theme=row.get("theme") or "lights-out",
        default_peek_mode=row.get("default_peek_mode") or "clean",
        created_at=row["created_at"],
    )


def count_users(db: Database) -> int:
    row = db.fetch_one("SELECT COUNT(*) AS cnt FROM users")
    return int(row["cnt"]) if row else 0


def get_user_by_id(db: Database, user_id: str) -> dict[str, Any] | None:
    return db.fetch_one("SELECT * FROM users WHERE id = ?", (user_id,))


def get_user_by_username(db: Database, username: str) -> dict[str, Any] | None:
    return db.fetch_one("SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (username.strip(),))


def ensure_unique_username(db: Database, desired: str) -> str:
    base = sanitize_username_for_provisioning(desired)
    candidate = base
    suffix = 2
    while get_user_by_username(db, candidate) is not None:
        candidate = f"{base[:40]}_{suffix}"
        suffix += 1
    return candidate


def create_user(
    db: Database,
    *,
    username: str,
    display_name: str,
    email: str | None = None,
    password: str | None = None,
    role: str = "member",
    oidc_sub: str | None = None,
    oidc_issuer: str | None = None,
    forward_auth_user: str | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    user_id = str(uuid.uuid4())
    pw_hash = hash_password(password) if password else None
    clean_display = display_name.strip() or username
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO users (
                id, username, display_name, email, password_hash, role, is_active,
                oidc_sub, oidc_issuer, forward_auth_user, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                username,
                clean_display,
                email.strip() if email else None,
                pw_hash,
                role,
                oidc_sub,
                oidc_issuer,
                forward_auth_user,
                now,
                now,
            ),
        )
    created = get_user_by_id(db, user_id)
    assert created is not None
    return created


def create_session(
    db: Database,
    settings: Settings,
    user_id: str,
    request: Request,
    response: Response,
) -> str:
    raw_token = secrets.token_urlsafe(36)
    token_hash = hash_token(raw_token)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires = now + timedelta(days=settings.session_ttl_days)
    now_iso = now.isoformat().replace("+00:00", "Z")
    expires_iso = expires.isoformat().replace("+00:00", "Z")

    with db.write() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso,))
        conn.execute(
            """
            INSERT INTO sessions (token_hash, user_id, created_at, expires_at, last_seen_at, user_agent, ip_address)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_hash,
                user_id,
                now_iso,
                expires_iso,
                now_iso,
                (request.headers.get("user-agent") or "")[:255],
                get_client_ip(request)[:64],
            ),
        )
        conn.execute("UPDATE users SET last_active_at = ? WHERE id = ?", (now_iso, user_id))

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request, settings),
        max_age=settings.session_ttl_days * 86400,
        path="/",
    )
    return raw_token


def extract_session_cookie_token(settings: Settings, request: Request) -> str | None:
    return _extract_session_cookie(settings, request)


def _extract_session_cookie(settings: Settings, request: Request) -> str | None:
    raw = request.cookies.get(settings.session_cookie_name)
    if raw:
        return raw
    for legacy_name in _LEGACY_SESSION_COOKIE_NAMES:
        if legacy_name != settings.session_cookie_name:
            legacy_val = request.cookies.get(legacy_name)
            if legacy_val:
                return legacy_val
    return None


def delete_session(
    db: Database,
    settings: Settings,
    request: Request,
    response: Response,
) -> None:
    raw_token = _extract_session_cookie(settings, request)
    if raw_token:
        with db.write() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw_token),))
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        samesite="lax",
    )
    for legacy_name in _LEGACY_SESSION_COOKIE_NAMES:
        if legacy_name != settings.session_cookie_name and legacy_name in request.cookies:
            response.delete_cookie(
                key=legacy_name,
                path="/",
                samesite="lax",
            )


def create_api_token(
    db: Database,
    user_id: str,
    name: str,
    *,
    scope: str = "full",
) -> tuple[dict[str, Any], str]:
    clean_scope = scope.strip().lower()
    if clean_scope not in VALID_API_TOKEN_SCOPES:
        raise ValueError(f"Unsupported API token scope: {scope!r}")
    raw_token = f"cx_{secrets.token_urlsafe(32)}"
    token_id = str(uuid.uuid4())
    token_prefix = raw_token[:11]
    now = utc_now_iso()
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO api_tokens (id, user_id, name, scope, token_prefix, token_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (token_id, user_id, name.strip()[:64], clean_scope, token_prefix, hash_token(raw_token), now),
        )
    row = db.fetch_one(
        "SELECT id, name, scope, token_prefix, created_at, last_used_at, revoked_at FROM api_tokens WHERE id = ?",
        (token_id,),
    )
    assert row is not None
    return row, raw_token


def _resolve_bearer_user(db: Database, auth_header: str) -> tuple[dict[str, Any], str] | None:
    parts = auth_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    raw_token = parts[1].strip()
    if not raw_token:
        return None
    row = db.fetch_one(
        """
        SELECT t.id AS token_id, COALESCE(t.scope, 'full') AS token_scope, u.*
        FROM api_tokens t
        JOIN users u ON u.id = t.user_id
        WHERE t.token_hash = ? AND t.revoked_at IS NULL
        """,
        (hash_token(raw_token),),
    )
    if not row or not row.get("is_active"):
        return None
    token_id = row.pop("token_id")
    token_scope = str(row.pop("token_scope", "full") or "full")
    with db.write() as conn:
        conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (utc_now_iso(), token_id))
    return row, token_scope


def _resolve_session_user(db: Database, settings: Settings, request: Request) -> dict[str, Any] | None:
    raw_token = _extract_session_cookie(settings, request)
    if not raw_token:
        return None
    now_iso = utc_now_iso()
    t_hash = hash_token(raw_token)
    row = db.fetch_one(
        """
        SELECT u.*, s.expires_at AS session_expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?
        """,
        (t_hash,),
    )
    if not row:
        return None
    if row["session_expires_at"] < now_iso:
        with db.write() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
        return None
    row.pop("session_expires_at", None)
    if not row.get("is_active"):
        return None
    return row


def _resolve_forward_auth_user(db: Database, settings: Settings, request: Request) -> dict[str, Any] | None:
    # Strictly off unless explicitly enabled via TRUSTED_PROXY_AUTH=true.
    if not settings.trusted_proxy_auth:
        return None
    remote_user = (request.headers.get("remote-user") or "").strip()
    if not remote_user:
        return None
    remote_email = (request.headers.get("remote-email") or "").strip() or None
    remote_name = (request.headers.get("remote-name") or "").strip() or remote_user
    remote_groups_raw = request.headers.get("remote-groups") or ""
    groups = {g.strip().lower() for g in remote_groups_raw.split(",") if g.strip()}

    existing = db.fetch_one(
        "SELECT * FROM users WHERE LOWER(forward_auth_user) = LOWER(?) OR LOWER(username) = LOWER(?)",
        (remote_user, remote_user),
    )
    if existing:
        if not existing.get("is_active"):
            return None
        if not existing.get("forward_auth_user"):
            with db.write() as conn:
                conn.execute(
                    "UPDATE users SET forward_auth_user = ?, updated_at = ? WHERE id = ?",
                    (remote_user.lower(), utc_now_iso(), existing["id"]),
                )
            existing["forward_auth_user"] = remote_user.lower()
        return existing

    is_first = count_users(db) == 0
    admin_group = settings.trusted_proxy_admin_group.lower()
    role = "admin" if (is_first or (admin_group and admin_group in groups)) else "member"
    username = ensure_unique_username(db, remote_user)
    return create_user(
        db,
        username=username,
        display_name=remote_name,
        email=remote_email,
        role=role,
        forward_auth_user=remote_user.lower(),
    )


def resolve_optional_user(
    request: Request,
    *,
    allow_cookie_sync: bool = False,
) -> dict[str, Any] | None:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings

    auth_header = request.headers.get("authorization")
    if auth_header:
        resolved = _resolve_bearer_user(db, auth_header)
        if resolved is not None:
            user, token_scope = resolved
            if token_scope != "full":
                endpoint = (request.method.upper(), request.url.path.rstrip("/") or "/")
                if (
                    token_scope != "cookie_sync"
                    or not allow_cookie_sync
                    or endpoint not in ALLOWED_COOKIE_SYNC_ENDPOINTS
                ):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="This API token is restricted to X cookie sync only.",
                    )
            request.state.auth_token_scope = token_scope
            touch_user_activity(db, user["id"])
            return user

    user = _resolve_session_user(db, settings, request)
    if user is not None:
        request.state.auth_token_scope = "full"
        touch_user_activity(db, user["id"])
        return user

    user = _resolve_forward_auth_user(db, settings, request)
    if user is not None:
        request.state.auth_token_scope = "full"
        touch_user_activity(db, user["id"])
    return user


def get_current_user(request: Request) -> dict[str, Any]:
    user = resolve_optional_user(request, allow_cookie_sync=False)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user


def get_cookie_sync_user(request: Request) -> dict[str, Any]:
    """Allow full-access users OR least-privilege `cookie_sync` tokens on allowlisted X sync routes."""
    user = resolve_optional_user(request, allow_cookie_sync=True)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user


def require_admin(request: Request) -> dict[str, Any]:
    user = get_current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return user
