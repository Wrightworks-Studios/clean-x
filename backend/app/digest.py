"""High-signal AI, Tech, and Markets digest builder and cross-author theme detector."""

from __future__ import annotations

import json
import math
import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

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
from .filtering import DEFAULT_THRESHOLD, FilterEngine

DIGEST_TOPICS = ("ai", "tech", "markets")
DEFAULT_DIGEST_PROFILE_NAME = "AI, Tech & Markets"
DEFAULT_DIGEST_INSTRUCTIONS = (
    "Focus on AI, technology, and market updates. Synthesize major developments that "
    "multiple accounts are discussing or that come from noteworthy sources so I stay "
    "on top of the fast-moving AI cycle. Group by theme—do not list individual accounts one by one."
)
DEFAULT_DIGEST_MAX_POSTS = 45
MAX_DIGEST_POSTS_CAP = 80
MAX_DIGEST_TWEET_CHARS = 600
MAX_DIGEST_QUOTED_CHARS = 300

STYLE_GUIDANCE: dict[str, str] = {
    "brief": (
        "Write a tight, scannable brief (~200–350 words) using short thematic subheadings and crisp bullet points. "
        "Prioritize the highest-signal developments so it can be read in under 60 seconds."
    ),
    "executive": (
        "Write a structured executive briefing (~400–650 words) grouped by theme with clear headings, "
        "a short 'Key Takeaways' opener, cross-account convergence highlights, and concise bullets."
    ),
    "detailed": (
        "Write an in-depth thematic digest (~700–1,100 words) with structured theme sections, key concrete metrics/claims, "
        "notable nuance or counterpoints, and clear synthesis across multiple sources."
    ),
}

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "just",
        "about", "into", "will", "what", "when", "where", "they", "them", "their",
        "been", "were", "being", "more", "most", "some", "very", "much", "over",
        "also", "than", "then", "here", "there", "today", "tomorrow", "yesterday",
        "breaking", "thread", "news", "update", "just", "really", "think", "going",
        "make", "made", "like", "know", "people", "years", "year", "week", "month",
        "first", "last", "next", "great", "good", "best", "new", "now", "how", "why",
        "http", "https", "com", "www",
    }
)

_HASHTAG_RE = re.compile(r"([#$][A-Za-z][A-Za-z0-9_]{1,30})")
_ENTITY_RE = re.compile(r"\b([A-Z][A-Za-z0-9.+-]{2,}(?:\s+[A-Z][A-Za-z0-9.+-]{1,}){0,2})\b")


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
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
    # Log-normalize onto ~0..1 (1000 weighted engagement ≈ 0.75, 10k ≈ 1.0)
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
    text = str(tweet.get("text") or "")
    quoted_text = str((tweet.get("quotedTweet") or {}).get("text") or "")
    combined = f"{text}\n{quoted_text}"

    # Shared hashtags & $cashtags
    for match in _HASHTAG_RE.findall(combined):
        norm = match.lower()
        keys[f"tag:{norm}"] = match

    # Shared external URLs (excluding x.com/t.co links)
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

    # Capitalized entities/product names (e.g. "OpenAI", "GPT-5", "Nvidia", "Fed", "Claude")
    for match in _ENTITY_RE.findall(text):
        cleaned = match.strip(" .,:;!?()[]{}")
        if len(cleaned) < 3:
            continue
        low = cleaned.lower()
        if low in _STOPWORDS or all(tok in _STOPWORDS for tok in low.split()):
            continue
        keys[f"entity:{low}"] = cleaned

    return list(keys.items())


