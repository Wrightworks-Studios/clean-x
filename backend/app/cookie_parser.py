"""Server-side parser for extracting X.com credentials from cURL commands or Cookie headers.

Supports:
- Chrome / Brave / Edge / Firefox / Safari "Copy as cURL (bash)" (-H 'cookie: ...', -b '...',
  --cookie '...', multiline backslash continuations, ANSI-C $'...' quoting)
- Windows "Copy as cURL (cmd)" (-H ^"cookie: ...^", -b ^"...^", ^ line continuations)
- Raw `Cookie: auth_token=...; ct0=...` header or plain `auth_token=...; ct0=...` string
- Multiline raw HTTP request headers block
- `x-csrf-token` header fallback for `ct0` when `ct0` is omitted from the cookie string

SECURITY: Never log raw inputs, cookie strings, auth_token, or ct0 values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_RAW_INPUT_LENGTH = 131_072  # 128 KiB ceiling against accidental huge pastes / DoS

_CURL_START_RE = re.compile(r"^\s*curl(?:\.exe)?(?=\s)", re.IGNORECASE)
_CMD_CONTINUATION_RE = re.compile(r"\^[ \t]*\r?\n")
_CMD_MARKER_RE = re.compile(r'\^"|\^[ \t]*\r?\n')
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_COOKIE_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


@dataclass
class ParsedXCredentials:
    detected_format: str  # curl_bash | curl_cmd | http_headers | cookie_header | cookie_string | empty | unknown
    auth_token: str | None = None
    ct0: str | None = None
    cookie_string: str | None = None
    ct0_from_csrf_header: bool = False
    cookie_count: int = 0
    missing: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def valid(self) -> bool:
        return bool(self.auth_token and self.ct0 and not self.error)


def sanitize_cookie_header(raw: str) -> str:
    cleaned = raw.replace("\r", "").replace("\n", "").replace("\x00", "").strip()
    if cleaned.lower().startswith("cookie:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    return cleaned


def unquote_cookie_value(val: str) -> str:
    v = val.strip()
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return v[1:-1]
    return v


def parse_cookie_pairs(raw: str) -> dict[str, str]:
    """Parse a semicolon-delimited cookie string into ordered key/value pairs."""
    parsed: dict[str, str] = {}
    cleaned = sanitize_cookie_header(raw)
    for part in cleaned.split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k or not _COOKIE_NAME_RE.match(k):
            continue
        if k in ("auth_token", "ct0"):
            v = unquote_cookie_value(v)
        # Strip any stray control characters from values
        v = _CONTROL_CHAR_RE.sub("", v)
        if v:
            parsed[k] = v
    return parsed


def _decode_ansi_c_escape(text: str, idx: int) -> tuple[str, int]:
    """Decode one escape sequence inside bash $'...' starting at the char after '\\'."""
    if idx >= len(text):
        return "\\", idx
    ch = text[idx]
    simple = {
        "a": "\a",
        "b": "\b",
        "e": "\x1b",
        "E": "\x1b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "v": "\v",
        "\\": "\\",
        "'": "'",
        '"': '"',
        "?": "?",
    }
    if ch in simple:
        return simple[ch], idx + 1
    if ch == "x":
        m = re.match(r"[0-9a-fA-F]{1,2}", text[idx + 1 : idx + 3])
        if m:
            return chr(int(m.group(0), 16)), idx + 1 + len(m.group(0))
        return "x", idx + 1
    if ch == "u":
        m = re.match(r"[0-9a-fA-F]{1,4}", text[idx + 1 : idx + 5])
        if m:
            return chr(int(m.group(0), 16)), idx + 1 + len(m.group(0))
        return "u", idx + 1
    if ch == "U":
        m = re.match(r"[0-9a-fA-F]{1,8}", text[idx + 1 : idx + 9])
        if m:
            code = int(m.group(0), 16)
            if 0 <= code <= 0x10FFFF:
                return chr(code), idx + 1 + len(m.group(0))
        return "U", idx + 1
    if ch in "01234567":
        m = re.match(r"[0-7]{1,3}", text[idx : idx + 3])
        if m:
            return chr(int(m.group(0), 8) & 0xFF), idx + len(m.group(0))
    return ch, idx + 1


def _tokenize_curl_bash(raw: str) -> list[str]:
    """Tokenize a bash/POSIX cURL command supporting ', \", $'...', and \\ line continuations."""
    tokens: list[str] = []
    buf: list[str] = []
    in_token = False
    i = 0
    n = len(raw)

    while i < n:
        ch = raw[i]

        # Whitespace separates tokens
        if ch in " \t\r\n":
            if in_token:
                tokens.append("".join(buf))
                buf = []
                in_token = False
            i += 1
            continue

        # Backslash outside quotes
        if ch == "\\":
            if i + 1 < n and raw[i + 1] == "\n":
                i += 2
                continue
            if i + 2 < n and raw[i + 1] == "\r" and raw[i + 2] == "\n":
                i += 3
                continue
            in_token = True
            if i + 1 < n:
                buf.append(raw[i + 1])
                i += 2
            else:
                buf.append("\\")
                i += 1
            continue

        # ANSI-C quoting: $'...'
        if ch == "$" and i + 1 < n and raw[i + 1] == "'":
            in_token = True
            i += 2
            while i < n:
                c = raw[i]
                if c == "'":
                    i += 1
                    break
                if c == "\\":
                    decoded, next_i = _decode_ansi_c_escape(raw, i + 1)
                    buf.append(decoded)
                    i = next_i
                else:
                    buf.append(c)
                    i += 1
            continue

        # Single quotes: literal until next '
        if ch == "'":
            in_token = True
            i += 1
            while i < n:
                c = raw[i]
                if c == "'":
                    i += 1
                    break
                buf.append(c)
                i += 1
            continue

        # Double quotes
        if ch == '"':
            in_token = True
            i += 1
            while i < n:
                c = raw[i]
                if c == '"':
                    i += 1
                    break
                if c == "\\":
                    if i + 1 < n and raw[i + 1] == "\n":
                        i += 2
                        continue
                    if i + 2 < n and raw[i + 1] == "\r" and raw[i + 2] == "\n":
                        i += 3
                        continue
                    if i + 1 < n and raw[i + 1] in ('"', "\\", "$", "`"):
                        buf.append(raw[i + 1])
                        i += 2
                        continue
                buf.append(c)
                i += 1
            continue

        in_token = True
        buf.append(ch)
        i += 1

    if in_token:
        tokens.append("".join(buf))
    return tokens


