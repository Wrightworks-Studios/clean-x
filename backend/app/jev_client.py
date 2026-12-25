"""Async TypeSafe System One (Jev) v1 API client with retry/backoff, text & multipart Vision support."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DANGER_ZONE_IMAGES_HEADER = "TypeSafe-Danger-Zone-Images"
MAX_TWEET_TEXT_CHARS = 1200
MAX_QUOTED_TEXT_CHARS = 600
MAX_AUTHOR_NAME_CHARS = 120
MAX_AUTHOR_HANDLE_CHARS = 64
MAX_URL_CHARS = 200


def _truncate_text(raw: Any, max_chars: int) -> str:
    text = str(raw or "")
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return text[:max_chars]
    return text[: max_chars - 1].rstrip() + "…"


class JevAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class ImageAssetPart:
    """Prepared image asset to upload via multipart/form-data to POST /v1/systemone."""

    ref: str
    part_name: str
    filename: str
    content_type: str
    data: bytes


@dataclass
class SystemOneResult:
    requested_model: str
    resolved_model: str
    answers: dict[str, dict[str, Any]]
    input_tokens: int
    output_tokens: int
    latency_ms: int


def build_tweet_state(
    tweet: dict[str, Any],
    *,
    media_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Construct the structured System One state payload for a tweet.

    Always includes author metadata and nested quoted_tweet context when present
    so quote-tweets, author identity/origin rules, and context-dependent posts
    are judged accurately. When `media_entries` is supplied (each containing a
    unique UUID image asset reference), attaches `state["media"]`.
    """
    author = tweet.get("author") or {}
    state: dict[str, Any] = {
        "tweet": {
            "text": _truncate_text(tweet.get("text"), MAX_TWEET_TEXT_CHARS),
            "lang": str(tweet.get("lang") or "")[:16],
            "is_retweet": bool(tweet.get("isRetweet", False)),
            "retweeted_by": _truncate_text(tweet.get("retweetedBy"), MAX_AUTHOR_HANDLE_CHARS)
            if tweet.get("retweetedBy")
            else None,
            "urls": [_truncate_text(u, MAX_URL_CHARS) for u in list(tweet.get("urls") or [])[:5]],
        },
        "author": {
            "name": _truncate_text(author.get("name"), MAX_AUTHOR_NAME_CHARS),
            "handle": _truncate_text(author.get("screenName"), MAX_AUTHOR_HANDLE_CHARS),
            "verified": bool(author.get("verified", False)),
            "followers": int(author.get("followers") or 0),
        },
    }
    quoted = tweet.get("quotedTweet")
    if isinstance(quoted, dict) and (quoted.get("text") or quoted.get("id")):
        q_author = quoted.get("author") or {}
        state["quoted_tweet"] = {
            "text": _truncate_text(quoted.get("text"), MAX_QUOTED_TEXT_CHARS),
            "author_name": _truncate_text(q_author.get("name"), MAX_AUTHOR_NAME_CHARS),
            "author_handle": _truncate_text(q_author.get("screenName"), MAX_AUTHOR_HANDLE_CHARS),
        }
    if media_entries:
        state["media"] = media_entries
    return state