def build_user_digest(
    db: Database,
    filter_engine: FilterEngine,
    user: dict[str, Any],
    *,
    hours: int = 24,
    min_signal: float = 1.5,
    topics: list[str] | None = None,
    feeds: list[str] | None = None,
    limit: int = 60,
) -> dict[str, Any]:
    """Assemble a high-signal AI / Tech / Markets digest for a user."""
    selected_feeds = [f for f in (feeds or ["for-you", "following"]) if f in {"for-you", "following", "bookmarks"}]
    if not selected_feeds:
        selected_feeds = ["for-you", "following"]
    selected_topics = [t.lower() for t in (topics or list(DIGEST_TOPICS)) if t.lower() in DIGEST_TOPICS]
    if not selected_topics:
        selected_topics = list(DIGEST_TOPICS)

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

    cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, min(168, hours)))
    raw_tweets: list[dict[str, Any]] = []
    feed_source_map: dict[str, list[str]] = {}
    for row in rows:
        try:
            tweet = json.loads(row["data_json"])
        except json.JSONDecodeError:
            continue
        ts = _parse_iso(tweet.get("createdAtISO") or "") or _parse_iso(row.get("latest_fetched_at") or "")
        if ts and ts < cutoff:
            continue
        raw_tweets.append(tweet)
        feed_source_map[tweet["id"]] = sorted(set((row.get("feed_sources") or "").split(",")))

    user_filters = filter_engine.list_user_filters(user["id"])
    active_filters = [f for f in user_filters if f["enabled"]]
    enriched = filter_engine.attach_scores_to_tweets(user, raw_tweets, user_filters)

    excluded_by_filters = 0
    unscored_count = 0
    grouped: dict[str, list[dict[str, Any]]] = {t: [] for t in selected_topics}
    kept_items: list[dict[str, Any]] = []

    for tweet in enriched:
        if _is_tweet_filtered_for_user(tweet, active_filters):
            excluded_by_filters += 1
            continue

        scores = tweet.get("scores") or {}
        topic = scores.get("topic")
        signal = scores.get("signal")
        if topic is None or signal is None:
            unscored_count += 1
            continue
        if topic not in selected_topics:
            continue
        if float(signal) < float(min_signal):
            continue

        sig_norm = float(scores.get("signal_normalized") or (float(signal) / 3.0))
        eng = _engagement_score(tweet.get("metrics") or {})
        rank_score = round(0.65 * sig_norm + 0.35 * eng, 4)

        item = dict(tweet)
        item["digest_rank"] = rank_score
        item["digest_topic"] = topic
        item["digest_signal"] = float(signal)
        item["feed_sources"] = feed_source_map.get(tweet["id"], [])
        grouped[topic].append(item)
        kept_items.append(item)

    for topic in grouped:
        grouped[topic].sort(key=lambda x: (x["digest_rank"], x["digest_signal"]), reverse=True)
        grouped[topic] = grouped[topic][:limit]

    # Detect repeated themes across >= 2 distinct authors
    theme_buckets: dict[str, dict[str, Any]] = {}
    for item in kept_items:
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
                    "topics": defaultdict(int),
                    "signal_sum": 0.0,
                },
            )
            bucket["authors"].add(author)
            bucket["tweet_ids"].append(item["id"])
            bucket["topics"][item["digest_topic"]] += 1
            bucket["signal_sum"] += float(item["digest_signal"])

    themes: list[dict[str, Any]] = []
    for bucket in theme_buckets.values():
        if len(bucket["authors"]) >= 2:
            top_topic = max(bucket["topics"].items(), key=lambda kv: kv[1])[0]
            themes.append(
                {
                    "label": bucket["label"],
                    "topic": top_topic,
                    "author_count": len(bucket["authors"]),
                    "tweet_count": len(bucket["tweet_ids"]),
                    "authors": sorted(bucket["authors"])[:8],
                    "tweet_ids": bucket["tweet_ids"][:10],
                    "avg_signal": round(bucket["signal_sum"] / max(1, len(bucket["tweet_ids"])), 2),
                }
            )

    themes.sort(key=lambda th: (th["author_count"], th["avg_signal"], th["tweet_count"]), reverse=True)

    return {
        "generated_at": utc_now_iso(),
        "user": user["username"],
        "window_hours": hours,
        "min_signal": min_signal,
        "feeds": selected_feeds,
        "stats": {
            "scanned_tweets": len(raw_tweets),
            "excluded_by_filters": excluded_by_filters,
            "unscored_tweets": unscored_count,
            "digest_items": sum(len(v) for v in grouped.values()),
            "counts_by_topic": {k: len(v) for k, v in grouped.items()},
        },
        "themes": themes[:12],
        "topics": grouped,
    }


