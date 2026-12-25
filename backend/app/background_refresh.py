"""Opt-in gentle background auto-refresh scheduler for pre-warmed instant opens."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException

from .config import Settings
from .db import Database, utc_now_iso
from .events import EventBus
from .filtering import FilterEngine
from .twitter_service import TwitterService

logger = logging.getLogger(__name__)


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class BackgroundRefreshScheduler:
    """Periodically pre-warms timelines & Jev scores for opted-in, recently active users."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        twitter: TwitterService,
        filter_engine: FilterEngine,
        events: EventBus,
        *,
        inter_feed_delay_seconds: float = 1.5,
        startup_delay_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.db = db
        self.twitter = twitter
        self.filter_engine = filter_engine
        self.events = events
        self.inter_feed_delay_seconds = max(0.0, float(inter_feed_delay_seconds))
        self.startup_delay_seconds = max(0.0, float(startup_delay_seconds))
        self._stop_event = asyncio.Event()
        self._run_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if not self.settings.allow_background_refresh:
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="cleanx-bg-refresh")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            self._task = None

    async def _loop(self) -> None:
        # Short grace delay so server startup stays snappy
        if self.startup_delay_seconds > 0:
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.startup_delay_seconds)
                return
            except asyncio.TimeoutError:
                pass

        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Background refresh scheduler tick failed: %s", exc)

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=float(self.settings.background_refresh_tick_seconds),
                )
            except asyncio.TimeoutError:
                continue

    def _update_user_bg_status(
        self,
        user_id: str,
        *,
        status_code: str,
        note: str,
        last_run_at: str | None = None,
        backoff_until: str | None = None,
    ) -> None:
        now_iso = utc_now_iso()
        with self.db.write() as conn:
            if last_run_at is not None:
                conn.execute(
                    """
                    UPDATE users
                    SET bg_refresh_last_run_at = ?, bg_refresh_status = ?, bg_refresh_note = ?,
                        bg_refresh_backoff_until = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (last_run_at, status_code, note, backoff_until, now_iso, user_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE users
                    SET bg_refresh_status = ?, bg_refresh_note = ?,
                        bg_refresh_backoff_until = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (status_code, note, backoff_until, now_iso, user_id),
                )

    def _get_effective_last_active(self, user: dict[str, Any]) -> datetime | None:
        candidates: list[datetime] = []
        for field in ("last_active_at",):
            dt = _parse_iso(user.get(field))
            if dt is not None:
                candidates.append(dt)
        sess_row = self.db.fetch_one(
            "SELECT MAX(last_seen_at) AS latest_seen FROM sessions WHERE user_id = ?",
            (user["id"],),
        )
        if sess_row and sess_row.get("latest_seen"):
            dt = _parse_iso(sess_row["latest_seen"])
            if dt is not None:
                candidates.append(dt)
        token_row = self.db.fetch_one(
            "SELECT MAX(last_used_at) AS latest_used FROM api_tokens WHERE user_id = ? AND revoked_at IS NULL",
            (user["id"],),
        )
        if token_row and token_row.get("latest_used"):
            dt = _parse_iso(token_row["latest_used"])
            if dt is not None:
                candidates.append(dt)
        if not candidates:
            fallback = _parse_iso(user.get("updated_at")) or _parse_iso(user.get("created_at"))
            if fallback is not None:
                candidates.append(fallback)
        return max(candidates) if candidates else None

    def _get_latest_refresh_at(self, user: dict[str, Any]) -> datetime | None:
        candidates: list[datetime] = []
        bg_dt = _parse_iso(user.get("bg_refresh_last_run_at"))
        if bg_dt is not None:
            candidates.append(bg_dt)
        row = self.db.fetch_one(
            """
            SELECT MAX(last_refresh_at) AS latest_refresh
            FROM user_feed_state
            WHERE user_id = ? AND feed_type IN ('for-you', 'following')
            """,
            (user["id"],),
        )
        if row and row.get("latest_refresh"):
            f_dt = _parse_iso(row["latest_refresh"])
            if f_dt is not None:
                candidates.append(f_dt)
        return max(candidates) if candidates else None

    async def run_once(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Run one scheduler pass across all eligible opted-in users."""
        summary: dict[str, Any] = {
            "checked": 0,
            "refreshed": 0,
            "skipped_interval": 0,
            "skipped_inactive": 0,
            "skipped_backoff": 0,
            "skipped_auth": 0,
            "errors": 0,
        }
        if not self.settings.allow_background_refresh:
            return summary

        if self._run_lock.locked():
            return summary

        async with self._run_lock:
            now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
            inactive_cutoff = now_dt - timedelta(days=self.settings.background_refresh_inactive_days)
            users = self.db.fetch_all(
                """
                SELECT * FROM users
                WHERE is_active = 1
                  AND auto_refresh_minutes > 0
                  AND (x_cookies_enc IS NOT NULL OR x_use_local_browser = 1)
                ORDER BY COALESCE(bg_refresh_last_run_at, '') ASC
                """
            )
            for user in users:
                if self._stop_event.is_set():
                    break
                summary["checked"] += 1

                # Skip local-browser accounts if server disabled local browser extraction
                if not user.get("x_cookies_enc") and not self.settings.allow_local_browser_cookies:
                    summary["skipped_auth"] += 1
                    continue

                # Stop polling X after auth expiry until user reconnects credentials
                if user.get("bg_refresh_status") == "auth_error":
                    summary["skipped_auth"] += 1
                    continue

                # Respect active rate-limit / transient error backoff
                backoff_dt = _parse_iso(user.get("bg_refresh_backoff_until"))
                if backoff_dt is not None and now_dt < backoff_dt:
                    summary["skipped_backoff"] += 1
                    continue

                # Do not keep polling X for abandoned accounts inactive > N days
                last_active = self._get_effective_last_active(user)
                if last_active is not None and last_active < inactive_cutoff:
                    summary["skipped_inactive"] += 1
                    if user.get("bg_refresh_status") != "paused_inactive":
                        self._update_user_bg_status(
                            user["id"],
                            status_code="paused_inactive",
                            note=(
                                f"Paused: account inactive for over "
                                f"{self.settings.background_refresh_inactive_days} days."
                            ),
                        )
                    continue

                interval_min = max(
                    int(user.get("auto_refresh_minutes") or 0),
                    int(self.settings.background_refresh_min_interval_minutes),
                )
                latest_refresh = self._get_latest_refresh_at(user)
                if latest_refresh is not None and (now_dt - latest_refresh) < timedelta(minutes=interval_min):
                    summary["skipped_interval"] += 1
                    continue

                ok = await self._refresh_single_user(user, now_dt=now_dt, interval_min=interval_min)
                if ok:
                    summary["refreshed"] += 1
                else:
                    summary["errors"] += 1

        return summary

    async def _refresh_single_user(
        self,
        user: dict[str, Any],
        *,
        now_dt: datetime,
        interval_min: int,
    ) -> bool:
        batch_count = self.settings.background_refresh_batch_count
        total_fetched = 0
        total_scored = 0
        total_cache_hits = 0
        refreshed_feeds: list[str] = []

        for idx, feed_type in enumerate(("for-you", "following")):
            if self._stop_event.is_set():
                return False
            if idx > 0 and self.inter_feed_delay_seconds > 0:
                await asyncio.sleep(self.inter_feed_delay_seconds)
            try:
                fetched, _ = await self.twitter.fetch_feed(
                    user,
                    feed_type,
                    count=batch_count,
                    force=True,
                    background=True,
                )
                refreshed_feeds.append(feed_type)
                total_fetched += len(fetched)
                if fetched:
                    score_sum = await self.filter_engine.score_tweets_for_user(
                        user,
                        fetched,
                        include_digest=True,
                        skip_local_filtered=True,
                        source="auto_refresh",
                        event_prefix="",
                        emit_scores_batch=False,
                    )
                    total_scored += score_sum.scored_via_api
                    total_cache_hits += score_sum.cache_hits
            except HTTPException as exc:
                if exc.status_code == 429:
                    backoff_mins = max(60, interval_min * 2)
                    backoff_until = _to_iso(now_dt + timedelta(minutes=backoff_mins))
                    logger.warning(
                        "Background refresh rate-limited (429) for user %s; backing off %dm",
                        user["id"],
                        backoff_mins,
                    )
                    self._update_user_bg_status(
                        user["id"],
                        status_code="rate_limited",
                        note=f"Paused by X rate limit (429) — backing off for {backoff_mins} min.",
                        backoff_until=backoff_until,
                    )
                    return False
                if exc.status_code in (401, 403):
                    logger.warning(
                        "Background refresh auth expired (%s) for user %s; pausing auto-refresh",
                        exc.status_code,
                        user["id"],
                    )
                    self._update_user_bg_status(
                        user["id"],
                        status_code="auth_error",
                        note="Paused: X session expired. Re-connect cookies in Settings → X Account.",
                        backoff_until=None,
                    )
                    return False

                backoff_until = _to_iso(now_dt + timedelta(minutes=30))
                logger.warning(
                    "Background refresh failed (HTTP %s) for user %s: %s",
                    exc.status_code,
                    user["id"],
                    exc.detail,
                )
                self._update_user_bg_status(
                    user["id"],
                    status_code="error",
                    note=f"Temporary X error (HTTP {exc.status_code}); retrying in 30 min.",
                    backoff_until=backoff_until,
                )
                return False
            except Exception as exc:
                backoff_until = _to_iso(now_dt + timedelta(minutes=30))
                logger.exception("Background refresh unexpected error for user %s: %s", user["id"], exc)
                self._update_user_bg_status(
                    user["id"],
                    status_code="error",
                    note="Temporary background refresh error; retrying in 30 min.",
                    backoff_until=backoff_until,
                )
                return False

        now_iso = _to_iso(now_dt)
        self._update_user_bg_status(
            user["id"],
            status_code="ok",
            note=f"Pre-warmed {total_fetched} posts ({total_scored} newly scored, {total_cache_hits} cached).",
            last_run_at=now_iso,
            backoff_until=None,
        )
        await self.events.publish(
            user["id"],
            "background_refresh_complete",
            {
                "feeds": refreshed_feeds,
                "fetched_count": total_fetched,
                "scored_via_api": total_scored,
                "cache_hits": total_cache_hits,
                "refreshed_at": now_iso,
            },
        )
        return True
