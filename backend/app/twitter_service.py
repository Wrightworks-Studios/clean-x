"""Read-only twitter-cli subprocess integration, cookie handling, and SQLite tweet caching."""

from __future__ import annotations

import asyncio
import contextvars
import html
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status

from .config import Settings
from .cookie_parser import (
    looks_like_curl_or_headers,
    parse_cookie_pairs,
    parse_x_credentials_input,
    sanitize_cookie_header,
    unquote_cookie_value,
)
from .crypto import CryptoManager
from .db import Database, utc_now_iso
from .twitter_inprocess import InProcessTwitterPool

logger = logging.getLogger(__name__)
_bg_fetch_var: contextvars.ContextVar[bool] = contextvars.ContextVar("_cleanx_bg_fetch", default=False)

# Explicit allowlist of strictly read-only twitter-cli commands.
ALLOWED_READ_SUBCOMMANDS = frozenset(
    {"status", "feed", "bookmarks", "tweet", "user", "user-posts", "search"}
)

# Minimal allowlist of parent environment variables safe to pass to the twitter-cli subprocess.
# Never passes APP_SECRET_KEY, TYPESAFE_API_KEY, OIDC_CLIENT_SECRET, DIGEST_LLM_API_KEY, etc.
_ALLOWED_SUBPROCESS_ENV_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "TZ",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
    }
)

_ALLOWED_BROWSERS = frozenset({"brave", "chrome", "arc", "edge", "firefox", "vivaldi", "zen"})
_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")
_TWEET_ID_RE = re.compile(r"^\d{1,30}$")
_CURSOR_RE = re.compile(r"^[\x21-\x7e]{1,512}$")


def validate_cursor(cursor: str | None) -> str | None:
    """Strictly validate a twitter-cli pagination cursor (printable ASCII non-whitespace, <= 512 chars)."""
    if cursor is None:
        return None
    if not isinstance(cursor, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid pagination cursor")
    if cursor == "":
        return None
    if len(cursor) > 512 or not _CURSOR_RE.match(cursor):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid pagination cursor")
    return cursor


def parse_cookie_header(raw: str) -> dict[str, str]:
    return parse_cookie_pairs(raw)


def normalize_x_credentials(
    *,
    auth_token: str | None,
    ct0: str | None,
    cookie_string: str | None,
    raw_input: str | None = None,
) -> dict[str, str]:
    tok = unquote_cookie_value(auth_token or "")
    csrf = unquote_cookie_value(ct0 or "")

    # Support Paste-as-cURL (bash/cmd), raw HTTP headers, or Cookie strings via raw_input
    # or when a cURL command / header block is pasted directly into cookie_string.
    candidate_raw = (raw_input or "").strip()
    if candidate_raw or looks_like_curl_or_headers(cookie_string):
        parsed_res = parse_x_credentials_input(candidate_raw or cookie_string)
        resolved_auth = tok or (parsed_res.auth_token or "")
        resolved_ct0 = csrf or (parsed_res.ct0 or "")
        if not resolved_auth or not resolved_ct0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=parsed_res.error or "Cookie header must include both 'auth_token' and 'ct0'.",
            )
        rebuilt = parse_cookie_pairs(parsed_res.cookie_string or "")
        rebuilt["auth_token"] = resolved_auth
        rebuilt["ct0"] = resolved_ct0
        effective_cookie = "; ".join(f"{k}={v}" for k, v in rebuilt.items())
        return {
            "auth_token": resolved_auth,
            "ct0": resolved_ct0,
            "cookie_string": effective_cookie,
        }

    raw_cookie = sanitize_cookie_header(cookie_string or "")
    if raw_cookie:
        parsed = parse_cookie_header(raw_cookie)
        resolved_auth = tok or parsed.get("auth_token", "")
        resolved_ct0 = csrf or parsed.get("ct0", "")
        if not resolved_auth or not resolved_ct0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cookie header must include both 'auth_token' and 'ct0'.",
            )
        if parsed.get("auth_token") != resolved_auth or parsed.get("ct0") != resolved_ct0:
            rebuilt = dict(parsed)
            rebuilt["auth_token"] = resolved_auth
            rebuilt["ct0"] = resolved_ct0
            effective_cookie = "; ".join(f"{k}={v}" for k, v in rebuilt.items())
        else:
            effective_cookie = raw_cookie
        return {
            "auth_token": resolved_auth,
            "ct0": resolved_ct0,
            "cookie_string": effective_cookie,
        }

    if tok and csrf:
        return {"auth_token": tok, "ct0": csrf}

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Provide a cURL command, a full Cookie header, or both auth_token and ct0.",
    )


def unescape_html_text(raw: Any) -> str:
    """Single-pass HTML entity unescaping for X GraphQL text fields (100% plain-text, no HTML parsing)."""
    if raw is None:
        return ""
    text = str(raw)
    if "&" not in text:
        return text
    return html.unescape(text)