def _truncate_digest_text(raw: Any, max_chars: int) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _profile_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": str(row.get("name") or DEFAULT_DIGEST_PROFILE_NAME),
        "custom_instructions": str(row.get("custom_instructions") or DEFAULT_DIGEST_INSTRUCTIONS),
        "style": str(row.get("style") or "executive"),
        "window_hours": max(1, min(168, int(row.get("window_hours") or 24))),
        "feed_sources": str(row.get("feed_sources") or "both"),
        "exclude_filtered": bool(row.get("exclude_filtered", 1)),
        "max_posts": max(5, min(MAX_DIGEST_POSTS_CAP, int(row.get("max_posts") or DEFAULT_DIGEST_MAX_POSTS))),
        "reasoning_effort": normalize_reasoning_effort(row.get("reasoning_effort"), allow_inherit=True) or "inherit",
        "sort_order": int(row.get("sort_order") or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _normalize_profile_fields(
    *,
    name: str | None = None,
    custom_instructions: str | None = None,
    style: str | None = None,
    window_hours: int | None = None,
    feed_sources: str | None = None,
    exclude_filtered: bool | None = None,
    max_posts: int | None = None,
    reasoning_effort: str | None = None,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base = fallback or {
        "name": DEFAULT_DIGEST_PROFILE_NAME,
        "custom_instructions": DEFAULT_DIGEST_INSTRUCTIONS,
        "style": "executive",
        "window_hours": 24,
        "feed_sources": "both",
        "exclude_filtered": True,
        "max_posts": DEFAULT_DIGEST_MAX_POSTS,
        "reasoning_effort": "inherit",
    }
    clean_name = (str(name).strip() if name is not None else str(base["name"])).strip() or DEFAULT_DIGEST_PROFILE_NAME
    clean_name = clean_name[:80]

    clean_instr = (
        str(custom_instructions).strip()
        if custom_instructions is not None
        else str(base["custom_instructions"])
    )
    if not clean_instr:
        clean_instr = DEFAULT_DIGEST_INSTRUCTIONS
    clean_instr = clean_instr[:2000]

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

    return {
        "name": clean_name,
        "custom_instructions": clean_instr,
        "style": clean_style,
        "window_hours": clean_hours,
        "feed_sources": clean_feeds,
        "exclude_filtered": clean_excl,
        "max_posts": clean_max,
        "reasoning_effort": clean_effort,
    }


def list_digest_profiles(db: Database, user_id: str) -> list[dict[str, Any]]:
    """List a user's named Digest profiles, auto-seeding the default profile if none exist yet."""
    rows = db.fetch_all(
        "SELECT * FROM digest_profiles WHERE user_id = ? ORDER BY sort_order ASC, created_at ASC",
        (user_id,),
    )
    if rows:
        return [_profile_row_to_dict(r) for r in rows]

    # Auto-seed a default profile (migrating legacy user_digest_settings if present)
    legacy = db.fetch_one("SELECT * FROM user_digest_settings WHERE user_id = ?", (user_id,))
    fields = _normalize_profile_fields(
        name=DEFAULT_DIGEST_PROFILE_NAME,
        custom_instructions=legacy.get("custom_instructions") if legacy else DEFAULT_DIGEST_INSTRUCTIONS,
        style=legacy.get("style") if legacy else "executive",
        window_hours=legacy.get("window_hours") if legacy else 24,
        feed_sources=legacy.get("feed_sources") if legacy else "both",
        exclude_filtered=bool(legacy.get("exclude_filtered", 1)) if legacy else True,
        max_posts=legacy.get("max_posts") if legacy else DEFAULT_DIGEST_MAX_POSTS,
    )
    profile_id = str(uuid.uuid4())
    now = utc_now_iso()
    with db.write() as conn:
        # Re-check inside write lock to avoid duplicate seeding under concurrent requests
        existing = conn.execute(
            "SELECT * FROM digest_profiles WHERE user_id = ? ORDER BY sort_order ASC, created_at ASC",
            (user_id,),
        ).fetchall()
        if existing:
            return [_profile_row_to_dict(dict(r)) for r in existing]
        conn.execute(
            """
            INSERT INTO digest_profiles (
                id, user_id, name, custom_instructions, style, window_hours,
                feed_sources, exclude_filtered, max_posts, reasoning_effort, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                profile_id,
                user_id,
                fields["name"],
                fields["custom_instructions"],
                fields["style"],
                fields["window_hours"],
                fields["feed_sources"],
                1 if fields["exclude_filtered"] else 0,
                fields["max_posts"],
                fields["reasoning_effort"],
                now,
                now,
            ),
        )
    created = get_digest_profile(db, user_id, profile_id)
    assert created is not None
    return [created]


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
    custom_instructions: str = "",
    style: str = "executive",
    window_hours: int = 24,
    feed_sources: str = "both",
    exclude_filtered: bool = True,
    max_posts: int = DEFAULT_DIGEST_MAX_POSTS,
    reasoning_effort: str = "inherit",
) -> dict[str, Any]:
    # Ensure default profile is seeded before adding additional custom profiles
    existing = list_digest_profiles(db, user_id)
    next_order = max((p["sort_order"] for p in existing), default=-1) + 1
    fields = _normalize_profile_fields(
        name=name,
        custom_instructions=custom_instructions or DEFAULT_DIGEST_INSTRUCTIONS,
        style=style,
        window_hours=window_hours,
        feed_sources=feed_sources,
        exclude_filtered=exclude_filtered,
        max_posts=max_posts,
        reasoning_effort=reasoning_effort,
    )
    profile_id = str(uuid.uuid4())
    now = utc_now_iso()
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO digest_profiles (
                id, user_id, name, custom_instructions, style, window_hours,
                feed_sources, exclude_filtered, max_posts, reasoning_effort, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile_id,
                user_id,
                fields["name"],
                fields["custom_instructions"],
                fields["style"],
                fields["window_hours"],
                fields["feed_sources"],
                1 if fields["exclude_filtered"] else 0,
                fields["max_posts"],
                fields["reasoning_effort"],
                next_order,
                now,
                now,
            ),
        )
    created = get_digest_profile(db, user_id, profile_id)
    assert created is not None
    return created


def update_digest_profile(
    db: Database,
    user_id: str,
    profile_id: str,
    updates: dict[str, Any],
) -> dict[str, Any] | None:
    existing = get_digest_profile(db, user_id, profile_id)
    if not existing:
        return None
    fields = _normalize_profile_fields(
        name=updates.get("name"),
        custom_instructions=updates.get("custom_instructions"),
        style=updates.get("style"),
        window_hours=updates.get("window_hours"),
        feed_sources=updates.get("feed_sources"),
        exclude_filtered=updates.get("exclude_filtered"),
        max_posts=updates.get("max_posts"),
        reasoning_effort=updates.get("reasoning_effort"),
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
            SET name = ?, custom_instructions = ?, style = ?, window_hours = ?,
                feed_sources = ?, exclude_filtered = ?, max_posts = ?, reasoning_effort = ?,
                sort_order = ?, updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                fields["name"],
                fields["custom_instructions"],
                fields["style"],
                fields["window_hours"],
                fields["feed_sources"],
                1 if fields["exclude_filtered"] else 0,
                fields["max_posts"],
                fields["reasoning_effort"],
                sort_order,
                now,
                profile_id,
                user_id,
            ),
        )
    return get_digest_profile(db, user_id, profile_id)


def delete_digest_profile(db: Database, user_id: str, profile_id: str) -> tuple[bool, str | None]:
    """Delete a digest profile. Returns (deleted, error_reason)."""
    profiles = list_digest_profiles(db, user_id)
    if not any(p["id"] == profile_id for p in profiles):
        return False, "not_found"
    if len(profiles) <= 1:
        return False, "last_profile"
    with db.write() as conn:
        cur = conn.execute(
            "DELETE FROM digest_profiles WHERE id = ? AND user_id = ?",
            (profile_id, user_id),
        )
        return (cur.rowcount > 0), None


def get_user_digest_settings(db: Database, user_id: str) -> dict[str, Any]:
    """Return the primary digest profile settings (backward-compatible helper)."""
    primary = list_digest_profiles(db, user_id)[0]
    return {
        "profile_id": primary["id"],
        "name": primary["name"],
        "custom_instructions": primary["custom_instructions"],
        "style": primary["style"],
        "window_hours": primary["window_hours"],
        "feed_sources": primary["feed_sources"],
        "exclude_filtered": primary["exclude_filtered"],
        "max_posts": primary["max_posts"],
        "reasoning_effort": primary["reasoning_effort"],
        "updated_at": primary["updated_at"],
    }


def save_user_digest_settings(
    db: Database,
    user_id: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Update the primary digest profile (backward-compatible helper)."""
    primary = list_digest_profiles(db, user_id)[0]
    updated = update_digest_profile(db, user_id, primary["id"], updates)
    assert updated is not None
    return {
        "profile_id": updated["id"],
        "name": updated["name"],
        "custom_instructions": updated["custom_instructions"],
        "style": updated["style"],
        "window_hours": updated["window_hours"],
        "feed_sources": updated["feed_sources"],
        "exclude_filtered": updated["exclude_filtered"],
        "max_posts": updated["max_posts"],
        "reasoning_effort": updated["reasoning_effort"],
        "updated_at": updated["updated_at"],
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
    # Selecting a personal reasoning_effort is safe because it never redirects the key; when set to
    # "default", inherit the household default reasoning level.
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


def _digest_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    supporting: list[dict[str, Any]] = []
    try:
        parsed = json.loads(row.get("supporting_tweets_json") or "[]")
        if isinstance(parsed, list):
            supporting = parsed
    except json.JSONDecodeError:
        pass
    return {
        "id": row["id"],
        "profile_id": row.get("profile_id"),
        "profile_name": row.get("profile_name") or DEFAULT_DIGEST_PROFILE_NAME,
        "provider": row["provider"],
        "model": row["model"],
        "reasoning_effort": normalize_reasoning_effort(row.get("reasoning_effort")) or "default",
        "prompt_summary": row["prompt_summary"],
        "markdown": row["markdown"],
        "post_count": int(row.get("post_count") or 0),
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
) -> dict[str, Any]:
    """Select bounded top high-signal non-filtered posts for a Digest profile, call the BYO LLM, and store history."""
    eff = resolve_digest_llm_config(settings, db, crypto, user)
    if not eff["provider"] or not eff["api_key"]:
        raise DigestLLMError(
            "No AI Digest LLM API key is configured yet. Add an OpenAI-compatible, DeepSeek, Anthropic, or Gemini key in Settings.",
            status_code=400,
        )

    if profile_id:
        profile = get_digest_profile(db, user["id"], profile_id)
        if not profile:
            raise DigestLLMError("Digest profile not found.", status_code=404)
    else:
        profile = list_digest_profiles(db, user["id"])[0]

    prefs = dict(profile)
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
    selected_feeds = (
        ["for-you", "following"]
        if feed_sources == "both"
        else [feed_sources]
        if feed_sources in {"for-you", "following"}
        else ["for-you", "following"]
    )
    exclude_filtered = bool(prefs["exclude_filtered"])
    max_posts = max(5, min(MAX_DIGEST_POSTS_CAP, int(prefs["max_posts"])))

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
    cutoff = now_dt - timedelta(hours=window_hours)
    raw_tweets: list[dict[str, Any]] = []
    ts_by_id: dict[str, datetime] = {}
    for row in rows:
        try:
            tweet = json.loads(row["data_json"])
        except json.JSONDecodeError:
            continue
        ts = _parse_iso(tweet.get("createdAtISO") or "") or _parse_iso(row.get("latest_fetched_at") or "")
        if ts and ts < cutoff:
            continue
        raw_tweets.append(tweet)
        if ts:
            ts_by_id[tweet["id"]] = ts

    user_filters = filter_engine.list_user_filters(user["id"])
    active_filters = [f for f in user_filters if f["enabled"]]
    enriched = filter_engine.attach_scores_to_tweets(user, raw_tweets, user_filters)

    candidates: list[tuple[float, dict[str, Any]]] = []
    for tweet in enriched:
        if exclude_filtered and _is_tweet_filtered_for_user(tweet, active_filters):
            continue
        scores = tweet.get("scores") or {}
        signal_raw = scores.get("signal")
        sig_norm = float(scores.get("signal_normalized") or (float(signal_raw) / 3.0 if signal_raw is not None else 0.45))
        topic = scores.get("topic")
        topic_bonus = 0.12 if topic in DIGEST_TOPICS else 0.0
        eng = _engagement_score(tweet.get("metrics") or {})
        ts = ts_by_id.get(tweet["id"])
        age_hours = max(0.0, (now_dt - ts).total_seconds() / 3600.0) if ts else float(window_hours)
        recency = max(0.0, 1.0 - (age_hours / max(1.0, float(window_hours))))
        rank = 0.55 * sig_norm + 0.25 * eng + 0.15 * recency + topic_bonus
        candidates.append((rank, tweet))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    selected = [tw for _, tw in candidates[:max_posts]]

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
        scores = tw.get("scores") or {}
        handle = str(author.get("screenName") or "")
        name = str(author.get("name") or handle)
        text_clean = _truncate_digest_text(tw.get("text"), MAX_DIGEST_TWEET_CHARS)
        quoted = tw.get("quotedTweet")
        quoted_line = ""
        if isinstance(quoted, dict) and quoted.get("text"):
            q_handle = str((quoted.get("author") or {}).get("screenName") or "")
            q_text = _truncate_digest_text(quoted.get("text"), MAX_DIGEST_QUOTED_CHARS)
            quoted_line = f' | Quoting @{q_handle}: "{q_text}"'
        topic_tag = scores.get("topic") or "general"
        sig_str = f"{float(scores['signal']):.1f}/3" if scores.get("signal") is not None else "n/a"
        post_lines.append(
            f"[{idx}] @{handle} ({name}) | topic={topic_tag} | signal={sig_str} | "
            f"likes={int(metrics.get('likes') or 0)} rts={int(metrics.get('retweets') or 0)}: "
            f"{text_clean}{quoted_line}"
        )
        supporting_tweets.append(
            {
                "index": idx,
                "id": tw["id"],
                "author_name": name,
                "author_handle": handle,
                "text": text_clean,
                "created_at_iso": str(tw.get("createdAtISO") or ""),
                "topic": scores.get("topic"),
                "signal": scores.get("signal"),
                "likes": int(metrics.get("likes") or 0),
                "retweets": int(metrics.get("retweets") or 0),
                "views": int(metrics.get("views") or 0),
            }
        )

    system_prompt = (
        "You are an expert editorial briefing assistant for Clean-X. "
        "Synthesize curated X/Twitter posts into a high-signal Markdown briefing tailored strictly to the user's focus instructions. "
        "Rules:\n"
        "- Group developments by theme or topic—do NOT list accounts one by one.\n"
        "- Highlight stories where multiple independent accounts converge or where a primary source shares concrete news/data.\n"
        "- Cite supporting posts inline using bracketed numbers like [1], [2] matching the numbered posts provided.\n"
        "- Stay strictly grounded in the provided posts; never invent facts, links, or citations.\n"
        "- Output clean Markdown only (headings, bold, bullets, inline citations). Do NOT output raw HTML tags.\n"
        f"- Style requirement ({style}): {STYLE_GUIDANCE[style]}"
    )

    themes_hint = f"\nConverging themes detected across multiple accounts: {', '.join(converging)}\n" if converging else ""
    user_prompt = (
        f"User focus instructions:\n{custom_instructions}\n\n"
        f"Time window: last {window_hours} hours | Feeds: {', '.join(selected_feeds)} | Posts supplied: {len(selected)}"
        f"{themes_hint}\n"
        "Posts:\n"
        + "\n".join(post_lines)
    )

    profile_reasoning = normalize_reasoning_effort(prefs.get("reasoning_effort"), allow_inherit=True) or "inherit"
    resolved_reasoning = eff["reasoning_effort"] if profile_reasoning == "inherit" else profile_reasoning

    max_tokens = 900 if style == "brief" else (1600 if style == "executive" else 2400)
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
    now = utc_now_iso()
    prompt_summary = (
        f"{profile['name']} · {style.title()} · {window_hours}h · {feed_sources} · "
        f"{_truncate_digest_text(custom_instructions, 100)}"
    )

    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO user_digests (
                id, user_id, profile_id, profile_name, provider, model, reasoning_effort,
                prompt_summary, markdown, post_count, supporting_tweets_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                digest_id,
                user["id"],
                profile["id"],
                profile["name"],
                llm_res.provider,
                llm_res.model,
                llm_res.reasoning_effort,
                prompt_summary,
                llm_res.markdown,
                len(supporting_tweets),
                json.dumps(supporting_tweets, ensure_ascii=False),
                now,
            ),
        )

    row = db.fetch_one("SELECT * FROM user_digests WHERE id = ?", (digest_id,))
    assert row is not None
    return _digest_row_to_dict(row)
