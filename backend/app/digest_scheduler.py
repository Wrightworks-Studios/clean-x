"""Scheduled editorial AI digest runner with timezone slot evaluation and strict LLM spend guards."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import Settings
from .crypto import CryptoManager
from .db import Database, utc_now_iso
from .digest import (
    _parse_iso,
    _profile_row_to_dict,
    collect_profile_candidates,
    generate_user_ai_digest,
    get_latest_user_digest,
    resolve_digest_llm_config,
)
from .digest_llm import DigestLLMClient, DigestLLMError
from .events import EventBus
from .filtering import FilterEngine

logger = logging.getLogger(__name__)

# Catch-up windows so a short restart or wake-from-sleep still runs the current scheduled slot,
# while newly configured schedules won't immediately misfire for a slot hours earlier.
DAILY_CATCHUP_WINDOW = timedelta(hours=3)
EVERY_6H_CATCHUP_WINDOW = timedelta(hours=2)


def _to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_hhmm_parts(raw: str | None, default_h: int, default_m: int) -> tuple[int, int]:
    try:
        parts = str(raw or "").strip().split(":")
        if len(parts) == 2:
            h, m = int(parts[0]), int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return h, m
    except Exception:
        pass
    return default_h, default_m


def compute_due_slot(
    *,
    schedule_mode: str,
    schedule_time: str,
    schedule_second_time: str,
    schedule_timezone: str,
    now_utc: datetime,
    last_scheduled_run_at: str | None = None,
) -> datetime | None:
    """Return the due scheduled slot (in UTC) if this profile should run at `now_utc`, else None.

    Uses `zoneinfo.ZoneInfo` for DST-aware local wall-clock evaluation and enforces duplicate-slot
    protection against `last_scheduled_run_at`.
    """
    mode = str(schedule_mode or "manual").strip().lower()
    if mode not in {"daily", "twice_daily", "every_6h"}:
        return None

    try:
        tz = ZoneInfo(str(schedule_timezone or "UTC").strip() or "UTC")
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        tz = ZoneInfo("UTC")

    ref_utc = now_utc.astimezone(timezone.utc)
    local_now = ref_utc.astimezone(tz)
    h1, m1 = _parse_hhmm_parts(schedule_time, 7, 30)
    h2, m2 = _parse_hhmm_parts(schedule_second_time, 18, 0)

    candidates_utc: list[datetime] = []
    if mode == "daily":
        for day_offset in (-1, 0):
            d = (local_now + timedelta(days=day_offset)).date()
            slot_local = datetime(d.year, d.month, d.day, h1, m1, tzinfo=tz)
            slot_utc = slot_local.astimezone(timezone.utc)
            if slot_utc <= ref_utc:
                candidates_utc.append(slot_utc)
        catchup = DAILY_CATCHUP_WINDOW
    elif mode == "twice_daily":
        times = sorted({(h1, m1), (h2, m2)})
        for day_offset in (-1, 0):
            d = (local_now + timedelta(days=day_offset)).date()
            for hh, mm in times:
                slot_local = datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz)
                slot_utc = slot_local.astimezone(timezone.utc)
                if slot_utc <= ref_utc:
                    candidates_utc.append(slot_utc)
        catchup = DAILY_CATCHUP_WINDOW
    else:  # every_6h anchored to (h1 % 6):m1 in user's local timezone
        base_hour = h1 % 6
        hours = [(base_hour + step * 6) % 24 for step in range(4)]
        for day_offset in (-1, 0):
            d = (local_now + timedelta(days=day_offset)).date()
            for hh in hours:
                slot_local = datetime(d.year, d.month, d.day, hh, m1, tzinfo=tz)
                slot_utc = slot_local.astimezone(timezone.utc)
                if slot_utc <= ref_utc:
                    candidates_utc.append(slot_utc)
        catchup = EVERY_6H_CATCHUP_WINDOW

    if not candidates_utc:
        return None

    latest_slot_utc = max(candidates_utc)
    if (ref_utc - latest_slot_utc) > catchup:
        return None

    last_run_dt = _parse_iso(last_scheduled_run_at)
    if last_run_dt is not None and last_run_dt >= latest_slot_utc:
        return None

    return latest_slot_utc


class DigestScheduler:
    """Periodic background scheduler generating scheduled AI briefings with strict spend guards."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        crypto: CryptoManager,
        filter_engine: FilterEngine,
        llm_client: DigestLLMClient,
        events: EventBus,
        *,
        startup_delay_seconds: float = 20.0,
    ) -> None:
        self.settings = settings
        self.db = db
        self.crypto = crypto
        self.filter_engine = filter_engine
        self.llm_client = llm_client
        self.events = events
        self.startup_delay_seconds = max(0.0, float(startup_delay_seconds))
        self._stop_event = asyncio.Event()
        self._run_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if not self.settings.allow_scheduled_digests:
            return
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="cleanx-digest-scheduler")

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
                logger.exception("Scheduled digest runner tick failed: %s", exc)

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=float(self.settings.digest_scheduler_tick_seconds),
                )
            except asyncio.TimeoutError:
                continue

    def _get_effective_last_active(self, user: dict[str, Any]) -> datetime | None:
        candidates: list[datetime] = []
        dt = _parse_iso(user.get("last_active_at"))
        if dt is not None:
            candidates.append(dt)
        sess_row = self.db.fetch_one(
            "SELECT MAX(last_seen_at) AS latest_seen FROM sessions WHERE user_id = ?",
            (user["id"],),
        )
        if sess_row and sess_row.get("latest_seen"):
            s_dt = _parse_iso(sess_row["latest_seen"])
            if s_dt is not None:
                candidates.append(s_dt)
        token_row = self.db.fetch_one(
            "SELECT MAX(last_used_at) AS latest_used FROM api_tokens WHERE user_id = ? AND revoked_at IS NULL",
            (user["id"],),
        )
        if token_row and token_row.get("latest_used"):
            t_dt = _parse_iso(token_row["latest_used"])
            if t_dt is not None:
                candidates.append(t_dt)
        if not candidates:
            fallback = _parse_iso(user.get("updated_at")) or _parse_iso(user.get("created_at"))
            if fallback is not None:
                candidates.append(fallback)
        return max(candidates) if candidates else None

    def _record_schedule_outcome(
        self,
        profile_id: str,
        *,
        run_at_iso: str,
        status_code: str,
        note: str,
    ) -> None:
        with self.db.write() as conn:
            conn.execute(
                """
                UPDATE digest_profiles
                SET last_scheduled_run_at = ?, last_scheduled_status = ?, last_scheduled_note = ?, updated_at = ?
                WHERE id = ?
                """,
                (run_at_iso, status_code, note, utc_now_iso(), profile_id),
            )

    def _has_new_matching_posts(
        self,
        user: dict[str, Any],
        profile: dict[str, Any],
        *,
        now_dt: datetime,
    ) -> tuple[bool, int]:
        """Check whether >= 1 new Jev-matched post exists for this profile since the previous digest run."""
        cand = collect_profile_candidates(
            self.db,
            self.filter_engine,
            user,
            profile=profile,
            window_hours=profile["window_hours"],
            feed_sources=profile["feed_sources"],
            exclude_filtered=profile["exclude_filtered"],
            now_dt=now_dt,
        )
        matched = [tw for _, tw in cand["matched_ranked"]]
        if not matched:
            return False, 0

        prev_digest = get_latest_user_digest(self.db, user["id"], profile_id=profile["id"])
        if prev_digest is None:
            return True, len(matched)

        prev_ids = {str(t.get("id") or "") for t in prev_digest.get("supporting_tweets") or []}
        prev_created_dt = _parse_iso(prev_digest.get("created_at"))

        new_count = 0
        for tw in matched:
            tid = str(tw.get("id") or "")
            fetched_dt = cand["fetched_by_id"].get(tid) or cand["ts_by_id"].get(tid)
            if tid not in prev_ids:
                new_count += 1
            elif prev_created_dt is not None and fetched_dt is not None and fetched_dt > prev_created_dt:
                new_count += 1

        return new_count > 0, new_count

    async def run_once(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Execute one scheduled digest pass across all enabled scheduled profiles."""
        summary: dict[str, Any] = {
            "checked": 0,
            "generated": 0,
            "skipped_not_due": 0,
            "skipped_inactive": 0,
            "skipped_no_key": 0,
            "skipped_no_new_posts": 0,
            "errors": 0,
        }
        if not self.settings.allow_scheduled_digests:
            return summary

        if self._run_lock.locked():
            return summary

        async with self._run_lock:
            now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
            now_iso = _to_iso(now_dt)
            inactive_cutoff = now_dt - timedelta(days=self.settings.digest_scheduler_inactive_days)

            rows = self.db.fetch_all(
                """
                SELECT dp.*
                FROM digest_profiles dp
                JOIN users u ON u.id = dp.user_id
                WHERE u.is_active = 1
                  AND dp.enabled = 1
                  AND dp.schedule_mode != 'manual'
                ORDER BY COALESCE(dp.last_scheduled_run_at, '') ASC
                """
            )
            users_cache: dict[str, dict[str, Any]] = {}

            for raw_prof in rows:
                if self._stop_event.is_set():
                    break
                summary["checked"] += 1
                profile = _profile_row_to_dict(raw_prof)
                uid = str(raw_prof["user_id"])

                # 1. Check due slot in profile timezone (includes duplicate-slot guard)
                due_slot = compute_due_slot(
                    schedule_mode=profile["schedule_mode"],
                    schedule_time=profile["schedule_time"],
                    schedule_second_time=profile["schedule_second_time"],
                    schedule_timezone=profile["schedule_timezone"],
                    now_utc=now_dt,
                    last_scheduled_run_at=profile.get("last_scheduled_run_at"),
                )
                if due_slot is None:
                    summary["skipped_not_due"] += 1
                    continue

                user = users_cache.get(uid)
                if user is None:
                    user = self.db.fetch_one("SELECT * FROM users WHERE id = ?", (uid,))
                    if user is None:
                        continue
                    users_cache[uid] = user

                # 2. Spend guard: skip inactive accounts (> N days, default 14)
                last_active = self._get_effective_last_active(user)
                if last_active is not None and last_active < inactive_cutoff:
                    summary["skipped_inactive"] += 1
                    self._record_schedule_outcome(
                        profile["id"],
                        run_at_iso=now_iso,
                        status_code="skipped_inactive",
                        note=(
                            f"Skipped: account inactive for over "
                            f"{self.settings.digest_scheduler_inactive_days} days."
                        ),
                    )
                    continue

                # 3. Spend guard: skip when no AI Digest LLM API key is configured
                eff_llm = resolve_digest_llm_config(self.settings, self.db, self.crypto, user)
                if not eff_llm["provider"] or not eff_llm["api_key"]:
                    summary["skipped_no_key"] += 1
                    self._record_schedule_outcome(
                        profile["id"],
                        run_at_iso=now_iso,
                        status_code="skipped_no_key",
                        note="Skipped: no AI Digest LLM API key configured.",
                    )
                    continue

                # 4. Spend guard: skip when 0 new Jev-matched posts exist since previous run
                has_new, new_match_count = self._has_new_matching_posts(user, profile, now_dt=now_dt)
                if not has_new:
                    summary["skipped_no_new_posts"] += 1
                    self._record_schedule_outcome(
                        profile["id"],
                        run_at_iso=now_iso,
                        status_code="skipped_no_new_posts",
                        note="Skipped: 0 new matching posts since last briefing (0 LLM tokens spent).",
                    )
                    continue

                # All guards passed -> generate scheduled editorial briefing!
                try:
                    digest = await generate_user_ai_digest(
                        settings=self.settings,
                        db=self.db,
                        crypto=self.crypto,
                        filter_engine=self.filter_engine,
                        llm_client=self.llm_client,
                        user=user,
                        profile_id=profile["id"],
                        trigger_source="scheduled",
                        now_dt=now_dt,
                    )
                    self._record_schedule_outcome(
                        profile["id"],
                        run_at_iso=now_iso,
                        status_code="ok",
                        note=f"Generated scheduled briefing ({digest['matched_count']} matched, {new_match_count} new).",
                    )
                    summary["generated"] += 1
                    await self.events.publish(
                        uid,
                        "digest_generated",
                        {
                            "profile_id": profile["id"],
                            "profile_name": profile["name"],
                            "digest_id": digest["id"],
                            "trigger_source": "scheduled",
                            "created_at": digest["created_at"],
                        },
                    )
                except DigestLLMError as exc:
                    logger.warning(
                        "Scheduled digest failed for user %s profile %s: %s",
                        uid,
                        profile["id"],
                        exc,
                    )
                    self._record_schedule_outcome(
                        profile["id"],
                        run_at_iso=now_iso,
                        status_code="error",
                        note=f"Scheduled generation error: {str(exc)[:180]}",
                    )
                    summary["errors"] += 1
                except Exception as exc:
                    logger.exception(
                        "Scheduled digest unexpected error for user %s profile %s: %s",
                        uid,
                        profile["id"],
                        exc,
                    )
                    self._record_schedule_outcome(
                        profile["id"],
                        run_at_iso=now_iso,
                        status_code="error",
                        note="Scheduled generation encountered an unexpected error.",
                    )
                    summary["errors"] += 1

        return summary
