/* Clean-X Session Sync — Manifest V3 Background Auto-Sync Service Worker */
"use strict";

const DEBOUNCE_MS = 5000;
const WATCHED_COOKIES = new Set(["auth_token", "ct0"]);

let syncTimerId = null;

function isXDomain(domain) {
  const d = String(domain || "").toLowerCase().replace(/^\./, "");
  return d === "x.com" || d.endsWith(".x.com") || d === "twitter.com" || d.endsWith(".twitter.com");
}

function normalizeServerUrl(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return null;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.username || parsed.password) return null;
  const protocol = parsed.protocol.toLowerCase();
  const host = parsed.hostname.toLowerCase();
  if (protocol === "https:") return parsed.origin;
  if (protocol === "http:" && (host === "localhost" || host === "127.0.0.1")) {
    return parsed.origin;
  }
  return null;
}

async function sha256Hex(text) {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

async function readXCookies() {
  const [xCookies, twCookies] = await Promise.all([
    chrome.cookies.getAll({ domain: "x.com" }).catch(() => []),
    chrome.cookies.getAll({ domain: "twitter.com" }).catch(() => []),
  ]);

  const map = new Map();
  for (const c of twCookies) {
    if (c && c.name && c.value) {
      map.set(c.name, c.value);
    }
  }
  for (const c of xCookies) {
    if (c && c.name && c.value) {
      map.set(c.name, c.value);
    }
  }

  const authToken = map.get("auth_token") || "";
  const ct0 = map.get("ct0") || "";
  if (!authToken || !ct0) {
    return null;
  }

  const cookieString = Array.from(map.entries())
    .map(([k, v]) => `${k}=${v}`)
    .join("; ");

  return { authToken, ct0, cookieString };
}

async function performAutoSync() {
  syncTimerId = null;

  const state = await chrome.storage.local.get([
    "serverUrl",
    "syncToken",
    "autoSync",
    "lastCookieHash",
    "screenName",
  ]);

  if (!state.autoSync || !state.syncToken || !state.serverUrl) {
    return;
  }

  const origin = normalizeServerUrl(state.serverUrl);
  if (!origin) {
    return;
  }

  const hasPerm = await chrome.permissions
    .contains({ origins: [`${origin}/*`] })
    .catch(() => false);
  if (!hasPerm) {
    return;
  }

  const creds = await readXCookies();
  if (!creds) {
    return;
  }

  const cookieHash = await sha256Hex(`${creds.authToken}:${creds.ct0}`);
  if (cookieHash === state.lastCookieHash) {
    return;
  }

  try {
    const resp = await fetch(`${origin}/api/twitter/credentials`, {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${state.syncToken}`,
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        auth_token: creds.authToken,
        ct0: creds.ct0,
        cookie_string: creds.cookieString,
      }),
    });

    if (resp.status === 401 || resp.status === 403) {
      await chrome.storage.local.set({
        autoSync: false,
        lastError: "Auto-sync paused because your sync token was revoked. Open the extension to re-pair.",
      });
      return;
    }

    if (!resp.ok) {
      return;
    }

    const data = await resp.json().catch(() => ({}));
    const patch = {
      lastCookieHash: cookieHash,
      lastSyncedAt: new Date().toISOString(),
      lastError: "",
    };
    if (typeof data.screen_name === "string" && data.screen_name.trim()) {
      patch.screenName = data.screen_name.replace(/^@/, "");
    }
    await chrome.storage.local.set(patch);
  } catch {
    // Transient network error — leave lastCookieHash untouched so next rotation retries
  }
}

chrome.cookies.onChanged.addListener((changeInfo) => {
  if (!changeInfo || changeInfo.removed || !changeInfo.cookie) {
    return;
  }
  const { name, domain } = changeInfo.cookie;
  if (!WATCHED_COOKIES.has(name) || !isXDomain(domain)) {
    return;
  }
  if (syncTimerId !== null) {
    clearTimeout(syncTimerId);
  }
  syncTimerId = setTimeout(() => {
    void performAutoSync();
  }, DEBOUNCE_MS);
});