def _tokenize_curl_cmd(raw: str) -> list[str]:
    """Tokenize a Windows cmd.exe "Copy as cURL (cmd)" command with ^ continuations and ^" quotes."""
    # Collapse caret line continuations first
    joined = _CMD_CONTINUATION_RE.sub("", raw)
    tokens: list[str] = []
    buf: list[str] = []
    in_token = False
    i = 0
    n = len(joined)

    while i < n:
        ch = joined[i]

        if ch in " \t\r\n":
            if in_token:
                tokens.append("".join(buf))
                buf = []
                in_token = False
            i += 1
            continue

        # Chrome/Brave Windows cmd caret-quoted argument: ^"...^"
        if ch == "^" and i + 1 < n and joined[i + 1] == '"':
            in_token = True
            i += 2
            while i < n:
                # Escaped inner quote forms: \^" or ^\" or \"
                if joined[i] == "\\" and i + 2 < n and joined[i + 1] == "^" and joined[i + 2] == '"':
                    buf.append('"')
                    i += 3
                    continue
                if joined[i] == "^" and i + 2 < n and joined[i + 1] == "\\" and joined[i + 2] == '"':
                    buf.append('"')
                    i += 3
                    continue
                if joined[i] == "^" and i + 1 < n and joined[i + 1] == '"':
                    i += 2
                    break
                if joined[i] == "^" and i + 1 < n:
                    buf.append(joined[i + 1])
                    i += 2
                    continue
                buf.append(joined[i])
                i += 1
            continue

        # Standard double-quoted argument in cmd
        if ch == '"':
            in_token = True
            i += 1
            while i < n:
                if joined[i] == "\\" and i + 1 < n and joined[i + 1] == '"':
                    buf.append('"')
                    i += 2
                    continue
                if joined[i] == '"' and i + 1 < n and joined[i + 1] == '"':
                    buf.append('"')
                    i += 2
                    continue
                if joined[i] == '"':
                    i += 1
                    break
                if joined[i] == "^" and i + 1 < n and joined[i + 1] in "%&|<>^!":
                    buf.append(joined[i + 1])
                    i += 2
                    continue
                buf.append(joined[i])
                i += 1
            continue

        # Caret escape outside quotes
        if ch == "^" and i + 1 < n:
            in_token = True
            buf.append(joined[i + 1])
            i += 2
            continue

        in_token = True
        buf.append(ch)
        i += 1

    if in_token:
        tokens.append("".join(buf))
    return tokens


