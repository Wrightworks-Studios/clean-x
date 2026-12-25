"""Media extraction, download, validation, and preparation for TypeSafe Jev Vision."""

from __future__ import annotations

import asyncio
import html
import logging
import re
import uuid
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

from .jev_client import ImageAssetPart
from .url_safety import URLValidationError, validate_media_url, validate_media_url_async

logger = logging.getLogger(__name__)

# TypeSafe Images limits (https://docs.typesafe.ai/images.md) plus strict token & bandwidth caps
MAX_VISION_IMAGES_PER_TWEET = 2
MAX_VIDEO_THUMBNAILS_PER_TWEET = 1
MAX_MEDIA_FILE_BYTES = 4 * 1024 * 1024  # 4 MiB per image (TypeSafe max is 16 MiB)
MAX_MEDIA_REDIRECTS = 3
MIN_IMAGE_DIM = 280
MAX_IMAGE_DIM = 1568
MIN_TOTAL_PIXELS = 78_400
MAX_TOTAL_PIXELS = 2_458_624
DEFAULT_TARGET_MAX_DIM = 680  # Compact thumbnail size matching X `name=small` for low vision tokens
MEDIA_FETCH_TIMEOUT_SECONDS = 8.0

_VIDEO_EXT_RE = re.compile(r"\.(?:mp4|m3u8|webm|mov|m4v)$", re.IGNORECASE)
_PBS_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp)$", re.IGNORECASE)

_PHOTO_URL_KEYS = (
    "url",
    "media_url_https",
    "mediaUrlHttps",
    "preview_image_url",
    "previewImageUrl",
    "thumbnail_url",
    "thumbnailUrl",
    "posterUrl",
    "poster_url",
)

_VIDEO_THUMB_URL_KEYS = (
    "posterUrl",
    "poster_url",
    "preview_image_url",
    "previewImageUrl",
    "thumbnail_url",
    "thumbnailUrl",
    "media_url_https",
    "mediaUrlHttps",
    "url",
)


@dataclass
class MediaCandidate:
    url: str
    fallback_url: str | None
    media_type: str  # "photo" | "video_thumbnail" | "gif_thumbnail"
    source: str  # "tweet" | "quoted_tweet"
    alt_text: str | None = None


def _is_allowed_media_url(url: str) -> bool:
    try:
        validate_media_url(url, resolve_dns=False)
        return True
    except URLValidationError:
        return False


def _is_video_stream_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host.startswith("video.twimg.com"):
            return True
        return bool(_VIDEO_EXT_RE.search(parsed.path or ""))
    except Exception:
        return False


def optimize_media_url(url: str) -> tuple[str, str | None]:
    """Use lightweight `?format=jpg&name=small` for pbs.twimg.com/media/ photos to save bandwidth/tokens."""
    try:
        parsed = urlparse(url)
    except Exception:
        return url, None

    if parsed.netloc.lower() == "pbs.twimg.com" and parsed.path.startswith("/media/"):
        clean_path = _PBS_IMAGE_EXT_RE.sub("", parsed.path)
        optimized = urlunparse(
            (parsed.scheme, parsed.netloc, clean_path, "", "format=jpg&name=small", "")
        )
        if optimized != url:
            return optimized, url
    return url, None


def _extract_item_candidate(item: dict[str, Any], *, source: str) -> MediaCandidate | None:
    raw_type = str(item.get("type") or "photo").strip().lower()
    is_video_or_gif = raw_type in {"video", "animated_gif", "gif"}
    keys = _VIDEO_THUMB_URL_KEYS if is_video_or_gif else _PHOTO_URL_KEYS

    chosen_url = ""
    for key in keys:
        val = item.get(key)
        if not val or not isinstance(val, str):
            continue
        candidate_url = val.strip()
        if not _is_allowed_media_url(candidate_url):
            continue
        if _is_video_stream_url(candidate_url):
            continue
        chosen_url = candidate_url
        break

    if not chosen_url:
        return None

    optimized_url, fallback_url = optimize_media_url(chosen_url)
    if raw_type == "video":
        media_type = "video_thumbnail"
    elif raw_type in {"animated_gif", "gif"}:
        media_type = "gif_thumbnail"
    else:
        media_type = "photo"

    raw_alt = item.get("altText") or item.get("alt_text")
    alt_text = html.unescape(str(raw_alt)).strip() if isinstance(raw_alt, str) and raw_alt.strip() else None
    return MediaCandidate(
        url=optimized_url,
        fallback_url=fallback_url,
        media_type=media_type,
        source=source,
        alt_text=alt_text,
    )