def _normalize_media_list(media_raw: Any) -> list[dict[str, Any]]:
    media_list: list[dict[str, Any]] = []
    if not isinstance(media_raw, list):
        return media_list
    for item in media_raw:
        if not isinstance(item, dict):
            continue
        primary_url = (
            item.get("url")
            or item.get("media_url_https")
            or item.get("mediaUrlHttps")
            or item.get("preview_image_url")
            or item.get("previewImageUrl")
            or item.get("thumbnail_url")
            or item.get("thumbnailUrl")
            or ""
        )
        poster_url = (
            item.get("posterUrl")
            or item.get("poster_url")
            or item.get("preview_image_url")
            or item.get("previewImageUrl")
            or item.get("thumbnail_url")
            or item.get("thumbnailUrl")
        )
        if not primary_url and not poster_url:
            continue
        raw_alt = item.get("altText") or item.get("alt_text")
        alt_text = unescape_html_text(raw_alt) if isinstance(raw_alt, str) and raw_alt else None
        media_list.append(
            {
                "type": str(item.get("type") or "photo"),
                "url": str(primary_url or poster_url or ""),
                "width": item.get("width"),
                "height": item.get("height"),
                "posterUrl": str(poster_url) if poster_url else None,
                "altText": alt_text,
                "durationMs": item.get("durationMs") or item.get("duration_ms"),
                "adultContent": bool(item.get("adultContent", False)),
                "graphicViolence": bool(item.get("graphicViolence", False)),
                "otherWarning": bool(item.get("otherWarning", False)),
            }
        )
    return media_list


