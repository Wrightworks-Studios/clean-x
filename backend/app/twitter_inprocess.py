"""In-process read-only twitter_cli adapter with strict per-user session isolation, LRU+TTL cache, and bounded thread pool."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, cast

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

# Strictly allowlisted read-only subcommands (mirrored from twitter_service.py)
READ_ONLY_SUBCOMMANDS = frozenset(
    {"status", "feed", "bookmarks", "tweet", "user", "user-posts", "search"}
)

# Only GraphQL POST operation permitted by Clean-X (X migrated SearchTimeline from GET to POST)
_ALLOWED_POST_GRAPHQL_OPS = frozenset({"SearchTimeline"})
_ALLOWED_POST_URL_RE = re.compile(
    r"^https://x\.com/i/api/graphql/[A-Za-z0-9_-]+/SearchTimeline$"
)

_DEFAULT_POOL_MAX_ENTRIES = 64
_DEFAULT_IDLE_TTL_SECONDS = 1800.0  # 30 minutes idle eviction
_DEFAULT_MAX_AGE_SECONDS = 3600.0   # 60 minutes max session age
_DEFAULT_BROWSER_COOKIE_TTL_SECONDS = 600.0  # 10 minutes local browser cookie cache
_SHARED_CT_TTL_SECONDS = 3600.0     # 1 hour public x-client-transaction-id bootstrap TTL

_shared_graphql_lock = threading.RLock()
_shared_ct_lock = threading.Lock()
_shared_anon_session_lock = threading.Lock()
_shared_anon_session: Any = None
_shared_ct_instance: Any = None
_shared_ct_loaded_at: float = 0.0
_chrome_target_lock = threading.Lock()
_cached_chrome_target: str | None = None


def compute_credential_fingerprint(creds: dict[str, str]) -> str:
    """Compute a deterministic non-reversible SHA-256 fingerprint for a user's X credentials."""
    canonical = json.dumps(
        {
            "auth_token": str(creds.get("auth_token") or ""),
            "ct0": str(creds.get("ct0") or ""),
            "cookie_string": str(creds.get("cookie_string") or ""),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _get_chrome_target() -> str:
    global _cached_chrome_target
    with _chrome_target_lock:
        if _cached_chrome_target is None:
            from twitter_cli.client import _best_chrome_target
            from twitter_cli.constants import sync_chrome_version

            target = _best_chrome_target()
            sync_chrome_version(target)
            _cached_chrome_target = target
        return _cached_chrome_target


def _create_isolated_cffi_session() -> Any:
    """Create a brand-new, private curl_cffi Session for a single user (never shared)."""
    from curl_cffi import requests as cffi_requests

    proxy = os.environ.get("TWITTER_PROXY", "").strip()
    target = _get_chrome_target()
    return cffi_requests.Session(
        impersonate=cast(Any, target),
        proxies={"https": proxy, "http": proxy} if proxy else None,
    )


def _get_shared_anon_session() -> Any:
    """Return unauthenticated anonymous curl_cffi Session for public JS/queryId metadata only."""
    global _shared_anon_session
    if _shared_anon_session is None:
        _shared_anon_session = _create_isolated_cffi_session()
    return _shared_anon_session


def _anon_url_fetch(url: str, headers: dict[str, str] | None = None) -> str:
    """Fetch public unauthenticated URLs (GitHub placeholder.json, abs.twimg.com bundles) safely."""
    with _shared_anon_session_lock:
        session = _get_shared_anon_session()
        # Ensure anonymous session never carries cookies between calls
        try:
            session.cookies.clear()
        except Exception:
            pass
        resp = session.get(url, headers=headers or {}, timeout=20)
        resp.raise_for_status()
        return str(resp.text)


def _get_shared_client_transaction() -> Any:
    """Return cached unauthenticated x-client-transaction-id generator (1h TTL, zero user cookies)."""
    global _shared_ct_instance, _shared_ct_loaded_at
    now = time.monotonic()
    if _shared_ct_instance is not None and (now - _shared_ct_loaded_at) < _SHARED_CT_TTL_SECONDS:
        return _shared_ct_instance

    with _shared_ct_lock:
        now = time.monotonic()
        if _shared_ct_instance is not None and (now - _shared_ct_loaded_at) < _SHARED_CT_TTL_SECONDS:
            return _shared_ct_instance

        try:
            import bs4
            from twitter_cli.client import TwitterClient
            from twitter_cli.graphql import _update_features_from_html
            from x_client_transaction import ClientTransaction
            from x_client_transaction.utils import (
                generate_headers as gen_ct_headers,
                get_ondemand_file_url,
            )

            # 1. Try disk cache first (created by unauthenticated bootstrap)
            cache_path = TwitterClient._ct_cache_path()
            if os.path.exists(cache_path):
                try:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        cache = json.load(f)
                    if time.time() - float(cache.get("created_at", 0)) <= _SHARED_CT_TTL_SECONDS:
                        home_html = cache.get("home_html", "")
                        ondemand_text = cache.get("ondemand_text", "")
                        if home_html and ondemand_text:
                            soup = bs4.BeautifulSoup(home_html, "html.parser")
                            ct = ClientTransaction(
                                home_page_response=soup,
                                ondemand_file_response=ondemand_text,
                            )
                            with _shared_graphql_lock:
                                _update_features_from_html(home_html)
                            _shared_ct_instance = ct
                            _shared_ct_loaded_at = time.monotonic()
                            return ct
                except Exception as exc:
                    logger.debug("Shared CT disk cache read skipped: %s", exc)

            # 2. Fetch unauthenticated https://x.com/i/jf/ + public CDN ondemand JS bundle
            base_headers = dict(gen_ct_headers())
            with _shared_anon_session_lock:
                session = _get_shared_anon_session()
                try:
                    session.cookies.clear()
                except Exception:
                    pass
                resp = session.get("https://x.com/i/jf/", headers=base_headers, timeout=10)
                if getattr(resp, "status_code", 200) >= 400:
                    raise ValueError(f"HTTP {resp.status_code} from https://x.com/i/jf/")
                soup = bs4.BeautifulSoup(resp.content, "html.parser")
                ondemand_url = get_ondemand_file_url(response=soup)
                if not ondemand_url:
                    raise ValueError("No ondemand.s URL found at https://x.com/i/jf/")
                ondemand_file = session.get(ondemand_url, headers=base_headers, timeout=10)
                if getattr(ondemand_file, "status_code", 200) >= 400:
                    raise ValueError(f"HTTP {ondemand_file.status_code} from {ondemand_url}")

            ct = ClientTransaction(
                home_page_response=soup,
                ondemand_file_response=ondemand_file.text,
            )
            with _shared_graphql_lock:
                _update_features_from_html(resp.text)
            _shared_ct_instance = ct
            _shared_ct_loaded_at = time.monotonic()
            logger.info("Initialized shared unauthenticated ClientTransaction in-process")
            return ct
        except Exception as exc:
            logger.debug("Shared unauthenticated ClientTransaction init failed: %s", exc)
            return None


def _build_isolated_readonly_client_class() -> type:
    """Create the strictly read-only, per-user isolated subclass of twitter_cli.client.TwitterClient."""
    from twitter_cli.client import TwitterClient, _is_stale_query_error
    from twitter_cli.exceptions import TwitterAPIError
    from twitter_cli.graphql import (
        FEATURES,
        _build_graphql_url,
        _invalidate_query_id,
        _resolve_query_id,
    )
    from twitter_cli.parser import _deep_get

    def _forbidden_write(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise PermissionError("Clean-X is strictly read-only; write operations are disabled.")

    class IsolatedReadOnlyTwitterClient(TwitterClient):
        """Per-user isolated TwitterClient with private curl_cffi Session and hard read-only guardrails."""

        def __init__(
            self,
            auth_token: str,
            ct0: str,
            rate_limit_config: dict[str, Any] | None = None,
            cookie_string: str | None = None,
            *,
            session_factory: Callable[[], Any] | None = None,
            shared_ct_getter: Callable[[], Any] | None = None,
        ) -> None:
            self._session_lock = threading.Lock()
            self._cffi_session = (session_factory or _create_isolated_cffi_session)()
            self._shared_ct_getter = shared_ct_getter or _get_shared_client_transaction
            self._closed = False
            super().__init__(
                auth_token,
                ct0,
                rate_limit_config=rate_limit_config,
                cookie_string=cookie_string,
            )

        def close(self) -> None:
            with self._session_lock:
                if self._closed:
                    return
                self._closed = True
                try:
                    if hasattr(self._cffi_session, "cookies"):
                        self._cffi_session.cookies.clear()
                except Exception:
                    pass
                try:
                    self._cffi_session.close()
                except Exception:
                    pass

        def _ensure_client_transaction(self) -> None:
            if self._ct_init_attempted:
                return
            self._ct_init_attempted = True
            shared_ct = self._shared_ct_getter()
            if shared_ct is not None:
                self._client_transaction = shared_ct
                return

            # Fallback: per-user authenticated bootstrap using ONLY this user's private session.
            # Never written to shared memory or disk cache.
            try:
                import bs4
                from x_client_transaction import ClientTransaction
                from x_client_transaction.utils import (
                    generate_headers as gen_ct_headers,
                    get_ondemand_file_url,
                )

                cookie_header = self._ct_bootstrap_cookie()
                if not cookie_header:
                    return
                base_headers = dict(gen_ct_headers())
                auth_headers = dict(base_headers)
                auth_headers["Cookie"] = cookie_header
                with self._session_lock:
                    resp = self._cffi_session.get("https://x.com/home", headers=auth_headers, timeout=10)
                    if getattr(resp, "status_code", 200) >= 400:
                        return
                    soup = bs4.BeautifulSoup(resp.content, "html.parser")
                    ondemand_url = get_ondemand_file_url(response=soup)
                    if not ondemand_url:
                        return
                    ondemand_file = self._cffi_session.get(ondemand_url, headers=base_headers, timeout=10)
                    if getattr(ondemand_file, "status_code", 200) >= 400:
                        return
                self._client_transaction = ClientTransaction(
                    home_page_response=soup,
                    ondemand_file_response=ondemand_file.text,
                )
            except Exception as exc:
                logger.debug("Per-user ClientTransaction fallback skipped: %s", exc)

        def _graphql_get(
            self,
            operation_name: str,
            variables: dict[str, Any],
            features: dict[str, Any],
            field_toggles: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            with _shared_graphql_lock:
                query_id = _resolve_query_id(
                    operation_name,
                    prefer_fallback=True,
                    url_fetch_fn=_anon_url_fetch,
                )
                features_snapshot = dict(features)
            url = _build_graphql_url(query_id, operation_name, variables, features_snapshot, field_toggles)
            try:
                return self._api_get(url)
            except TwitterAPIError as exc:
                if _is_stale_query_error(exc):
                    logger.info("Retrying %s with refreshed queryId", operation_name)
                    with _shared_graphql_lock:
                        _invalidate_query_id(operation_name)
                        refreshed_qid = _resolve_query_id(
                            operation_name,
                            prefer_fallback=False,
                            url_fetch_fn=_anon_url_fetch,
                            exclude_ids={query_id},
                        )
                    if refreshed_qid != query_id:
                        retry_url = _build_graphql_url(
                            refreshed_qid, operation_name, variables, features_snapshot, field_toggles
                        )
                        return self._api_get(retry_url)
                raise

        def _graphql_post(
            self,
            operation_name: str,
            variables: dict[str, Any],
            features: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            if operation_name not in _ALLOWED_POST_GRAPHQL_OPS:
                raise PermissionError(
                    f"Clean-X is strictly read-only; POST operation '{operation_name}' is blocked."
                )
            with _shared_graphql_lock:
                query_id = _resolve_query_id(
                    operation_name,
                    prefer_fallback=True,
                    url_fetch_fn=_anon_url_fetch,
                )
                features_snapshot = dict(features) if features else None

            def _do_post(qid: str) -> dict[str, Any]:
                url = f"https://x.com/i/api/graphql/{qid}/{operation_name}"
                body: dict[str, Any] = {"variables": variables, "queryId": qid}
                if features_snapshot:
                    body["features"] = features_snapshot
                return self._api_request(url, method="POST", body=body)

            try:
                return _do_post(query_id)
            except TwitterAPIError as exc:
                if _is_stale_query_error(exc):
                    logger.info("Retrying POST %s with refreshed queryId", operation_name)
                    with _shared_graphql_lock:
                        _invalidate_query_id(operation_name)
                        refreshed = _resolve_query_id(
                            operation_name,
                            prefer_fallback=False,
                            url_fetch_fn=_anon_url_fetch,
                            exclude_ids={query_id},
                        )
                    if refreshed != query_id:
                        return _do_post(refreshed)
                raise

        def _api_request(
            self,
            url: str,
            method: str = "GET",
            body: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            upper_method = method.upper()
            if upper_method != "GET":
                if upper_method != "POST" or not _ALLOWED_POST_URL_RE.match(url):
                    raise PermissionError(
                        f"Clean-X is strictly read-only; {upper_method} to {url} is blocked."
                    )

            headers = self._build_headers(url=url, method=upper_method)

            for attempt in range(self._max_retries + 1):
                try:
                    with self._session_lock:
                        if self._closed:
                            raise TwitterAPIError(0, "User X session was closed")
                        if upper_method == "POST":
                            response = self._cffi_session.post(
                                url, headers=headers, json=body, timeout=30
                            )
                        else:
                            response = self._cffi_session.get(url, headers=headers, timeout=30)

                    status_code = response.status_code
                    if status_code == 429 and attempt < self._max_retries:
                        wait = self._retry_base_delay * (2**attempt) + random.uniform(0.1, 1.0)
                        logger.warning(
                            "X rate limited (429), retrying in %.1fs (attempt %d/%d)",
                            wait,
                            attempt + 1,
                            self._max_retries,
                        )
                        time.sleep(wait)
                        continue
                    if status_code >= 400:
                        message = f"Twitter API error {status_code}: {response.text[:500]}"
                        raise TwitterAPIError(status_code, message)
                    payload = response.text
                except TwitterAPIError:
                    raise
                except PermissionError:
                    raise
                except Exception as exc:
                    raise TwitterAPIError(0, f"Twitter API network error: {exc}") from exc

                try:
                    parsed = json.loads(payload)
                except (json.JSONDecodeError, ValueError) as exc:
                    raise TwitterAPIError(0, "Twitter API returned invalid JSON") from exc

                if isinstance(parsed, dict) and parsed.get("errors"):
                    err_msg = parsed["errors"][0].get("message", "Unknown error")
                    err_code = parsed["errors"][0].get("code", 0)
                    if err_code == 88 and attempt < self._max_retries:
                        wait = self._retry_base_delay * (2**attempt) + random.uniform(0.1, 1.0)
                        time.sleep(wait)
                        continue
                    if err_code == 88:
                        raise TwitterAPIError(429, f"Rate limited: {err_msg}")
                    raise TwitterAPIError(0, f"Twitter API returned errors: {err_msg}")

                return parsed

            raise TwitterAPIError(429, f"Rate limited after {self._max_retries} retries")

        def fetch_user_tweets_paginated(
            self,
            user_id: str,
            count: int = 20,
            *,
            cursor: str | None = None,
        ) -> tuple[list[Any], str | None]:
            return self._fetch_timeline(
                "UserTweets",
                count,
                lambda data: (
                    _deep_get(data, "data", "user", "result", "timeline", "timeline", "instructions")
                    or _deep_get(data, "data", "user", "result", "timeline_v2", "timeline", "instructions")
                ),
                extra_variables={
                    "userId": user_id,
                    "includePromotedContent": True,
                    "withQuickPromoteEligibilityTweetFields": True,
                    "withVoice": True,
                    "withV2Timeline": True,
                },
                start_cursor=cursor,
                return_cursor=True,
            )

        # Hard read-only blocks on every write method inherited from TwitterClient
        create_tweet = _forbidden_write
        delete_tweet = _forbidden_write
        like_tweet = _forbidden_write
        unlike_tweet = _forbidden_write
        retweet = _forbidden_write
        unretweet = _forbidden_write
        bookmark_tweet = _forbidden_write
        unbookmark_tweet = _forbidden_write
        quote_tweet = _forbidden_write
        follow_user = _forbidden_write
        unfollow_user = _forbidden_write
        upload_media = _forbidden_write
        create_article = _forbidden_write
        _create_article_draft = _forbidden_write
        _update_article_title = _forbidden_write
        _update_article_content = _forbidden_write
        _publish_article = _forbidden_write

    return IsolatedReadOnlyTwitterClient


_ISOLATED_CLIENT_CLS: type | None = None
_ISOLATED_CLIENT_CLS_LOCK = threading.Lock()


def get_isolated_client_class() -> type:
    global _ISOLATED_CLIENT_CLS
    if _ISOLATED_CLIENT_CLS is None:
        with _ISOLATED_CLIENT_CLS_LOCK:
            if _ISOLATED_CLIENT_CLS is None:
                _ISOLATED_CLIENT_CLS = _build_isolated_readonly_client_class()
    return _ISOLATED_CLIENT_CLS


def extract_local_browser_cookies_once(browser_name: str) -> dict[str, str] | None:
    """Extract X cookies for a specific local browser without mutating os.environ."""
    try:
        import browser_cookie3
        from twitter_cli.auth import (
            _CHROMIUM_BASE_DIRS,
            _extract_cookies_from_jar,
            _get_browser_cookie_fn,
            _iter_chrome_cookie_files,
            _iter_zen_cookie_files,
        )
    except Exception:
        return None

    clean_browser = browser_name.strip().lower()
    try:
        fn = _get_browser_cookie_fn(browser_cookie3, clean_browser)
    except Exception:
        return None

    if clean_browser in _CHROMIUM_BASE_DIRS or clean_browser == "zen":
        cookie_files = (
            _iter_zen_cookie_files() if clean_browser == "zen" else _iter_chrome_cookie_files(clean_browser)
        )
        if not cookie_files:
            try:
                jar = fn()
                return _extract_cookies_from_jar(jar, source=f"{clean_browser}(in-process)")
            except Exception:
                return None
        for cookie_file in cookie_files:
            try:
                jar = fn(cookie_file=cookie_file)
            except Exception:
                continue
            cookies = _extract_cookies_from_jar(jar, source=f"{clean_browser}(in-process)")
            if cookies:
                return cookies
        return None

    try:
        jar = fn()
        return _extract_cookies_from_jar(jar, source=f"{clean_browser}(in-process)")
    except Exception:
        return None


@dataclass
class _PoolEntry:
    user_id: str
    fingerprint: str
    client: Any
    created_at: float
    last_used_at: float


@dataclass
class _BrowserCookieEntry:
    browser: str
    creds: dict[str, str]
    extracted_at: float


class InProcessTwitterPool:
    """Strict per-user isolated LRU+TTL pool of read-only twitter_cli clients + bounded worker thread pool."""

    def __init__(
        self,
        *,
        max_entries: int = _DEFAULT_POOL_MAX_ENTRIES,
        idle_ttl_seconds: float = _DEFAULT_IDLE_TTL_SECONDS,
        max_age_seconds: float = _DEFAULT_MAX_AGE_SECONDS,
        browser_cookie_ttl_seconds: float = _DEFAULT_BROWSER_COOKIE_TTL_SECONDS,
        max_workers: int = 8,
        client_factory: Callable[[dict[str, str], dict[str, Any]], Any] | None = None,
    ) -> None:
        self.max_entries = max(1, max_entries)
        self.idle_ttl_seconds = float(idle_ttl_seconds)
        self.max_age_seconds = float(max_age_seconds)
        self.browser_cookie_ttl_seconds = float(browser_cookie_ttl_seconds)
        self._client_factory = client_factory
        self._pool_lock = threading.Lock()
        self._sessions: OrderedDict[tuple[str, str], _PoolEntry] = OrderedDict()
        self._browser_cookies: dict[tuple[str, str], _BrowserCookieEntry] = {}
        self._executor = ThreadPoolExecutor(max_workers=max(2, max_workers), thread_name_prefix="cleanx-x")

    def _make_client(self, creds: dict[str, str], rate_limit_config: dict[str, Any]) -> Any:
        if self._client_factory is not None:
            return self._client_factory(creds, rate_limit_config)
        cls = get_isolated_client_class()
        return cls(
            creds["auth_token"],
            creds["ct0"],
            rate_limit_config=rate_limit_config,
            cookie_string=creds.get("cookie_string"),
        )

    def _evict_expired_locked(self, now: float) -> list[Any]:
        to_close: list[Any] = []
        expired_keys = [
            key
            for key, entry in self._sessions.items()
            if (now - entry.last_used_at) > self.idle_ttl_seconds
            or (now - entry.created_at) > self.max_age_seconds
        ]
        for key in expired_keys:
            entry = self._sessions.pop(key, None)
            if entry is not None:
                to_close.append(entry.client)
        return to_close

    @staticmethod
    def _close_clients(clients: list[Any]) -> None:
        for client in clients:
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    def get_client(
        self,
        user_id: str,
        creds: dict[str, str],
        *,
        rate_limit_config: dict[str, Any] | None = None,
    ) -> Any:
        """Return this user's isolated client for `(user_id, credential_fingerprint)`."""
        fingerprint = compute_credential_fingerprint(creds)
        cache_key = (user_id, fingerprint)
        now = time.monotonic()
        to_close: list[Any] = []

        with self._pool_lock:
            to_close.extend(self._evict_expired_locked(now))

            # Evict any older credential fingerprint for this same user immediately
            stale_user_keys = [
                k for k in self._sessions.keys() if k[0] == user_id and k[1] != fingerprint
            ]
            for sk in stale_user_keys:
                old = self._sessions.pop(sk, None)
                if old is not None:
                    to_close.append(old.client)

            existing = self._sessions.get(cache_key)
            if existing is not None:
                existing.last_used_at = now
                self._sessions.move_to_end(cache_key)
                client = existing.client
            else:
                rl_cfg = rate_limit_config or {
                    "requestDelay": 1.0,
                    "maxRetries": 1,
                    "retryBaseDelay": 2.0,
                    "maxCount": 200,
                }
                client = self._make_client(creds, rl_cfg)
                self._sessions[cache_key] = _PoolEntry(
                    user_id=user_id,
                    fingerprint=fingerprint,
                    client=client,
                    created_at=now,
                    last_used_at=now,
                )
                while len(self._sessions) > self.max_entries:
                    _, evicted = self._sessions.popitem(last=False)
                    to_close.append(evicted.client)

        self._close_clients(to_close)
        return client

    def get_or_extract_local_browser_cookies(
        self,
        user_id: str,
        browser: str,
    ) -> dict[str, str] | None:
        key = (user_id, browser.lower())
        now = time.monotonic()
        with self._pool_lock:
            entry = self._browser_cookies.get(key)
            if entry is not None and (now - entry.extracted_at) <= self.browser_cookie_ttl_seconds:
                return dict(entry.creds)
            if entry is not None:
                self._browser_cookies.pop(key, None)

        extracted = extract_local_browser_cookies_once(browser)
        if not extracted or not extracted.get("auth_token") or not extracted.get("ct0"):
            return None

        with self._pool_lock:
            self._browser_cookies[key] = _BrowserCookieEntry(
                browser=browser.lower(),
                creds=dict(extracted),
                extracted_at=time.monotonic(),
            )
        return dict(extracted)

    def invalidate_user(self, user_id: str) -> int:
        """Immediately evict and close all cached X sessions & local browser cookies for `user_id`."""
        to_close: list[Any] = []
        with self._pool_lock:
            keys = [k for k in self._sessions.keys() if k[0] == user_id]
            for k in keys:
                entry = self._sessions.pop(k, None)
                if entry is not None:
                    to_close.append(entry.client)
            bkeys = [k for k in self._browser_cookies.keys() if k[0] == user_id]
            for bk in bkeys:
                self._browser_cookies.pop(bk, None)
        self._close_clients(to_close)
        return len(to_close)

    def active_session_keys(self) -> list[tuple[str, str]]:
        with self._pool_lock:
            return list(self._sessions.keys())

    def close(self) -> None:
        """Close all cached user sessions, shared anonymous session, and worker thread pool."""
        global _shared_anon_session
        with self._pool_lock:
            clients = [e.client for e in self._sessions.values()]
            self._sessions.clear()
            self._browser_cookies.clear()
        self._close_clients(clients)
        with _shared_anon_session_lock:
            if _shared_anon_session is not None:
                try:
                    _shared_anon_session.close()
                except Exception:
                    pass
                _shared_anon_session = None
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def execute_read_command(
        self,
        *,
        user_id: str,
        creds: dict[str, str],
        args: list[str],
        timeout: float = 45.0,
        max_retries_override: int | None = None,
        profile_user_id_hint: str | None = None,
    ) -> dict[str, Any]:
        """Run an allowlisted read-only twitter-cli command in-process on the bounded thread pool."""
        if not args or args[0] not in READ_ONLY_SUBCOMMANDS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only read-only X.com commands are permitted in Clean-X.",
            )

        loop = asyncio.get_running_loop()

        def _worker() -> dict[str, Any]:
            client = self.get_client(user_id, creds)
            prev_retries = getattr(client, "_max_retries", None)
            if max_retries_override is not None and prev_retries is not None:
                client._max_retries = max_retries_override
            try:
                return _dispatch_readonly_args(
                    client,
                    args,
                    profile_user_id_hint=profile_user_id_hint,
                )
            finally:
                if max_retries_override is not None and prev_retries is not None:
                    client._max_retries = prev_retries

        try:
            return await asyncio.wait_for(
                loop.run_in_executor(self._executor, _worker),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Timed out waiting for X.com response.",
            ) from exc
        except HTTPException:
            raise
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except Exception as exc:
            raise _map_twitter_exception(exc, on_auth_error=lambda: self.invalidate_user(user_id)) from exc


def _map_twitter_exception(exc: Exception, *, on_auth_error: Callable[[], Any] | None = None) -> HTTPException:
    from twitter_cli.exceptions import (
        AuthenticationError,
        NotFoundError,
        RateLimitError,
        TwitterAPIError,
        TwitterError,
    )

    if isinstance(exc, AuthenticationError):
        if on_auth_error:
            on_auth_error()
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"[not_authenticated] {str(exc)[:200]}",
        )
    if isinstance(exc, RateLimitError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"[rate_limited] {str(exc)[:200]}",
        )
    if isinstance(exc, NotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"[not_found] {str(exc)[:200]}",
        )
    if isinstance(exc, TwitterAPIError):
        code = getattr(exc, "error_code", "api_error")
        msg = str(getattr(exc, "message", exc))[:200]
        if exc.status_code in (401, 403) or code in {"auth_error", "authentication_error", "not_authenticated"}:
            if on_auth_error:
                on_auth_error()
            return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"[{code}] {msg}")
        if exc.status_code == 429 or code in {"rate_limited", "rate_limit"}:
            return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"[{code}] {msg}")
        if exc.status_code == 404 or code == "not_found":
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"[{code}] {msg}")
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"[{code}] {msg}")
    if isinstance(exc, TwitterError):
        code = getattr(exc, "error_code", "api_error")
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"[{code}] {str(exc)[:200]}")

    logger.warning("Unexpected in-process twitter_cli error: %s", exc)
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="X.com upstream request failed.",
    )


