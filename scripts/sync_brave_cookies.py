#!/usr/bin/env python3
"""Sync local Brave (or Chrome/Firefox/Arc) X.com cookies to your Clean-X account.

Usage (recommended — pass your API token via CLEAN_X_TOKEN env var so it stays out of shell history):
    export CLEAN_X_TOKEN="cx_your_personal_api_token"
    python3 scripts/sync_brave_cookies.py \
        --url https://clean-x.yourdomain.com \
        --verify

Tip: If browser-cookie3 is not installed in your system Python, run via uv:
    CLEAN_X_TOKEN="cx_..." uv run --with browser-cookie3 python scripts/sync_brave_cookies.py \
        --url https://clean-x.yourdomain.com --verify
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

TWITTER_DOMAINS = {"x.com", "twitter.com", ".x.com", ".twitter.com"}

CHROMIUM_BASE_DIRS = {
    "brave": os.path.join("BraveSoftware", "Brave-Browser"),
    "chrome": os.path.join("Google", "Chrome"),
    "arc": os.path.join("Arc", "User Data"),
    "edge": "Microsoft Edge",
    "vivaldi": "Vivaldi",
}


def _is_twitter_domain(domain: str) -> bool:
    return domain in TWITTER_DOMAINS or domain.endswith(".x.com") or domain.endswith(".twitter.com")


def _extract_from_jar(jar: Any) -> dict[str, str] | None:
    auth_token = ""
    ct0 = ""
    all_cookies: dict[str, str] = {}
    for cookie in jar:
        domain = getattr(cookie, "domain", "") or ""
        if not _is_twitter_domain(domain):
            continue
        name = getattr(cookie, "name", "")
        value = getattr(cookie, "value", "")
        if not name or not value:
            continue
        all_cookies[name] = value
        if name == "auth_token":
            auth_token = value
        elif name == "ct0":
            ct0 = value

    if auth_token and ct0:
        cookie_string = "; ".join(f"{k}={v}" for k, v in all_cookies.items())
        return {
            "auth_token": auth_token,
            "ct0": ct0,
            "cookie_string": cookie_string,
        }
    return None


def _chromium_cookie_files(browser: str, profile: str | None) -> list[str]:
    base = CHROMIUM_BASE_DIRS.get(browser)
    if not base:
        return []
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        root = os.path.join(home, "Library", "Application Support", base)
    else:
        root = os.path.join(home, ".config", base)
    if not os.path.isdir(root):
        return []

    candidates: list[str] = []
    profiles = [profile] if profile else ["Default"] + [
        os.path.basename(p) for p in sorted(glob.glob(os.path.join(root, "Profile *")))
    ]
    for p in profiles:
        if not p:
            continue
        pdir = p if os.path.isabs(p) else os.path.join(root, p)
        for rel in ("Cookies", os.path.join("Network", "Cookies")):
            cf = os.path.join(pdir, rel)
            if os.path.isfile(cf):
                candidates.append(cf)
    return candidates


def extract_browser_cookies(browser: str, profile: str | None = None) -> dict[str, str]:
    try:
        import browser_cookie3  # type: ignore[import-not-found]
    except ImportError:
        print(
            "Error: 'browser-cookie3' is required to read local browser cookies.\n"
            "Install it with `pip install browser-cookie3` or run via:\n"
            "  uv run --with browser-cookie3 python scripts/sync_brave_cookies.py ...",
            file=sys.stderr,
        )
        sys.exit(2)

    loader = getattr(browser_cookie3, browser, None)
    if loader is None:
        print(f"Error: Unsupported browser '{browser}'", file=sys.stderr)
        sys.exit(2)

    if browser in CHROMIUM_BASE_DIRS:
        files = _chromium_cookie_files(browser, profile)
        for cf in files:
            try:
                jar = loader(cookie_file=cf)
            except Exception as exc:
                print(f"Warning: Could not read {cf}: {exc}", file=sys.stderr)
                continue
            creds = _extract_from_jar(jar)
            if creds:
                return creds

    # Fallback to browser_cookie3 default path discovery
    try:
        jar = loader()
        creds = _extract_from_jar(jar)
        if creds:
            return creds
    except Exception as exc:
        print(f"Error reading {browser} cookies: {exc}", file=sys.stderr)
        sys.exit(1)

    print(
        f"Error: No x.com cookies (auth_token + ct0) found in {browser}. Make sure you are signed into x.com.",
        file=sys.stderr,
    )
    sys.exit(1)


def _http_json(url: str, method: str, token: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP {exc.code} from {url}: {body}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"Network error contacting {url}: {exc}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync your local Brave (or Chrome/Firefox/Arc) X.com cookies to Clean-X."
    )
    parser.add_argument(
        "--url",
        default=os.getenv("CLEAN_X_URL") or os.getenv("X_CURATOR_URL") or "http://localhost:8080",
        help="Base URL of your Clean-X instance (or CLEAN_X_URL env var).",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("CLEAN_X_TOKEN") or os.getenv("X_CURATOR_TOKEN") or "",
        help="Your personal Clean-X API token (prefer CLEAN_X_TOKEN env var over CLI arg).",
    )
    parser.add_argument(
        "--browser",
        default="brave",
        choices=["brave", "chrome", "arc", "edge", "firefox", "vivaldi"],
        help="Browser to extract x.com cookies from (default: brave).",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Optional Chromium profile folder name (e.g. 'Default' or 'Profile 1').",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Call /api/twitter/test after uploading to confirm your connected @handle.",
    )
    parser.add_argument(
        "--allow-insecure-http",
        action="store_true",
        help="Explicitly allow plaintext http:// to non-localhost hosts (NOT recommended).",
    )
    args = parser.parse_args()

    if not args.token.strip():
        print("Error: Set CLEAN_X_TOKEN (recommended) or pass --token cx_...", file=sys.stderr)
        sys.exit(2)

    base = args.url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(base)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in {"http", "https"} or not host:
        print(f"Error: Invalid --url '{args.url}'. Expected https://... (or http://localhost:...).", file=sys.stderr)
        sys.exit(2)

    is_localhost = host in {"localhost", "127.0.0.1", "::1"}
    if scheme == "http" and not is_localhost:
        if not args.allow_insecure_http:
            print(
                f"Error: Refusing to send X session cookies and API token over plaintext HTTP to '{host}'.\n"
                "Use https:// instead, or pass --allow-insecure-http if you intentionally trust this local network.",
                file=sys.stderr,
            )
            sys.exit(2)
        print(
            f"Warning: Uploading X session cookies and API token over plaintext HTTP to '{host}' (--allow-insecure-http).",
            file=sys.stderr,
        )
    print(f"Extracting x.com cookies from {args.browser}...")
    creds = extract_browser_cookies(args.browser, args.profile)

    print(f"Uploading encrypted credentials to {base}/api/twitter/credentials...")
    _http_json(f"{base}/api/twitter/credentials", "PUT", args.token.strip(), creds)
    print("Saved X credentials to Clean-X.")

    if args.verify:
        print("Verifying connection with twitter-cli...")
        res = _http_json(f"{base}/api/twitter/test", "POST", args.token.strip(), {})
        status_info = res.get("status") or {}
        handle = status_info.get("screenName") or status_info.get("name") or "unknown"
        print(f"Verified read-only X connection as @{handle}.")


if __name__ == "__main__":
    main()