def normalize_tweet(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a tweet object from twitter-cli JSON into our canonical dict."""
    author_raw = raw.get("author") or {}
    metrics_raw = raw.get("metrics") or {}
    media_raw = raw.get("media") or []
    quoted_raw = raw.get("quotedTweet")

    quoted_tweet = None
    if isinstance(quoted_raw, dict) and (
        quoted_raw.get("id") or quoted_raw.get("text") or quoted_raw.get("media")
    ):
        q_author = quoted_raw.get("author") or {}
        q_media = _normalize_media_list(quoted_raw.get("media"))
        q_urls = [str(u) for u in (quoted_raw.get("urls") or []) if u]
        q_lang = str(quoted_raw.get("lang") or "").strip().lower()
        q_created_at = str(quoted_raw.get("createdAt") or "")
        q_created_iso = str(quoted_raw.get("createdAtISO") or "")
        if not q_created_iso and q_created_at:
            q_created_iso = _parse_twitter_date_to_iso(q_created_at)
        q_handle = str(q_author.get("screenName") or q_author.get("username") or "").lstrip("@")
        quoted_tweet = {
            "id": str(quoted_raw.get("id") or ""),
            "text": unescape_html_text(quoted_raw.get("text")),
            "author": {
                "id": str(q_author.get("id") or ""),
                "name": unescape_html_text(q_author.get("name")),
                "screenName": q_handle,
                "profileImageUrl": str(q_author.get("profileImageUrl") or ""),
                "verified": bool(q_author.get("verified", False)),
            },
            "possiblySensitive": bool(quoted_raw.get("possiblySensitive", False)),
        }
        if q_media:
            quoted_tweet["media"] = q_media
        if q_urls:
            quoted_tweet["urls"] = q_urls
        if q_lang:
            quoted_tweet["lang"] = q_lang
        if q_created_at:
            quoted_tweet["createdAt"] = q_created_at
        if q_created_iso:
            quoted_tweet["createdAtISO"] = q_created_iso
        if quoted_raw.get("articleTitle"):
            quoted_tweet["articleTitle"] = unescape_html_text(quoted_raw.get("articleTitle"))

    media_list = _normalize_media_list(media_raw)

    created_iso = str(raw.get("createdAtISO") or "")
    created_at = str(raw.get("createdAt") or "")
    if not created_iso and created_at:
        created_iso = _parse_twitter_date_to_iso(created_at)

    author_handle = str(author_raw.get("screenName") or author_raw.get("username") or "").lstrip("@")
    raw_article_title = raw.get("articleTitle")
    article_title = unescape_html_text(raw_article_title) if isinstance(raw_article_title, str) and raw_article_title else None
    return {
        "id": str(raw.get("id") or ""),
        "text": unescape_html_text(raw.get("text")),
        "author": {
            "id": str(author_raw.get("id") or ""),
            "name": unescape_html_text(author_raw.get("name") or author_handle),
            "screenName": author_handle,
            "profileImageUrl": str(author_raw.get("profileImageUrl") or ""),
            "verified": bool(author_raw.get("verified", False)),
            "followers": int(author_raw.get("followers") or 0),
            "following": int(author_raw.get("following") or 0),
        },
        "metrics": {
            "likes": int(metrics_raw.get("likes") or 0),
            "retweets": int(metrics_raw.get("retweets") or 0),
            "replies": int(metrics_raw.get("replies") or 0),
            "quotes": int(metrics_raw.get("quotes") or 0),
            "views": int(metrics_raw.get("views") or 0),
            "bookmarks": int(metrics_raw.get("bookmarks") or 0),
        },
        "createdAt": created_at,
        "createdAtISO": created_iso,
        "media": media_list,
        "urls": [str(u) for u in (raw.get("urls") or []) if u],
        "isRetweet": bool(raw.get("isRetweet", False)),
        "retweetedBy": raw.get("retweetedBy"),
        "lang": str(raw.get("lang") or "").strip().lower(),
        "isPromoted": bool(raw.get("isPromoted", False)),
        "possiblySensitive": bool(raw.get("possiblySensitive", False)),
        "conversationId": raw.get("conversationId"),
        "inReplyToStatusId": raw.get("inReplyToStatusId"),
        "inReplyToScreenName": raw.get("inReplyToScreenName"),
        "articleTitle": article_title,
        "quotedTweet": quoted_tweet,
    }


def _parse_twitter_date_to_iso(raw_date: str) -> str:
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return ""


def parse_twitter_cli_json(stdout: str, stderr: str = "", returncode: int = 0) -> dict[str, Any]:
    """Parse twitter-cli structured --json output, raising clean HTTP errors on failure."""
    raw = stdout.strip()
    if not raw:
        if stderr.strip():
            logger.warning("twitter-cli exited with status %s and empty stdout: %s", returncode, stderr.strip()[:400])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="X.com request returned an empty response. Check your X connection and try again.",
        )

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        # Sometimes rich warnings leak before JSON; try finding first JSON object/array
        first_brace = raw.find("{")
        first_bracket = raw.find("[")
        starts = [i for i in (first_brace, first_bracket) if i >= 0]
        if starts:
            try:
                payload = json.loads(raw[min(starts) :])
            except json.JSONDecodeError:
                logger.warning("Failed to parse twitter-cli JSON output (rc=%s): %s", returncode, raw[:400])
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Failed to parse X.com response from twitter-cli.",
                ) from exc
        else:
            logger.warning("Failed to parse twitter-cli JSON output (rc=%s): %s", returncode, raw[:400])
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to parse X.com response from twitter-cli.",
            ) from exc

    if isinstance(payload, dict) and payload.get("ok") is False:
        err = payload.get("error") or {}
        code = str(err.get("code") or "twitter_error")
        msg = str(err.get("message") or "X.com request failed")[:200]
        logger.warning("twitter-cli returned error [%s]: %s", code, msg)
        http_status = (
            status.HTTP_401_UNAUTHORIZED
            if code in {"auth_error", "authentication_error", "not_authenticated"}
            else status.HTTP_429_TOO_MANY_REQUESTS
            if code in {"rate_limited", "rate_limit"}
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(status_code=http_status, detail=f"[{code}] {msg}")

    if returncode != 0 and not (isinstance(payload, dict) and payload.get("ok") is True):
        logger.warning("twitter-cli exited with code %s: %s", returncode, stderr.strip()[:400])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="X.com upstream request failed via twitter-cli.",
        )

    if isinstance(payload, list):
        return {"data": payload, "pagination": {}}

    if isinstance(payload, dict):
        return {
            "data": payload.get("data", payload),
            "pagination": payload.get("pagination") or {},
        }

    raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Unexpected twitter-cli response shape")


class TwitterService:
    """Executes strictly read-only twitter-cli operations per user (in-process with isolated sessions) and caches tweets in SQLite."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        crypto: CryptoManager,
        *,
        inprocess_pool: InProcessTwitterPool | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.crypto = crypto
        self.inprocess_pool = inprocess_pool or InProcessTwitterPool()
        # Lightweight per-(user_id, handle_lower) rest_id hint to avoid duplicate UserByScreenName calls
        self._handle_rest_ids: dict[tuple[str, str], tuple[str, float]] = {}

    def close(self) -> None:
        self.inprocess_pool.close()

    def invalidate_user_session(self, user_id: str) -> None:
        self.inprocess_pool.invalidate_user(user_id)
        for key in [k for k in self._handle_rest_ids.keys() if k[0] == user_id]:
            self._handle_rest_ids.pop(key, None)

    def _resolve_user_creds_for_inprocess(self, user: dict[str, Any]) -> tuple[dict[str, str] | None, bool]:
        """Return (creds_dict, used_local_browser) for in-process execution, or raise 400 if disconnected."""
        enc = user.get("x_cookies_enc")
        if enc:
            creds = self.crypto.decrypt_json(enc)
            if creds.get("auth_token") and creds.get("ct0"):
                out: dict[str, str] = {
                    "auth_token": str(creds["auth_token"]),
                    "ct0": str(creds["ct0"]),
                }
                if creds.get("cookie_string"):
                    out["cookie_string"] = str(creds["cookie_string"])
                return out, False

        if self.settings.allow_local_browser_cookies and user.get("x_use_local_browser"):
            browser = (user.get("x_local_browser") or self.settings.default_twitter_browser or "brave").strip().lower()
            if browser in _ALLOWED_BROWSERS:
                extracted = self.inprocess_pool.get_or_extract_local_browser_cookies(user["id"], browser)
                if extracted:
                    return extracted, True
                return None, True

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your X.com account is not connected yet. Add your X cookies in Settings → X Account.",
        )

    def _build_env_for_user(self, user: dict[str, Any]) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k in _ALLOWED_SUBPROCESS_ENV_KEYS or k.startswith("LC_")
        }
        env["OUTPUT"] = "json"
        env["PYTHONUNBUFFERED"] = "1"

        enc = user.get("x_cookies_enc")
        if enc:
            creds = self.crypto.decrypt_json(enc)
            if creds.get("cookie_string"):
                env["TWITTER_COOKIE_STRING"] = str(creds["cookie_string"])
            if creds.get("auth_token"):
                env["TWITTER_AUTH_TOKEN"] = str(creds["auth_token"])
            if creds.get("ct0"):
                env["TWITTER_CT0"] = str(creds["ct0"])
            return env

        if self.settings.allow_local_browser_cookies and user.get("x_use_local_browser"):
            browser = (user.get("x_local_browser") or self.settings.default_twitter_browser or "brave").strip().lower()
            if browser in _ALLOWED_BROWSERS:
                env["TWITTER_BROWSER"] = browser
            return env

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your X.com account is not connected yet. Add your X cookies in Settings → X Account.",
        )

    async def _run_subprocess_cli(self, user: dict[str, Any], args: list[str], timeout: float = 45.0) -> dict[str, Any]:
        if not args or args[0] not in ALLOWED_READ_SUBCOMMANDS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only read-only X.com commands are permitted in Clean-X.",
            )

        env = self._build_env_for_user(user)
        cmd = [self.settings.twitter_bin, *args]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except FileNotFoundError as exc:
            logger.error("twitter-cli binary '%s' not found on PATH", self.settings.twitter_bin)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="twitter-cli binary is not installed or not found on the server.",
            ) from exc
        except asyncio.TimeoutError as exc:
            try:
                proc.kill()
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Timed out waiting for X.com response via twitter-cli.",
            ) from exc

        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")
        return parse_twitter_cli_json(stdout, stderr, proc.returncode or 0)

    async def _run_cli(self, user: dict[str, Any], args: list[str], timeout: float = 45.0) -> dict[str, Any]:
        if not args or args[0] not in ALLOWED_READ_SUBCOMMANDS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only read-only X.com commands are permitted in Clean-X.",
            )

        if self.settings.twitter_in_process:
            creds, used_local_browser = self._resolve_user_creds_for_inprocess(user)
            if creds is not None:
                profile_hint: str | None = None
                if args[0] == "user-posts" and len(args) > 1:
                    h_key = (user["id"], args[1].strip().lstrip("@").lower())
                    cached_hint = self._handle_rest_ids.get(h_key)
                    if cached_hint and (datetime.now(timezone.utc).timestamp() - cached_hint[1]) <= max(
                        60, self.settings.profile_cache_ttl_seconds
                    ):
                        profile_hint = cached_hint[0]
                is_bg = _bg_fetch_var.get()
                return await self.inprocess_pool.execute_read_command(
                    user_id=user["id"],
                    creds=creds,
                    args=args,
                    timeout=timeout,
                    max_retries_override=0 if is_bg else None,
                    profile_user_id_hint=profile_hint,
                )
            if used_local_browser:
                # Clean fallback to allowlisted subprocess ONLY for local browser cookie extraction
                return await self._run_subprocess_cli(user, args, timeout=timeout)

        return await self._run_subprocess_cli(user, args, timeout=timeout)

    def save_user_credentials(
        self,
        user_id: str,
        *,
        auth_token: str | None = None,
        ct0: str | None = None,
        cookie_string: str | None = None,
        raw_input: str | None = None,
        use_local_browser: bool = False,
        local_browser: str | None = None,
    ) -> None:
        now = utc_now_iso()
        if use_local_browser:
            if not self.settings.allow_local_browser_cookies:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Local browser cookie extraction is disabled on this server.",
                )
            browser = (local_browser or self.settings.default_twitter_browser or "brave").strip().lower()
            if browser not in _ALLOWED_BROWSERS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Unsupported browser '{browser}'.",
                )
            with self.db.write() as conn:
                conn.execute(
                    """
                    UPDATE users
                    SET x_cookies_enc = NULL, x_use_local_browser = 1, x_local_browser = ?,
                        x_connected_at = ?,
                        bg_refresh_status = NULL, bg_refresh_note = NULL, bg_refresh_backoff_until = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (browser, now, now, user_id),
                )
            self.invalidate_user_session(user_id)
            return

        creds = normalize_x_credentials(
            auth_token=auth_token,
            ct0=ct0,
            cookie_string=cookie_string,
            raw_input=raw_input,
        )
        encrypted = self.crypto.encrypt_json(creds)
        with self.db.write() as conn:
            conn.execute(
                """
                UPDATE users
                SET x_cookies_enc = ?, x_use_local_browser = 0, x_local_browser = NULL,
                    x_connected_at = ?,
                    bg_refresh_status = NULL, bg_refresh_note = NULL, bg_refresh_backoff_until = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (encrypted, now, now, user_id),
            )
        self.invalidate_user_session(user_id)

    def clear_user_credentials(self, user_id: str) -> None:
        now = utc_now_iso()
        with self.db.write() as conn:
            conn.execute(
                """
                UPDATE users
                SET x_cookies_enc = NULL, x_use_local_browser = 0, x_local_browser = NULL,
                    x_screen_name = NULL, x_display_name = NULL, x_profile_image_url = NULL,
                    x_connected_at = NULL,
                    bg_refresh_status = NULL, bg_refresh_note = NULL, bg_refresh_backoff_until = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, user_id),
            )
        self.invalidate_user_session(user_id)

    async def test_connection(self, user: dict[str, Any]) -> dict[str, Any]:
        result = await self._run_cli(user, ["status", "--json"])
        data = result.get("data") or {}
        profile = data.get("user") if isinstance(data, dict) else {}
        if not isinstance(profile, dict):
            profile = {}
        screen_name = str(profile.get("screenName") or profile.get("username") or "").lstrip("@")
        display_name = unescape_html_text(profile.get("name") or screen_name)
        avatar = str(profile.get("profileImageUrl") or "")
        now = utc_now_iso()

        with self.db.write() as conn:
            conn.execute(
                """
                UPDATE users
                SET x_screen_name = ?, x_display_name = ?, x_profile_image_url = ?,
                    x_connected_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (screen_name or None, display_name or None, avatar or None, now, now, user["id"]),
            )
        return {
            "authenticated": bool(data.get("authenticated", True)),
            "screenName": screen_name,
            "name": display_name,
            "profileImageUrl": avatar,
            "followers": int(profile.get("followers") or 0),
            "following": int(profile.get("following") or 0),
            "verified": bool(profile.get("verified", False)),
            "connectedAt": now,
        }

    def get_refresh_cooldown_remaining(self, user_id: str, feed_type: str) -> int:
        configured = self.db.get_setting("refresh_cooldown_seconds")
        cooldown = int(configured) if configured is not None else self.settings.refresh_cooldown_seconds
        if cooldown <= 0:
            return 0
        row = self.db.fetch_one(
            "SELECT last_refresh_at FROM user_feed_state WHERE user_id = ? AND feed_type = ?",
            (user_id, feed_type),
        )
        if not row or not row.get("last_refresh_at"):
            return 0
        try:
            last_dt = datetime.fromisoformat(str(row["last_refresh_at"]).replace("Z", "+00:00"))
            elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
            remaining = int(cooldown - elapsed)
            return max(0, remaining)
        except Exception:
            return 0

    def cache_tweets(
        self,
        user_id: str,
        feed_type: str,
        tweets: list[dict[str, Any]],
        *,
        next_cursor: str | None = None,
        is_pagination: bool = False,
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for raw in tweets:
            if not isinstance(raw, dict):
                continue
            tweet = normalize_tweet(raw)
            if not tweet["id"] or tweet["id"] in seen_ids:
                continue
            seen_ids.add(tweet["id"])
            normalized.append(tweet)

        with self.db.write() as conn:
            base_pos = 0
            if is_pagination:
                row = conn.execute(
                    "SELECT COALESCE(MAX(position), -1) AS max_pos FROM user_feed_items WHERE user_id = ? AND feed_type = ?",
                    (user_id, feed_type),
                ).fetchone()
                base_pos = int(row["max_pos"]) + 1 if row else 0
            else:
                # Shift existing feed items down so newest batch appears first while preserving history
                conn.execute(
                    "UPDATE user_feed_items SET position = position + ? WHERE user_id = ? AND feed_type = ?",
                    (max(len(normalized), 1) + 10, user_id, feed_type),
                )

            for idx, tweet in enumerate(normalized):
                data_json = json.dumps(tweet, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO tweets (id, data_json, author_handle, lang, is_promoted, created_at_iso, fetched_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        data_json = excluded.data_json,
                        author_handle = excluded.author_handle,
                        lang = excluded.lang,
                        is_promoted = excluded.is_promoted,
                        created_at_iso = CASE WHEN excluded.created_at_iso != '' THEN excluded.created_at_iso ELSE tweets.created_at_iso END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        tweet["id"],
                        data_json,
                        tweet["author"]["screenName"].lower(),
                        tweet["lang"],
                        1 if tweet["isPromoted"] else 0,
                        tweet["createdAtISO"],
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO user_feed_items (user_id, feed_type, tweet_id, position, fetched_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, feed_type, tweet_id) DO UPDATE SET
                        position = excluded.position,
                        fetched_at = excluded.fetched_at
                    """,
                    (user_id, feed_type, tweet["id"], base_pos + idx, now),
                )
                conn.execute(
                    """
                    INSERT INTO user_seen_tweets (user_id, tweet_id, parent_tweet_id, source, seen_at)
                    VALUES (?, ?, '', ?, ?)
                    ON CONFLICT(user_id, tweet_id, parent_tweet_id) DO UPDATE SET
                        source = excluded.source,
                        seen_at = excluded.seen_at
                    """,
                    (user_id, tweet["id"], feed_type, now),
                )

            conn.execute(
                """
                INSERT INTO user_feed_state (user_id, feed_type, next_cursor, last_refresh_at, last_count)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, feed_type) DO UPDATE SET
                    next_cursor = excluded.next_cursor,
                    last_refresh_at = excluded.last_refresh_at,
                    last_count = excluded.last_count
                """,
                (user_id, feed_type, next_cursor, now, len(normalized)),
            )

        return normalized

    async def fetch_feed(
        self,
        user: dict[str, Any],
        feed_type: str,
        *,
        count: int | None = None,
        cursor: str | None = None,
        force: bool = False,
        background: bool = False,
    ) -> tuple[list[dict[str, Any]], str | None]:
        if feed_type not in {"for-you", "following", "bookmarks"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid feed type")

        if not cursor and not force:
            remaining = self.get_refresh_cooldown_remaining(user["id"], feed_type)
            if remaining > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Refresh cooldown active. Please wait {remaining}s before refreshing {feed_type} again.",
                )

        fetch_count = count or self.settings.default_fetch_count
        if feed_type == "bookmarks":
            args = ["bookmarks", "-n", str(fetch_count), "--json"]
        else:
            promoted_flag = "--no-include-promoted" if user.get("filter_promoted", 1) else "--include-promoted"
            args = ["feed", "-t", feed_type, "-n", str(fetch_count), promoted_flag, "--json"]

        clean_cursor = validate_cursor(cursor)
        if clean_cursor:
            args.append(f"--cursor={clean_cursor}")

        token = _bg_fetch_var.set(True) if background else None
        try:
            res = await self._run_cli(user, args)
        finally:
            if token is not None:
                _bg_fetch_var.reset(token)
        raw_tweets = res.get("data") if isinstance(res.get("data"), list) else []
        next_cursor = (res.get("pagination") or {}).get("nextCursor")
        tweets = self.cache_tweets(
            user["id"],
            feed_type,
            raw_tweets,
            next_cursor=next_cursor,
            is_pagination=bool(clean_cursor),
        )
        return tweets, next_cursor

    async def fetch_thread(
        self,
        user: dict[str, Any],
        tweet_id: str,
        *,
        max_replies: int = 30,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        clean_id = tweet_id.strip()
        if not _TWEET_ID_RE.match(clean_id):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid tweet ID")
        clean_cursor = validate_cursor(cursor)
        args = ["tweet", clean_id, "-n", str(max(1, min(100, max_replies))), "--json"]
        if clean_cursor:
            args.append(f"--cursor={clean_cursor}")
        res = await self._run_cli(user, args)
        raw_tweets = res.get("data") if isinstance(res.get("data"), list) else []
        next_cursor = (res.get("pagination") or {}).get("nextCursor")
        normalized = [normalize_tweet(t) for t in raw_tweets if isinstance(t, dict) and t.get("id")]
        self._upsert_standalone_tweets(
            normalized,
            user_id=user["id"],
            parent_tweet_id=clean_id,
            source="thread",
        )
        return normalized, next_cursor

    async def fetch_user_profile(self, user: dict[str, Any], handle: str) -> dict[str, Any]:
        clean = handle.strip().lstrip("@")
        if not _HANDLE_RE.match(clean):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid X handle")
        res = await self._run_cli(user, ["user", clean, "--json"])
        data = res.get("data")
        if not isinstance(data, dict):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"User @{clean} not found")
        normalized_profile = dict(data)
        for field in ("name", "bio", "location"):
            if isinstance(normalized_profile.get(field), str):
                normalized_profile[field] = unescape_html_text(normalized_profile[field])
        rest_id = str(normalized_profile.get("id") or "").strip()
        if rest_id:
            self._handle_rest_ids[(user["id"], clean.lower())] = (
                rest_id,
                datetime.now(timezone.utc).timestamp(),
            )
        return normalized_profile

    def get_cached_thread(
        self,
        user_id: str,
        tweet_id: str,
        *,
        min_replies: int = 1,
    ) -> tuple[list[dict[str, Any]], str | None, str] | None:
        """Return short-TTL cached thread for `(user_id, tweet_id)` strictly scoped via `user_seen_tweets`."""
        if self.settings.thread_cache_ttl_seconds <= 0:
            return None
        clean_id = tweet_id.strip()
        if not _TWEET_ID_RE.match(clean_id):
            return None
        now = utc_now_iso()
        row = self.db.fetch_one(
            """
            SELECT max_replies, tweet_ids_json, next_cursor, cached_at, expires_at
            FROM thread_cache
            WHERE user_id = ? AND tweet_id = ? AND expires_at > ?
            """,
            (user_id, clean_id, now),
        )
        if not row or int(row.get("max_replies") or 0) < min_replies:
            return None
        try:
            tweet_ids = [str(tid) for tid in json.loads(row["tweet_ids_json"]) if tid]
        except Exception:
            return None
        if not tweet_ids:
            return None

        ph = ",".join("?" for _ in tweet_ids)
        tweet_rows = self.db.fetch_all(
            f"""
            SELECT t.id, t.data_json
            FROM tweets t
            JOIN user_seen_tweets ust
              ON ust.tweet_id = t.id AND ust.user_id = ? AND ust.parent_tweet_id = ?
            WHERE t.id IN ({ph})
            """,
            (user_id, clean_id, *tweet_ids),
        )
        by_id: dict[str, dict[str, Any]] = {}
        for tr in tweet_rows:
            try:
                by_id[tr["id"]] = json.loads(tr["data_json"])
            except json.JSONDecodeError:
                continue
        ordered = [by_id[tid] for tid in tweet_ids if tid in by_id]
        if not ordered:
            return None
        return ordered, row.get("next_cursor"), str(row["cached_at"])

    def save_cached_thread(
        self,
        user_id: str,
        tweet_id: str,
        tweets: list[dict[str, Any]],
        *,
        max_replies: int,
        next_cursor: str | None,
    ) -> None:
        if self.settings.thread_cache_ttl_seconds <= 0 or not tweets:
            return
        clean_id = tweet_id.strip()
        if not _TWEET_ID_RE.match(clean_id):
            return
        tweet_ids = [str(t["id"]) for t in tweets if isinstance(t, dict) and t.get("id")]
        if not tweet_ids:
            return
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        cached_at = now_dt.isoformat().replace("+00:00", "Z")
        expires_at = (now_dt + timedelta(seconds=self.settings.thread_cache_ttl_seconds)).isoformat().replace(
            "+00:00", "Z"
        )
        with self.db.write() as conn:
            conn.execute("DELETE FROM thread_cache WHERE expires_at <= ?", (cached_at,))
            conn.execute(
                """
                INSERT INTO thread_cache (
                    user_id, tweet_id, max_replies, tweet_ids_json, next_cursor, cached_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, tweet_id) DO UPDATE SET
                    max_replies = excluded.max_replies,
                    tweet_ids_json = excluded.tweet_ids_json,
                    next_cursor = excluded.next_cursor,
                    cached_at = excluded.cached_at,
                    expires_at = excluded.expires_at
                """,
                (
                    user_id,
                    clean_id,
                    max(1, int(max_replies)),
                    json.dumps(tweet_ids),
                    next_cursor,
                    cached_at,
                    expires_at,
                ),
            )

    def get_cached_profile(
        self,
        user_id: str,
        handle: str,
        *,
        min_count: int = 1,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], str | None, str] | None:
        """Return short-TTL cached `(profile, posts, next_cursor, cached_at)` strictly scoped to `user_id`."""
        if self.settings.profile_cache_ttl_seconds <= 0:
            return None
        clean = handle.strip().lstrip("@").lower()
        if not _HANDLE_RE.match(clean):
            return None
        now = utc_now_iso()
        row = self.db.fetch_one(
            """
            SELECT profile_json, post_ids_json, next_cursor, cached_at, expires_at
            FROM profile_cache
            WHERE user_id = ? AND handle_lower = ? AND expires_at > ?
            """,
            (user_id, clean, now),
        )
        if not row:
            return None
        try:
            profile = json.loads(row["profile_json"])
            post_ids = [str(pid) for pid in json.loads(row["post_ids_json"]) if pid]
        except Exception:
            return None
        if not isinstance(profile, dict):
            return None
        if not post_ids:
            return profile, [], row.get("next_cursor"), str(row["cached_at"])
        if len(post_ids) < min_count and row.get("next_cursor"):
            return None

        ph = ",".join("?" for _ in post_ids)
        tweet_rows = self.db.fetch_all(
            f"""
            SELECT DISTINCT t.id, t.data_json
            FROM tweets t
            JOIN user_seen_tweets ust ON ust.tweet_id = t.id AND ust.user_id = ?
            WHERE t.id IN ({ph})
            """,
            (user_id, *post_ids),
        )
        by_id: dict[str, dict[str, Any]] = {}
        for tr in tweet_rows:
            try:
                by_id[tr["id"]] = json.loads(tr["data_json"])
            except json.JSONDecodeError:
                continue
        ordered = [by_id[pid] for pid in post_ids if pid in by_id]
        return profile, ordered, row.get("next_cursor"), str(row["cached_at"])

    def save_cached_profile(
        self,
        user_id: str,
        handle: str,
        profile: dict[str, Any],
        posts: list[dict[str, Any]],
        *,
        next_cursor: str | None,
    ) -> None:
        if self.settings.profile_cache_ttl_seconds <= 0 or not isinstance(profile, dict):
            return
        clean = handle.strip().lstrip("@").lower()
        if not _HANDLE_RE.match(clean):
            return
        post_ids = [str(p["id"]) for p in posts if isinstance(p, dict) and p.get("id")]
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        cached_at = now_dt.isoformat().replace("+00:00", "Z")
        expires_at = (now_dt + timedelta(seconds=self.settings.profile_cache_ttl_seconds)).isoformat().replace(
            "+00:00", "Z"
        )
        with self.db.write() as conn:
            conn.execute("DELETE FROM profile_cache WHERE expires_at <= ?", (cached_at,))
            conn.execute(
                """
                INSERT INTO profile_cache (
                    user_id, handle_lower, profile_json, post_ids_json, next_cursor, cached_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, handle_lower) DO UPDATE SET
                    profile_json = excluded.profile_json,
                    post_ids_json = excluded.post_ids_json,
                    next_cursor = excluded.next_cursor,
                    cached_at = excluded.cached_at,
                    expires_at = excluded.expires_at
                """,
                (
                    user_id,
                    clean,
                    json.dumps(profile, ensure_ascii=False),
                    json.dumps(post_ids),
                    next_cursor,
                    cached_at,
                    expires_at,
                ),
            )

    async def fetch_user_posts(
        self,
        user: dict[str, Any],
        handle: str,
        *,
        count: int = 30,
        cursor: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        clean = handle.strip().lstrip("@")
        if not _HANDLE_RE.match(clean):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid X handle")
        clean_cursor = validate_cursor(cursor)
        args = ["user-posts", clean, "-n", str(max(1, min(100, count))), "--json"]
        if clean_cursor:
            args.append(f"--cursor={clean_cursor}")
        res = await self._run_cli(user, args)
        raw_tweets = res.get("data") if isinstance(res.get("data"), list) else []
        next_cursor = (res.get("pagination") or {}).get("nextCursor")
        normalized = [normalize_tweet(t) for t in raw_tweets if isinstance(t, dict) and t.get("id")]
        self._upsert_standalone_tweets(normalized, user_id=user["id"], source="profile")
        return normalized, next_cursor

    def record_user_seen_tweets(
        self,
        user_id: str,
        tweets: list[dict[str, Any]],
        *,
        parent_tweet_id: str = "",
        source: str = "thread",
    ) -> None:
        """Record per-user tweet visibility for tenant-scoped thread/reply operations."""
        tweet_ids = [
            str(t.get("id") or "").strip()
            for t in tweets
            if isinstance(t, dict) and str(t.get("id") or "").strip()
        ]
        if not tweet_ids:
            return
        now = utc_now_iso()
        clean_parent = parent_tweet_id.strip()
        with self.db.write() as conn:
            for tid in dict.fromkeys(tweet_ids):
                exists = conn.execute("SELECT 1 FROM tweets WHERE id = ?", (tid,)).fetchone()
                if not exists:
                    continue
                conn.execute(
                    """
                    INSERT INTO user_seen_tweets (user_id, tweet_id, parent_tweet_id, source, seen_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, tweet_id, parent_tweet_id) DO UPDATE SET
                        source = excluded.source,
                        seen_at = excluded.seen_at
                    """,
                    (user_id, tid, clean_parent, source, now),
                )

    def get_user_thread_replies_by_ids(
        self,
        user_id: str,
        parent_tweet_id: str,
        tweet_ids: list[str],
    ) -> list[dict[str, Any]]:
        """Retrieve cached thread replies strictly scoped to tweets seen by `user_id` in `parent_tweet_id`'s thread."""
        clean_parent = parent_tweet_id.strip()
        if not _TWEET_ID_RE.match(clean_parent):
            return []
        unique_ids = [
            tid.strip()
            for tid in dict.fromkeys(tweet_ids)
            if isinstance(tid, str) and _TWEET_ID_RE.match(tid.strip()) and tid.strip() != clean_parent
        ]
        if not unique_ids:
            return []

        focal_conv_ids: set[str] = {clean_parent}
        focal_row = self.db.fetch_one(
            """
            SELECT t.data_json
            FROM tweets t
            JOIN user_seen_tweets ust ON ust.tweet_id = t.id AND ust.user_id = ?
            WHERE t.id = ?
            LIMIT 1
            """,
            (user_id, clean_parent),
        )
        if focal_row:
            try:
                focal_data = json.loads(focal_row["data_json"])
                conv_id = str(focal_data.get("conversationId") or "").strip()
                if conv_id:
                    focal_conv_ids.add(conv_id)
            except json.JSONDecodeError:
                pass

        ph = ",".join("?" for _ in unique_ids)
        rows = self.db.fetch_all(
            f"""
            SELECT t.id, t.data_json,
                   MAX(CASE WHEN ust.parent_tweet_id = ? THEN 1 ELSE 0 END) AS seen_in_thread
            FROM tweets t
            JOIN user_seen_tweets ust ON ust.tweet_id = t.id AND ust.user_id = ?
            WHERE t.id IN ({ph})
            GROUP BY t.id
            """,
            (clean_parent, user_id, *unique_ids),
        )
        by_id: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                tweet = json.loads(row["data_json"])
            except json.JSONDecodeError:
                continue
            in_thread = bool(row["seen_in_thread"])
            if not in_thread:
                conv_id = str(tweet.get("conversationId") or "").strip()
                reply_to = str(tweet.get("inReplyToStatusId") or "").strip()
                in_thread = (reply_to == clean_parent) or (conv_id in focal_conv_ids)
            if in_thread:
                by_id[row["id"]] = tweet
        return [by_id[tid] for tid in unique_ids if tid in by_id]

    async def search_tweets(
        self,
        user: dict[str, Any],
        query: str,
        *,
        search_type: str = "top",
        count: int = 30,
        lang: str | None = None,
    ) -> list[dict[str, Any]]:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in query):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Search query contains invalid control characters",
            )
        clean_q = query.strip()
        if not clean_q:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Search query is required")
        tab = search_type.lower() if search_type.lower() in {"top", "latest", "photos", "videos"} else "top"
        args = ["search", "-t", tab, "-n", str(max(1, min(100, count))), "--json"]
        if lang and re.match(r"^[a-z]{2,5}$", lang.strip().lower()):
            args.extend(["--lang", lang.strip().lower()])
        # End-of-options separator prevents queries starting with '-' from being parsed as CLI flags.
        args.extend(["--", clean_q])
        res = await self._run_cli(user, args)
        raw_tweets = res.get("data") if isinstance(res.get("data"), list) else []
        normalized = [normalize_tweet(t) for t in raw_tweets if isinstance(t, dict) and t.get("id")]
        self._upsert_standalone_tweets(normalized, user_id=user["id"], source="search")
        return normalized

    def _upsert_standalone_tweets(
        self,
        tweets: list[dict[str, Any]],
        *,
        user_id: str | None = None,
        parent_tweet_id: str = "",
        source: str = "standalone",
    ) -> None:
        if not tweets:
            return
        now = utc_now_iso()
        clean_parent = parent_tweet_id.strip()
        with self.db.write() as conn:
            for tweet in tweets:
                conn.execute(
                    """
                    INSERT INTO tweets (id, data_json, author_handle, lang, is_promoted, created_at_iso, fetched_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        tweet["id"],
                        json.dumps(tweet, ensure_ascii=False),
                        tweet["author"]["screenName"].lower(),
                        tweet["lang"],
                        1 if tweet["isPromoted"] else 0,
                        tweet["createdAtISO"],
                        now,
                        now,
                    ),
                )
                if user_id:
                    conn.execute(
                        """
                        INSERT INTO user_seen_tweets (user_id, tweet_id, parent_tweet_id, source, seen_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, tweet_id, parent_tweet_id) DO UPDATE SET
                            source = excluded.source,
                            seen_at = excluded.seen_at
                        """,
                        (user_id, tweet["id"], clean_parent, source, now),
                    )

    def get_cached_feed(
        self,
        user_id: str,
        feed_type: str,
        *,
        limit: int = 200,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        rows = self.db.fetch_all(
            """
            SELECT t.data_json, ufi.fetched_at AS item_fetched_at
            FROM user_feed_items ufi
            JOIN tweets t ON t.id = ufi.tweet_id
            WHERE ufi.user_id = ? AND ufi.feed_type = ?
            ORDER BY ufi.position ASC, ufi.fetched_at DESC
            LIMIT ?
            """,
            (user_id, feed_type, limit),
        )
        tweets: list[dict[str, Any]] = []
        for row in rows:
            try:
                tweets.append(json.loads(row["data_json"]))
            except json.JSONDecodeError:
                continue

        state = self.db.fetch_one(
            "SELECT next_cursor, last_refresh_at, last_count FROM user_feed_state WHERE user_id = ? AND feed_type = ?",
            (user_id, feed_type),
        ) or {}
        meta = {
            "next_cursor": state.get("next_cursor"),
            "last_refresh_at": state.get("last_refresh_at"),
            "last_count": int(state.get("last_count") or 0),
            "cooldown_remaining": self.get_refresh_cooldown_remaining(user_id, feed_type),
        }
        return tweets, meta

    def get_all_user_cached_tweets(self, user_id: str, limit: int = 400) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            """
            SELECT DISTINCT t.id, t.data_json, MAX(ufi.fetched_at) AS latest_fetch
            FROM user_feed_items ufi
            JOIN tweets t ON t.id = ufi.tweet_id
            WHERE ufi.user_id = ?
            GROUP BY t.id
            ORDER BY latest_fetch DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        tweets: list[dict[str, Any]] = []
        for row in rows:
            try:
                tweets.append(json.loads(row["data_json"]))
            except json.JSONDecodeError:
                continue
        return tweets