def _extract_opt_value(args: list[str], flags: tuple[str, ...]) -> str | None:
    for idx, token in enumerate(args):
        if token == "--":
            break
        for flag in flags:
            if token == flag and idx + 1 < len(args):
                return args[idx + 1]
            if token.startswith(f"{flag}="):
                return token.split("=", 1)[1]
    return None


def _serialize_media_obj(media: Any) -> dict[str, Any]:
    """Serialize a twitter_cli.models.TweetMedia dataclass (or dict) without losing metadata."""
    if isinstance(media, dict):
        return dict(media)
    item: dict[str, Any] = {
        "type": str(getattr(media, "type", "") or "photo"),
        "url": str(getattr(media, "url", "") or ""),
        "width": getattr(media, "width", None),
        "height": getattr(media, "height", None),
        "adultContent": bool(getattr(media, "adult_content", False)),
        "graphicViolence": bool(getattr(media, "graphic_violence", False)),
        "otherWarning": bool(getattr(media, "other_warning", False)),
    }
    poster_url = getattr(media, "poster_url", None)
    if poster_url is not None:
        item["posterUrl"] = poster_url
    alt_text = getattr(media, "alt_text", None)
    if alt_text is not None:
        item["altText"] = alt_text
    duration_ms = getattr(media, "duration_ms", None)
    if duration_ms is not None:
        item["durationMs"] = duration_ms
    return item


