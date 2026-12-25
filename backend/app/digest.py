"""Optional Starter Digest Presets, Jev-sorted candidate selection, and editorial AI briefing synthesis."""

from __future__ import annotations

import html
import json
import math
import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import Settings
from .crypto import CryptoManager
from .db import Database, utc_now_iso
from .digest_llm import (
    DigestLLMClient,
    DigestLLMError,
    default_base_url_for,
    default_model_for,
    normalize_provider,
    normalize_reasoning_effort,
)
from .filtering import (
    DEFAULT_THRESHOLD,
    DIGEST_MATCH_THRESHOLD,
    FilterEngine,
    compute_digest_rule_hash,
    normalize_digest_topic_rule,
)

DEFAULT_DIGEST_INSTRUCTIONS = (
    "Write a cohesive editorial briefing synthesizing the most important developments across these posts. "
    "Start with a crisp TL;DR, group related posts into clear themes explaining what happened and why it matters, "
    "highlight stories multiple independent accounts converge on, and cite supporting posts inline with [1], [2], etc."
)
DEFAULT_DIGEST_MAX_POSTS = 45
MAX_DIGEST_POSTS_CAP = 80
MAX_DIGEST_TWEET_CHARS = 600
MAX_DIGEST_QUOTED_CHARS = 300

SCHEDULE_MODES = ("manual", "every_6h", "daily", "twice_daily")
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

STYLE_GUIDANCE: dict[str, str] = {
    "brief": (
        "Write a tight, scannable executive brief (~220–380 words): a 2-sentence TL;DR, "
        "2–4 crisp themed subsections with inline [n] citations, and a brief 3-item Worth Reading list."
    ),
    "executive": (
        "Write a newspaper-grade executive briefing (~450–700 words): a sharp 2–3 sentence TL;DR, "
        "clearly titled Top Stories / Themes sections explaining what happened and why it matters with inline [n] citations, "
        "and a concise 3–5 item Worth Reading highlight at the end."
    ),
    "detailed": (
        "Write a comprehensive editorial briefing (~750–1,200 words): a 3-sentence TL;DR, "
        "deep thematic sections synthesizing concrete metrics, primary announcements, and counterpoints across sources "
        "with inline [n] citations, plus a 5-item Worth Reading highlight."
    ),
}

