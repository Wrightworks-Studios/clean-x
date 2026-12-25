/**
 * Client-side parser for extracting X.com credentials from DevTools "Copy as cURL"
 * commands (bash or Windows cmd), raw HTTP headers, or Cookie strings.
 *
 * Mirrors backend/app/cookie_parser.py for instant live validation feedback.
 * SECURITY: Never log raw inputs, cookie strings, auth_token, or ct0 values.
 */

export type DetectedCookieFormat =
  | "empty"
  | "curl_bash"
  | "curl_cmd"
  | "http_headers"
  | "cookie_header"
  | "cookie_string"
  | "unknown";

export interface ParsedCookieInput {
  detectedFormat: DetectedCookieFormat;
  authToken: string | null;
  ct0: string | null;
  cookieString: string | null;
  ct0FromCsrfHeader: boolean;
  cookieCount: number;
  missing: Array<"auth_token" | "ct0">;
  valid: boolean;
  summary: string;
  hint: string | null;
}

const MAX_RAW_INPUT_LENGTH = 131_072;
const CURL_START_RE = /^\s*curl(?:\.exe)?(?=\s)/i;
const CMD_CONTINUATION_RE = /\^[ \t]*\r?\n/g;
const CMD_MARKER_RE = /\^"|\^[ \t]*\r?\n/;
const CONTROL_CHAR_RE = /[\x00-\x1f\x7f]/g;
const COOKIE_NAME_RE = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/;

function sanitizeCookieHeader(raw: string): string {
  let cleaned = raw.replace(/\r/g, "").replace(/\n/g, "").replace(/\x00/g, "").trim();
  if (cleaned.toLowerCase().startsWith("cookie:")) {
    cleaned = cleaned.slice(cleaned.indexOf(":") + 1).trim();
  }
  return cleaned;
}

function unquoteCookieValue(val: string): string {
  const v = val.trim();
  if (v.length >= 2 && v.startsWith('"') && v.endsWith('"')) {
    return v.slice(1, -1);
  }
  return v;
}

export function parseCookiePairs(raw: string): Map<string, string> {
  const parsed = new Map<string, string>();
  const cleaned = sanitizeCookieHeader(raw);
  for (const part of cleaned.split(";")) {
    const item = part.trim();
    const eqIdx = item.indexOf("=");
    if (!item || eqIdx <= 0) continue;
    const k = item.slice(0, eqIdx).trim();
    let v = item.slice(eqIdx + 1).trim();
    if (!k || !COOKIE_NAME_RE.test(k)) continue;
    if (k === "auth_token" || k === "ct0") {
      v = unquoteCookieValue(v);
    }
    v = v.replace(CONTROL_CHAR_RE, "");
    if (v) {
      parsed.set(k, v);
    }
  }
  return parsed;
}

function decodeAnsiCEscape(text: string, idx: number): [string, number] {
  if (idx >= text.length) return ["\\", idx];
  const ch = text[idx];
  const simple: Record<string, string> = {
    a: "\x07",
    b: "\b",
    e: "\x1b",
    E: "\x1b",
    f: "\f",
    n: "\n",
    r: "\r",
    t: "\t",
    v: "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
  };
  if (ch in simple) {
    return [simple[ch], idx + 1];
  }
  if (ch === "x") {
    const m = text.slice(idx + 1, idx + 3).match(/^[0-9a-fA-F]{1,2}/);
    if (m) return [String.fromCharCode(parseInt(m[0], 16)), idx + 1 + m[0].length];
    return ["x", idx + 1];
  }
  if (ch === "u") {
    const m = text.slice(idx + 1, idx + 5).match(/^[0-9a-fA-F]{1,4}/);
    if (m) return [String.fromCodePoint(parseInt(m[0], 16)), idx + 1 + m[0].length];
    return ["u", idx + 1];
  }
  if (ch === "U") {
    const m = text.slice(idx + 1, idx + 9).match(/^[0-9a-fA-F]{1,8}/);
    if (m) {
      const code = parseInt(m[0], 16);
      if (code >= 0 && code <= 0x10ffff) {
        return [String.fromCodePoint(code), idx + 1 + m[0].length];
      }
    }
    return ["U", idx + 1];
  }
  if (ch >= "0" && ch <= "7") {
    const m = text.slice(idx, idx + 3).match(/^[0-7]{1,3}/);
    if (m) return [String.fromCharCode(parseInt(m[0], 8) & 0xff), idx + m[0].length];
  }
  return [ch, idx + 1];
}

