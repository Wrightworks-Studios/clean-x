"""Strict outbound URL, hostname, and resolved-IP validation to prevent SSRF and key exfiltration."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

ALLOWED_MEDIA_HOSTS = frozenset({"pbs.twimg.com", "abs.twimg.com", "ton.twimg.com"})

_BLOCKED_EXACT_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
    }
)
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".localdomain",
    ".internal",
    ".home.arpa",
)


class URLValidationError(ValueError):
    """Raised when an outbound URL fails scheme, host allowlist, or IP safety checks."""


def _has_control_or_whitespace(value: str) -> bool:
    return any(ord(ch) <= 32 or ord(ch) == 127 for ch in value)


def is_public_ip(ip_str: str) -> bool:
    """Return True iff `ip_str` is a globally routable public unicast IP (v4 or v6)."""
    clean_ip = ip_str.split("%", 1)[0].strip()
    try:
        ip = ipaddress.ip_address(clean_ip)
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def resolve_host_ips(hostname: str, port: int) -> list[str]:
    """Resolve `hostname` to a deduplicated list of IP address strings."""
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise URLValidationError(f"Could not resolve hostname '{hostname}'.") from exc

    ips: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        if ip_str and ip_str not in seen:
            seen.add(ip_str)
            ips.append(ip_str)
    if not ips:
        raise URLValidationError(f"Hostname '{hostname}' did not resolve to any IP address.")
    return ips


async def resolve_host_ips_async(hostname: str, port: int) -> list[str]:
    """Async wrapper around `resolve_host_ips` so callers never block the event loop."""
    return await asyncio.to_thread(resolve_host_ips, hostname, port)


def _parse_and_check_llm_url_structure(url: str, *, allow_private: bool) -> tuple[str, str, int]:
    clean = str(url or "").strip().rstrip("/")
    if not clean:
        raise URLValidationError("LLM base URL cannot be empty.")
    if len(clean) > 300:
        raise URLValidationError("LLM base URL is too long (max 300 characters).")
    if _has_control_or_whitespace(clean):
        raise URLValidationError("LLM base URL must not contain whitespace or control characters.")

    try:
        parsed = urlparse(clean)
    except Exception as exc:
        raise URLValidationError("Invalid LLM base URL.") from exc

    allowed_schemes = {"https", "http"} if allow_private else {"https"}
    scheme = (parsed.scheme or "").lower()
    if scheme not in allowed_schemes:
        if allow_private:
            raise URLValidationError("LLM base URL must use https:// or http://.")
        raise URLValidationError(
            "LLM base URL must use https:// (set ALLOW_PRIVATE_LLM_BASE_URLS=true as admin for local HTTP endpoints)."
        )

    if parsed.username is not None or parsed.password is not None:
        raise URLValidationError("LLM base URL must not contain embedded credentials.")
    if parsed.query or parsed.fragment:
        raise URLValidationError("LLM base URL must not include query parameters or URL fragments.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise URLValidationError("LLM base URL must include a valid hostname.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise URLValidationError("LLM base URL has an invalid port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise URLValidationError("LLM base URL port must be between 1 and 65535.")

    resolved_port = port or (443 if scheme == "https" else 80)

    if not allow_private:
        if hostname in _BLOCKED_EXACT_HOSTS or any(hostname.endswith(sfx) for sfx in _BLOCKED_HOST_SUFFIXES):
            raise URLValidationError("Private or local hostnames are not permitted for LLM base URLs.")
        try:
            ipaddress.ip_address(hostname)
            is_literal = True
        except ValueError:
            is_literal = False

        if is_literal and not is_public_ip(hostname):
            raise URLValidationError("Private, loopback, link-local, or reserved IP addresses are not permitted.")

    return clean, hostname, resolved_port


def _check_resolved_ips_public(ips: list[str], *, label: str) -> None:
    for ip_str in ips:
        if not is_public_ip(ip_str):
            raise URLValidationError(
                f"{label} resolves to a private, loopback, link-local, or non-public IP address."
            )


def validate_llm_base_url(url: str, *, allow_private: bool = False) -> str:
    """Strictly validate a custom Digest LLM base URL (sync, with DNS resolution)."""
    clean, hostname, port = _parse_and_check_llm_url_structure(url, allow_private=allow_private)
    if not allow_private:
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            ips = resolve_host_ips(hostname, port)
            _check_resolved_ips_public(ips, label="LLM base URL")
    return clean


async def validate_llm_base_url_async(url: str, *, allow_private: bool = False) -> str:
    """Strictly validate a custom Digest LLM base URL (async, with DNS resolution)."""
    clean, hostname, port = _parse_and_check_llm_url_structure(url, allow_private=allow_private)
    if not allow_private:
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            ips = await resolve_host_ips_async(hostname, port)
            _check_resolved_ips_public(ips, label="LLM base URL")
    return clean


def _parse_and_check_media_url_structure(url: str) -> tuple[str, str, int]:
    clean = str(url or "").strip()
    if not clean or len(clean) > 2048 or _has_control_or_whitespace(clean):
        raise URLValidationError("Invalid media URL.")
    try:
        parsed = urlparse(clean)
    except Exception as exc:
        raise URLValidationError("Invalid media URL.") from exc

    if (parsed.scheme or "").lower() != "https":
        raise URLValidationError("Media URLs must use https://.")
    if parsed.username is not None or parsed.password is not None:
        raise URLValidationError("Media URLs must not contain credentials.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if hostname not in ALLOWED_MEDIA_HOSTS:
        raise URLValidationError(f"Media host '{hostname}' is not in the allowed twimg host allowlist.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise URLValidationError("Invalid port in media URL.") from exc
    if port is not None and port != 443:
        raise URLValidationError("Media URLs must use standard HTTPS port 443.")

    return clean, hostname, 443


def validate_media_url(url: str, *, resolve_dns: bool = False) -> str:
    """Validate a tweet media URL against strict HTTPS + twimg allowlist (optionally resolving DNS)."""
    clean, hostname, port = _parse_and_check_media_url_structure(url)
    if resolve_dns:
        ips = resolve_host_ips(hostname, port)
        _check_resolved_ips_public(ips, label="Media URL")
    return clean


async def validate_media_url_async(url: str) -> str:
    """Validate a tweet media URL against HTTPS + twimg allowlist + public DNS-resolved IPs."""
    clean, hostname, port = _parse_and_check_media_url_structure(url)
    ips = await resolve_host_ips_async(hostname, port)
    _check_resolved_ips_public(ips, label="Media URL")
    return clean
