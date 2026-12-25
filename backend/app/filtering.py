"""TypeSafe Jev custom filtering engine, starter presets, Vision batching, shared cache, and live backfill."""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .crypto import CryptoManager
from .db import Database, utc_now_iso
from .events import EventBus
from .jev_client import JevAPIError, JevClient, build_tweet_state
from .media_utils import MEDIA_FETCH_TIMEOUT_SECONDS, fetch_and_prepare_tweet_images, tweet_has_media

logger = logging.getLogger(__name__)

# Strict cost & batching guardrails for background backfill
MAX_BACKFILL_TEXT_TWEETS = 50
MAX_BACKFILL_VISION_TWEETS = 25
MAX_DIGEST_BACKFILL_TWEETS = 60

# Standardized default Jev Noul probability threshold for pure On/Off filtering
DEFAULT_THRESHOLD = 0.65
# Jev Noul probability threshold for matching a post to a Digest profile
DIGEST_MATCH_THRESHOLD = 0.60

# Color palette for quick-created custom filters
FILTER_COLORS = [
    "#ef4444",  # red
    "#f97316",  # orange
    "#eab308",  # amber
    "#a855f7",  # purple
    "#ec4899",  # pink
    "#06b6d4",  # cyan
    "#10b981",  # emerald
    "#6366f1",  # indigo
]