function tokenizeCurlBash(raw: string): string[] {
  const tokens: string[] = [];
  let buf = "";
  let inToken = false;
  let i = 0;
  const n = raw.length;

  while (i < n) {
    const ch = raw[i];

    if (ch === " " || ch === "\t" || ch === "\r" || ch === "\n") {
      if (inToken) {
        tokens.push(buf);
        buf = "";
        inToken = false;
      }
      i += 1;
      continue;
    }

    if (ch === "\\") {
      if (i + 1 < n && raw[i + 1] === "\n") {
        i += 2;
        continue;
      }
      if (i + 2 < n && raw[i + 1] === "\r" && raw[i + 2] === "\n") {
        i += 3;
        continue;
      }
      inToken = true;
      if (i + 1 < n) {
        buf += raw[i + 1];
        i += 2;
      } else {
        buf += "\\";
        i += 1;
      }
      continue;
    }

    if (ch === "$" && i + 1 < n && raw[i + 1] === "'") {
      inToken = true;
      i += 2;
      while (i < n) {
        const c = raw[i];
        if (c === "'") {
          i += 1;
          break;
        }
        if (c === "\\") {
          const [decoded, nextIdx] = decodeAnsiCEscape(raw, i + 1);
          buf += decoded;
          i = nextIdx;
        } else {
          buf += c;
          i += 1;
        }
      }
      continue;
    }

    if (ch === "'") {
      inToken = true;
      i += 1;
      while (i < n) {
        const c = raw[i];
        if (c === "'") {
          i += 1;
          break;
        }
        buf += c;
        i += 1;
      }
      continue;
    }

    if (ch === '"') {
      inToken = true;
      i += 1;
      while (i < n) {
        const c = raw[i];
        if (c === '"') {
          i += 1;
          break;
        }
        if (c === "\\") {
          if (i + 1 < n && raw[i + 1] === "\n") {
            i += 2;
            continue;
          }
          if (i + 2 < n && raw[i + 1] === "\r" && raw[i + 2] === "\n") {
            i += 3;
            continue;
          }
          if (i + 1 < n && (raw[i + 1] === '"' || raw[i + 1] === "\\" || raw[i + 1] === "$" || raw[i + 1] === "`")) {
            buf += raw[i + 1];
            i += 2;
            continue;
          }
        }
        buf += c;
        i += 1;
      }
      continue;
    }

    inToken = true;
    buf += ch;
    i += 1;
  }

  if (inToken) {
    tokens.push(buf);
  }
  return tokens;
}

function tokenizeCurlCmd(raw: string): string[] {
  const joined = raw.replace(CMD_CONTINUATION_RE, "");
  const tokens: string[] = [];
  let buf = "";
  let inToken = false;
  let i = 0;
  const n = joined.length;

  while (i < n) {
    const ch = joined[i];

    if (ch === " " || ch === "\t" || ch === "\r" || ch === "\n") {
      if (inToken) {
        tokens.push(buf);
        buf = "";
        inToken = false;
      }
      i += 1;
      continue;
    }

    if (ch === "^" && i + 1 < n && joined[i + 1] === '"') {
      inToken = true;
      i += 2;
      while (i < n) {
        if (joined[i] === "\\" && i + 2 < n && joined[i + 1] === "^" && joined[i + 2] === '"') {
          buf += '"';
          i += 3;
          continue;
        }
        if (joined[i] === "^" && i + 2 < n && joined[i + 1] === "\\" && joined[i + 2] === '"') {
          buf += '"';
          i += 3;
          continue;
        }
        if (joined[i] === "^" && i + 1 < n && joined[i + 1] === '"') {
          i += 2;
          break;
        }
        if (joined[i] === "^" && i + 1 < n) {
          buf += joined[i + 1];
          i += 2;
          continue;
        }
        buf += joined[i];
        i += 1;
      }
      continue;
    }

    if (ch === '"') {
      inToken = true;
      i += 1;
      while (i < n) {
        if (joined[i] === "\\" && i + 1 < n && joined[i + 1] === '"') {
          buf += '"';
          i += 2;
          continue;
        }
        if (joined[i] === '"' && i + 1 < n && joined[i + 1] === '"') {
          buf += '"';
          i += 2;
          continue;
        }
        if (joined[i] === '"') {
          i += 1;
          break;
        }
        if (joined[i] === "^" && i + 1 < n && "%&|<>^!".includes(joined[i + 1])) {
          buf += joined[i + 1];
          i += 2;
          continue;
        }
        buf += joined[i];
        i += 1;
      }
      continue;
    }

    if (ch === "^" && i + 1 < n) {
      inToken = true;
      buf += joined[i + 1];
      i += 2;
      continue;
    }

    inToken = true;
    buf += ch;
    i += 1;
  }

  if (inToken) {
    tokens.push(buf);
  }
  return tokens;
}