def _extract_from_curl_tokens(tokens: list[str]) -> tuple[list[str], str | None]:
    """Extract Cookie values and optional x-csrf-token from tokenized cURL arguments."""
    cookie_parts: list[str] = []
    csrf_token: str | None = None

    def _consume_header(header_val: str) -> None:
        nonlocal csrf_token
        if ":" not in header_val:
            return
        name, val = header_val.split(":", 1)
        clean_name = name.strip().lower()
        clean_val = val.strip()
        if clean_name == "cookie" and clean_val:
            cookie_parts.append(clean_val)
        elif clean_name == "x-csrf-token" and clean_val and not csrf_token:
            csrf_token = unquote_cookie_value(clean_val)

    def _consume_cookie_arg(arg_val: str) -> None:
        clean_val = arg_val.strip()
        if "=" in clean_val:
            cookie_parts.append(clean_val)

    i = 1  # skip 'curl' / 'curl.exe'
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in ("-H", "--header"):
            if i + 1 < n:
                _consume_header(tokens[i + 1])
                i += 2
                continue
        elif tok.startswith("--header="):
            _consume_header(tok[len("--header=") :])
        elif tok in ("-b", "--cookie"):
            if i + 1 < n:
                _consume_cookie_arg(tokens[i + 1])
                i += 2
                continue
        elif tok.startswith("--cookie="):
            _consume_cookie_arg(tok[len("--cookie=") :])
        elif tok.startswith("-b") and len(tok) > 2 and "=" in tok[2:]:
            _consume_cookie_arg(tok[2:])
        i += 1

    return cookie_parts, csrf_token


def _try_extract_http_headers(raw: str) -> tuple[list[str], str | None] | None:
    """Detect a multiline raw HTTP request headers block containing Cookie / x-csrf-token."""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    cookie_parts: list[str] = []
    csrf_token: str | None = None
    header_like = 0
    for ln in lines:
        if ":" not in ln:
            continue
        name, val = ln.split(":", 1)
        clean_name = name.strip().lower()
        # HTTP header names contain only token chars (no spaces, no '=')
        if not clean_name or not re.match(r"^[a-z0-9\-]+$", clean_name):
            continue
        header_like += 1
        clean_val = val.strip()
        if clean_name == "cookie" and clean_val:
            cookie_parts.append(clean_val)
        elif clean_name == "x-csrf-token" and clean_val and not csrf_token:
            csrf_token = unquote_cookie_value(clean_val)
    if header_like >= 2 and (cookie_parts or csrf_token):
        return cookie_parts, csrf_token
    return None


def looks_like_curl_or_headers(raw: str | None) -> bool:
    """Quick predicate to check if a string is a cURL command or multiline HTTP header block."""
    if not raw:
        return False
    stripped = raw.strip()
    if _CURL_START_RE.match(stripped):
        return True
    if "\n" in stripped and _try_extract_http_headers(stripped) is not None:
        return True
    return False