def serialize_tweet_for_cleanx(tweet: Any) -> dict[str, Any]:
    """Serialize a twitter_cli Tweet dataclass, preserving full quotedTweet media/urls/lang/author metadata.

    twitter_cli.serialization.tweet_to_dict strips quoted_tweet.media, urls, lang, created_at,
    and author profileImageUrl/verified even though twitter_cli.parser already parses them onto
    tweet.quoted_tweet. Enriching from the dataclass here preserves them cleanly across upgrades.
    """
    from twitter_cli.serialization import tweet_to_dict
    from twitter_cli.timeutil import format_iso8601

    data = tweet_to_dict(tweet)
    qt = getattr(tweet, "quoted_tweet", None)
    if qt is not None:
        q_author = getattr(qt, "author", None)
        q_media = [_serialize_media_obj(m) for m in (getattr(qt, "media", None) or [])]
        q_urls = [str(u) for u in (getattr(qt, "urls", None) or []) if u]
        q_created_at = str(getattr(qt, "created_at", "") or "")
        q_created_iso = format_iso8601(q_created_at) if q_created_at else ""
        q_dict: dict[str, Any] = {
            "id": str(getattr(qt, "id", "") or ""),
            "text": str(getattr(qt, "text", "") or ""),
            "author": {
                "id": str(getattr(q_author, "id", "") or "") if q_author is not None else "",
                "screenName": str(getattr(q_author, "screen_name", "") or "") if q_author is not None else "",
                "name": str(getattr(q_author, "name", "") or "") if q_author is not None else "",
                "profileImageUrl": str(getattr(q_author, "profile_image_url", "") or "") if q_author is not None else "",
                "verified": bool(getattr(q_author, "verified", False)) if q_author is not None else False,
            },
            "possiblySensitive": bool(getattr(qt, "possibly_sensitive", False)),
            "media": q_media,
            "urls": q_urls,
            "lang": str(getattr(qt, "lang", "") or ""),
        }
        if q_created_at:
            q_dict["createdAt"] = q_created_at
        if q_created_iso:
            q_dict["createdAtISO"] = q_created_iso
        q_article_title = getattr(qt, "article_title", None)
        if q_article_title is not None:
            q_dict["articleTitle"] = q_article_title
        data["quotedTweet"] = q_dict
    return data