function extractFromCurlTokens(tokens: string[]): { cookieParts: string[]; csrfToken: string | null } {
  const cookieParts: string[] = [];
  let csrfToken: string | null = null;

  const consumeHeader = (headerVal: string) => {
    const colonIdx = headerVal.indexOf(":");
    if (colonIdx <= 0) return;
    const name = headerVal.slice(0, colonIdx).trim().toLowerCase();
    const val = headerVal.slice(colonIdx + 1).trim();
    if (name === "cookie" && val) {
      cookieParts.push(val);
    } else if (name === "x-csrf-token" && val && !csrfToken) {
      csrfToken = unquoteCookieValue(val);
    }
  };

  const consumeCookieArg = (argVal: string) => {
    const clean = argVal.trim();
    if (clean.includes("=")) {
      cookieParts.push(clean);
    }
  };

  let i = 1;
  while (i < tokens.length) {
    const tok = tokens[i];
    if (tok === "-H" || tok === "--header") {
      if (i + 1 < tokens.length) {
        consumeHeader(tokens[i + 1]);
        i += 2;
        continue;
      }
    } else if (tok.startsWith("--header=")) {
      consumeHeader(tok.slice("--header=".length));
    } else if (tok === "-b" || tok === "--cookie") {
      if (i + 1 < tokens.length) {
        consumeCookieArg(tokens[i + 1]);
        i += 2;
        continue;
      }
    } else if (tok.startsWith("--cookie=")) {
      consumeCookieArg(tok.slice("--cookie=".length));
    } else if (tok.startsWith("-b") && tok.length > 2 && tok.slice(2).includes("=")) {
      consumeCookieArg(tok.slice(2));
    }
    i += 1;
  }

  return { cookieParts, csrfToken };
}

function tryExtractHttpHeaders(raw: string): { cookieParts: string[]; csrfToken: string | null } | null {
  const lines = raw
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length < 2) return null;

  const cookieParts: string[] = [];
  let csrfToken: string | null = null;
  let headerLike = 0;

  for (const ln of lines) {
    const colonIdx = ln.indexOf(":");
    if (colonIdx <= 0) continue;
    const name = ln.slice(0, colonIdx).trim().toLowerCase();
    if (!name || !/^[a-z0-9-]+$/.test(name)) continue;
    headerLike += 1;
    const val = ln.slice(colonIdx + 1).trim();
    if (name === "cookie" && val) {
      cookieParts.push(val);
    } else if (name === "x-csrf-token" && val && !csrfToken) {
      csrfToken = unquoteCookieValue(val);
    }
  }

  if (headerLike >= 2 && (cookieParts.length > 0 || csrfToken)) {
    return { cookieParts, csrfToken };
  }
  return null;
}

function formatLabel(format: DetectedCookieFormat): string {
  switch (format) {
    case "curl_bash":
      return "cURL command";
    case "curl_cmd":
      return "Windows cURL (cmd) command";
    case "http_headers":
      return "HTTP headers";
    case "cookie_header":
      return "Cookie header";
    case "cookie_string":
      return "Cookie string";
    default:
      return "input";
  }
}