# 8 Optional Starter Digest Presets — never auto-created for new users!
_RAW_DIGEST_PRESETS: list[dict[str, Any]] = [
    {
        "preset_key": "ai_ml",
        "name": "AI & Machine Learning",
        "category": "Tech & AI",
        "description": "Frontier models, AI engineering & agents, research breakthroughs, benchmarks, and industry shifts.",
        "topic_rule": (
            "Frontier AI models, LLMs, AI engineering, coding agents, machine learning research breakthroughs, "
            "inference hardware/GPUs, benchmarks, and major AI industry shifts"
        ),
        "custom_instructions": (
            "Synthesize the biggest AI & machine learning developments by theme—covering frontier model launches, "
            "AI engineering/agent patterns, research papers, benchmarks, and industry shifts. Explain what changed and why it matters."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "tech_engineering",
        "name": "Technology & Engineering",
        "category": "Tech & AI",
        "description": "Software engineering, hardware, cloud infrastructure, cybersecurity, dev tools, and major product launches.",
        "topic_rule": (
            "Software engineering, programming languages, developer tools, hardware, operating systems, "
            "cloud infrastructure, cybersecurity incidents, and major technology product launches"
        ),
        "custom_instructions": (
            "Synthesize notable software engineering, hardware, cloud/infrastructure, security, and product launch developments by theme. "
            "Highlight concrete technical details, releases, vulnerabilities, and lessons builders are sharing."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "markets_investing",
        "name": "Stock Market & Economy",
        "category": "Finance",
        "description": "Equities, macroeconomics, earnings, interest rates/Fed policy, commodities, and major financial moves.",
        "topic_rule": (
            "Stock market moves, equities, corporate earnings, macroeconomics, inflation, interest rates and Fed policy, "
            "commodities, and major financial market developments"
        ),
        "custom_instructions": (
            "Synthesize the top stock market, earnings, macroeconomic, interest-rate/Fed, and commodity developments by theme. "
            "Focus on concrete data releases, guidance, and cross-market implications rather than noisy speculation."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "world_news",
        "name": "World News & Geopolitics",
        "category": "News",
        "description": "Major international events, policy shifts, diplomacy, elections, and global developments.",
        "topic_rule": (
            "Major international news, geopolitics, diplomacy, government policy shifts, trade agreements, "
            "elections, and significant global developments"
        ),
        "custom_instructions": (
            "Deliver a calm, fact-focused editorial briefing of major international events, diplomacy, and policy shifts grouped by storyline or region. "
            "Emphasize corroborated developments and broader context over partisan hot takes."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "startups_business",
        "name": "Startups & Business",
        "category": "Business",
        "description": "Fundraising, M&A, IPOs, leadership moves, venture capital, and corporate strategy.",
        "topic_rule": (
            "Startups, venture capital fundraising, mergers and acquisitions (M&A), IPOs, executive leadership changes, "
            "and major corporate business strategy moves"
        ),
        "custom_instructions": (
            "Synthesize notable startup funding rounds, M&A/IPO news, leadership changes, and business strategy shifts by theme. "
            "Surface concrete deal terms, strategic rationale, and emerging sector trends."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "science_space",
        "name": "Science & Space",
        "category": "Science",
        "description": "Biotech, medicine, physics, clean energy, climate research, and spaceflight milestones.",
        "topic_rule": (
            "Scientific breakthroughs, biotech and medicine, physics, clean energy and fusion, "
            "astronomy, and spaceflight or rocket launch milestones"
        ),
        "custom_instructions": (
            "Synthesize meaningful breakthroughs and milestones across biotech, medicine, physics, energy, and spaceflight grouped by theme. "
            "Focus on primary findings, mission updates, and real-world impact."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "sports",
        "name": "Sports Highlights",
        "category": "Culture",
        "description": "Major scores, trades, injuries, coaching moves, playoff races, and standout sports news.",
        "topic_rule": (
            "Major sports scores and game highlights, player trades, free agency signings, injury updates, "
            "playoff standings, coaching moves, and standout sports news"
        ),
        "custom_instructions": (
            "Recap the biggest sports stories, standout game results, trades, injury updates, and league developments grouped by sport or headline. "
            "Keep it crisp and highlight what changed."
        ),
        "style": "brief",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
    {
        "preset_key": "gaming_entertainment",
        "name": "Gaming & Entertainment",
        "category": "Culture",
        "description": "Game releases, studio news, gaming hardware, and major film, TV, or streaming announcements.",
        "topic_rule": (
            "Video game releases, trailers, game studio news, console/PC gaming hardware, "
            "and major film, TV, or streaming entertainment announcements"
        ),
        "custom_instructions": (
            "Synthesize notable video game releases, studio news, gaming hardware updates, and major film/TV announcements grouped by theme. "
            "Focus on confirmed announcements, reception, and industry developments."
        ),
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
    },
]

DIGEST_PRESETS: list[dict[str, Any]] = [
    {
        **preset,
        "topic_rule": normalize_digest_topic_rule(preset["topic_rule"]),
        "digest_rule_hash": compute_digest_rule_hash(preset["topic_rule"]),
    }
    for preset in _RAW_DIGEST_PRESETS
]

DIGEST_PRESET_BY_KEY: dict[str, dict[str, Any]] = {
    p["preset_key"]: p for p in DIGEST_PRESETS
}

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "just",
        "about", "into", "will", "what", "when", "where", "they", "them", "their",
        "been", "were", "being", "more", "most", "some", "very", "much", "over",
        "also", "than", "then", "here", "there", "today", "tomorrow", "yesterday",
        "breaking", "thread", "news", "update", "really", "think", "going",
        "make", "made", "like", "know", "people", "years", "year", "week", "month",
        "first", "last", "next", "great", "good", "best", "new", "now", "how", "why",
        "http", "https", "com", "www",
    }
)

_HASHTAG_RE = re.compile(r"([#$][A-Za-z][A-Za-z0-9_]{1,30})")
_ENTITY_RE = re.compile(r"\b([A-Z][A-Za-z0-9.+-]{2,}(?:\s+[A-Z][A-Za-z0-9.+-]{1,}){0,2})\b")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _engagement_score(metrics: dict[str, Any]) -> float:
    likes = max(0, int(metrics.get("likes") or 0))
    retweets = max(0, int(metrics.get("retweets") or 0))
    bookmarks = max(0, int(metrics.get("bookmarks") or 0))
    replies = max(0, int(metrics.get("replies") or 0))
    raw = likes + 2.0 * retweets + 3.0 * bookmarks + 0.5 * replies
    # Log-normalize onto ~0..1 (1000 weighted engagement ≈ 0.75, 12k ≈ 1.0)
    return min(1.0, math.log1p(raw) / math.log1p(12000.0))


def _is_tweet_filtered_for_user(tweet: dict[str, Any], active_filters: list[dict[str, Any]]) -> bool:
    if tweet.get("local_reasons"):
        return True
    score_bundle = tweet.get("scores") or {}
    scores = score_bundle.get("filters") or {}
    hash_scores = score_bundle.get("rule_hashes") or {}
    for flt in active_filters:
        if not flt.get("enabled", True):
            continue
        prob = scores.get(flt["id"])
        if prob is None:
            prob = hash_scores.get(flt.get("rule_hash"))
        if prob is not None and float(prob) >= DEFAULT_THRESHOLD:
            return True
    return False


def _extract_theme_keys(tweet: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract normalized (key, display_label) theme candidates from a tweet."""
    keys: dict[str, str] = {}
    text = html.unescape(str(tweet.get("text") or ""))
    quoted_text = html.unescape(str((tweet.get("quotedTweet") or {}).get("text") or ""))
    combined = f"{text}\n{quoted_text}"

    for match in _HASHTAG_RE.findall(combined):
        norm = match.lower()
        keys[f"tag:{norm}"] = match

    for url in tweet.get("urls") or []:
        try:
            parsed = urlparse(url)
            host = (parsed.netloc or "").lower().removeprefix("www.")
            if not host or host in {"x.com", "twitter.com", "t.co"}:
                continue
            path = parsed.path.rstrip("/")
            norm_url = f"{host}{path}".lower()
            label = f"{host}{path[:36]}"
            keys[f"url:{norm_url}"] = label
        except Exception:
            continue

    for match in _ENTITY_RE.findall(text):
        cleaned = match.strip(" .,:;!?()[]{}")
        if len(cleaned) < 3:
            continue
        low = cleaned.lower()
        if low in _STOPWORDS or all(tok in _STOPWORDS for tok in low.split()):
            continue
        keys[f"entity:{low}"] = cleaned

    return list(keys.items())


def _truncate_digest_text(raw: Any, max_chars: int) -> str:
    text = html.unescape(str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _tweet_status_url(handle: str, tweet_id: str) -> str:
    clean_handle = str(handle or "").strip().lstrip("@")
    if clean_handle:
        return f"https://x.com/{clean_handle}/status/{tweet_id}"
    return f"https://x.com/i/web/status/{tweet_id}"


def _normalize_hhmm(raw: str | None, default: str) -> str:
    val = str(raw or "").strip()
    return val if _HHMM_RE.match(val) else default


def _normalize_timezone(raw: str | None, default: str = "UTC") -> str:
    val = str(raw or "").strip()
    if not val:
        return default
    try:
        ZoneInfo(val)
        return val
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return default


def _normalize_schedule_mode(raw: str | None, default: str = "manual") -> str:
    val = str(raw or "").strip().lower()
    return val if val in SCHEDULE_MODES else default


def _profile_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    name = str(row.get("name") or "Custom Digest").strip() or "Custom Digest"
    custom_instructions = str(row.get("custom_instructions") or DEFAULT_DIGEST_INSTRUCTIONS).strip() or DEFAULT_DIGEST_INSTRUCTIONS
    raw_topic = normalize_digest_topic_rule(row.get("topic_rule"))
    effective_topic = raw_topic or normalize_digest_topic_rule(custom_instructions) or name
    stored_hash = str(row.get("digest_rule_hash") or "").strip()
    effective_hash = stored_hash or compute_digest_rule_hash(effective_topic)

    return {
        "id": row["id"],
        "preset_key": row.get("preset_key"),
        "name": name,
        "topic_rule": effective_topic,
        "digest_rule_hash": effective_hash,
        "custom_instructions": custom_instructions,
        "style": str(row.get("style") or "executive"),
        "window_hours": max(1, min(168, int(row.get("window_hours") or 24))),
        "feed_sources": str(row.get("feed_sources") or "both"),
        "exclude_filtered": bool(row.get("exclude_filtered", 1)),
        "max_posts": max(5, min(MAX_DIGEST_POSTS_CAP, int(row.get("max_posts") or DEFAULT_DIGEST_MAX_POSTS))),
        "reasoning_effort": normalize_reasoning_effort(row.get("reasoning_effort"), allow_inherit=True) or "inherit",
        "enabled": bool(row.get("enabled", 1)),
        "schedule_mode": _normalize_schedule_mode(row.get("schedule_mode"), "manual"),
        "schedule_time": _normalize_hhmm(row.get("schedule_time"), "07:30"),
        "schedule_second_time": _normalize_hhmm(row.get("schedule_second_time"), "18:00"),
        "schedule_timezone": _normalize_timezone(row.get("schedule_timezone"), "UTC"),
        "last_scheduled_run_at": row.get("last_scheduled_run_at"),
        "last_scheduled_status": row.get("last_scheduled_status"),
        "last_scheduled_note": row.get("last_scheduled_note"),
        "sort_order": int(row.get("sort_order") or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _normalize_profile_fields(
    *,
    name: str | None = None,
    topic_rule: str | None = None,
    custom_instructions: str | None = None,
    style: str | None = None,
    window_hours: int | None = None,
    feed_sources: str | None = None,
    exclude_filtered: bool | None = None,
    max_posts: int | None = None,
    reasoning_effort: str | None = None,
    enabled: bool | None = None,
    schedule_mode: str | None = None,
    schedule_time: str | None = None,
    schedule_second_time: str | None = None,
    schedule_timezone: str | None = None,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = fallback or {
        "name": "Custom Digest",
        "topic_rule": "",
        "custom_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
        "reasoning_effort": "inherit",
        "enabled": True,
        "schedule_mode": "manual",
        "schedule_time": "07:30",
        "schedule_second_time": "18:00",
        "schedule_timezone": "UTC",
    }
    clean_name = (str(name).strip() if name is not None else str(base["name"])).strip() or "Custom Digest"
    clean_name = clean_name[:80]

    clean_instr = (
        str(custom_instructions).strip()
        if custom_instructions is not None
        else str(base["custom_instructions"])
    )
    if not clean_instr:
        clean_instr = DEFAULT_DIGEST_INSTRUCTIONS
    clean_instr = clean_instr[:2000]

    raw_topic = topic_rule if topic_rule is not None else base.get("topic_rule", "")
    clean_topic = normalize_digest_topic_rule(raw_topic)
    if not clean_topic:
        # Derive a sensible Jev topic rule from custom instructions or digest name
        clean_topic = normalize_digest_topic_rule(custom_instructions) if custom_instructions else ""
    if not clean_topic:
        clean_topic = normalize_digest_topic_rule(clean_name)
    clean_topic = clean_topic[:1000]
    digest_rule_hash = compute_digest_rule_hash(clean_topic)

    clean_style = str(style if style is not None else base["style"]).strip().lower()
    if clean_style not in STYLE_GUIDANCE:
        clean_style = "executive"

    clean_hours = max(
        1,
        min(168, int(window_hours if window_hours is not None else base["window_hours"])),
    )

    clean_feeds = str(feed_sources if feed_sources is not None else base["feed_sources"]).strip().lower()
    if clean_feeds not in {"both", "for-you", "following"}:
        clean_feeds = "both"

    clean_excl = bool(exclude_filtered) if exclude_filtered is not None else bool(base["exclude_filtered"])
    clean_max = max(
        5,
        min(MAX_DIGEST_POSTS_CAP, int(max_posts if max_posts is not None else base["max_posts"])),
    )
    raw_effort = reasoning_effort if reasoning_effort is not None else base.get("reasoning_effort", "inherit")
    clean_effort = normalize_reasoning_effort(raw_effort, allow_inherit=True) or "inherit"
    clean_enabled = bool(enabled) if enabled is not None else bool(base.get("enabled", True))
    clean_sched_mode = _normalize_schedule_mode(
        schedule_mode if schedule_mode is not None else base.get("schedule_mode"),
        "manual",
    )
    clean_sched_time = _normalize_hhmm(
        schedule_time if schedule_time is not None else base.get("schedule_time"),
        "07:30",
    )
    clean_sched_second = _normalize_hhmm(
        schedule_second_time if schedule_second_time is not None else base.get("schedule_second_time"),
        "18:00",
    )
    clean_sched_tz = _normalize_timezone(
        schedule_timezone if schedule_timezone is not None else base.get("schedule_timezone"),
        "UTC",
    )

    return {
        "name": clean_name,
        "topic_rule": clean_topic,
        "digest_rule_hash": digest_rule_hash,
        "custom_instructions": clean_instr,
        "style": clean_style,
        "window_hours": clean_hours,
        "feed_sources": clean_feeds,
        "exclude_filtered": clean_excl,
        "max_posts": clean_max,
        "reasoning_effort": clean_effort,
        "enabled": clean_enabled,
        "schedule_mode": clean_sched_mode,
        "schedule_time": clean_sched_time,
        "schedule_second_time": clean_sched_second,
        "schedule_timezone": clean_sched_tz,
    }


def list_digest_profiles(db: Database, user_id: str) -> list[dict[str, Any]]:
    """List a user's digest profiles. Brand-new users start with 0 profiles (never auto-seeded!)."""
    rows = db.fetch_all(
        "SELECT * FROM digest_profiles WHERE user_id = ? ORDER BY sort_order ASC, created_at ASC",
        (user_id,),
    )
    return [_profile_row_to_dict(r) for r in rows]


def get_digest_profile(db: Database, user_id: str, profile_id: str) -> dict[str, Any] | None:
    row = db.fetch_one(
        "SELECT * FROM digest_profiles WHERE id = ? AND user_id = ?",
        (profile_id, user_id),
    )
    return _profile_row_to_dict(row) if row else None


def create_digest_profile(
    db: Database,
    user_id: str,
    *,
    name: str,
    topic_rule: str = "",
    custom_instructions: str = "",
    style: str = "executive",
    window_hours: int = 24,
    feed_sources: str = "both",
    exclude_filtered: bool = True,
    max_posts: int = DEFAULT_DIGEST_MAX_POSTS,
    reasoning_effort: str = "inherit",
    enabled: bool = True,
    schedule_mode: str = "manual",
    schedule_time: str = "07:30",
    schedule_second_time: str = "18:00",
    schedule_timezone: str = "UTC",
    preset_key: str | None = None,
) -> dict[str, Any]:
    existing = list_digest_profiles(db, user_id)
    next_order = max((p["sort_order"] for p in existing), default=-1) + 1
    fields = _normalize_profile_fields(
        name=name,
        topic_rule=topic_rule,
        custom_instructions=custom_instructions or DEFAULT_DIGEST_INSTRUCTIONS,
        style=style,
        window_hours=window_hours,
        feed_sources=feed_sources,
        exclude_filtered=exclude_filtered,
        max_posts=max_posts,
        reasoning_effort=reasoning_effort,
        enabled=enabled,
        schedule_mode=schedule_mode,
        schedule_time=schedule_time,
        schedule_second_time=schedule_second_time,
        schedule_timezone=schedule_timezone,
    )
    profile_id = str(uuid.uuid4())
    now = utc_now_iso()
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO digest_profiles (
                id, user_id, preset_key, name, topic_rule, digest_rule_hash,
                custom_instructions, style, window_hours, feed_sources,
                exclude_filtered, max_posts, reasoning_effort, enabled,
                schedule_mode, schedule_time, schedule_second_time, schedule_timezone,
                sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                user_id,
                preset_key,
                fields["name"],
                fields["topic_rule"],
                fields["digest_rule_hash"],
                fields["custom_instructions"],
                fields["style"],
                fields["window_hours"],
                fields["feed_sources"],
                1 if fields["exclude_filtered"] else 0,
                fields["max_posts"],
                fields["reasoning_effort"],
                1 if fields["enabled"] else 0,
                fields["schedule_mode"],
                fields["schedule_time"],
                fields["schedule_second_time"],
                fields["schedule_timezone"],
                next_order,
                now,
                now,
            ),
        )
    created = get_digest_profile(db, user_id, profile_id)
    assert created is not None
    return created


def create_digest_profile_from_preset(
    db: Database,
    user_id: str,
    preset_key: str,
    *,
    schedule_mode: str | None = None,
    schedule_time: str | None = None,
    schedule_second_time: str | None = None,
    schedule_timezone: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Create (or re-enable) a digest profile from the optional starter preset library.

    Returns `(profile, already_existed)`.
    """
    preset = DIGEST_PRESET_BY_KEY.get(preset_key)
    if not preset:
        raise KeyError(preset_key)

    existing = next(
        (p for p in list_digest_profiles(db, user_id) if p.get("preset_key") == preset_key),
        None,
    )
    if existing:
        updates: dict[str, Any] = {"enabled": True}
        if schedule_mode is not None:
            updates["schedule_mode"] = schedule_mode
        if schedule_time is not None:
            updates["schedule_time"] = schedule_time
        if schedule_second_time is not None:
            updates["schedule_second_time"] = schedule_second_time
        if schedule_timezone is not None:
            updates["schedule_timezone"] = schedule_timezone
        updated, _ = update_digest_profile(db, user_id, existing["id"], updates)
        assert updated is not None
        return updated, True

    created = create_digest_profile(
        db,
        user_id,
        name=preset["name"],
        topic_rule=preset["topic_rule"],
        custom_instructions=preset["custom_instructions"],
        style=preset["style"],
        window_hours=preset["window_hours"],
        feed_sources=preset["feed_sources"],
        exclude_filtered=preset["exclude_filtered"],
        max_posts=preset["max_posts"],
        reasoning_effort="inherit",
        enabled=True,
        schedule_mode=schedule_mode or "manual",
        schedule_time=schedule_time or "07:30",
        schedule_second_time=schedule_second_time or "18:00",
        schedule_timezone=schedule_timezone or "UTC",
        preset_key=preset_key,
    )
    return created, False


def update_digest_profile(
    db: Database,
    user_id: str,
    profile_id: str,
    updates: dict[str, Any],
) -> tuple[dict[str, Any] | None, bool]:
    """Update a digest profile. Returns `(updated_profile, needs_jev_backfill)`."""
    existing = get_digest_profile(db, user_id, profile_id)
    if not existing:
        return None, False

    fields = _normalize_profile_fields(
        name=updates.get("name"),
        topic_rule=updates.get("topic_rule"),
        custom_instructions=updates.get("custom_instructions"),
        style=updates.get("style"),
        window_hours=updates.get("window_hours"),
        feed_sources=updates.get("feed_sources"),
        exclude_filtered=updates.get("exclude_filtered"),
        max_posts=updates.get("max_posts"),
        reasoning_effort=updates.get("reasoning_effort"),
        enabled=updates.get("enabled"),
        schedule_mode=updates.get("schedule_mode"),
        schedule_time=updates.get("schedule_time"),
        schedule_second_time=updates.get("schedule_second_time"),
        schedule_timezone=updates.get("schedule_timezone"),
        fallback=existing,
    )
    sort_order = (
        int(updates["sort_order"])
        if "sort_order" in updates and updates["sort_order"] is not None
        else existing["sort_order"]
    )
    now = utc_now_iso()
    with db.write() as conn:
        conn.execute(
            """
            UPDATE digest_profiles
            SET name = ?, topic_rule = ?, digest_rule_hash = ?,
                custom_instructions = ?, style = ?, window_hours = ?,
                feed_sources = ?, exclude_filtered = ?, max_posts = ?,
                reasoning_effort = ?, enabled = ?,
                schedule_mode = ?, schedule_time = ?, schedule_second_time = ?, schedule_timezone = ?,
                sort_order = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                fields["name"],
                fields["topic_rule"],
                fields["digest_rule_hash"],
                fields["custom_instructions"],
                fields["style"],
                fields["window_hours"],
                fields["feed_sources"],
                1 if fields["exclude_filtered"] else 0,
                fields["max_posts"],
                fields["reasoning_effort"],
                1 if fields["enabled"] else 0,
                fields["schedule_mode"],
                fields["schedule_time"],
                fields["schedule_second_time"],
                fields["schedule_timezone"],
                sort_order,
                now,
                profile_id,
                user_id,
            ),
        )
    updated = get_digest_profile(db, user_id, profile_id)
    assert updated is not None
    hash_changed = updated["digest_rule_hash"] != existing["digest_rule_hash"]
    turned_on = (not existing["enabled"]) and updated["enabled"]
    needs_backfill = bool(updated["enabled"]) and (hash_changed or turned_on)
    return updated, needs_backfill


def delete_digest_profile(db: Database, user_id: str, profile_id: str) -> bool:
    """Delete a digest profile owned by user_id (deleting the last profile returns user to 0 profiles)."""
    with db.write() as conn:
        cur = conn.execute(
            "DELETE FROM digest_profiles WHERE id = ? AND user_id = ?",
            (profile_id, user_id),
        )
        return cur.rowcount > 0


def get_user_digest_settings(db: Database, user_id: str) -> dict[str, Any]:
    """Return primary digest profile settings or legacy/default settings without auto-seeding profiles."""
    profiles = list_digest_profiles(db, user_id)
    if profiles:
        primary = profiles[0]
        return {
            "profile_id": primary["id"],
            "name": primary["name"],
            "topic_rule": primary["topic_rule"],
            "custom_instructions": primary["custom_instructions"],
            "style": primary["style"],
            "window_hours": primary["window_hours"],
            "feed_sources": primary["feed_sources"],
            "exclude_filtered": primary["exclude_filtered"],
            "max_posts": primary["max_posts"],
            "reasoning_effort": primary["reasoning_effort"],
            "updated_at": primary["updated_at"],
        }
    legacy = db.fetch_one("SELECT * FROM user_digest_settings WHERE user_id = ?", (user_id,))
    if legacy:
        return {
            "profile_id": None,
            "name": "Custom Briefing",
            "topic_rule": "",
            "custom_instructions": str(legacy.get("custom_instructions") or DEFAULT_DIGEST_INSTRUCTIONS),
            "style": str(legacy.get("style") or "executive"),
            "window_hours": max(1, min(168, int(legacy.get("window_hours") or 24))),
            "feed_sources": str(legacy.get("feed_sources") or "both"),
            "exclude_filtered": bool(legacy.get("exclude_filtered", 1)),
            "max_posts": max(5, min(MAX_DIGEST_POSTS_CAP, int(legacy.get("max_posts") or DEFAULT_DIGEST_MAX_POSTS))),
            "reasoning_effort": "inherit",
            "updated_at": legacy.get("updated_at"),
        }
    return {
        "profile_id": None,
        "name": "Custom Briefing",
        "topic_rule": "",
        "custom_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
        "reasoning_effort": "inherit",
        "updated_at": None,
    }


def save_user_digest_settings(
    db: Database,
    user_id: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Backward-compatible helper updating primary digest profile (or legacy table when user has 0 profiles)."""
    profiles = list_digest_profiles(db, user_id)
    if profiles:
        updated, _ = update_digest_profile(db, user_id, profiles[0]["id"], updates)
        assert updated is not None
        return {
            "profile_id": updated["id"],
            "name": updated["name"],
            "topic_rule": updated["topic_rule"],
            "custom_instructions": updated["custom_instructions"],
            "style": updated["style"],
            "window_hours": updated["window_hours"],
            "feed_sources": updated["feed_sources"],
            "exclude_filtered": updated["exclude_filtered"],
            "max_posts": updated["max_posts"],
            "reasoning_effort": updated["reasoning_effort"],
            "updated_at": updated["updated_at"],
        }

    current = get_user_digest_settings(db, user_id)
    fields = _normalize_profile_fields(
        name="Custom Briefing",
        custom_instructions=updates.get("custom_instructions"),
        style=updates.get("style"),
        window_hours=updates.get("window_hours"),
        feed_sources=updates.get("feed_sources"),
        exclude_filtered=updates.get("exclude_filtered"),
        max_posts=updates.get("max_posts"),
        reasoning_effort=updates.get("reasoning_effort"),
        fallback=current,
    )
    now = utc_now_iso()
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO user_digest_settings (
                user_id, custom_instructions, style, window_hours,
                feed_sources, exclude_filtered, max_posts, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                custom_instructions = excluded.custom_instructions,
                style = excluded.style,
                window_hours = excluded.window_hours,
                feed_sources = excluded.feed_sources,
                exclude_filtered = excluded.exclude_filtered,
                max_posts = excluded.max_posts,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                fields["custom_instructions"],
                fields["style"],
                fields["window_hours"],
                fields["feed_sources"],
                1 if fields["exclude_filtered"] else 0,
                fields["max_posts"],
                now,
            ),
        )
    return {
        "profile_id": None,
        "name": "Custom Briefing",
        "topic_rule": "",
        "custom_instructions": fields["custom_instructions"],
        "style": fields["style"],
        "window_hours": fields["window_hours"],
        "feed_sources": fields["feed_sources"],
        "exclude_filtered": fields["exclude_filtered"],
        "max_posts": fields["max_posts"],
        "reasoning_effort": fields["reasoning_effort"],
        "updated_at": now,
    }


def get_user_recent_feed_tweets(db: Database, user_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """Fetch recent cached timeline tweets (for-you & following only) for bounded digest backfill."""
    rows = db.fetch_all(
        """
        SELECT t.id, t.data_json, MAX(ufi.fetched_at) AS latest_fetch
        FROM user_feed_items ufi
        JOIN tweets t ON t.id = ufi.tweet_id
        WHERE ufi.user_id = ? AND ufi.feed_type IN ('for-you', 'following')
        GROUP BY t.id
        ORDER BY latest_fetch DESC
        LIMIT ?
        """,
        (user_id, max(1, min(500, limit))),
    )
    tweets: list[dict[str, Any]] = []
    for row in rows:
        try:
            tweets.append(json.loads(row["data_json"]))
        except json.JSONDecodeError:
            continue
    return tweets


def collect_profile_candidates(
    db: Database,
    filter_engine: FilterEngine,
    user: dict[str, Any],
    *,
    profile: dict[str, Any] | None = None,
    window_hours: int = 24,
    feed_sources: str = "both",
    exclude_filtered: bool = True,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Gather window-scoped feed tweets, exclude filtered items, and rank by Jev digest Noul + signal + engagement + recency."""
    clean_feeds = str(feed_sources or "both").strip().lower()
    selected_feeds = (
        ["for-you", "following"]
        if clean_feeds == "both"
        else [clean_feeds]
        if clean_feeds in {"for-you", "following"}
        else ["for-you", "following"]
    )
    clean_hours = max(1, min(168, int(window_hours)))
    ref_now = (now_dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff = ref_now - timedelta(hours=clean_hours)

    feed_ph = ",".join("?" for _ in selected_feeds)
    rows = db.fetch_all(
        f"""
        SELECT t.id, t.data_json, GROUP_CONCAT(DISTINCT ufi.feed_type) AS feed_sources,
               MAX(ufi.fetched_at) AS latest_fetched_at
        FROM user_feed_items ufi
        JOIN tweets t ON t.id = ufi.tweet_id
        WHERE ufi.user_id = ? AND ufi.feed_type IN ({feed_ph})
        GROUP BY t.id
        ORDER BY latest_fetched_at DESC
        LIMIT 800
        """,
        (user["id"], *selected_feeds),
    )

    raw_tweets: list[dict[str, Any]] = []
    feed_source_map: dict[str, list[str]] = {}
    ts_by_id: dict[str, datetime] = {}
    fetched_by_id: dict[str, datetime] = {}

    for row in rows:
        try:
            tweet = json.loads(row["data_json"])
        except json.JSONDecodeError:
            continue
        created_ts = _parse_iso(tweet.get("createdAtISO"))
        fetched_ts = _parse_iso(row.get("latest_fetched_at"))
        effective_ts = created_ts or fetched_ts
        if effective_ts and effective_ts < cutoff:
            continue
        raw_tweets.append(tweet)
        feed_source_map[tweet["id"]] = sorted(set((row.get("feed_sources") or "").split(",")))
        if effective_ts:
            ts_by_id[tweet["id"]] = effective_ts
        if fetched_ts:
            fetched_by_id[tweet["id"]] = fetched_ts

    user_filters = filter_engine.list_user_filters(user["id"])
    active_filters = [f for f in user_filters if f["enabled"]]
    digest_profiles_list = [profile] if profile is not None else []
    enriched = filter_engine.attach_scores_to_tweets(
        user,
        raw_tweets,
        user_filters,
        digest_profiles=digest_profiles_list,
    )

    profile_id = profile["id"] if profile is not None else None
    profile_hash = str(profile.get("digest_rule_hash") or "").strip() if profile is not None else ""

    excluded_by_filters = 0
    matched_ranked: list[tuple[float, dict[str, Any]]] = []
    unscored_ranked: list[tuple[float, dict[str, Any]]] = []
    below_threshold_count = 0
    all_eligible_ranked: list[tuple[float, dict[str, Any]]] = []

    for tweet in enriched:
        if exclude_filtered and _is_tweet_filtered_for_user(tweet, active_filters):
            excluded_by_filters += 1
            continue

        scores = tweet.get("scores") or {}
        signal_raw = scores.get("signal")
        signal_val = float(signal_raw) if signal_raw is not None else 1.35
        eng = _engagement_score(tweet.get("metrics") or {})
        ts = ts_by_id.get(tweet["id"])
        age_hours = max(0.0, (ref_now - ts).total_seconds() / 3600.0) if ts else float(clean_hours)
        recency = max(0.0, 1.0 - (age_hours / max(1.0, float(clean_hours))))

        digest_prob: float | None = None
        if profile is not None:
            dig_map = scores.get("digests") or {}
            dig_hash_map = scores.get("digest_hashes") or {}
            if profile_id and profile_id in dig_map:
                digest_prob = float(dig_map[profile_id])
            elif profile_hash and profile_hash in dig_hash_map:
                digest_prob = float(dig_hash_map[profile_hash])

        item = dict(tweet)
        item["feed_sources"] = feed_source_map.get(tweet["id"], [])
        item["digest_prob"] = round(digest_prob, 4) if digest_prob is not None else None
        item["digest_signal"] = round(float(signal_raw), 3) if signal_raw is not None else None
        item["fetched_at_iso"] = (
            fetched_by_id[tweet["id"]].replace(microsecond=0).isoformat().replace("+00:00", "Z")
            if tweet["id"] in fetched_by_id
            else ""
        )

        # Rank formula: digest_match_prob * 2.0 + signal_score * 0.8 + engagement_log + recency
        effective_match_prob = digest_prob if digest_prob is not None else 0.5
        rank_score = round(effective_match_prob * 2.0 + signal_val * 0.8 + eng + recency, 4)
        item["digest_rank"] = rank_score

        all_eligible_ranked.append((rank_score, item))
        if profile is not None:
            if digest_prob is None:
                unscored_ranked.append((rank_score, item))
            elif digest_prob >= DIGEST_MATCH_THRESHOLD:
                matched_ranked.append((rank_score, item))
            else:
                below_threshold_count += 1

    matched_ranked.sort(key=lambda pair: pair[0], reverse=True)
    unscored_ranked.sort(key=lambda pair: pair[0], reverse=True)
    all_eligible_ranked.sort(key=lambda pair: pair[0], reverse=True)

    return {
        "selected_feeds": selected_feeds,
        "window_hours": clean_hours,
        "collected_count": len(raw_tweets),
        "excluded_by_filters": excluded_by_filters,
        "matched_count": len(matched_ranked),
        "unscored_count": len(unscored_ranked),
        "below_threshold_count": below_threshold_count,
        "matched_ranked": matched_ranked,
        "unscored_ranked": unscored_ranked,
        "all_eligible_ranked": all_eligible_ranked,
        "ts_by_id": ts_by_id,
        "fetched_by_id": fetched_by_id,
    }


def _detect_converging_themes(items: list[dict[str, Any]], *, default_label: str = "digest") -> list[dict[str, Any]]:
    theme_buckets: dict[str, dict[str, Any]] = {}
    for item in items:
        author = str((item.get("author") or {}).get("screenName") or "").lower()
        if not author:
            continue
        for key, label in _extract_theme_keys(item):
            bucket = theme_buckets.setdefault(
                key,
                {
                    "key": key,
                    "label": label,
                    "authors": set(),
                    "tweet_ids": [],
                    "signal_sum": 0.0,
                },
            )
            bucket["authors"].add(author)
            bucket["tweet_ids"].append(item["id"])
            bucket["signal_sum"] += float(item.get("digest_signal") or 0.0)

    themes: list[dict[str, Any]] = []
    for bucket in theme_buckets.values():
        if len(bucket["authors"]) >= 2:
            themes.append(
                {
                    "label": bucket["label"],
                    "topic": default_label,
                    "author_count": len(bucket["authors"]),
                    "tweet_count": len(bucket["tweet_ids"]),
                    "authors": sorted(bucket["authors"])[:8],
                    "tweet_ids": bucket["tweet_ids"][:10],
                    "avg_signal": round(bucket["signal_sum"] / max(1, len(bucket["tweet_ids"])), 2),
                }
            )
    themes.sort(key=lambda th: (th["author_count"], th["avg_signal"], th["tweet_count"]), reverse=True)
    return themes[:12]


def build_profile_posts_view(
    db: Database,
    filter_engine: FilterEngine,
    user: dict[str, Any],
    profile: dict[str, Any],
    *,
    limit: int = 60,
) -> dict[str, Any]:
    """Return Jev-sorted source posts and collection counts for a single Digest profile."""
    cand = collect_profile_candidates(
        db,
        filter_engine,
        user,
        profile=profile,
        window_hours=profile["window_hours"],
        feed_sources=profile["feed_sources"],
        exclude_filtered=profile["exclude_filtered"],
    )
    using_unscored_fallback = False
    if cand["matched_ranked"]:
        chosen = [tw for _, tw in cand["matched_ranked"][:limit]]
    elif cand["unscored_ranked"]:
        chosen = [tw for _, tw in cand["unscored_ranked"][:limit]]
        using_unscored_fallback = True
    else:
        chosen = []

    themes = _detect_converging_themes(chosen, default_label=profile["name"])
    return {
        "generated_at": utc_now_iso(),
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "window_hours": profile["window_hours"],
        "feeds": cand["selected_feeds"],
        "stats": {
            "collected_count": cand["collected_count"],
            "matched_count": cand["matched_count"],
            "excluded_by_filters": cand["excluded_by_filters"],
            "unscored_count": cand["unscored_count"],
            "using_unscored_fallback": using_unscored_fallback,
        },
        "themes": themes,
        "posts": chosen,
    }


def build_user_digest(
    db: Database,
    filter_engine: FilterEngine,
    user: dict[str, Any],
    *,
    hours: int = 24,
    min_signal: float = 1.5,
    profile_id: str | None = None,
    feeds: list[str] | None = None,
    limit: int = 60,
) -> dict[str, Any]:
    """Assemble a Jev-ranked digest view for Bot API & High-Signal Pulse sidebar.

    Uses the user's dynamic digest profiles (no hardcoded AI/Tech/Markets Jev topic).
    """
    selected_feeds = [f for f in (feeds or ["for-you", "following"]) if f in {"for-you", "following", "bookmarks"}]
    if not selected_feeds:
        selected_feeds = ["for-you", "following"]

    user_profiles = list_digest_profiles(db, user["id"])
    if profile_id:
        target_profiles = [p for p in user_profiles if p["id"] == profile_id]
    else:
        target_profiles = [p for p in user_profiles if p.get("enabled", True)]

    feed_ph = ",".join("?" for _ in selected_feeds)
    rows = db.fetch_all(
        f"""
        SELECT t.id, t.data_json, GROUP_CONCAT(DISTINCT ufi.feed_type) AS feed_sources,
               MAX(ufi.fetched_at) AS latest_fetched_at
        FROM user_feed_items ufi
        JOIN tweets t ON t.id = ufi.tweet_id
        WHERE ufi.user_id = ? AND ufi.feed_type IN ({feed_ph})
        GROUP BY t.id
        ORDER BY latest_fetched_at DESC
        LIMIT 500
        """,
        (user["id"], *selected_feeds),
    )

    now_dt = datetime.now(timezone.utc)
    clean_hours = max(1, min(168, hours))
    cutoff = now_dt - timedelta(hours=clean_hours)
    raw_tweets: list[dict[str, Any]] = []
    feed_source_map: dict[str, list[str]] = {}
    ts_by_id: dict[str, datetime] = {}

    for row in rows:
        try:
            tweet = json.loads(row["data_json"])
        except json.JSONDecodeError:
            continue
        ts = _parse_iso(tweet.get("createdAtISO")) or _parse_iso(row.get("latest_fetched_at"))
        if ts and ts < cutoff:
            continue
        raw_tweets.append(tweet)
        feed_source_map[tweet["id"]] = sorted(set((row.get("feed_sources") or "").split(",")))
        if ts:
            ts_by_id[tweet["id"]] = ts

    user_filters = filter_engine.list_user_filters(user["id"])
    active_filters = [f for f in user_filters if f["enabled"]]
    enriched = filter_engine.attach_scores_to_tweets(
        user,
        raw_tweets,
        user_filters,
        digest_profiles=target_profiles,
    )

    excluded_by_filters = 0
    unscored_count = 0
    grouped: dict[str, list[dict[str, Any]]] = {p["name"]: [] for p in target_profiles}
    kept_items: list[dict[str, Any]] = []
    seen_kept_ids: set[str] = set()

    for tweet in enriched:
        if _is_tweet_filtered_for_user(tweet, active_filters):
            excluded_by_filters += 1
            continue

        scores = tweet.get("scores") or {}
        signal = scores.get("signal")
        eng = _engagement_score(tweet.get("metrics") or {})
        ts = ts_by_id.get(tweet["id"])
        age_hours = max(0.0, (now_dt - ts).total_seconds() / 3600.0) if ts else float(clean_hours)
        recency = max(0.0, 1.0 - (age_hours / max(1.0, float(clean_hours))))

        if target_profiles:
            dig_map = scores.get("digests") or {}
            matched_any = False
            missing_any = False
            for prof in target_profiles:
                prob = dig_map.get(prof["id"])
                if prob is None:
                    missing_any = True
                    continue
                if float(prob) < DIGEST_MATCH_THRESHOLD:
                    continue
                if signal is not None and float(signal) < float(min_signal):
                    continue
                sig_val = float(signal) if signal is not None else 1.5
                rank_score = round(float(prob) * 2.0 + sig_val * 0.8 + eng + recency, 4)
                item = dict(tweet)
                item["digest_rank"] = rank_score
                item["digest_prob"] = round(float(prob), 4)
                item["digest_topic"] = prof["name"]
                item["digest_signal"] = round(sig_val, 3) if signal is not None else None
                item["feed_sources"] = feed_source_map.get(tweet["id"], [])
                grouped[prof["name"]].append(item)
                if tweet["id"] not in seen_kept_ids:
                    seen_kept_ids.add(tweet["id"])
                    kept_items.append(item)
                matched_any = True
            if not matched_any and missing_any:
                unscored_count += 1
        else:
            # No digest profiles yet -> surface high-signal posts if signal score exists
            if signal is None:
                unscored_count += 1
                continue
            if float(signal) < float(min_signal):
                continue
            rank_score = round(float(signal) * 0.8 + eng + recency, 4)
            item = dict(tweet)
            item["digest_rank"] = rank_score
            item["digest_topic"] = "High Signal"
            item["digest_signal"] = round(float(signal), 3)
            item["feed_sources"] = feed_source_map.get(tweet["id"], [])
            grouped.setdefault("High Signal", []).append(item)
            kept_items.append(item)

    for grp_name in grouped:
        grouped[grp_name].sort(key=lambda x: (x["digest_rank"], x.get("digest_signal") or 0.0), reverse=True)
        grouped[grp_name] = grouped[grp_name][:limit]

    kept_items.sort(key=lambda x: (x["digest_rank"], x.get("digest_signal") or 0.0), reverse=True)
    themes = _detect_converging_themes(kept_items, default_label=target_profiles[0]["name"] if len(target_profiles) == 1 else "Digest")

    return {
        "generated_at": utc_now_iso(),
        "user": user["username"],
        "window_hours": clean_hours,
        "min_signal": min_signal,
        "feeds": selected_feeds,
        "stats": {
            "scanned_tweets": len(raw_tweets),
            "collected_count": len(raw_tweets),
            "excluded_by_filters": excluded_by_filters,
            "unscored_tweets": unscored_count,
            "digest_items": len(kept_items),
            "counts_by_topic": {k: len(v) for k, v in grouped.items()},
        },
        "themes": themes,
        "topics": grouped,
        "items": kept_items[:limit],
    }


def resolve_digest_llm_config(
    settings: Settings,
    db: Database,
    crypto: CryptoManager,
    user: dict[str, Any],
) -> dict[str, Any]:
    """Resolve effective (provider, api_key, model, base_url, reasoning_effort) with personal -> household DB -> env fallback."""
    hh_provider = normalize_provider(db.get_setting("digest_llm_provider")) or normalize_provider(
        settings.digest_llm_provider
    )
    hh_model = (db.get_setting("digest_llm_model") or "").strip() or settings.digest_llm_model
    hh_base = (db.get_setting("digest_llm_base_url") or "").strip().rstrip("/") or settings.digest_llm_base_url
    hh_reasoning = (
        normalize_reasoning_effort(db.get_setting("digest_llm_reasoning_effort"))
        or normalize_reasoning_effort(settings.digest_llm_reasoning_effort)
        or "default"
    )
    hh_key = ""
    hh_key_enc = db.get_setting("digest_llm_api_key_enc")
    if hh_key_enc:
        try:
            hh_key = crypto.decrypt_str(hh_key_enc)
        except Exception:
            hh_key = ""
    if not hh_key:
        hh_key = settings.digest_llm_api_key

    personal_key = ""
    if user.get("digest_llm_api_key_enc"):
        try:
            personal_key = crypto.decrypt_str(user["digest_llm_api_key_enc"])
        except Exception:
            personal_key = ""
    personal_provider = normalize_provider(user.get("digest_llm_provider"))
    personal_model = (user.get("digest_llm_model") or "").strip()
    personal_base = (user.get("digest_llm_base_url") or "").strip().rstrip("/")
    personal_reasoning = normalize_reasoning_effort(user.get("digest_llm_reasoning_effort")) or "default"

    if personal_key:
        provider = personal_provider or hh_provider or "openai"
        same_as_hh = provider == hh_provider
        model = personal_model or (hh_model if same_as_hh else "") or default_model_for(provider)
        using_personal_base = bool(personal_base)
        base_url = personal_base or (hh_base if same_as_hh else "") or default_base_url_for(provider)
        # Private/local URLs are only permitted when explicitly enabled AND configured by an admin.
        allow_private = bool(
            settings.allow_private_llm_base_urls
            and (user.get("role") == "admin" if using_personal_base else bool(hh_base and same_as_hh))
        )
        return {
            "provider": provider,
            "api_key": personal_key,
            "model": model,
            "base_url": base_url,
            "reasoning_effort": personal_reasoning,
            "source": "personal",
            "allow_private_base_url": allow_private,
        }

    # Security (B1): NEVER apply personal_base or personal_provider when falling back to the
    # shared household key — prevents non-admin users from redirecting hh_key to an attacker host.
    provider = hh_provider or ("openai" if hh_key else "")
    model = hh_model or (default_model_for(provider) if provider else "")
    base_url = hh_base or (default_base_url_for(provider) if provider else "")
    reasoning_effort = personal_reasoning if personal_reasoning != "default" else hh_reasoning
    allow_private = bool(settings.allow_private_llm_base_urls and hh_base)
    return {
        "provider": provider,
        "api_key": hh_key,
        "model": model,
        "base_url": base_url,
        "reasoning_effort": reasoning_effort,
        "source": "household" if hh_key else "none",
        "allow_private_base_url": allow_private,
    }


def describe_digest_llm_config(
    settings: Settings,
    db: Database,
    crypto: CryptoManager,
    user: dict[str, Any],
) -> dict[str, Any]:
    """Return safe public metadata (NEVER plaintext keys) about household & personal AI digest LLM settings."""
    eff = resolve_digest_llm_config(settings, db, crypto, user)
    hh_provider = normalize_provider(db.get_setting("digest_llm_provider")) or normalize_provider(
        settings.digest_llm_provider
    )
    hh_model = (db.get_setting("digest_llm_model") or "").strip() or settings.digest_llm_model
    hh_base = (db.get_setting("digest_llm_base_url") or "").strip().rstrip("/") or settings.digest_llm_base_url
    hh_reasoning = (
        normalize_reasoning_effort(db.get_setting("digest_llm_reasoning_effort"))
        or normalize_reasoning_effort(settings.digest_llm_reasoning_effort)
        or "default"
    )
    personal_reasoning = normalize_reasoning_effort(user.get("digest_llm_reasoning_effort")) or "default"
    has_hh_db_key = bool(db.get_setting("digest_llm_api_key_enc"))
    has_hh_env_key = bool(settings.digest_llm_api_key)
    has_personal_key = bool(user.get("digest_llm_api_key_enc"))

    return {
        "configured": bool(eff["provider"] and eff["api_key"]),
        "has_household_key": has_hh_db_key or has_hh_env_key,
        "has_personal_key": has_personal_key,
        "effective_provider": eff["provider"] or None,
        "effective_model": eff["model"] or None,
        "effective_base_url": eff["base_url"] or None,
        "effective_reasoning_effort": eff["reasoning_effort"],
        "household_provider": hh_provider or None,
        "household_model": hh_model or (default_model_for(hh_provider) if hh_provider else None),
        "household_base_url": hh_base or (default_base_url_for(hh_provider) if hh_provider else None),
        "household_reasoning_effort": hh_reasoning,
        "personal_provider": normalize_provider(user.get("digest_llm_provider")) or None,
        "personal_model": (user.get("digest_llm_model") or "").strip() or None,
        "personal_base_url": (user.get("digest_llm_base_url") or "").strip().rstrip("/") or None,
        "personal_reasoning_effort": personal_reasoning,
    }


def _normalize_supporting_tweet_entry(entry: dict[str, Any], fallback_idx: int) -> dict[str, Any]:
    cit_idx = int(entry.get("citation_index") or entry.get("index") or fallback_idx)
    tid = str(entry.get("id") or "")
    author_obj = entry.get("author") if isinstance(entry.get("author"), dict) else {}
    handle = str(author_obj.get("handle") or entry.get("author_handle") or "").lstrip("@")
    name = html.unescape(str(author_obj.get("name") or entry.get("author_name") or handle))
    avatar = str(author_obj.get("profile_image_url") or "")
    metrics_obj = entry.get("metrics") if isinstance(entry.get("metrics"), dict) else {}
    likes = int(metrics_obj.get("likes", entry.get("likes", 0)) or 0)
    retweets = int(metrics_obj.get("retweets", entry.get("retweets", 0)) or 0)
    replies = int(metrics_obj.get("replies", 0) or 0)
    bookmarks = int(metrics_obj.get("bookmarks", 0) or 0)
    views = int(metrics_obj.get("views", entry.get("views", 0)) or 0)
    sig_score = entry.get("signal_score") if entry.get("signal_score") is not None else entry.get("signal")
    digest_prob = entry.get("digest_prob")
    return {
        "citation_index": cit_idx,
        "index": cit_idx,
        "id": tid,
        "author": {
            "name": name,
            "handle": handle,
            "profile_image_url": avatar,
        },
        "author_name": name,
        "author_handle": handle,
        "text": html.unescape(str(entry.get("text") or "")),
        "url": str(entry.get("url") or _tweet_status_url(handle, tid)),
        "created_at_iso": str(entry.get("created_at_iso") or ""),
        "metrics": {
            "likes": likes,
            "retweets": retweets,
            "replies": replies,
            "bookmarks": bookmarks,
            "views": views,
        },
        "likes": likes,
        "retweets": retweets,
        "views": views,
        "digest_prob": round(float(digest_prob), 4) if digest_prob is not None else None,
        "signal_score": round(float(sig_score), 3) if sig_score is not None else None,
        "signal": round(float(sig_score), 3) if sig_score is not None else None,
        "topic": entry.get("topic"),
    }


def _digest_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    supporting: list[dict[str, Any]] = []
    try:
        parsed = json.loads(row.get("supporting_tweets_json") or "[]")
        if isinstance(parsed, list):
            supporting = [
                _normalize_supporting_tweet_entry(item, idx)
                for idx, item in enumerate(parsed, start=1)
                if isinstance(item, dict)
            ]
    except json.JSONDecodeError:
        pass
    post_count = int(row.get("post_count") or 0)
    collected_count = int(row.get("collected_count") or 0)
    matched_count = int(row.get("matched_count") or 0)
    trigger_source = str(row.get("trigger_source") or "manual").strip().lower()
    if trigger_source not in {"manual", "scheduled"}:
        trigger_source = "manual"
    return {
        "id": row["id"],
        "profile_id": row.get("profile_id"),
        "profile_name": row.get("profile_name") or "Custom Briefing",
        "provider": row["provider"],
        "model": row["model"],
        "reasoning_effort": normalize_reasoning_effort(row.get("reasoning_effort")) or "default",
        "trigger_source": trigger_source,
        "prompt_summary": row["prompt_summary"],
        "markdown": row["markdown"],
        "post_count": post_count,
        "collected_count": collected_count,
        "matched_count": matched_count,
        "supporting_tweets": supporting,
        "created_at": row["created_at"],
    }


def get_latest_user_digest(
    db: Database,
    user_id: str,
    *,
    profile_id: str | None = None,
) -> dict[str, Any] | None:
    if profile_id:
        row = db.fetch_one(
            "SELECT * FROM user_digests WHERE user_id = ? AND profile_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (user_id, profile_id),
        )
    else:
        row = db.fetch_one(
            "SELECT * FROM user_digests WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (user_id,),
        )
    return _digest_row_to_dict(row) if row else None


def list_user_digests(
    db: Database,
    user_id: str,
    *,
    profile_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    capped = max(1, min(50, limit))
    if profile_id:
        rows = db.fetch_all(
            "SELECT * FROM user_digests WHERE user_id = ? AND profile_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (user_id, profile_id, capped),
        )
    else:
        rows = db.fetch_all(
            "SELECT * FROM user_digests WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (user_id, capped),
        )
    return [_digest_row_to_dict(r) for r in rows]


def delete_user_digest(db: Database, user_id: str, digest_id: str) -> bool:
    with db.write() as conn:
        cur = conn.execute(
            "DELETE FROM user_digests WHERE id = ? AND user_id = ?",
            (digest_id, user_id),
        )
        return cur.rowcount > 0


async def generate_user_ai_digest(
    *,
    settings: Settings,
    db: Database,
    crypto: CryptoManager,
    filter_engine: FilterEngine,
    llm_client: DigestLLMClient,
    user: dict[str, Any],
    profile_id: str | None = None,
    overrides: dict[str, Any] | None = None,
    trigger_source: str = "manual",
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Select Jev-sorted top non-filtered posts for a Digest profile, synthesize an editorial briefing, and persist history."""
    eff = resolve_digest_llm_config(settings, db, crypto, user)
    if not eff["provider"] or not eff["api_key"]:
        raise DigestLLMError(
            "No AI Digest LLM API key is configured yet. Add an OpenAI-compatible, DeepSeek, Anthropic, or Gemini key in Settings.",
            status_code=400,
        )

    profile: dict[str, Any] | None = None
    if profile_id:
        profile = get_digest_profile(db, user["id"], profile_id)
        if not profile:
            raise DigestLLMError("Digest profile not found.", status_code=404)
    else:
        profiles = list_digest_profiles(db, user["id"])
        if profiles:
            profile = next((p for p in profiles if p.get("enabled", True)), profiles[0])

    if profile is not None:
        prefs = dict(profile)
        profile_name = profile["name"]
        topic_rule = profile["topic_rule"]
    else:
        # Ad-hoc generation when user has 0 saved profiles (never auto-seeds a profile!)
        prefs = get_user_digest_settings(db, user["id"])
        profile_name = "Custom Briefing"
        topic_rule = ""

    if overrides:
        for key in (
            "custom_instructions",
            "style",
            "window_hours",
            "feed_sources",
            "exclude_filtered",
            "max_posts",
            "reasoning_effort",
        ):
            if key in overrides and overrides[key] is not None:
                prefs[key] = overrides[key]

    custom_instructions = (str(prefs["custom_instructions"]).strip() or DEFAULT_DIGEST_INSTRUCTIONS)[:2000]
    style = str(prefs["style"]).strip().lower()
    if style not in STYLE_GUIDANCE:
        style = "executive"
    window_hours = max(1, min(168, int(prefs["window_hours"])))
    feed_sources = str(prefs["feed_sources"]).strip().lower()
    exclude_filtered = bool(prefs["exclude_filtered"])
    max_posts = max(5, min(MAX_DIGEST_POSTS_CAP, int(prefs["max_posts"])))

    cand = collect_profile_candidates(
        db,
        filter_engine,
        user,
        profile=profile,
        window_hours=window_hours,
        feed_sources=feed_sources,
        exclude_filtered=exclude_filtered,
        now_dt=now_dt,
    )
    collected_count = cand["collected_count"]
    matched_count = cand["matched_count"]
    unscored_count = cand["unscored_count"]
    selected_feeds = cand["selected_feeds"]

    used_unscored_fallback = False
    if profile is not None:
        if cand["matched_ranked"]:
            selected = [tw for _, tw in cand["matched_ranked"][:max_posts]]
        elif cand["unscored_ranked"]:
            selected = [tw for _, tw in cand["unscored_ranked"][:max_posts]]
            used_unscored_fallback = True
        else:
            if collected_count == 0:
                raise DigestLLMError(
                    "No posts found in your selected time window to summarize. Refresh your timeline or widen the window.",
                    status_code=400,
                )
            raise DigestLLMError(
                f"0 posts matched '{profile_name}' in the last {window_hours}h "
                f"(out of {collected_count} collected). Refresh your timeline, widen the window, or broaden the topic rule.",
                status_code=400,
            )
    else:
        selected = [tw for _, tw in cand["all_eligible_ranked"][:max_posts]]
        if not selected:
            raise DigestLLMError(
                "No eligible posts found in your selected time window to summarize. Refresh your timeline or widen the window.",
                status_code=400,
            )

    # Detect cross-account themes among selected posts as synthesis hints
    theme_buckets: dict[str, tuple[str, set[str]]] = {}
    for tw in selected:
        author = str((tw.get("author") or {}).get("screenName") or "").lower()
        if not author:
            continue
        for k, label in _extract_theme_keys(tw):
            existing_label, authors_set = theme_buckets.get(k, (label, set()))
            authors_set.add(author)
            theme_buckets[k] = (existing_label, authors_set)
    converging = [
        f"{label} ({len(authors)} accounts)"
        for label, authors in sorted(theme_buckets.values(), key=lambda x: len(x[1]), reverse=True)
        if len(authors) >= 2
    ][:8]

    supporting_tweets: list[dict[str, Any]] = []
    post_lines: list[str] = []
    for idx, tw in enumerate(selected, start=1):
        author = tw.get("author") or {}
        metrics = tw.get("metrics") or {}
        handle = str(author.get("screenName") or "").lstrip("@")
        name = html.unescape(str(author.get("name") or handle))
        avatar = str(author.get("profileImageUrl") or "")
        text_clean = _truncate_digest_text(tw.get("text"), MAX_DIGEST_TWEET_CHARS)
        quoted = tw.get("quotedTweet")
        quoted_line = ""
        if isinstance(quoted, dict) and quoted.get("text"):
            q_handle = str((quoted.get("author") or {}).get("screenName") or "").lstrip("@")
            q_text = _truncate_digest_text(quoted.get("text"), MAX_DIGEST_QUOTED_CHARS)
            quoted_line = f' | Quoting @{q_handle}: "{q_text}"'

        digest_prob = tw.get("digest_prob")
        sig_score = tw.get("digest_signal")
        match_str = f"{int(round(float(digest_prob) * 100))}%" if digest_prob is not None else "unscored"
        sig_str = f"{float(sig_score):.1f}/3" if sig_score is not None else "n/a"
        likes = int(metrics.get("likes") or 0)
        rts = int(metrics.get("retweets") or 0)
        replies = int(metrics.get("replies") or 0)
        bookmarks = int(metrics.get("bookmarks") or 0)
        views = int(metrics.get("views") or 0)

        post_lines.append(
            f"[{idx}] (id={tw['id']}) @{handle} ({name}) | match={match_str} | signal={sig_str} | "
            f"likes={likes} rts={rts} bookmarks={bookmarks}: {text_clean}{quoted_line}"
        )
        supporting_tweets.append(
            {
                "citation_index": idx,
                "index": idx,
                "id": tw["id"],
                "author": {
                    "name": name,
                    "handle": handle,
                    "profile_image_url": avatar,
                },
                "author_name": name,
                "author_handle": handle,
                "text": text_clean,
                "url": _tweet_status_url(handle, tw["id"]),
                "created_at_iso": str(tw.get("createdAtISO") or ""),
                "metrics": {
                    "likes": likes,
                    "retweets": rts,
                    "replies": replies,
                    "bookmarks": bookmarks,
                    "views": views,
                },
                "likes": likes,
                "retweets": rts,
                "views": views,
                "digest_prob": round(float(digest_prob), 4) if digest_prob is not None else None,
                "signal_score": round(float(sig_score), 3) if sig_score is not None else None,
                "signal": round(float(sig_score), 3) if sig_score is not None else None,
                "topic": profile_name,
            }
        )

    system_prompt = (
        "You are an expert editorial briefing writer for Clean-X.\n"
        "Your job is to synthesize curated X/Twitter posts into a sharp, cohesive executive briefing — "
        "NEVER a tweet-by-tweet dump or an account-by-account list.\n"
        "Required structure & rules:\n"
        "1. Start with `## TL;DR` (2–3 crisp sentences summarizing the single biggest takeaways).\n"
        "2. Follow with `## Top Stories & Themes`, grouping related posts under clear thematic subheadings (`### ...`). "
        "Explain *what happened*, *why it matters*, and highlight stories where multiple independent accounts converge.\n"
        "3. Cite supporting posts inline using bracketed numbers like `[1]`, `[2]` directly inside sentences and bullets "
        "(matching ONLY the numbered posts `[1]`..`[N]` provided). Never invent facts, links, or citation numbers.\n"
        "4. End with a concise `## Worth Reading` section listing 3–5 standout primary posts with their `[n]` citation and a one-line reason to read.\n"
        "5. Output clean Markdown only (headings, bold, bullets, blockquotes, inline citations). Do NOT output raw HTML tags.\n"
        f"6. Style requirement ({style}): {STYLE_GUIDANCE[style]}"
    )

    topic_block = f"Digest name: {profile_name}\nTopic focus: {topic_rule}\n" if topic_rule else f"Digest name: {profile_name}\n"
    match_note = (
        f"Jev sorting: {matched_count} posts matched this topic out of {collected_count} collected in the last {window_hours}h "
        f"(supplying top {len(selected)})."
        if not used_unscored_fallback
        else f"Note: Jev has not finished scoring these posts yet ({unscored_count} unscored out of {collected_count} collected); "
        f"focus strictly on posts relevant to the topic above and ignore off-topic items."
    )
    themes_hint = f"\nConverging themes across multiple accounts: {', '.join(converging)}\n" if converging else ""
    user_prompt = (
        f"{topic_block}"
        f"Editorial instructions:\n{custom_instructions}\n\n"
        f"Window: last {window_hours} hours | Feeds: {', '.join(selected_feeds)} | {match_note}"
        f"{themes_hint}\n"
        "Numbered source posts:\n"
        + "\n".join(post_lines)
    )

    profile_reasoning = normalize_reasoning_effort(prefs.get("reasoning_effort"), allow_inherit=True) or "inherit"
    resolved_reasoning = eff["reasoning_effort"] if profile_reasoning == "inherit" else profile_reasoning

    max_tokens = 1000 if style == "brief" else (1800 if style == "executive" else 2600)
    llm_res = await llm_client.generate_markdown(
        provider=eff["provider"],
        api_key=eff["api_key"],
        model=eff["model"],
        base_url=eff["base_url"],
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=max_tokens,
        reasoning_effort=resolved_reasoning,
        allow_private_base_url=bool(eff.get("allow_private_base_url", False)),
    )

    digest_id = str(uuid.uuid4())
    now = (now_dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")) if now_dt else utc_now_iso()
    clean_trigger = "scheduled" if str(trigger_source).strip().lower() == "scheduled" else "manual"
    prompt_summary = (
        f"{profile_name} · {style.title()} · {window_hours}h · {feed_sources} · "
        f"{_truncate_digest_text(custom_instructions, 100)}"
    )

    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO user_digests (
                id, user_id, profile_id, profile_name, provider, model, reasoning_effort,
                trigger_source, prompt_summary, markdown, post_count,
                collected_count, matched_count, supporting_tweets_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                digest_id,
                user["id"],
                profile["id"] if profile is not None else None,
                profile_name,
                llm_res.provider,
                llm_res.model,
                llm_res.reasoning_effort,
                clean_trigger,
                prompt_summary,
                llm_res.markdown,
                len(supporting_tweets),
                collected_count,
                matched_count,
                json.dumps(supporting_tweets, ensure_ascii=False),
                now,
            ),
        )

    row = db.fetch_one("SELECT * FROM user_digests WHERE id = ?", (digest_id,))
    assert row is not None
    return _digest_row_to_dict(row)