def _finalize_result(
    detected_format: str,
    cookie_parts: list[str],
    csrf_token: str | None,
) -> ParsedXCredentials:
    merged: dict[str, str] = {}
    for part in cookie_parts:
        for k, v in parse_cookie_pairs(part).items():
            merged[k] = v

    auth_token = merged.get("auth_token") or None
    ct0 = merged.get("ct0") or None
    ct0_from_csrf = False

    if not ct0 and csrf_token:
        clean_csrf = _CONTROL_CHAR_RE.sub("", unquote_cookie_value(csrf_token)).strip()
        if clean_csrf and not any(ch.isspace() for ch in clean_csrf):
            ct0 = clean_csrf
            merged["ct0"] = clean_csrf
            ct0_from_csrf = True

    if auth_token and any(ch.isspace() for ch in auth_token):
        return ParsedXCredentials(
            detected_format=detected_format,
            error="Extracted auth_token contains invalid whitespace.",
            missing=["auth_token"],
        )
    if ct0 and any(ch.isspace() for ch in ct0):
        return ParsedXCredentials(
            detected_format=detected_format,
            error="Extracted ct0 contains invalid whitespace.",
            missing=["ct0"],
        )

    missing: list[str] = []
    if not auth_token:
        missing.append("auth_token")
    if not ct0:
        missing.append("ct0")

    cookie_string = "; ".join(f"{k}={v}" for k, v in merged.items()) if merged else None
    error: str | None = None
    if missing:
        if len(missing) == 2:
            if detected_format in ("curl_bash", "curl_cmd"):
                error = (
                    "Could not find auth_token or ct0 in this cURL command. "
                    "Make sure you are signed into x.com and copy an authenticated X request."
                )
            else:
                error = "Input must include both 'auth_token' and 'ct0' cookies."
        elif "auth_token" in missing:
            error = "Found ct0, but missing 'auth_token'. Make sure you copied a signed-in x.com request."
        else:
            error = "Found auth_token, but missing 'ct0' (or x-csrf-token header)."

    return ParsedXCredentials(
        detected_format=detected_format,
        auth_token=auth_token,
        ct0=ct0,
        cookie_string=cookie_string,
        ct0_from_csrf_header=ct0_from_csrf,
        cookie_count=len(merged),
        missing=missing,
        error=error,
    )


def parse_x_credentials_input(raw: str | None) -> ParsedXCredentials:
    """Parse X.com credentials from a cURL command (bash/cmd), HTTP headers, or Cookie string."""
    if not raw or not raw.strip():
        return ParsedXCredentials(
            detected_format="empty",
            missing=["auth_token", "ct0"],
            error="Paste a Copy as cURL command or Cookie header containing auth_token and ct0.",
        )

    if len(raw) > MAX_RAW_INPUT_LENGTH:
        return ParsedXCredentials(
            detected_format="unknown",
            missing=["auth_token", "ct0"],
            error="Input is too large (maximum 128 KB).",
        )

    stripped = raw.strip()

    # 1. cURL command (bash or Windows cmd)
    if _CURL_START_RE.match(stripped):
        is_cmd = bool(_CMD_MARKER_RE.search(stripped))
        if is_cmd:
            tokens = _tokenize_curl_cmd(stripped)
            cookie_parts, csrf_token = _extract_from_curl_tokens(tokens)
            return _finalize_result("curl_cmd", cookie_parts, csrf_token)
        tokens = _tokenize_curl_bash(stripped)
        cookie_parts, csrf_token = _extract_from_curl_tokens(tokens)
        return _finalize_result("curl_bash", cookie_parts, csrf_token)

    # 2. Multiline raw HTTP headers block
    if "\n" in stripped:
        hdr_res = _try_extract_http_headers(stripped)
        if hdr_res is not None:
            cookie_parts, csrf_token = hdr_res
            return _finalize_result("http_headers", cookie_parts, csrf_token)

    # 3. Single-line Cookie: header or plain cookie string
    if stripped.lower().startswith("cookie:"):
        return _finalize_result("cookie_header", [stripped], None)

    if "=" in stripped:
        return _finalize_result("cookie_string", [stripped], None)

    return ParsedXCredentials(
        detected_format="unknown",
        missing=["auth_token", "ct0"],
        error="Unrecognized format. Paste a DevTools 'Copy as cURL' command or a Cookie header.",
    )