def extract_tweet_media_candidates(
    tweet: dict[str, Any],
    *,
    max_images: int = MAX_VISION_IMAGES_PER_TWEET,
    max_video_thumbnails: int = MAX_VIDEO_THUMBNAILS_PER_TWEET,
) -> list[MediaCandidate]:
    """Extract up to `max_images` (default 2) lightweight thumbnails (at most 1 video/GIF poster)."""
    candidates: list[MediaCandidate] = []
    seen_urls: set[str] = set()
    video_thumb_count = 0

    sources: list[tuple[str, Any]] = [("tweet", tweet.get("media"))]
    quoted = tweet.get("quotedTweet")
    if isinstance(quoted, dict):
        sources.append(("quoted_tweet", quoted.get("media")))

    for source_name, media_list in sources:
        if not isinstance(media_list, list):
            continue
        for item in media_list:
            if not isinstance(item, dict):
                continue
            cand = _extract_item_candidate(item, source=source_name)
            if cand is None:
                continue
            is_video_thumb = cand.media_type in {"video_thumbnail", "gif_thumbnail"}
            if is_video_thumb and video_thumb_count >= max_video_thumbnails:
                continue
            dedup_key = cand.fallback_url or cand.url
            if dedup_key in seen_urls or cand.url in seen_urls:
                continue
            seen_urls.add(dedup_key)
            seen_urls.add(cand.url)
            candidates.append(cand)
            if is_video_thumb:
                video_thumb_count += 1
            if len(candidates) >= max_images:
                return candidates

    return candidates


def tweet_has_media(tweet: dict[str, Any]) -> bool:
    """Return True if the tweet (or quoted tweet) has at least one downloadable image/thumbnail."""
    return bool(extract_tweet_media_candidates(tweet, max_images=1))