function finalizeResult(
  detectedFormat: DetectedCookieFormat,
  cookieParts: string[],
  csrfToken: string | null
): ParsedCookieInput {
  const merged = new Map<string, string>();
  for (const part of cookieParts) {
    for (const [k, v] of parseCookiePairs(part).entries()) {
      merged.set(k, v);
    }
  }

  const authToken = merged.get("auth_token") || null;
  let ct0 = merged.get("ct0") || null;
  let ct0FromCsrfHeader = false;

  if (!ct0 && csrfToken) {
    const cleanCsrf = unquoteCookieValue(csrfToken).replace(CONTROL_CHAR_RE, "").trim();
    if (cleanCsrf && !/\s/.test(cleanCsrf)) {
      ct0 = cleanCsrf;
      merged.set("ct0", cleanCsrf);
      ct0FromCsrfHeader = true;
    }
  }

  if (authToken && /\s/.test(authToken)) {
    return {
      detectedFormat,
      authToken: null,
      ct0,
      cookieString: null,
      ct0FromCsrfHeader,
      cookieCount: merged.size,
      missing: ["auth_token"],
      valid: false,
      summary: "Invalid auth_token value",
      hint: "Extracted auth_token contains unexpected whitespace.",
    };
  }

  if (ct0 && /\s/.test(ct0)) {
    return {
      detectedFormat,
      authToken,
      ct0: null,
      cookieString: null,
      ct0FromCsrfHeader,
      cookieCount: merged.size,
      missing: ["ct0"],
      valid: false,
      summary: "Invalid ct0 value",
      hint: "Extracted ct0 contains unexpected whitespace.",
    };
  }

  const missing: Array<"auth_token" | "ct0"> = [];
  if (!authToken) missing.push("auth_token");
  if (!ct0) missing.push("ct0");

  const cookieString =
    merged.size > 0
      ? Array.from(merged.entries())
          .map(([k, v]) => `${k}=${v}`)
          .join("; ")
      : null;

  const valid = Boolean(authToken && ct0);
  const label = formatLabel(detectedFormat);

  if (valid) {
    const csrfNote = ct0FromCsrfHeader ? " (ct0 via x-csrf-token)" : "";
    return {
      detectedFormat,
      authToken,
      ct0,
      cookieString,
      ct0FromCsrfHeader,
      cookieCount: merged.size,
      missing: [],
      valid: true,
      summary: `✓ Detected ${label} — found auth_token & ct0${csrfNote}`,
      hint: null,
    };
  }

  let hint: string;
  if (missing.length === 2) {
    hint =
      detectedFormat === "curl_bash" || detectedFormat === "curl_cmd"
        ? "Detected cURL command, but missing both auth_token and ct0. Make sure you are signed into x.com and copy an authenticated X API request."
        : "Missing both auth_token and ct0. Paste a full Copy as cURL command or a Cookie header containing auth_token and ct0.";
  } else if (missing.includes("auth_token")) {
    hint = "Found ct0, but missing auth_token. Make sure you copied a signed-in x.com request (not a logged-out request).";
  } else {
    hint = "Found auth_token, but missing ct0 (or x-csrf-token header).";
  }

  return {
    detectedFormat,
    authToken,
    ct0,
    cookieString,
    ct0FromCsrfHeader,
    cookieCount: merged.size,
    missing,
    valid: false,
    summary: `Missing ${missing.join(" & ")}`,
    hint,
  };
}

export function parseCookieInput(raw: string): ParsedCookieInput {
  if (!raw || !raw.trim()) {
    return {
      detectedFormat: "empty",
      authToken: null,
      ct0: null,
      cookieString: null,
      ct0FromCsrfHeader: false,
      cookieCount: 0,
      missing: ["auth_token", "ct0"],
      valid: false,
      summary: "",
      hint: null,
    };
  }

  if (raw.length > MAX_RAW_INPUT_LENGTH) {
    return {
      detectedFormat: "unknown",
      authToken: null,
      ct0: null,
      cookieString: null,
      ct0FromCsrfHeader: false,
      cookieCount: 0,
      missing: ["auth_token", "ct0"],
      valid: false,
      summary: "Input too large",
      hint: "Input exceeds 128 KB limit.",
    };
  }

  const stripped = raw.trim();

  if (CURL_START_RE.test(stripped)) {
    const isCmd = CMD_MARKER_RE.test(stripped);
    const tokens = isCmd ? tokenizeCurlCmd(stripped) : tokenizeCurlBash(stripped);
    const { cookieParts, csrfToken } = extractFromCurlTokens(tokens);
    return finalizeResult(isCmd ? "curl_cmd" : "curl_bash", cookieParts, csrfToken);
  }

  if (stripped.includes("\n")) {
    const hdr = tryExtractHttpHeaders(stripped);
    if (hdr) {
      return finalizeResult("http_headers", hdr.cookieParts, hdr.csrfToken);
    }
  }

  if (stripped.toLowerCase().startsWith("cookie:")) {
    return finalizeResult("cookie_header", [stripped], null);
  }

  if (stripped.includes("=")) {
    return finalizeResult("cookie_string", [stripped], null);
  }

  return {
    detectedFormat: "unknown",
    authToken: null,
    ct0: null,
    cookieString: null,
    ct0FromCsrfHeader: false,
    cookieCount: 0,
    missing: ["auth_token", "ct0"],
    valid: false,
    summary: "Unrecognized format",
    hint: "Paste a DevTools 'Copy as cURL' command (bash or cmd) or a raw Cookie header containing auth_token and ct0.",
  };
}