def serialize_tweets_for_cleanx(tweets: Any) -> list[dict[str, Any]]:
    return [serialize_tweet_for_cleanx(t) for t in tweets]


def _dispatch_readonly_args(
    client: Any,
    args: list[str],
    *,
    profile_user_id_hint: str | None = None,
) -> dict[str, Any]:
    """Dispatch validated allowlisted read-only CLI args directly onto an isolated client."""
    from twitter_cli.search import build_search_query
    from twitter_cli.serialization import user_profile_to_dict

    subcmd = args[0]
    rest = args[1:]

    if subcmd == "status":
        profile = client.fetch_me()
        pdata = user_profile_to_dict(profile)
        return {
            "data": {
                "authenticated": True,
                "user": {
                    **pdata,
                    "username": pdata.get("screenName", ""),
                },
            },
            "pagination": {},
        }

    if subcmd == "feed":
        feed_type = (_extract_opt_value(rest, ("-t", "--type")) or "for-you").strip().lower()
        count_raw = _extract_opt_value(rest, ("-n", "--max"))
        count = max(1, min(200, int(count_raw))) if count_raw and count_raw.isdigit() else 50
        cursor = _extract_opt_value(rest, ("--cursor",))
        include_promoted = "--include-promoted" in rest and "--no-include-promoted" not in rest
        if feed_type == "following":
            tweets, next_cursor = client.fetch_following_feed(
                count,
                include_promoted=include_promoted,
                cursor=cursor,
                return_cursor=True,
            )
        else:
            tweets, next_cursor = client.fetch_home_timeline(
                count,
                include_promoted=include_promoted,
                cursor=cursor,
                return_cursor=True,
            )
        return {
            "data": serialize_tweets_for_cleanx(tweets),
            "pagination": {"nextCursor": next_cursor} if next_cursor else {},
        }

    if subcmd == "bookmarks":
        count_raw = _extract_opt_value(rest, ("-n", "--max"))
        count = max(1, min(200, int(count_raw))) if count_raw and count_raw.isdigit() else 50
        cursor = _extract_opt_value(rest, ("--cursor",))
        tweets, next_cursor = client.fetch_bookmarks(count, cursor=cursor, return_cursor=True)
        return {
            "data": serialize_tweets_for_cleanx(tweets),
            "pagination": {"nextCursor": next_cursor} if next_cursor else {},
        }

    if subcmd == "tweet":
        tweet_id = rest[0] if rest else ""
        count_raw = _extract_opt_value(rest, ("-n", "--max"))
        count = max(1, min(100, int(count_raw))) if count_raw and count_raw.isdigit() else 30
        cursor = _extract_opt_value(rest, ("--cursor",))
        tweets, next_cursor = client.fetch_tweet_detail(
            tweet_id,
            count,
            cursor=cursor,
            return_cursor=True,
        )
        return {
            "data": serialize_tweets_for_cleanx(tweets),
            "pagination": {"nextCursor": next_cursor} if next_cursor else {},
        }

    if subcmd == "user":
        handle = (rest[0] if rest else "").lstrip("@")
        profile = client.fetch_user(handle)
        return {"data": user_profile_to_dict(profile), "pagination": {}}

    if subcmd == "user-posts":
        handle = (rest[0] if rest else "").lstrip("@")
        count_raw = _extract_opt_value(rest, ("-n", "--max"))
        count = max(1, min(100, int(count_raw))) if count_raw and count_raw.isdigit() else 30
        cursor = _extract_opt_value(rest, ("--cursor",))
        target_uid = (profile_user_id_hint or "").strip()
        if not target_uid:
            profile = client.fetch_user(handle)
            target_uid = profile.id
        if hasattr(client, "fetch_user_tweets_paginated"):
            tweets, next_cursor = client.fetch_user_tweets_paginated(target_uid, count, cursor=cursor)
        else:
            tweets = client.fetch_user_tweets(target_uid, count)
            next_cursor = None
        return {
            "data": serialize_tweets_for_cleanx(tweets),
            "pagination": {"nextCursor": next_cursor} if next_cursor else {},
        }

    if subcmd == "search":
        product_raw = (_extract_opt_value(rest, ("-t", "--type")) or "top").strip().lower()
        product_map = {"top": "Top", "latest": "Latest", "photos": "Photos", "videos": "Videos"}
        product = product_map.get(product_raw, "Top")
        count_raw = _extract_opt_value(rest, ("-n", "--max"))
        count = max(1, min(100, int(count_raw))) if count_raw and count_raw.isdigit() else 30
        lang = _extract_opt_value(rest, ("--lang",))
        if "--" in rest:
            sep_idx = rest.index("--")
            raw_query = rest[sep_idx + 1] if sep_idx + 1 < len(rest) else ""
        else:
            raw_query = rest[-1] if rest else ""
        composed = build_search_query(raw_query, lang=lang)
        tweets = client.fetch_search(composed, count, product)
        return {"data": serialize_tweets_for_cleanx(tweets), "pagination": {}}

    raise PermissionError(f"Unsupported command '{subcmd}'; Clean-X is strictly read-only.")