def prepare_image_bytes(raw: bytes) -> tuple[bytes, str, str] | None:
    """Validate, EXIF-orient, resize/pad to TypeSafe image limits, and encode as baseline JPEG.

    Returns (jpeg_bytes, "image/jpeg", "jpg") or None if invalid/unsupported/oversized.
    """
    if not raw or len(raw) > MAX_MEDIA_FILE_BYTES:
        return None

    try:
        with Image.open(BytesIO(raw)) as original:
            # Always take first frame for animated GIF/WebP/APNG
            if getattr(original, "is_animated", False):
                original.seek(0)
            img = ImageOps.exif_transpose(original)

            # Flatten transparency onto white background so text/diagrams remain legible
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.getchannel("A"))
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

            w, h = img.size
            if w <= 0 or h <= 0:
                return None

            # 1. Shrink oversized images (aim for <= 1024px when it keeps shortest side >= 280px)
            if max(w, h) > DEFAULT_TARGET_MAX_DIM:
                s_target = DEFAULT_TARGET_MAX_DIM / max(w, h)
                if min(w, h) * s_target >= MIN_IMAGE_DIM:
                    scale = s_target
                elif max(w, h) > MAX_IMAGE_DIM:
                    scale = MAX_IMAGE_DIM / max(w, h)
                else:
                    scale = 1.0
                if scale < 1.0:
                    new_w = max(1, int(round(w * scale)))
                    new_h = max(1, int(round(h * scale)))
                    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                    w, h = img.size

            # 2. Upscale or pad undersized images so both sides are >= 280px and <= 1568px
            if min(w, h) < MIN_IMAGE_DIM:
                up_scale = MIN_IMAGE_DIM / min(w, h)
                cand_w = int(round(w * up_scale))
                cand_h = int(round(h * up_scale))
                if (
                    cand_w >= MIN_IMAGE_DIM
                    and cand_h >= MIN_IMAGE_DIM
                    and max(cand_w, cand_h) <= MAX_IMAGE_DIM
                    and cand_w * cand_h <= MAX_TOTAL_PIXELS
                ):
                    img = img.resize((cand_w, cand_h), Image.Resampling.LANCZOS)
                    w, h = img.size
                else:
                    # Extreme aspect ratio: fit inside MAX_IMAGE_DIM and center-pad to >= MIN_IMAGE_DIM
                    if max(w, h) > MAX_IMAGE_DIM:
                        fit_scale = MAX_IMAGE_DIM / max(w, h)
                        img = img.resize(
                            (max(1, int(round(w * fit_scale))), max(1, int(round(h * fit_scale)))),
                            Image.Resampling.LANCZOS,
                        )
                        w, h = img.size
                    canvas_w = min(MAX_IMAGE_DIM, max(w, MIN_IMAGE_DIM))
                    canvas_h = min(MAX_IMAGE_DIM, max(h, MIN_IMAGE_DIM))
                    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
                    canvas.paste(img, ((canvas_w - w) // 2, (canvas_h - h) // 2))
                    img = canvas
                    w, h = img.size

            if not (
                MIN_IMAGE_DIM <= w <= MAX_IMAGE_DIM
                and MIN_IMAGE_DIM <= h <= MAX_IMAGE_DIM
                and MIN_TOTAL_PIXELS <= (w * h) <= MAX_TOTAL_PIXELS
            ):
                return None

            out = BytesIO()
            img.save(out, format="JPEG", quality=85, progressive=False, optimize=True)
            data = out.getvalue()
            if len(data) > MAX_MEDIA_FILE_BYTES:
                out = BytesIO()
                img.save(out, format="JPEG", quality=70, progressive=False, optimize=True)
                data = out.getvalue()
                if len(data) > MAX_MEDIA_FILE_BYTES:
                    return None
            return data, "image/jpeg", "jpg"
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.warning("Skipping unsupported/invalid tweet image: %s", exc)
        return None


async def _download_bounded(client: httpx.AsyncClient, url: str) -> bytes | None:
    current_url = url
    for hop in range(MAX_MEDIA_REDIRECTS + 1):
        try:
            current_url = await validate_media_url_async(current_url)
        except URLValidationError as exc:
            logger.warning("Blocked disallowed media URL (hop %d): %s", hop, exc)
            return None

        try:
            async with client.stream("GET", current_url, follow_redirects=False) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location or hop >= MAX_MEDIA_REDIRECTS:
                        logger.warning(
                            "Rejecting media redirect (HTTP %s, hop %d) for %s",
                            resp.status_code,
                            hop,
                            current_url,
                        )
                        return None
                    current_url = urljoin(current_url, location.strip())
                    continue

                if resp.status_code != 200:
                    logger.warning("Media fetch returned HTTP %s for %s", resp.status_code, current_url)
                    return None
                content_len = resp.headers.get("content-length")
                if content_len:
                    try:
                        if int(content_len) > MAX_MEDIA_FILE_BYTES:
                            logger.warning("Skipping media > 4 MiB (%s bytes): %s", content_len, current_url)
                            return None
                    except ValueError:
                        pass
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_MEDIA_FILE_BYTES:
                        logger.warning("Skipping media exceeding 4 MiB while streaming: %s", current_url)
                        return None
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError as exc:
            logger.warning("Failed to download tweet media %s: %s", current_url, exc)
            return None
        except Exception as exc:
            logger.warning("Unexpected media fetch error for %s: %s", current_url, exc)
            return None
    return None


async def fetch_and_prepare_tweet_images(
    tweet: dict[str, Any],
    *,
    http_client: httpx.AsyncClient | None = None,
    max_images: int = MAX_VISION_IMAGES_PER_TWEET,
) -> tuple[list[ImageAssetPart], list[dict[str, Any]]]:
    """Download and prepare up to `max_images` valid images for a tweet's Jev Vision state."""
    candidates = extract_tweet_media_candidates(tweet, max_images=max_images)
    if not candidates:
        return [], []

    should_close = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=MEDIA_FETCH_TIMEOUT_SECONDS,
        follow_redirects=False,
        headers={"User-Agent": "Clean-X/0.1 (Jev-Vision-Fetcher)"},
    )

    async def _fetch_one(cand: MediaCandidate) -> tuple[MediaCandidate, tuple[bytes, str, str] | None]:
        raw = await _download_bounded(client, cand.url)
        if raw is None and cand.fallback_url and cand.fallback_url != cand.url:
            raw = await _download_bounded(client, cand.fallback_url)
        if raw is None:
            return cand, None
        prepared = prepare_image_bytes(raw)
        if prepared is None and cand.fallback_url and cand.fallback_url != cand.url:
            raw_fb = await _download_bounded(client, cand.fallback_url)
            if raw_fb is not None:
                prepared = prepare_image_bytes(raw_fb)
        return cand, prepared

    try:
        results = await asyncio.gather(*(_fetch_one(c) for c in candidates))
    finally:
        if should_close:
            await client.aclose()

    assets: list[ImageAssetPart] = []
    media_entries: list[dict[str, Any]] = []
    for cand, prepared in results:
        if prepared is None:
            continue
        img_bytes, content_type, ext = prepared
        idx = len(assets)
        ref = str(uuid.uuid4())
        part_name = f"media_{idx}"
        assets.append(
            ImageAssetPart(
                ref=ref,
                part_name=part_name,
                filename=f"{part_name}.{ext}",
                content_type=content_type,
                data=img_bytes,
            )
        )
        entry: dict[str, Any] = {
            "index": idx,
            "source": cand.source,
            "media_type": cand.media_type,
            "image": ref,
        }
        if cand.alt_text:
            entry["alt_text"] = cand.alt_text[:200]
        media_entries.append(entry)

    return assets, media_entries