# 1-Click Starter Preset Library (8 presets)
STARTER_PRESETS: list[dict[str, Any]] = [
    {
        "preset_key": "rage_bait",
        "name": "Rage Bait & Outrage",
        "category": "Mood & Signal",
        "description": "Posts engineered to provoke anger, tribal dunking, bad-faith gotchas, or engagement-farming controversy.",
        "prompt": (
            "Is this post rage bait, outrage farming, tribal dunking, a bad-faith gotcha, "
            "or inflammatory engagement bait primarily designed to provoke anger or arguments?"
        ),
        "examples": [
            "Can you believe these idiots actually think X? Wake up people!",
            "Name a more overrated group than X, I'll wait.",
            "Out-of-context screenshot paired with mocking outrage to farm replies",
        ],
        "exclusions": [
            "Calm, fact-based reporting or constructive criticism of a policy, product, or paper",
            "Genuine technical disagreement backed by concrete evidence or benchmarks",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#ef4444",
        "include_media": False,
    },
    {
        "preset_key": "doom_gloom",
        "name": "Doom & Gloom",
        "category": "Mood & Signal",
        "description": "Defeatist, apocalyptic, hyper-cynical, or relentlessly bleak takes focused on despair and anxiety.",
        "prompt": (
            "Is this post defeatist, apocalyptic, hyper-cynical doom-and-gloom commentary "
            "that amplifies despair, helplessness, or anxiety rather than sharing concrete facts?"
        ),
        "examples": [
            "Everything is collapsing and there is no hope left for any of us.",
            "We are completely cooked, society is over, nothing will ever get better.",
        ],
        "exclusions": [
            "Objective reporting of negative earnings, market moves, security incidents, or research risks",
            "Practical risk analysis with concrete numbers or mitigations",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#64748b",
        "include_media": False,
    },
    {
        "preset_key": "ai_slop",
        "name": "AI-Generated Slop",
        "category": "Quality",
        "description": "Synthetic LLM-written threads, robotic engagement bait, generic listicles, or obvious AI fluff.",
        "prompt": (
            "Does this post read like generic AI-generated slop, a robotic LLM-written listicle/thread, "
            "or low-effort synthetic engagement filler with clichéd hooks and hollow takeaways?"
        ),
        "examples": [
            "I spent 100 hours studying X so you don't have to. Here are 10 game-changing lessons 🧵👇",
            "Over-formatted emoji bullets full of generic platitudes and 'In today's fast-paced world' phrasing",
        ],
        "exclusions": [
            "Genuine posts ABOUT AI research, models, tools, benchmarks, or engineering by a real human",
            "Detailed primary-source technical threads with real code, metrics, or original insight",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#a855f7",
        "include_media": False,
    },
    {
        "preset_key": "superhero_mcu",
        "name": "Superhero / MCU / DC",
        "category": "Topics",
        "description": "Marvel, DC, Avengers, Spider-Man, Batman, comic lore, superhero casting, trailers, and box office.",
        "prompt": (
            "Is this post (or its quoted tweet) about superhero movies, superhero TV shows, comic book lore, "
            "Marvel/MCU, DC/DCU, Avengers, Spider-Man, Batman, Superman, X-Men, or superhero casting/trailers/box office?"
        ),
        "examples": [
            "New #AvengersDoomsday teaser trailer breakdown and rumors",
            "Quote-tweeting a Batman casting leak or Marvel Phase 6 box office debate",
        ],
        "exclusions": [
            "Non-superhero cinema, general software/tech metaphors that merely use a word like 'superpower'",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#f97316",
        "include_media": False,
    },
    {
        "preset_key": "india_posts",
        "name": "Posts from India",
        "category": "Regional",
        "description": (
            "Posts about India OR from accounts whose username, display name, regional phrasing, "
            "script, or context indicates Indian origin."
        ),
        "prompt": (
            "Is this post either primarily about India (Indian news, politics, cricket/IPL, Bollywood, "
            "Indian cities, rupees, or Indian domestic topics) OR posted by an account whose "
            "`author.handle`, `author.name`, regional phrasing, Indian script (e.g. Devanagari, Tamil, "
            "Telugu, or Hinglish), or context indicates Indian origin?"
        ),
        "examples": [
            "Indian parliamentary politics, state elections, IPL cricket match threads, Bollywood box office, or Indian city/rupee updates",
            "Posts from accounts whose username (`author.handle`, e.g. @TweetsOfSumit, @Rohan_IND) or display name (`author.name`) and regional phrasing indicate Indian origin",
            "Quote-tweets amplifying Indian domestic news, memes, Hinglish commentary, or regional Indian accounts",
        ],
        "exclusions": [
            "Unrelated global tech, science, or international markets posts from non-Indian accounts that merely mention India in passing as part of global geography or supply chains",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#eab308",
        "include_media": False,
    },
    {
        "preset_key": "spanish_semantic",
        "name": "Spanish / Spanglish",
        "category": "Regional",
        "description": "Semantic catch for Spanish or Spanglish posts even when X mislabels the language field.",
        "prompt": (
            "Is the primary language of `tweet.text` (or `quoted_tweet.text`) Spanish or heavy Spanglish, "
            "even if `tweet.lang` is missing or mislabeled?"
        ),
        "examples": [
            "No puedo creer lo que pasó hoy en el partido",
            "Literalmente bro esto está increíble, vamos con todo",
        ],
        "exclusions": [
            "English posts that contain a single common loanword or proper noun",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#06b6d4",
        "include_media": False,
    },
    {
        "preset_key": "partisan_politics",
        "name": "Partisan Politics",
        "category": "Topics",
        "description": "Partisan punditry, election drama, political tribalism, and culture-war discourse.",
        "prompt": (
            "Is this post primarily partisan political commentary, election drama, party-line punditry, "
            "or culture-war arguing?"
        ),
        "examples": [
            "Cable-news partisan attacks, politician dunking, election polling flame wars, culture-war debates",
        ],
        "exclusions": [
            "Neutral reporting on technology regulation, semiconductor export controls, or central-bank macro policy affecting markets",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#ec4899",
        "include_media": False,
    },
    {
        "preset_key": "crypto_shilling",
        "name": "Crypto & Memecoins",
        "category": "Topics",
        "description": "Token hype, memecoin pumps, airdrop farming, and speculative crypto shilling.",
        "prompt": (
            "Is this post promoting a cryptocurrency token, memecoin pump, NFT drop, airdrop farm, "
            "or speculative crypto price hype/shilling?"
        ),
        "examples": [
            "$PEPE to 100x this week, drop your wallet below for airdrop!",
            "Contract address hype, 'gm fam buy this coin before it moons'",
        ],
        "exclusions": [
            "Technical cryptography, zero-knowledge proof research, or sober macroeconomic/ETF coverage",
        ],
        "threshold": DEFAULT_THRESHOLD,
        "color": "#10b981",
        "include_media": False,
    },
]

PRESET_BY_KEY = {p["preset_key"]: p for p in STARTER_PRESETS}


# Shared topic-agnostic informational signal question (bundled ONLY when user has >=1 enabled digest profile!)
DIGEST_SIGNAL_QUESTION: dict[str, Any] = {
    "type": "score",
    "instructions": (
        "Rate the informational substance and newsworthiness of this post "
        "(`tweet.text`, `author`, `quoted_tweet`) for a curated news briefing."
    ),
    "criteria": [
        "Noise, meme, joke, banter, self-promo, outrage, or vague reaction",
        "Mild opinion or brief reaction without concrete facts or data",
        "Substantive insight, useful analysis, concrete data/link, or notable update",
        "Major launch, breaking news, significant research, earnings/policy shift, or authoritative primary announcement",
    ],
}

# Read-only fallback hashes so signal scores cached prior to Digest v2 stay 100% warm
_LEGACY_DIGEST_SIGNAL_HASHES: tuple[str, ...] = (
    "digest_signal_117811cdb1ab4136",
    "digest_signal_fe475cbf2c7e2fac",
)

# Progressive SSE batching thresholds
SSE_SCORE_BATCH_SIZE = 4
SSE_SCORE_FLUSH_INTERVAL_SECONDS = 0.30


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_question_hash(question: dict[str, Any], *, include_media: bool = False) -> str:
    if include_media:
        payload: dict[str, Any] = {
            "state_schema": "v1_media",
            "include_media": True,
            "question": question,
        }
    else:
        payload = {"state_schema": "v1", "question": question}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:32]


DIGEST_SIGNAL_HASH = f"digest_signal_{compute_question_hash(DIGEST_SIGNAL_QUESTION)[:16]}"


def normalize_digest_topic_rule(topic_rule: str | None) -> str:
    """Normalize a digest profile topic_rule so identical rules share the exact same Jev cache key."""
    return re.sub(r"\s+", " ", str(topic_rule or "").strip())


def build_digest_noul_question(topic_rule: str) -> dict[str, Any]:
    """Build a lightweight TypeSafe v1 Noul question for sorting posts into a Digest profile."""
    clean_topic = normalize_digest_topic_rule(topic_rule)
    return {
        "type": "noul",
        "instructions": (
            f"Does this post (including `quoted_tweet`) contain substantive news, insights, "
            f"or noteworthy developments matching this digest topic: {clean_topic}?"
        ),
        "criteria": {
            "true": "Concrete news, announcements, analysis, data, or noteworthy developments clearly relevant to the topic",
            "false": "Off-topic posts, pure banter, memes, vague reactions, or low-value filler",
        },
    }


def compute_digest_rule_hash(topic_rule: str) -> str:
    """Compute a deterministic SHA-256 cache hash for a normalized digest topic_rule Noul."""
    clean_topic = normalize_digest_topic_rule(topic_rule)
    if not clean_topic:
        return ""
    q = build_digest_noul_question(clean_topic)
    return f"digest_noul_{compute_question_hash(q, include_media=False)}"


def build_noul_question(
    *,
    prompt: str,
    examples: list[str] | None = None,
    exclusions: list[str] | None = None,
    include_media: bool = False,
) -> dict[str, Any]:
    """Build a well-structured TypeSafe v1 Noul question from a user's custom rule.

    Explicitly directs Jev to inspect `author.name`, `author.handle`, `tweet.text`,
    `tweet.lang`, and `quoted_tweet` (and attached `media` images when `include_media=True`).
    """
    clean_prompt = prompt.strip()
    clean_examples = [e.strip() for e in (examples or []) if e and e.strip()]
    clean_exclusions = [e.strip() for e in (exclusions or []) if e and e.strip()]

    if include_media:
        instructions = (
            f"{clean_prompt} "
            "Check `tweet.text`, `tweet.lang`, `quoted_tweet`, `author.name`, `author.handle`, "
            "and attached `media` images/text."
        )
    else:
        instructions = (
            f"{clean_prompt} "
            "Check `tweet.text`, `tweet.lang`, `quoted_tweet`, `author.name`, and `author.handle` "
            "(weigh author identity/origin when relevant)."
        )

    question: dict[str, Any] = {
        "type": "noul",
        "instructions": instructions,
    }
    criteria: dict[str, Any] = {}
    if clean_examples:
        criteria["true"] = {"examples": clean_examples}
    if clean_exclusions:
        criteria["false"] = {"exclusions": clean_exclusions}
    if criteria:
        question["criteria"] = criteria
    return question


def compute_filter_rule_hash(
    *,
    prompt: str,
    examples: list[str] | None = None,
    exclusions: list[str] | None = None,
    include_media: bool = False,
) -> str:
    q = build_noul_question(
        prompt=prompt,
        examples=examples,
        exclusions=exclusions,
        include_media=include_media,
    )
    return compute_question_hash(q, include_media=include_media)


def parse_quick_filter_text(raw_text: str) -> tuple[str, str]:
    """Convert natural quick-entry text like 'filter out all superhero posts' into (name, prompt)."""
    cleaned = raw_text.strip()
    stripped = re.sub(
        r"^(?:please\s+)?(?:filter\s+out|hide|block|remove|mute|no\s+more|exclude|skip)\s+(?:all\s+|any\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" .!?")
    subject = stripped or cleaned

    # Concise display label
    words = [w for w in re.split(r"\s+", subject) if w]
    short_label = " ".join(words[:4])
    if len(short_label) > 36:
        short_label = short_label[:33].rstrip() + "..."
    name = short_label[0].upper() + short_label[1:] if short_label else "Custom Filter"

    # Phrase as a crisp yes/no question so high probability == match to filter out
    if cleaned.endswith("?") and len(cleaned) >= 12:
        prompt = cleaned
    else:
        prompt = f"Does this post (considering its content, author username/name, and context) match: {subject}?"
    return name, prompt


def _json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        v = json.loads(raw)
        if isinstance(v, list):
            return [str(x) for x in v]
    except json.JSONDecodeError:
        pass
    return []


def filter_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "preset_key": row.get("preset_key"),
        "name": row["name"],
        "prompt": row["prompt"],
        "examples": _json_list(row.get("examples_json")),
        "exclusions": _json_list(row.get("exclusions_json")),
        "threshold": float(row.get("threshold", DEFAULT_THRESHOLD)),
        "color": row.get("color") or "#ef4444",
        "enabled": bool(row.get("enabled", 1)),
        "include_media": bool(row.get("include_media", 0)),
        "rule_hash": row["rule_hash"],
        "sort_order": int(row.get("sort_order") or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def evaluate_local_filters(tweet: dict[str, Any], user: dict[str, Any]) -> list[dict[str, str]]:
    """Evaluate zero-cost local fast filters (promoted, lang, muted handles, muted keywords)."""
    reasons: list[dict[str, str]] = []

    if bool(user.get("filter_promoted", 1)) and bool(tweet.get("isPromoted", False)):
        reasons.append({"kind": "promoted", "label": "Promoted", "color": "#64748b"})

    excluded_langs = {x.strip().lower() for x in _json_list(user.get("excluded_langs_json")) if x.strip()}
    tweet_lang = str(tweet.get("lang") or "").strip().lower()
    if tweet_lang and tweet_lang in excluded_langs:
        reasons.append({"kind": "lang", "label": f"Lang: {tweet_lang}", "color": "#06b6d4"})

    muted_handles = {x.strip().lstrip("@").lower() for x in _json_list(user.get("muted_handles_json")) if x.strip()}
    if muted_handles:
        author_handle = str((tweet.get("author") or {}).get("screenName") or "").lstrip("@").lower()
        retweeted_by = str(tweet.get("retweetedBy") or "").lstrip("@").lower()
        quoted_handle = str(((tweet.get("quotedTweet") or {}).get("author") or {}).get("screenName") or "").lstrip("@").lower()
        matched_handle = next(
            (h for h in (author_handle, retweeted_by, quoted_handle) if h and h in muted_handles),
            None,
        )
        if matched_handle:
            reasons.append({"kind": "muted_handle", "label": f"Muted @{matched_handle}", "color": "#71717a"})

    muted_keywords = [x.strip().lower() for x in _json_list(user.get("muted_keywords_json")) if x.strip()]
    if muted_keywords:
        combined_text = html.unescape(
            str(tweet.get("text") or "")
            + "\n"
            + str((tweet.get("quotedTweet") or {}).get("text") or "")
        ).lower()
        for kw in muted_keywords:
            if kw in combined_text:
                reasons.append({"kind": "muted_keyword", "label": f'Keyword: "{kw}"', "color": "#71717a"})
                break

    return reasons


def compute_tweet_matches(
    enriched_tweet: dict[str, Any],
    active_filters: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compute server-side filter match reasons (local + Jev rules at DEFAULT_THRESHOLD) for an enriched tweet."""
    matches: list[dict[str, Any]] = []
    for lr in enriched_tweet.get("local_reasons") or []:
        matches.append(
            {
                "source": "local",
                "kind": lr.get("kind"),
                "label": lr.get("label"),
                "color": lr.get("color", "#71717a"),
            }
        )

    scores = enriched_tweet.get("scores") or {}
    filter_probs = scores.get("filters") or {}
    hash_probs = scores.get("rule_hashes") or {}
    for flt in active_filters:
        if not flt.get("enabled", True):
            continue
        prob = filter_probs.get(flt["id"])
        if prob is None:
            prob = hash_probs.get(flt["rule_hash"])
        if prob is not None and float(prob) >= DEFAULT_THRESHOLD:
            matches.append(
                {
                    "source": "jev",
                    "filterId": flt["id"],
                    "label": flt["name"],
                    "color": flt.get("color") or "#ef4444",
                    "probability": round(float(prob), 4),
                    "threshold": DEFAULT_THRESHOLD,
                }
            )
    matches.sort(key=lambda m: float(m.get("probability", 1.0)), reverse=True)
    return matches


@dataclass
class ScoringSummary:
    total_tweets: int = 0
    scored_via_api: int = 0
    vision_calls: int = 0
    vision_fallbacks: int = 0
    cache_hits: int = 0
    skipped_local: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    resolved_model: str | None = None
    jev_configured: bool = True


class FilterEngine:
    """Manages user filters, shared household score cache, batched Jev scoring (text + Vision), and live backfill."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        crypto: CryptoManager,
        jev_client: JevClient,
        events: EventBus,
        *,
        media_http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.crypto = crypto
        self.jev_client = jev_client
        self.events = events
        self.media_http_client = media_http_client
        self._owned_media_client: httpx.AsyncClient | None = None
        self._active_jobs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}

    def _get_media_http_client(self) -> httpx.AsyncClient:
        if self.media_http_client is not None:
            return self.media_http_client
        if self._owned_media_client is None or self._owned_media_client.is_closed:
            self._owned_media_client = httpx.AsyncClient(
                timeout=MEDIA_FETCH_TIMEOUT_SECONDS,
                follow_redirects=False,
                headers={"User-Agent": "Clean-X/0.1 (Jev-Vision-Fetcher)"},
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
        return self._owned_media_client

    async def aclose(self) -> None:
        if self._owned_media_client is not None and not self._owned_media_client.is_closed:
            await self._owned_media_client.aclose()
        self._owned_media_client = None

    def _prune_finished_jobs(self, *, max_keep: int = 50, max_age_seconds: int = 3600) -> None:
        """Evict old finished jobs so `_active_jobs` never grows unboundedly."""
        cutoff = (
            (datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds))
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )
        finished: list[tuple[str, str]] = []
        for jid, info in list(self._active_jobs.items()):
            if info.get("status") == "running":
                continue
            ts = str(info.get("finished_at") or info.get("started_at") or "")
            if ts and ts < cutoff:
                self._active_jobs.pop(jid, None)
            else:
                finished.append((jid, ts))
        if len(finished) > max_keep:
            finished.sort(key=lambda pair: pair[1], reverse=True)
            for jid, _ in finished[max_keep:]:
                self._active_jobs.pop(jid, None)

    def resolve_jev_config(self, user: dict[str, Any]) -> tuple[str, str]:
        """Resolve effective (api_key, model) with per-user override -> admin DB -> env fallback."""
        api_key = ""
        if user.get("typesafe_api_key_enc"):
            try:
                api_key = self.crypto.decrypt_str(user["typesafe_api_key_enc"])
            except Exception:
                api_key = ""

        if not api_key:
            global_enc = self.db.get_setting("typesafe_api_key_enc")
            if global_enc:
                try:
                    api_key = self.crypto.decrypt_str(global_enc)
                except Exception:
                    api_key = ""

        if not api_key:
            api_key = self.settings.typesafe_api_key

        model = (
            (user.get("typesafe_model") or "").strip()
            or (self.db.get_setting("typesafe_model") or "").strip()
            or self.settings.typesafe_model
            or "jev-latest"
        )
        return api_key, model

    def list_user_filters(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT * FROM user_filters WHERE user_id = ? ORDER BY sort_order ASC, created_at ASC",
            (user_id,),
        )
        return [filter_row_to_dict(r) for r in rows]

    def list_user_digest_profiles_for_scoring(
        self,
        user_id: str,
        *,
        enabled_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Return lightweight digest profile descriptors needed for Jev Noul scoring & score attachment."""
        where = "WHERE user_id = ? AND enabled = 1" if enabled_only else "WHERE user_id = ?"
        rows = self.db.fetch_all(
            f"SELECT id, name, topic_rule, custom_instructions, digest_rule_hash, enabled, exclude_filtered "
            f"FROM digest_profiles {where} ORDER BY sort_order ASC, created_at ASC",
            (user_id,),
        )
        profiles: list[dict[str, Any]] = []
        for row in rows:
            topic_rule = normalize_digest_topic_rule(
                row.get("topic_rule") or row.get("custom_instructions") or row.get("name")
            )
            drh = (str(row.get("digest_rule_hash") or "").strip()) or compute_digest_rule_hash(topic_rule)
            profiles.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "topic_rule": topic_rule,
                    "digest_rule_hash": drh,
                    "enabled": bool(row.get("enabled", 1)),
                    "exclude_filtered": bool(row.get("exclude_filtered", 1)),
                }
            )
        return profiles

    def get_user_filter(self, user_id: str, filter_id: str) -> dict[str, Any] | None:
        row = self.db.fetch_one(
            "SELECT * FROM user_filters WHERE id = ? AND user_id = ?",
            (filter_id, user_id),
        )
        return filter_row_to_dict(row) if row else None

    def create_filter(
        self,
        user_id: str,
        *,
        name: str,
        prompt: str,
        examples: list[str] | None = None,
        exclusions: list[str] | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        color: str | None = None,
        enabled: bool = True,
        include_media: bool = False,
        preset_key: str | None = None,
    ) -> dict[str, Any]:
        filter_id = str(uuid.uuid4())
        now = utc_now_iso()
        existing_count_row = self.db.fetch_one(
            "SELECT COUNT(*) AS cnt FROM user_filters WHERE user_id = ?",
            (user_id,),
        )
        sort_order = int(existing_count_row["cnt"]) if existing_count_row else 0
        chosen_color = (color or "").strip() or FILTER_COLORS[sort_order % len(FILTER_COLORS)]
        rule_hash = compute_filter_rule_hash(
            prompt=prompt,
            examples=examples,
            exclusions=exclusions,
            include_media=bool(include_media),
        )

        with self.db.write() as conn:
            conn.execute(
                """
                INSERT INTO user_filters (
                    id, user_id, preset_key, name, prompt, examples_json, exclusions_json,
                    threshold, color, enabled, include_media, rule_hash, sort_order, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    filter_id,
                    user_id,
                    preset_key,
                    name.strip(),
                    prompt.strip(),
                    json.dumps(examples or [], ensure_ascii=False),
                    json.dumps(exclusions or [], ensure_ascii=False),
                    round(float(threshold), 2),
                    chosen_color,
                    1 if enabled else 0,
                    1 if include_media else 0,
                    rule_hash,
                    sort_order,
                    now,
                    now,
                ),
            )
        created = self.get_user_filter(user_id, filter_id)
        assert created is not None
        return created

    def update_filter(
        self,
        user_id: str,
        filter_id: str,
        updates: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, bool]:
        """Update a filter rule. Returns (updated_rule, rule_changed_needs_backfill)."""
        existing = self.get_user_filter(user_id, filter_id)
        if not existing:
            return None, False

        name = updates.get("name", existing["name"])
        prompt = updates.get("prompt", existing["prompt"])
        examples = updates.get("examples", existing["examples"])
        exclusions = updates.get("exclusions", existing["exclusions"])
        threshold = updates.get("threshold", existing["threshold"])
        color = updates.get("color", existing["color"])
        enabled = updates.get("enabled", existing["enabled"])
        include_media = bool(updates.get("include_media", existing["include_media"]))

        new_hash = compute_filter_rule_hash(
            prompt=prompt,
            examples=examples,
            exclusions=exclusions,
            include_media=include_media,
        )
        # Only mark rule_changed when prompt/examples/exclusions/include_media actually changed
        # (so moving only threshold/name/color on an older filter never triggers needless backfill)
        semantic_fields_changed = (
            str(prompt).strip() != existing["prompt"]
            or list(examples or []) != existing["examples"]
            or list(exclusions or []) != existing["exclusions"]
            or include_media != bool(existing["include_media"])
        )
        effective_hash = new_hash if semantic_fields_changed else existing["rule_hash"]
        rule_changed = semantic_fields_changed and (effective_hash != existing["rule_hash"])
        now = utc_now_iso()

        with self.db.write() as conn:
            conn.execute(
                """
                UPDATE user_filters
                SET name = ?, prompt = ?, examples_json = ?, exclusions_json = ?,
                    threshold = ?, color = ?, enabled = ?, include_media = ?, rule_hash = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    str(name).strip(),
                    str(prompt).strip(),
                    json.dumps(examples or [], ensure_ascii=False),
                    json.dumps(exclusions or [], ensure_ascii=False),
                    round(float(threshold), 2),
                    str(color).strip() or existing["color"],
                    1 if enabled else 0,
                    1 if include_media else 0,
                    effective_hash,
                    now,
                    filter_id,
                    user_id,
                ),
            )
        updated = self.get_user_filter(user_id, filter_id)
        return updated, rule_changed

    def delete_filter(self, user_id: str, filter_id: str) -> bool:
        with self.db.write() as conn:
            cur = conn.execute(
                "DELETE FROM user_filters WHERE id = ? AND user_id = ?",
                (filter_id, user_id),
            )
            return cur.rowcount > 0

    def copy_cached_scores_for_hash(
        self,
        tweet_ids: list[str],
        *,
        from_hash: str,
        to_hash: str,
        model: str,
    ) -> int:
        """Reuse cached text-only scores under a vision rule_hash for tweets that have no media."""
        if not tweet_ids or not from_hash or not to_hash or from_hash == to_hash:
            return 0
        unique_ids = list(dict.fromkeys(tweet_ids))
        ph = ",".join("?" for _ in unique_ids)
        rows = self.db.fetch_all(
            f"""
            SELECT * FROM jev_scores
            WHERE tweet_id IN ({ph})
              AND rule_hash = ?
              AND (requested_model = ? OR resolved_model = ?)
            """,
            (*unique_ids, from_hash, model, model),
        )
        if not rows:
            return 0
        copied = 0
        now = utc_now_iso()
        with self.db.write() as conn:
            for row in rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO jev_scores (
                        tweet_id, rule_hash, requested_model, resolved_model,
                        question_type, probability, score_value, choice_value,
                        confidence, raw_answer_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["tweet_id"],
                        to_hash,
                        row["requested_model"],
                        row["resolved_model"],
                        row["question_type"],
                        row["probability"],
                        row["score_value"],
                        row["choice_value"],
                        row["confidence"],
                        row["raw_answer_json"],
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    copied += 1
        return copied

    def lookup_cached_scores(
        self,
        tweet_ids: list[str],
        rule_hashes: list[str],
        model: str,
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Look up shared household cached scores across all requested tweets & rule hashes."""
        if not tweet_ids or not rule_hashes:
            return {}
        unique_tids = list(dict.fromkeys(tweet_ids))
        unique_hashes = list(dict.fromkeys(rule_hashes))

        tid_ph = ",".join("?" for _ in unique_tids)
        rh_ph = ",".join("?" for _ in unique_hashes)
        rows = self.db.fetch_all(
            f"""
            SELECT * FROM jev_scores
            WHERE tweet_id IN ({tid_ph})
              AND rule_hash IN ({rh_ph})
              AND (requested_model = ? OR resolved_model = ?)
            """,
            (*unique_tids, *unique_hashes, model, model),
        )
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            key = (row["tweet_id"], row["rule_hash"])
            # Prefer exact requested_model match if both exist
            if key not in result or row["requested_model"] == model:
                result[key] = row
        return result

    def _store_scores(
        self,
        *,
        tweet_id: str,
        requested_model: str,
        resolved_model: str,
        key_to_hash: dict[str, str],
        answers: dict[str, dict[str, Any]],
    ) -> None:
        now = utc_now_iso()
        with self.db.write() as conn:
            for q_key, ans in answers.items():
                rule_hash = key_to_hash.get(q_key)
                if not rule_hash or not isinstance(ans, dict):
                    continue
                q_type = str(ans.get("type") or "")
                prob: float | None = None
                score_val: float | None = None
                choice_val: str | None = None
                conf: float | None = None

                if q_type == "noul":
                    prob = float(ans.get("noul", 0.0))
                elif q_type == "choice":
                    choice_val = str(ans.get("choice") or "")
                    conf = float(ans.get("confidence", 0.0))
                    probs = ans.get("probabilities") or {}
                    if isinstance(probs, dict) and choice_val in probs:
                        prob = float(probs[choice_val])
                elif q_type == "score":
                    score_val = float(ans.get("score", 0.0))
                    conf = float(ans.get("confidence", 0.0))
                    legend = ans.get("legend") or {}
                    max_level = max(1, len(legend) - 1) if isinstance(legend, dict) and len(legend) > 1 else 3
                    prob = round(score_val / max_level, 4)

                conn.execute(
                    """
                    INSERT INTO jev_scores (
                        tweet_id, rule_hash, requested_model, resolved_model,
                        question_type, probability, score_value, choice_value,
                        confidence, raw_answer_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tweet_id, rule_hash, requested_model) DO UPDATE SET
                        resolved_model = excluded.resolved_model,
                        probability = excluded.probability,
                        score_value = excluded.score_value,
                        choice_value = excluded.choice_value,
                        confidence = excluded.confidence,
                        raw_answer_json = excluded.raw_answer_json,
                        created_at = excluded.created_at
                    """,
                    (
                        tweet_id,
                        rule_hash,
                        requested_model,
                        resolved_model,
                        q_type,
                        prob,
                        score_val,
                        choice_val,
                        conf,
                        json.dumps(ans, ensure_ascii=False),
                        now,
                    ),
                )

    def _log_usage(
        self,
        *,
        user_id: str,
        requested_model: str,
        resolved_model: str,
        input_tokens: int,
        output_tokens: int,
        questions_count: int,
        cache_hits: int,
        latency_ms: int,
        source: str,
    ) -> None:
        with self.db.write() as conn:
            conn.execute(
                """
                INSERT INTO jev_usage_log (
                    user_id, requested_model, resolved_model, input_tokens, output_tokens,
                    questions_count, cache_hits, latency_ms, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    requested_model,
                    resolved_model,
                    input_tokens,
                    output_tokens,
                    questions_count,
                    cache_hits,
                    latency_ms,
                    source,
                    utc_now_iso(),
                ),
            )

    def find_unscored_tweets(
        self,
        user: dict[str, Any],
        tweets: list[dict[str, Any]],
        *,
        filters_subset: list[dict[str, Any]] | None = None,
        skip_local_filtered: bool = True,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (tweets_missing_any_filter_score, total_cache_hits)."""
        if not tweets:
            return [], 0
        _, model = self.resolve_jev_config(user)
        active_filters = (
            filters_subset
            if filters_subset is not None
            else [f for f in self.list_user_filters(user["id"]) if f["enabled"]]
        )
        rule_hashes = list(dict.fromkeys(f["rule_hash"] for f in active_filters))
        if not rule_hashes:
            return [], 0
        cached = self.lookup_cached_scores([t["id"] for t in tweets], rule_hashes, model)
        unscored: list[dict[str, Any]] = []
        hits = 0
        for tweet in tweets:
            if skip_local_filtered and evaluate_local_filters(tweet, user):
                continue
            missing = False
            for rh in rule_hashes:
                if (tweet["id"], rh) in cached:
                    hits += 1
                else:
                    missing = True
            if missing:
                unscored.append(tweet)
        return unscored, hits

    async def score_tweets_for_user(
        self,
        user: dict[str, Any],
        tweets: list[dict[str, Any]],
        *,
        filters_subset: list[dict[str, Any]] | None = None,
        digest_profiles_subset: list[dict[str, Any]] | None = None,
        include_digest: bool = True,
        skip_local_filtered: bool = True,
        source: str = "refresh",
        job_id: str | None = None,
        event_prefix: str = "scoring",
        on_tweet_scored: Callable[[dict[str, Any], int, int], Awaitable[None]] | None = None,
        emit_scores_batch: bool = True,
        feed_type: str | None = None,
        thread_tweet_id: str | None = None,
        all_user_filters: list[dict[str, Any]] | None = None,
    ) -> ScoringSummary:
        """Score a batch of tweets for a user, reusing the shared household cache and streaming progressive SSE score batches."""
        summary = ScoringSummary(total_tweets=len(tweets))
        if not tweets:
            return summary

        api_key, model = self.resolve_jev_config(user)
        if not api_key:
            summary.jev_configured = False
            return summary

        user_all_filters = (
            all_user_filters if all_user_filters is not None else self.list_user_filters(user["id"])
        )
        active_filters = (
            filters_subset
            if filters_subset is not None
            else [f for f in user_all_filters if f["enabled"]]
        )

        # Deduplicate filters by rule_hash so we never send the same question twice
        hash_to_question: dict[str, dict[str, Any]] = {}
        hash_to_include_media: dict[str, bool] = {}
        for flt in active_filters:
            rh = flt["rule_hash"]
            inc_media = bool(flt.get("include_media", False))
            if rh not in hash_to_question:
                hash_to_question[rh] = build_noul_question(
                    prompt=flt["prompt"],
                    examples=flt["examples"],
                    exclusions=flt["exclusions"],
                    include_media=inc_media,
                )
                hash_to_include_media[rh] = inc_media

        # Dynamic per-profile Digest Nouls + shared signal Score (ONLY when user has >= 1 enabled digest profile!)
        include_signal_hash = False
        if include_digest:
            active_digest_profiles = (
                [p for p in digest_profiles_subset if p.get("enabled", True)]
                if digest_profiles_subset is not None
                else self.list_user_digest_profiles_for_scoring(user["id"], enabled_only=True)
            )
            added_digest_noul = False
            for prof in active_digest_profiles:
                topic_rule = normalize_digest_topic_rule(
                    prof.get("topic_rule") or prof.get("custom_instructions") or prof.get("name")
                )
                if not topic_rule:
                    continue
                drh = str(prof.get("digest_rule_hash") or "").strip() or compute_digest_rule_hash(topic_rule)
                if not drh:
                    continue
                if drh not in hash_to_question:
                    hash_to_question[drh] = build_digest_noul_question(topic_rule)
                    hash_to_include_media[drh] = False
                added_digest_noul = True

            if added_digest_noul:
                hash_to_question[DIGEST_SIGNAL_HASH] = DIGEST_SIGNAL_QUESTION
                hash_to_include_media[DIGEST_SIGNAL_HASH] = False
                include_signal_hash = True

        if not hash_to_question:
            return summary

        all_hashes = list(hash_to_question.keys())
        lookup_hashes = list(all_hashes)
        if include_signal_hash:
            lookup_hashes.extend(_LEGACY_DIGEST_SIGNAL_HASHES)
        cached = self.lookup_cached_scores([t["id"] for t in tweets], lookup_hashes, model)

        work_items: list[
            tuple[
                dict[str, Any],
                dict[str, dict[str, Any]],
                dict[str, str],
                dict[str, dict[str, Any]],
                dict[str, str],
                int,
            ]
        ] = []
        for tweet in tweets:
            if skip_local_filtered and evaluate_local_filters(tweet, user):
                summary.skipped_local += 1
                continue

            text_questions: dict[str, dict[str, Any]] = {}
            text_key_to_hash: dict[str, str] = {}
            vision_questions: dict[str, dict[str, Any]] = {}
            vision_key_to_hash: dict[str, str] = {}
            tweet_cache_hits = 0

            for idx, rh in enumerate(all_hashes):
                hit = (tweet["id"], rh) in cached
                if not hit and rh == DIGEST_SIGNAL_HASH:
                    hit = any((tweet["id"], lh) in cached for lh in _LEGACY_DIGEST_SIGNAL_HASHES)
                if hit:
                    tweet_cache_hits += 1
                else:
                    q_key = f"q_{idx}"
                    if hash_to_include_media.get(rh, False):
                        vision_questions[q_key] = hash_to_question[rh]
                        vision_key_to_hash[q_key] = rh
                    else:
                        text_questions[q_key] = hash_to_question[rh]
                        text_key_to_hash[q_key] = rh

            summary.cache_hits += tweet_cache_hits
            if text_questions or vision_questions:
                work_items.append(
                    (
                        tweet,
                        text_questions,
                        text_key_to_hash,
                        vision_questions,
                        vision_key_to_hash,
                        tweet_cache_hits,
                    )
                )

        # Record pure cache-hit event if everything was cached
        if not work_items and summary.cache_hits > 0:
            self._log_usage(
                user_id=user["id"],
                requested_model=model,
                resolved_model=model,
                input_tokens=0,
                output_tokens=0,
                questions_count=0,
                cache_hits=summary.cache_hits,
                latency_ms=0,
                source=source,
            )
            return summary

        sem = asyncio.Semaphore(self.settings.jev_max_concurrency)
        completed = 0
        total_to_call = len(work_items)
        should_stream_batch = bool(emit_scores_batch and source != "auto_refresh")
        pending_batch_updates: dict[str, dict[str, Any]] = {}
        last_batch_flush = time.monotonic()

        async def _flush_scores_batch(*, force: bool = False) -> None:
            nonlocal last_batch_flush
            if not should_stream_batch or not pending_batch_updates:
                return
            now_mono = time.monotonic()
            if (
                not force
                and len(pending_batch_updates) < SSE_SCORE_BATCH_SIZE
                and (now_mono - last_batch_flush) < SSE_SCORE_FLUSH_INTERVAL_SECONDS
            ):
                return
            updates_payload = dict(pending_batch_updates)
            pending_batch_updates.clear()
            last_batch_flush = now_mono
            batch_event: dict[str, Any] = {
                "source": source,
                "job_id": job_id,
                "completed": completed,
                "total": total_to_call,
                "scored": summary.scored_via_api,
                "cache_hits": summary.cache_hits,
                "model": summary.resolved_model or model,
                "updates": updates_payload,
            }
            if feed_type:
                batch_event["feed_type"] = feed_type
            if thread_tweet_id:
                batch_event["tweet_id"] = thread_tweet_id
            await self.events.publish(user["id"], "scores_batch", batch_event)
            if thread_tweet_id:
                await self.events.publish(
                    user["id"],
                    "thread_scores_update",
                    {
                        "job_id": job_id,
                        "tweet_id": thread_tweet_id,
                        "completed": completed,
                        "total": total_to_call,
                        "updates": updates_payload,
                    },
                )

        async def _periodic_batch_flusher(stop_evt: asyncio.Event) -> None:
            while not stop_evt.is_set():
                try:
                    await asyncio.wait_for(stop_evt.wait(), timeout=SSE_SCORE_FLUSH_INTERVAL_SECONDS)
                except asyncio.TimeoutError:
                    await _flush_scores_batch(force=False)

        async def _score_one(
            tweet: dict[str, Any],
            text_questions: dict[str, dict[str, Any]],
            text_kh: dict[str, str],
            vision_questions: dict[str, dict[str, Any]],
            vision_kh: dict[str, str],
            local_hits: int,
        ) -> None:
            nonlocal completed
            async with sem:
                scored_any = False
                try:
                    wants_vision = bool(vision_questions) and tweet_has_media(tweet)
                    if not wants_vision:
                        # Single text-only call for all missing questions (zero vision cost)
                        combined_q = {**text_questions, **vision_questions}
                        combined_kh = {**text_kh, **vision_kh}
                        result = await self.jev_client.system_one(
                            api_key=api_key,
                            model=model,
                            state=build_tweet_state(tweet),
                            questions=combined_q,
                        )
                        self._store_scores(
                            tweet_id=tweet["id"],
                            requested_model=result.requested_model,
                            resolved_model=result.resolved_model,
                            key_to_hash=combined_kh,
                            answers=result.answers,
                        )
                        self._log_usage(
                            user_id=user["id"],
                            requested_model=result.requested_model,
                            resolved_model=result.resolved_model,
                            input_tokens=result.input_tokens,
                            output_tokens=result.output_tokens,
                            questions_count=len(combined_q),
                            cache_hits=local_hits,
                            latency_ms=result.latency_ms,
                            source=source,
                        )
                        summary.input_tokens += result.input_tokens
                        summary.output_tokens += result.output_tokens
                        summary.resolved_model = result.resolved_model
                        scored_any = True
                    else:
                        # Tweet has media AND vision-enabled filters exist: fetch & prepare images
                        assets, media_entries = await fetch_and_prepare_tweet_images(
                            tweet,
                            http_client=self._get_media_http_client(),
                        )
                        if not assets:
                            # Graceful fallback: image fetch/validation failed -> single text-only call
                            logger.warning(
                                "Media fetch/preparation yielded no usable images for tweet %s; "
                                "falling back to text-only Jev evaluation.",
                                tweet["id"],
                            )
                            summary.vision_fallbacks += 1
                            combined_q = {**text_questions, **vision_questions}
                            combined_kh = {**text_kh, **vision_kh}
                            result = await self.jev_client.system_one(
                                api_key=api_key,
                                model=model,
                                state=build_tweet_state(tweet),
                                questions=combined_q,
                            )
                            self._store_scores(
                                tweet_id=tweet["id"],
                                requested_model=result.requested_model,
                                resolved_model=result.resolved_model,
                                key_to_hash=combined_kh,
                                answers=result.answers,
                            )
                            self._log_usage(
                                user_id=user["id"],
                                requested_model=result.requested_model,
                                resolved_model=result.resolved_model,
                                input_tokens=result.input_tokens,
                                output_tokens=result.output_tokens,
                                questions_count=len(combined_q),
                                cache_hits=local_hits,
                                latency_ms=result.latency_ms,
                                source=source,
                            )
                            summary.input_tokens += result.input_tokens
                            summary.output_tokens += result.output_tokens
                            summary.resolved_model = result.resolved_model
                            scored_any = True
                        else:
                            # 1. Text-only filters + digest in the cheap shared text-only call
                            remaining_hits = local_hits
                            if text_questions:
                                text_res = await self.jev_client.system_one(
                                    api_key=api_key,
                                    model=model,
                                    state=build_tweet_state(tweet),
                                    questions=text_questions,
                                )
                                self._store_scores(
                                    tweet_id=tweet["id"],
                                    requested_model=text_res.requested_model,
                                    resolved_model=text_res.resolved_model,
                                    key_to_hash=text_kh,
                                    answers=text_res.answers,
                                )
                                self._log_usage(
                                    user_id=user["id"],
                                    requested_model=text_res.requested_model,
                                    resolved_model=text_res.resolved_model,
                                    input_tokens=text_res.input_tokens,
                                    output_tokens=text_res.output_tokens,
                                    questions_count=len(text_questions),
                                    cache_hits=remaining_hits,
                                    latency_ms=text_res.latency_ms,
                                    source=source,
                                )
                                remaining_hits = 0
                                summary.input_tokens += text_res.input_tokens
                                summary.output_tokens += text_res.output_tokens
                                summary.resolved_model = text_res.resolved_model
                                scored_any = True

                            # 2. Vision-enabled filters in multipart/form-data call with Danger-Zone header
                            used_vision = True
                            try:
                                vision_res = await self.jev_client.system_one(
                                    api_key=api_key,
                                    model=model,
                                    state=build_tweet_state(tweet, media_entries=media_entries),
                                    questions=vision_questions,
                                    images=assets,
                                )
                            except JevAPIError as exc:
                                if exc.status_code in (400, 413, 415, 422):
                                    logger.warning(
                                        "TypeSafe Vision rejected media for tweet %s (HTTP %s); "
                                        "falling back cleanly to text-only evaluation: %s",
                                        tweet["id"],
                                        exc.status_code,
                                        exc,
                                    )
                                    used_vision = False
                                    summary.vision_fallbacks += 1
                                    vision_res = await self.jev_client.system_one(
                                        api_key=api_key,
                                        model=model,
                                        state=build_tweet_state(tweet),
                                        questions=vision_questions,
                                    )
                                else:
                                    raise

                            self._store_scores(
                                tweet_id=tweet["id"],
                                requested_model=vision_res.requested_model,
                                resolved_model=vision_res.resolved_model,
                                key_to_hash=vision_kh,
                                answers=vision_res.answers,
                            )
                            self._log_usage(
                                user_id=user["id"],
                                requested_model=vision_res.requested_model,
                                resolved_model=vision_res.resolved_model,
                                input_tokens=vision_res.input_tokens,
                                output_tokens=vision_res.output_tokens,
                                questions_count=len(vision_questions),
                                cache_hits=remaining_hits,
                                latency_ms=vision_res.latency_ms,
                                source=f"{source}_vision" if used_vision else source,
                            )
                            if used_vision:
                                summary.vision_calls += 1
                            summary.input_tokens += vision_res.input_tokens
                            summary.output_tokens += vision_res.output_tokens
                            summary.resolved_model = vision_res.resolved_model
                            scored_any = True

                    if scored_any:
                        summary.scored_via_api += 1
                except JevAPIError as exc:
                    logger.warning("Jev scoring failed for tweet %s: %s", tweet["id"], exc)
                    summary.failed += 1
                except Exception as exc:
                    logger.exception("Unexpected error scoring tweet %s: %s", tweet["id"], exc)
                    summary.failed += 1
                finally:
                    completed += 1
                    if job_id and job_id in self._active_jobs:
                        self._active_jobs[job_id]["completed"] = completed
                        self._active_jobs[job_id]["scored"] = summary.scored_via_api
                        self._active_jobs[job_id]["failed"] = summary.failed
                    if scored_any and should_stream_batch:
                        enriched_one = self.attach_scores_to_tweets(
                            user,
                            [tweet],
                            user_all_filters,
                            include_matches=True,
                        )
                        if enriched_one:
                            item = enriched_one[0]
                            pending_batch_updates[item["id"]] = {
                                "scores": item["scores"],
                                "local_reasons": item["local_reasons"],
                                "matches": item.get("matches", []),
                            }
                        await _flush_scores_batch(force=(completed == total_to_call))
                    if on_tweet_scored is not None and scored_any:
                        try:
                            await on_tweet_scored(tweet, completed, total_to_call)
                        except Exception:
                            logger.exception("on_tweet_scored callback failed for tweet %s", tweet["id"])
                    if event_prefix and (completed == total_to_call or completed % 3 == 0 or total_to_call <= 6):
                        await self.events.publish(
                            user["id"],
                            f"{event_prefix}_progress",
                            {
                                "job_id": job_id,
                                "completed": completed,
                                "total": total_to_call,
                                "scored": summary.scored_via_api,
                                "cache_hits": summary.cache_hits,
                                "failed": summary.failed,
                                "model": summary.resolved_model or model,
                            },
                        )

        stop_flusher = asyncio.Event()
        flusher_task = (
            asyncio.create_task(_periodic_batch_flusher(stop_flusher))
            if should_stream_batch and total_to_call > 0
            else None
        )
        try:
            await asyncio.gather(
                *(_score_one(t, tq, tkh, vq, vkh, ch) for t, tq, tkh, vq, vkh, ch in work_items)
            )
        finally:
            stop_flusher.set()
            if flusher_task is not None:
                try:
                    await flusher_task
                except Exception:
                    pass
            await _flush_scores_batch(force=True)
        return summary

    def attach_scores_to_tweets(
        self,
        user: dict[str, Any],
        tweets: list[dict[str, Any]],
        filters: list[dict[str, Any]] | None = None,
        *,
        digest_profiles: list[dict[str, Any]] | None = None,
        include_matches: bool = False,
    ) -> list[dict[str, Any]]:
        """Attach cached Jev scores (filters, per-profile digest Nouls, signal) and local filter reasons to tweets."""
        if not tweets:
            return []
        user_filters = filters if filters is not None else self.list_user_filters(user["id"])
        active_filters = [f for f in user_filters if f.get("enabled", True)]
        user_digest_profiles = (
            digest_profiles
            if digest_profiles is not None
            else self.list_user_digest_profiles_for_scoring(user["id"], enabled_only=False)
        )
        _, model = self.resolve_jev_config(user)
        digest_hashes = {
            str(p.get("digest_rule_hash") or "").strip()
            for p in user_digest_profiles
            if str(p.get("digest_rule_hash") or "").strip()
        }
        rule_hashes = list(
            {f["rule_hash"] for f in user_filters}
            | digest_hashes
            | {DIGEST_SIGNAL_HASH, *_LEGACY_DIGEST_SIGNAL_HASHES}
        )
        cached = self.lookup_cached_scores([t["id"] for t in tweets], rule_hashes, model)

        enriched: list[dict[str, Any]] = []
        for tweet in tweets:
            tid = tweet["id"]
            filter_probs: dict[str, float] = {}
            hash_probs: dict[str, float] = {}
            digest_probs: dict[str, float] = {}
            digest_hash_probs: dict[str, float] = {}
            resolved_model: str | None = None

            for flt in user_filters:
                row = cached.get((tid, flt["rule_hash"]))
                if row and row.get("probability") is not None:
                    p = round(float(row["probability"]), 4)
                    filter_probs[flt["id"]] = p
                    hash_probs[flt["rule_hash"]] = p
                    resolved_model = resolved_model or row.get("resolved_model")

            for prof in user_digest_profiles:
                drh = str(prof.get("digest_rule_hash") or "").strip()
                if not drh:
                    continue
                d_row = cached.get((tid, drh))
                if d_row and d_row.get("probability") is not None:
                    p = round(float(d_row["probability"]), 4)
                    digest_probs[prof["id"]] = p
                    digest_hash_probs[drh] = p
                    resolved_model = resolved_model or d_row.get("resolved_model")

            signal_val = None
            signal_norm = None
            signal_conf = None
            sig_row = cached.get((tid, DIGEST_SIGNAL_HASH))
            if sig_row is None:
                for lh in _LEGACY_DIGEST_SIGNAL_HASHES:
                    sig_row = cached.get((tid, lh))
                    if sig_row is not None:
                        break
            if sig_row:
                signal_val = round(float(sig_row["score_value"]), 3) if sig_row.get("score_value") is not None else None
                signal_norm = round(float(sig_row["probability"]), 4) if sig_row.get("probability") is not None else None
                signal_conf = round(float(sig_row["confidence"]), 3) if sig_row.get("confidence") is not None else None
                resolved_model = resolved_model or sig_row.get("resolved_model")

            item = dict(tweet)
            item["scores"] = {
                "filters": filter_probs,
                "rule_hashes": hash_probs,
                "digests": digest_probs,
                "digest_hashes": digest_hash_probs,
                "topic": None,
                "topic_confidence": None,
                "topic_probabilities": {},
                "signal": signal_val,
                "signal_normalized": signal_norm,
                "signal_confidence": signal_conf,
                "model": resolved_model,
            }
            item["local_reasons"] = evaluate_local_filters(tweet, user)
            if include_matches:
                item["matches"] = compute_tweet_matches(item, active_filters)
            enriched.append(item)
        return enriched

    def start_filter_backfill(
        self,
        user: dict[str, Any],
        filter_rule: dict[str, Any],
        tweets: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Launch bounded async background backfill scoring recent cached tweets for ONE new/updated filter.

        Enforces strict cost caps:
        - Text filters: at most `MAX_BACKFILL_TEXT_TWEETS` (50) most recent tweets.
        - Vision filters (`include_media=True`): at most `MAX_BACKFILL_VISION_TWEETS` (25) media tweets
          and at most `MAX_BACKFILL_TEXT_TWEETS` (50) total tweets.
        """
        job_id = str(uuid.uuid4())
        api_key, model = self.resolve_jev_config(user)
        include_media = bool(filter_rule.get("include_media", False))

        if include_media:
            bounded_tweets: list[dict[str, Any]] = []
            media_selected = 0
            for t in tweets:
                if len(bounded_tweets) >= MAX_BACKFILL_TEXT_TWEETS:
                    break
                if tweet_has_media(t):
                    if media_selected >= MAX_BACKFILL_VISION_TWEETS:
                        continue
                    media_selected += 1
                bounded_tweets.append(t)
        else:
            bounded_tweets = list(tweets[:MAX_BACKFILL_TEXT_TWEETS])

        job_info: dict[str, Any] = {
            "job_id": job_id,
            "user_id": user["id"],
            "filter_id": filter_rule["id"],
            "filter_name": filter_rule["name"],
            "include_media": include_media,
            "status": "running" if (api_key and bounded_tweets) else ("skipped_no_key" if not api_key else "completed"),
            "total": len(bounded_tweets),
            "completed": 0,
            "scored": 0,
            "cache_hits": 0,
            "failed": 0,
            "model": model,
            "started_at": utc_now_iso(),
            "finished_at": None,
        }
        self._prune_finished_jobs()
        self._active_jobs[job_id] = job_info

        if not api_key or not bounded_tweets:
            job_info["finished_at"] = utc_now_iso()
            self._prune_finished_jobs()
            return dict(job_info)

        async def _runner() -> None:
            await self.events.publish(
                user["id"],
                "backfill_start",
                {
                    "job_id": job_id,
                    "filter_id": filter_rule["id"],
                    "filter_name": filter_rule["name"],
                    "include_media": include_media,
                    "total": len(bounded_tweets),
                },
            )
            try:
                summary = await self.score_tweets_for_user(
                    user,
                    bounded_tweets,
                    filters_subset=[filter_rule],
                    include_digest=False,
                    skip_local_filtered=True,
                    source="backfill",
                    job_id=job_id,
                    event_prefix="backfill",
                )
                job_info["status"] = "completed"
                job_info["completed"] = summary.scored_via_api + summary.failed
                job_info["scored"] = summary.scored_via_api
                job_info["cache_hits"] = summary.cache_hits
                job_info["failed"] = summary.failed
                job_info["model"] = summary.resolved_model or model
                job_info["finished_at"] = utc_now_iso()
                await self.events.publish(
                    user["id"],
                    "backfill_complete",
                    {
                        "job_id": job_id,
                        "filter_id": filter_rule["id"],
                        "filter_name": filter_rule["name"],
                        "include_media": bool(filter_rule.get("include_media", False)),
                        "scored": summary.scored_via_api,
                        "vision_calls": summary.vision_calls,
                        "cache_hits": summary.cache_hits,
                        "failed": summary.failed,
                        "model": job_info["model"],
                    },
                )
            except Exception as exc:
                logger.exception("Backfill job %s failed: %s", job_id, exc)
                job_info["status"] = "failed"
                job_info["error"] = "Background scoring failed. Check server logs for details."
                job_info["finished_at"] = utc_now_iso()
                await self.events.publish(
                    user["id"],
                    "backfill_error",
                    {"job_id": job_id, "filter_id": filter_rule["id"], "error": job_info["error"]},
                )
            finally:
                self._tasks.pop(job_id, None)
                self._prune_finished_jobs()

        task = asyncio.create_task(_runner())
        self._tasks[job_id] = task
        return dict(job_info)

    def start_digest_profile_backfill(
        self,
        user: dict[str, Any],
        profile: dict[str, Any],
        tweets: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Launch strictly bounded background backfill (<= 60 non-filtered feed tweets) for ONE digest profile.

        Asks Jev ONLY the missing single digest Noul (+ shared signal Score if uncached) and
        reuses shared household `jev_scores` entries at $0 cost.
        """
        job_id = str(uuid.uuid4())
        api_key, model = self.resolve_jev_config(user)
        enabled = bool(profile.get("enabled", True))

        # Strictly exclude locally filtered & Jev-filtered posts before bounding to MAX_DIGEST_BACKFILL_TWEETS (60)
        bounded_tweets: list[dict[str, Any]] = []
        if tweets and enabled:
            user_filters = self.list_user_filters(user["id"])
            active_filters = [f for f in user_filters if f.get("enabled", True)]
            enriched = self.attach_scores_to_tweets(
                user,
                tweets,
                user_filters,
                digest_profiles=[],
                include_matches=True,
            )
            for raw_t, enr_t in zip(tweets, enriched):
                if enr_t.get("local_reasons"):
                    continue
                if enr_t.get("matches"):
                    continue
                bounded_tweets.append(raw_t)
                if len(bounded_tweets) >= MAX_DIGEST_BACKFILL_TWEETS:
                    break

        job_info: dict[str, Any] = {
            "job_id": job_id,
            "user_id": user["id"],
            "filter_id": f"digest:{profile['id']}",
            "profile_id": profile["id"],
            "filter_name": profile["name"],
            "profile_name": profile["name"],
            "kind": "digest_backfill",
            "status": (
                "running"
                if (api_key and enabled and bounded_tweets)
                else ("skipped_no_key" if not api_key else "completed")
            ),
            "total": len(bounded_tweets),
            "completed": 0,
            "scored": 0,
            "cache_hits": 0,
            "failed": 0,
            "model": model,
            "started_at": utc_now_iso(),
            "finished_at": None,
        }
        self._prune_finished_jobs()
        self._active_jobs[job_id] = job_info

        if not api_key or not enabled or not bounded_tweets:
            job_info["finished_at"] = utc_now_iso()
            self._prune_finished_jobs()
            return dict(job_info)

        async def _runner() -> None:
            await self.events.publish(
                user["id"],
                "digest_backfill_start",
                {
                    "job_id": job_id,
                    "profile_id": profile["id"],
                    "profile_name": profile["name"],
                    "total": len(bounded_tweets),
                },
            )
            try:
                summary = await self.score_tweets_for_user(
                    user,
                    bounded_tweets,
                    filters_subset=[],
                    digest_profiles_subset=[profile],
                    include_digest=True,
                    skip_local_filtered=True,
                    source="digest_backfill",
                    job_id=job_id,
                    event_prefix="digest_backfill",
                    emit_scores_batch=False,
                )
                job_info["status"] = "completed"
                job_info["completed"] = summary.scored_via_api + summary.failed
                job_info["scored"] = summary.scored_via_api
                job_info["cache_hits"] = summary.cache_hits
                job_info["failed"] = summary.failed
                job_info["model"] = summary.resolved_model or model
                job_info["finished_at"] = utc_now_iso()
                await self.events.publish(
                    user["id"],
                    "digest_backfill_complete",
                    {
                        "job_id": job_id,
                        "profile_id": profile["id"],
                        "profile_name": profile["name"],
                        "scored": summary.scored_via_api,
                        "cache_hits": summary.cache_hits,
                        "failed": summary.failed,
                        "model": job_info["model"],
                    },
                )
            except Exception as exc:
                logger.exception("Digest backfill job %s failed: %s", job_id, exc)
                job_info["status"] = "failed"
                job_info["error"] = "Digest background sorting failed. Check server logs for details."
                job_info["finished_at"] = utc_now_iso()
                await self.events.publish(
                    user["id"],
                    "digest_backfill_error",
                    {"job_id": job_id, "profile_id": profile["id"], "error": job_info["error"]},
                )
            finally:
                self._tasks.pop(job_id, None)
                self._prune_finished_jobs()

        task = asyncio.create_task(_runner())
        self._tasks[job_id] = task
        return dict(job_info)

    def start_thread_reply_scoring(
        self,
        user: dict[str, Any],
        tweet_id: str,
        replies: list[dict[str, Any]],
        filters: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Launch async background Jev scoring for thread replies and stream live SSE updates."""
        api_key, model = self.resolve_jev_config(user)
        active_filters = [f for f in filters if f.get("enabled", True)]
        if not api_key or not replies or not active_filters:
            return None

        job_id = str(uuid.uuid4())
        job_info: dict[str, Any] = {
            "job_id": job_id,
            "user_id": user["id"],
            "filter_id": f"thread:{tweet_id}",
            "filter_name": f"Thread replies ({tweet_id})",
            "status": "running",
            "total": len(replies),
            "completed": 0,
            "scored": 0,
            "cache_hits": 0,
            "failed": 0,
            "model": model,
            "started_at": utc_now_iso(),
            "finished_at": None,
        }
        self._prune_finished_jobs()
        self._active_jobs[job_id] = job_info

        async def _runner() -> None:
            await self.events.publish(
                user["id"],
                "thread_scoring_start",
                {
                    "job_id": job_id,
                    "tweet_id": tweet_id,
                    "total": len(replies),
                },
            )
            try:
                summary = await self.score_tweets_for_user(
                    user,
                    replies,
                    filters_subset=active_filters,
                    include_digest=False,
                    skip_local_filtered=True,
                    source="thread_replies",
                    job_id=job_id,
                    event_prefix="",
                    emit_scores_batch=True,
                    thread_tweet_id=tweet_id,
                    all_user_filters=filters,
                )
                enriched_all = self.attach_scores_to_tweets(user, replies, filters, include_matches=True)
                final_updates = {
                    item["id"]: {
                        "scores": item["scores"],
                        "local_reasons": item["local_reasons"],
                        "matches": item.get("matches", []),
                    }
                    for item in enriched_all
                }
                job_info["status"] = "completed"
                job_info["completed"] = summary.scored_via_api + summary.failed
                job_info["scored"] = summary.scored_via_api
                job_info["cache_hits"] = summary.cache_hits
                job_info["failed"] = summary.failed
                job_info["model"] = summary.resolved_model or model
                job_info["finished_at"] = utc_now_iso()
                await self.events.publish(
                    user["id"],
                    "thread_scoring_complete",
                    {
                        "job_id": job_id,
                        "tweet_id": tweet_id,
                        "scored": summary.scored_via_api,
                        "cache_hits": summary.cache_hits,
                        "failed": summary.failed,
                        "model": job_info["model"],
                        "updates": final_updates,
                    },
                )
            except Exception as exc:
                logger.exception("Thread reply scoring job %s failed: %s", job_id, exc)
                job_info["status"] = "failed"
                job_info["error"] = "Thread reply scoring failed. Check server logs for details."
                job_info["finished_at"] = utc_now_iso()
                await self.events.publish(
                    user["id"],
                    "thread_scoring_complete",
                    {
                        "job_id": job_id,
                        "tweet_id": tweet_id,
                        "error": job_info["error"],
                        "updates": {},
                    },
                )
            finally:
                self._tasks.pop(job_id, None)
                self._prune_finished_jobs()

        task = asyncio.create_task(_runner())
        self._tasks[job_id] = task
        return dict(job_info)

    def get_user_jobs(self, user_id: str) -> list[dict[str, Any]]:
        self._prune_finished_jobs()
        jobs = [dict(j) for j in self._active_jobs.values() if j["user_id"] == user_id]
        jobs.sort(key=lambda j: j["started_at"], reverse=True)
        return jobs[:10]

    def get_usage_stats(self, user_id: str | None = None) -> dict[str, Any]:
        where = "WHERE user_id = ?" if user_id else ""
        params = (user_id,) if user_id else ()
        agg = self.db.fetch_one(
            f"""
            SELECT
                COUNT(*) AS api_calls,
                COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(questions_count), 0) AS questions_evaluated,
                COALESCE(SUM(cache_hits), 0) AS cache_hits,
                COALESCE(AVG(NULLIF(latency_ms, 0)), 0) AS avg_latency_ms
            FROM jev_usage_log
            {where}
            """,
            params,
        ) or {}

        models_rows = self.db.fetch_all(
            f"""
            SELECT resolved_model, COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens
            FROM jev_usage_log
            {where}
            GROUP BY resolved_model
            ORDER BY calls DESC
            """,
            params,
        )

        input_tokens = int(agg.get("input_tokens") or 0)
        q_eval = int(agg.get("questions_evaluated") or 0)
        cache_hits = int(agg.get("cache_hits") or 0)
        total_lookups = q_eval + cache_hits
        hit_rate = round(cache_hits / total_lookups, 4) if total_lookups > 0 else 0.0
        # Standard Jev rate: $0.042 per 1M input tokens; output tokens are free
        est_cost_usd = round((input_tokens / 1_000_000) * 0.042, 6)

        cache_count_row = self.db.fetch_one("SELECT COUNT(*) AS cnt FROM jev_scores")
        return {
            "api_calls": int(agg.get("api_calls") or 0),
            "input_tokens": input_tokens,
            "output_tokens": int(agg.get("output_tokens") or 0),
            "questions_evaluated": q_eval,
            "cache_hits": cache_hits,
            "cache_hit_rate": hit_rate,
            "cached_scores_total": int(cache_count_row["cnt"]) if cache_count_row else 0,
            "avg_latency_ms": round(float(agg.get("avg_latency_ms") or 0.0), 1),
            "estimated_cost_usd": est_cost_usd,
            "models": [
                {
                    "model": r["resolved_model"],
                    "calls": int(r["calls"]),
                    "input_tokens": int(r["input_tokens"]),
                }
                for r in models_rows
            ],
        }