class JevClient:
    """Async client for POST /v1/systemone (JSON and multipart Vision) and GET /v1/models."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.typesafe.ai",
        http_client: httpx.AsyncClient | None = None,
        max_retries: int = 4,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._external_client = http_client
        self.max_retries = max_retries

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.AsyncClient(timeout=30.0), True

    async def system_one(
        self,
        *,
        api_key: str,
        model: str,
        state: Any,
        questions: dict[str, dict[str, Any]],
        images: list[ImageAssetPart] | None = None,
    ) -> SystemOneResult:
        if not api_key:
            raise JevAPIError("TypeSafe API key is not configured", status_code=401)
        if not questions:
            raise ValueError("questions must contain at least one entry")

        url = f"{self.base_url}/v1/systemone"
        use_images = bool(images)
        payload: dict[str, Any] = {
            "model": model,
            "state": state,
            "questions": questions,
        }

        if use_images and images:
            assets: dict[str, dict[str, str]] = {}
            seen_parts: set[str] = set()
            for img in images:
                if not img.part_name or img.part_name == "request" or img.part_name in seen_parts:
                    raise ValueError(f"Invalid or duplicate multipart image part name: {img.part_name!r}")
                seen_parts.add(img.part_name)
                assets[img.ref] = {"type": "image", "part": img.part_name}
            payload["assets"] = assets
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
                DANGER_ZONE_IMAGES_HEADER: "true",
            }
            request_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            multipart_files: list[tuple[str, tuple[str | None, bytes, str]]] = [
                ("request", (None, request_bytes, "application/json")),
            ]
            for img in images:
                multipart_files.append((img.part_name, (img.filename, img.data, img.content_type)))
        else:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            multipart_files = []

        client, should_close = self._get_client()
        started = time.monotonic()
        last_exc: Exception | None = None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    if use_images:
                        resp = await client.post(url, files=multipart_files, headers=headers)
                    else:
                        resp = await client.post(url, json=payload, headers=headers)
                except httpx.HTTPError as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(self._backoff_delay(attempt))
                        continue
                    logger.warning("Network error calling TypeSafe API: %s", exc)
                    raise JevAPIError("Network error calling TypeSafe API") from exc

                if resp.status_code == 200:
                    body = resp.json()
                    latency_ms = int((time.monotonic() - started) * 1000)
                    usage = body.get("usage") or {}
                    return SystemOneResult(
                        requested_model=model,
                        resolved_model=str(body.get("model") or model),
                        answers=body.get("answers") or {},
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        latency_ms=latency_ms,
                    )

                if resp.status_code == 429 or resp.status_code >= 500:
                    if attempt < self.max_retries:
                        retry_after = self._parse_retry_after(resp.headers.get("retry-after"))
                        delay = retry_after if retry_after is not None else self._backoff_delay(attempt)
                        await asyncio.sleep(delay)
                        continue
                    logger.warning(
                        "TypeSafe API returned HTTP %s after retries: %s",
                        resp.status_code,
                        resp.text[:240],
                    )
                    raise JevAPIError(
                        f"TypeSafe API returned HTTP {resp.status_code}",
                        status_code=resp.status_code,
                    )

                # Non-retryable 4xx
                logger.warning("TypeSafe API error (HTTP %s): %s", resp.status_code, resp.text[:240])
                raise JevAPIError(
                    f"TypeSafe API error (HTTP {resp.status_code})",
                    status_code=resp.status_code,
                )

            logger.warning("TypeSafe API failed after retries: %s", last_exc)
            raise JevAPIError("TypeSafe API failed after retries")
        finally:
            if should_close:
                await client.aclose()

    async def list_models(self, *, api_key: str) -> list[dict[str, Any]]:
        if not api_key:
            raise JevAPIError("TypeSafe API key is not configured", status_code=401)
        url = f"{self.base_url}/v1/models"
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        client, should_close = self._get_client()
        try:
            try:
                resp = await client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                logger.warning("Network error listing TypeSafe models: %s", exc)
                raise JevAPIError("Network error contacting TypeSafe API", status_code=502) from exc
            if resp.status_code != 200:
                logger.warning("Failed to list TypeSafe models (HTTP %s): %s", resp.status_code, resp.text[:200])
                raise JevAPIError(
                    f"Failed to list TypeSafe models (HTTP {resp.status_code})",
                    status_code=resp.status_code,
                )
            data = resp.json()
            models = data.get("models")
            return models if isinstance(models, list) else []
        finally:
            if should_close:
                await client.aclose()

    @staticmethod
    def _parse_retry_after(header_value: str | None) -> float | None:
        if not header_value:
            return None
        try:
            return max(0.2, min(30.0, float(header_value.strip())))
        except ValueError:
            return None

    @staticmethod
    def _backoff_delay(attempt: int) -> float:
        base = min(8.0, 0.5 * (2**attempt))
        return base + random.uniform(0.05, 0.35)
