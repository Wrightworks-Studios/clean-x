"""SQLite database management with WAL mode and versioned schema migrations."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            email TEXT,
            password_hash TEXT,
            role TEXT NOT NULL DEFAULT 'member',
            is_active INTEGER NOT NULL DEFAULT 1,
            oidc_sub TEXT UNIQUE,
            oidc_issuer TEXT,
            forward_auth_user TEXT UNIQUE,
            x_cookies_enc TEXT,
            x_screen_name TEXT,
            x_display_name TEXT,
            x_profile_image_url TEXT,
            x_use_local_browser INTEGER NOT NULL DEFAULT 0,
            x_local_browser TEXT,
            x_connected_at TEXT,
            typesafe_api_key_enc TEXT,
            typesafe_model TEXT,
            filter_promoted INTEGER NOT NULL DEFAULT 1,
            excluded_langs_json TEXT NOT NULL DEFAULT '[]',
            muted_handles_json TEXT NOT NULL DEFAULT '[]',
            muted_keywords_json TEXT NOT NULL DEFAULT '[]',
            auto_refresh_minutes INTEGER NOT NULL DEFAULT 0,
            theme TEXT NOT NULL DEFAULT 'lights-out',
            default_peek_mode TEXT NOT NULL DEFAULT 'clean',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            user_agent TEXT,
            ip_address TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
        CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

        CREATE TABLE IF NOT EXISTS api_tokens (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            token_prefix TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);

        CREATE TABLE IF NOT EXISTS invites (
            id TEXT PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL DEFAULT 'member',
            created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
            used_by TEXT REFERENCES users(id) ON DELETE SET NULL,
            used_at TEXT,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS oidc_states (
            state TEXT PRIMARY KEY,
            nonce TEXT NOT NULL,
            code_verifier TEXT NOT NULL,
            redirect_uri TEXT NOT NULL,
            next_url TEXT NOT NULL DEFAULT '/',
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tweets (
            id TEXT PRIMARY KEY,
            data_json TEXT NOT NULL,
            author_handle TEXT NOT NULL,
            lang TEXT NOT NULL DEFAULT '',
            is_promoted INTEGER NOT NULL DEFAULT 0,
            created_at_iso TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tweets_created_at ON tweets(created_at_iso DESC);

        CREATE TABLE IF NOT EXISTS user_feed_items (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            feed_type TEXT NOT NULL,
            tweet_id TEXT NOT NULL REFERENCES tweets(id) ON DELETE CASCADE,
            position INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (user_id, feed_type, tweet_id)
        );
        CREATE INDEX IF NOT EXISTS idx_user_feed_items_lookup
            ON user_feed_items(user_id, feed_type, fetched_at DESC, position ASC);

        CREATE TABLE IF NOT EXISTS user_feed_state (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            feed_type TEXT NOT NULL,
            next_cursor TEXT,
            last_refresh_at TEXT,
            last_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, feed_type)
        );

        CREATE TABLE IF NOT EXISTS user_filters (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            preset_key TEXT,
            name TEXT NOT NULL,
            prompt TEXT NOT NULL,
            examples_json TEXT NOT NULL DEFAULT '[]',
            exclusions_json TEXT NOT NULL DEFAULT '[]',
            threshold REAL NOT NULL DEFAULT 0.65,
            color TEXT NOT NULL DEFAULT '#ef4444',
            enabled INTEGER NOT NULL DEFAULT 1,
            rule_hash TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_user_filters_user ON user_filters(user_id, sort_order ASC);

        CREATE TABLE IF NOT EXISTS jev_scores (
            tweet_id TEXT NOT NULL REFERENCES tweets(id) ON DELETE CASCADE,
            rule_hash TEXT NOT NULL,
            requested_model TEXT NOT NULL,
            resolved_model TEXT NOT NULL,
            question_type TEXT NOT NULL,
            probability REAL,
            score_value REAL,
            choice_value TEXT,
            confidence REAL,
            raw_answer_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (tweet_id, rule_hash, requested_model)
        );
        CREATE INDEX IF NOT EXISTS idx_jev_scores_resolved
            ON jev_scores(tweet_id, rule_hash, resolved_model);

        CREATE TABLE IF NOT EXISTS jev_usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
            requested_model TEXT NOT NULL,
            resolved_model TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            questions_count INTEGER NOT NULL DEFAULT 0,
            cache_hits INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_jev_usage_user ON jev_usage_log(user_id, created_at DESC);
        """,
    ),
    (
        2,
        """
        ALTER TABLE user_filters ADD COLUMN include_media INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE users ADD COLUMN filter_comments INTEGER NOT NULL DEFAULT 1;
        ALTER TABLE users ADD COLUMN infinite_scroll INTEGER NOT NULL DEFAULT 1;
        """,
    ),
    (
        3,
        """
        ALTER TABLE users ADD COLUMN digest_llm_provider TEXT;
        ALTER TABLE users ADD COLUMN digest_llm_api_key_enc TEXT;
        ALTER TABLE users ADD COLUMN digest_llm_model TEXT;
        ALTER TABLE users ADD COLUMN digest_llm_base_url TEXT;

        CREATE TABLE IF NOT EXISTS user_digest_settings (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            custom_instructions TEXT NOT NULL,
            style TEXT NOT NULL DEFAULT 'executive',
            window_hours INTEGER NOT NULL DEFAULT 24,
            feed_sources TEXT NOT NULL DEFAULT 'both',
            exclude_filtered INTEGER NOT NULL DEFAULT 1,
            max_posts INTEGER NOT NULL DEFAULT 45,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS digest_profiles (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            custom_instructions TEXT NOT NULL,
            style TEXT NOT NULL DEFAULT 'executive',
            window_hours INTEGER NOT NULL DEFAULT 24,
            feed_sources TEXT NOT NULL DEFAULT 'both',
            exclude_filtered INTEGER NOT NULL DEFAULT 1,
            max_posts INTEGER NOT NULL DEFAULT 45,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_digest_profiles_user
            ON digest_profiles(user_id, sort_order ASC, created_at ASC);

        CREATE TABLE IF NOT EXISTS user_digests (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            profile_id TEXT REFERENCES digest_profiles(id) ON DELETE SET NULL,
            profile_name TEXT NOT NULL DEFAULT 'AI, Tech & Markets',
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt_summary TEXT NOT NULL,
            markdown TEXT NOT NULL,
            post_count INTEGER NOT NULL DEFAULT 0,
            supporting_tweets_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_user_digests_user_created
            ON user_digests(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_user_digests_user_profile_created
            ON user_digests(user_id, profile_id, created_at DESC);
        """,
    ),
    (
        4,
        """
        CREATE TABLE IF NOT EXISTS user_seen_tweets (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tweet_id TEXT NOT NULL REFERENCES tweets(id) ON DELETE CASCADE,
            parent_tweet_id TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'feed',
            seen_at TEXT NOT NULL,
            PRIMARY KEY (user_id, tweet_id, parent_tweet_id)
        );
        CREATE INDEX IF NOT EXISTS idx_user_seen_tweets_lookup
            ON user_seen_tweets(user_id, parent_tweet_id, tweet_id);
        CREATE INDEX IF NOT EXISTS idx_user_seen_tweets_user_tweet
            ON user_seen_tweets(user_id, tweet_id);

        INSERT OR IGNORE INTO user_seen_tweets (user_id, tweet_id, parent_tweet_id, source, seen_at)
        SELECT user_id, tweet_id, '', feed_type, fetched_at
        FROM user_feed_items;
        """,
    ),
    (
        5,
        """
        ALTER TABLE users ADD COLUMN digest_llm_reasoning_effort TEXT NOT NULL DEFAULT 'default';
        ALTER TABLE digest_profiles ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT 'inherit';
        ALTER TABLE user_digests ADD COLUMN reasoning_effort TEXT NOT NULL DEFAULT 'default';
        """,
    ),
    (
        6,
        """
        ALTER TABLE users ADD COLUMN last_active_at TEXT;
        ALTER TABLE users ADD COLUMN bg_refresh_last_run_at TEXT;
        ALTER TABLE users ADD COLUMN bg_refresh_status TEXT;
        ALTER TABLE users ADD COLUMN bg_refresh_note TEXT;
        ALTER TABLE users ADD COLUMN bg_refresh_backoff_until TEXT;

        CREATE TABLE IF NOT EXISTS thread_cache (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tweet_id TEXT NOT NULL,
            max_replies INTEGER NOT NULL DEFAULT 25,
            tweet_ids_json TEXT NOT NULL DEFAULT '[]',
            next_cursor TEXT,
            cached_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            PRIMARY KEY (user_id, tweet_id)
        );
        CREATE INDEX IF NOT EXISTS idx_thread_cache_expires ON thread_cache(expires_at);

        CREATE TABLE IF NOT EXISTS profile_cache (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            handle_lower TEXT NOT NULL,
            profile_json TEXT NOT NULL,
            post_ids_json TEXT NOT NULL DEFAULT '[]',
            next_cursor TEXT,
            cached_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            PRIMARY KEY (user_id, handle_lower)
        );
        CREATE INDEX IF NOT EXISTS idx_profile_cache_expires ON profile_cache(expires_at);
        """,
    ),
    (
        7,
        """
        ALTER TABLE users ADD COLUMN auto_translate INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE users ADD COLUMN translate_target_lang TEXT NOT NULL DEFAULT 'en';

        CREATE TABLE IF NOT EXISTS tweet_translations (
            tweet_id TEXT NOT NULL,
            target_lang TEXT NOT NULL,
            source_lang TEXT NOT NULL DEFAULT '',
            translated_text TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            PRIMARY KEY (tweet_id, target_lang)
        );
        CREATE INDEX IF NOT EXISTS idx_tweet_translations_target
            ON tweet_translations(target_lang, tweet_id);
        """,
    ),
    (
        8,
        """
        ALTER TABLE digest_profiles ADD COLUMN preset_key TEXT;
        ALTER TABLE digest_profiles ADD COLUMN topic_rule TEXT NOT NULL DEFAULT '';
        ALTER TABLE digest_profiles ADD COLUMN digest_rule_hash TEXT NOT NULL DEFAULT '';
        ALTER TABLE digest_profiles ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1;
        ALTER TABLE digest_profiles ADD COLUMN schedule_mode TEXT NOT NULL DEFAULT 'manual';
        ALTER TABLE digest_profiles ADD COLUMN schedule_time TEXT NOT NULL DEFAULT '07:30';
        ALTER TABLE digest_profiles ADD COLUMN schedule_second_time TEXT NOT NULL DEFAULT '18:00';
        ALTER TABLE digest_profiles ADD COLUMN schedule_timezone TEXT NOT NULL DEFAULT 'UTC';
        ALTER TABLE digest_profiles ADD COLUMN last_scheduled_run_at TEXT;
        ALTER TABLE digest_profiles ADD COLUMN last_scheduled_status TEXT;
        ALTER TABLE digest_profiles ADD COLUMN last_scheduled_note TEXT;

        ALTER TABLE user_digests ADD COLUMN collected_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE user_digests ADD COLUMN matched_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE user_digests ADD COLUMN trigger_source TEXT NOT NULL DEFAULT 'manual';

        CREATE INDEX IF NOT EXISTS idx_digest_profiles_schedule
            ON digest_profiles(enabled, schedule_mode);
        """,
    ),
    (
        9,
        """
        CREATE TABLE IF NOT EXISTS x_pairing_codes (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            code_hash TEXT NOT NULL UNIQUE,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_x_pairing_codes_user ON x_pairing_codes(user_id);
        CREATE INDEX IF NOT EXISTS idx_x_pairing_codes_expires ON x_pairing_codes(expires_at);

        ALTER TABLE api_tokens ADD COLUMN scope TEXT NOT NULL DEFAULT 'full';
        """,
    ),
]


class Database:
    """Thread-safe SQLite database wrapper configured for WAL mode."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.write() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            applied = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for version, sql in MIGRATIONS:
                if version not in applied:
                    conn.executescript(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                        (version, utc_now_iso()),
                    )

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.read() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self.write() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def delete_setting(self, key: str) -> None:
        with self.write() as conn:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))

    def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self.read() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.read() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
