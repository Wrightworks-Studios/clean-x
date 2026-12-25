/* Clean-X Session Sync — Popup Logic (Manifest V3, zero external dependencies) */
"use strict";

const STORAGE_KEYS = [
  "serverUrl",
  "syncToken",
  "autoSync",
  "screenName",
  "lastSyncedAt",
  "lastCookieHash",
  "lastError",
];

let currentXSession = null;
let storedState = {};
let showingRepairForm = false;

const els = {
  xStatusDot: document.getElementById("x-status-dot"),
  xStatusTitle: document.getElementById("x-status-title"),
  xStatusDesc: document.getElementById("x-status-desc"),
  xMissingActions: document.getElementById("x-missing-actions"),
  openXBtn: document.getElementById("open-x-btn"),
  recheckXBtn: document.getElementById("recheck-x-btn"),
  noticeBanner: document.getElementById("notice-banner"),
  errorBanner: document.getElementById("error-banner"),
  connectedView: document.getElementById("connected-view"),
  connectedHandle: document.getElementById("connected-handle"),
  connectedServer: document.getElementById("connected-server"),
  connectedLastSync: document.getElementById("connected-last-sync"),
  connectedAutosync: document.getElementById("connected-autosync"),
  resyncBtn: document.getElementById("resync-btn"),
  disconnectBtn: document.getElementById("disconnect-btn"),
  repairToggleBtn: document.getElementById("repair-toggle-btn"),
  pairForm: document.getElementById("pair-form"),
  quickCodeInput: document.getElementById("quick-code"),
  bundleHint: document.getElementById("bundle-hint"),
  serverUrlInput: document.getElementById("server-url"),
  autosyncCheckbox: document.getElementById("autosync-checkbox"),
  connectBtn: document.getElementById("connect-btn"),
  cancelRepairBtn: document.getElementById("cancel-repair-btn"),
};

function showNotice(msg) {
  els.errorBanner.classList.add("hidden");
  els.errorBanner.textContent = "";
  if (!msg) {
    els.noticeBanner.classList.add("hidden");
    els.noticeBanner.textContent = "";
    return;
  }
  els.noticeBanner.textContent = msg;
  els.noticeBanner.classList.remove("hidden");
}

function showError(msg) {
  els.noticeBanner.classList.add("hidden");
  els.noticeBanner.textContent = "";
  if (!msg) {
    els.errorBanner.classList.add("hidden");
    els.errorBanner.textContent = "";
    return;
  }
  els.errorBanner.textContent = msg;
  els.errorBanner.classList.remove("hidden");
}

function clearBanners() {
  showNotice("");
  showError("");
}

/**
 * Strictly validate and normalize the Clean-X server origin.
 * Enforces https:// for all non-localhost hosts so X cookies can never travel over plaintext HTTP.
 */
function normalizeServerUrl(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed) {
    return { ok: false, error: "Enter your Clean-X server URL (e.g. https://clean-x.yourdomain.com)." };
  }
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return { ok: false, error: "Invalid Server URL. Expected https://clean-x.yourdomain.com" };
  }
  if (parsed.username || parsed.password) {
    return { ok: false, error: "Server URL must not contain embedded credentials." };
  }
  const protocol = parsed.protocol.toLowerCase();
  const host = parsed.hostname.toLowerCase();
  const isLocalhost = host === "localhost" || host === "127.0.0.1";
  if (protocol === "https:") {
    return { ok: true, origin: parsed.origin };
  }
  if (protocol === "http:" && isLocalhost) {
    return { ok: true, origin: parsed.origin };
  }
  return {
    ok: false,
    error: "Server URL must use https:// (plaintext http:// is allowed only for localhost or 127.0.0.1).",
  };
}

/**
 * Parse a 1-line Quick-Connect Bundle (cleanx-pair|<url>|<code> or JSON) or a plain pairing code.
 */
function parsePairBundleOrCode(raw) {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return { isBundle: false, serverUrl: null, code: "" };

  if (trimmed.toLowerCase().startsWith("cleanx-pair|")) {
    const parts = trimmed.split("|");
    if (parts.length >= 3) {
      const serverUrl = parts[1].trim();
      const code = parts.slice(2).join("|").trim().toUpperCase();
      return { isBundle: true, serverUrl, code };
    }
  }

  if (trimmed.startsWith("{") && trimmed.endsWith("}")) {
    try {
      const obj = JSON.parse(trimmed);
      const serverUrl = String(obj.server_url || obj.serverUrl || "").trim();
      const code = String(obj.code || "").trim().toUpperCase();
      if (serverUrl && code) {
        return { isBundle: true, serverUrl, code };
      }
    } catch {
      // Fall through as plain code
    }
  }

  return { isBundle: false, serverUrl: null, code: trimmed.toUpperCase() };
}

async function sha256Hex(text) {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function detectBrowserLabel() {
  const ua = navigator.userAgent || "";
  if (navigator.brave) return "Brave";
  if (ua.includes("Edg/")) return "Edge";
  if (ua.includes("Chrome/")) return "Chrome";
  return "Browser";
}

async function readXCookies() {
  const [xCookies, twCookies] = await Promise.all([
    chrome.cookies.getAll({ domain: "x.com" }).catch(() => []),
    chrome.cookies.getAll({ domain: "twitter.com" }).catch(() => []),
  ]);

  const map = new Map();
  // Add twitter.com fallback first so x.com cookies take precedence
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
  const hasSession = Boolean(authToken && ct0);
  const cookieString = hasSession
    ? Array.from(map.entries())
        .map(([k, v]) => `${k}=${v}`)
        .join("; ")
    : "";

  return {
    hasSession,
    authToken,
    ct0,
    cookieString,
    cookieCount: map.size,
  };
}

function formatLastSynced(iso) {
  if (!iso) return "Never";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "Recently";
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (diffSec < 60) return "Just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return dt.toLocaleDateString();
}

function renderXSessionStatus() {
  if (currentXSession && currentXSession.hasSession) {
    els.xStatusDot.className = "dot dot-ok";
    els.xStatusTitle.textContent = "X session detected (auth_token + ct0)";
    els.xStatusDesc.textContent = `${currentXSession.cookieCount} x.com cookies ready for encrypted sync.`;
    els.xMissingActions.classList.add("hidden");
  } else {
    els.xStatusDot.className = "dot dot-warn";
    els.xStatusTitle.textContent = "No active X session found";
    els.xStatusDesc.textContent = "Sign into x.com in this browser first, then click Recheck.";
    els.xMissingActions.classList.remove("hidden");
  }
  updateActionButtons();
}

function updateActionButtons() {
  const hasCookies = Boolean(currentXSession && currentXSession.hasSession);
  els.connectBtn.disabled = !hasCookies;
  els.resyncBtn.disabled = !hasCookies;
}

function renderViews() {
  const isConnected = Boolean(storedState.syncToken && storedState.serverUrl);
  if (isConnected && !showingRepairForm) {
    els.connectedView.classList.remove("hidden");
    els.pairForm.classList.add("hidden");
    const handle = storedState.screenName ? `@${storedState.screenName}` : "Connected";
    els.connectedHandle.textContent = handle;
    els.connectedServer.textContent = storedState.serverUrl;
    els.connectedLastSync.textContent = formatLastSynced(storedState.lastSyncedAt);
    els.connectedAutosync.checked = storedState.autoSync !== false;
    if (storedState.lastError) {
      showError(storedState.lastError);
    }
  } else {
    els.connectedView.classList.add("hidden");
    els.pairForm.classList.remove("hidden");
    if (storedState.serverUrl && !els.serverUrlInput.value) {
      els.serverUrlInput.value = storedState.serverUrl;
    }
    if (isConnected) {
      els.cancelRepairBtn.classList.remove("hidden");
    } else {
      els.cancelRepairBtn.classList.add("hidden");
    }
  }
  updateActionButtons();
}

async function refreshXStatus() {
  currentXSession = await readXCookies();
  renderXSessionStatus();
}

async function verifyStoredConnectionSilently() {
  if (!storedState.syncToken || !storedState.serverUrl) return;
  const check = normalizeServerUrl(storedState.serverUrl);
  if (!check.ok) return;
  const originPattern = `${check.origin}/*`;
  const hasPerm = await chrome.permissions.contains({ origins: [originPattern] }).catch(() => false);
  if (!hasPerm) return;

  try {
    const resp = await fetch(`${check.origin}/api/twitter/status`, {
      method: "GET",
      headers: {
        Authorization: `Bearer ${storedState.syncToken}`,
        Accept: "application/json",
      },
    });
    if (resp.status === 401 || resp.status === 403) {
      const msg = "Your sync token was revoked on Clean-X. Please pair again.";
      await chrome.storage.local.set({ lastError: msg, autoSync: false });
      storedState.lastError = msg;
      storedState.autoSync = false;
      renderViews();
      return;
    }
    if (resp.ok) {
      const data = await resp.json();
      const updatedPatch = { lastError: "" };
      if (data.screen_name) {
        updatedPatch.screenName = data.screen_name;
      }
      if (data.x_connected_at && !storedState.lastSyncedAt) {
        updatedPatch.lastSyncedAt = data.x_connected_at;
      }
      await chrome.storage.local.set(updatedPatch);
      Object.assign(storedState, updatedPatch);
      renderViews();
    }
  } catch {
    // Offline or unreachable server — keep current UI state quietly
  }
}

async function parseErrorDetail(resp, fallback) {
  try {
    const data = await resp.json();
    if (typeof data?.detail === "string" && data.detail.trim()) {
      return data.detail.trim();
    }
  } catch {
    // Ignore non-JSON body
  }
  return `${fallback} (HTTP ${resp.status})`;
}

async function handlePairSubmit(event) {
  event.preventDefault();
  clearBanners();

  // Re-read cookies right before sending so we always push fresh values
  await refreshXStatus();
  if (!currentXSession || !currentXSession.hasSession) {
    showError("Sign into x.com first so auth_token and ct0 are available.");
    return;
  }

  const parsedInput = parsePairBundleOrCode(els.quickCodeInput.value);
  if (parsedInput.isBundle && parsedInput.serverUrl) {
    els.serverUrlInput.value = parsedInput.serverUrl;
    els.quickCodeInput.value = parsedInput.code;
  }

  const code = (parsedInput.code || "").trim();
  if (!code) {
    showError("Enter the pairing code or Quick-Connect Bundle from Clean-X Settings.");
    return;
  }

  const urlCheck = normalizeServerUrl(els.serverUrlInput.value);
  if (!urlCheck.ok) {
    showError(urlCheck.error);
    return;
  }

  const origin = urlCheck.origin;
  const originPattern = `${origin}/*`;

  // Request least-privilege host permission for ONLY this Clean-X origin on click
  let granted = false;
  try {
    granted = await chrome.permissions.request({ origins: [originPattern] });
  } catch {
    granted = false;
  }
  if (!granted) {
    showError(`Permission to connect to ${origin} was denied.`);
    return;
  }

  const requestSyncToken = Boolean(els.autosyncCheckbox.checked);
  els.connectBtn.disabled = true;
  els.connectBtn.textContent = "Pairing & Syncing…";

  try {
    const resp = await fetch(`${origin}/api/twitter/pair/exchange`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        code,
        auth_token: currentXSession.authToken,
        ct0: currentXSession.ct0,
        cookie_string: currentXSession.cookieString,
        request_sync_token: requestSyncToken,
        device_label: `${detectBrowserLabel()} Extension`,
      }),
    });

    if (!resp.ok) {
      const errMsg = await parseErrorDetail(resp, "Pairing failed");
      showError(errMsg);
      return;
    }

    const data = await resp.json();
    const screenName = String(data.screen_name || "").replace(/^@/, "");
    const syncedAt = new Date().toISOString();
    const cookieHash = await sha256Hex(`${currentXSession.authToken}:${currentXSession.ct0}`);

    if (requestSyncToken && data.sync_token) {
      const nextState = {
        serverUrl: origin,
        syncToken: data.sync_token,
        autoSync: true,
        screenName,
        lastSyncedAt: syncedAt,
        lastCookieHash: cookieHash,
        lastError: "",
      };
      await chrome.storage.local.set(nextState);
      storedState = nextState;
      showingRepairForm = false;
      els.quickCodeInput.value = "";
      renderViews();
    } else {
      // One-time sync without auto-sync token
      await chrome.storage.local.remove(["syncToken", "lastCookieHash", "lastError"]);
      await chrome.storage.local.set({ serverUrl: origin, autoSync: false, screenName, lastSyncedAt: syncedAt });
      storedState = { serverUrl: origin, autoSync: false, screenName, lastSyncedAt: syncedAt };
      els.quickCodeInput.value = "";
      renderViews();
    }

    const baseMsg = screenName ? `Connected as @${screenName}!` : "Connected to Clean-X!";
    if (data.verify_warning) {
      showNotice(`${baseMsg} Cookies saved (${data.verify_warning}).`);
    } else if (!requestSyncToken) {
      showNotice(`${baseMsg} One-time sync complete.`);
    } else {
      showNotice(`${baseMsg} Auto-sync is active.`);
    }
  } catch {
    showError(`Could not reach ${origin}. Check your server URL and network connection.`);
  } finally {
    els.connectBtn.textContent = "Connect & Sync X Session";
    updateActionButtons();
  }
}

async function handleResync() {
  clearBanners();
  await refreshXStatus();
  if (!currentXSession || !currentXSession.hasSession) {
    showError("Sign into x.com first before re-syncing.");
    return;
  }

  const urlCheck = normalizeServerUrl(storedState.serverUrl);
  if (!urlCheck.ok || !storedState.syncToken) {
    showError("Connection info is incomplete. Please pair again.");
    return;
  }

  const origin = urlCheck.origin;
  const originPattern = `${origin}/*`;
  const hasPerm = await chrome.permissions.contains({ origins: [originPattern] }).catch(() => false);
  if (!hasPerm) {
    const granted = await chrome.permissions.request({ origins: [originPattern] }).catch(() => false);
    if (!granted) {
      showError(`Permission to connect to ${origin} was denied.`);
      return;
    }
  }

  els.resyncBtn.disabled = true;
  els.resyncBtn.textContent = "Syncing…";

  try {
    const resp = await fetch(`${origin}/api/twitter/credentials`, {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${storedState.syncToken}`,
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        auth_token: currentXSession.authToken,
        ct0: currentXSession.ct0,
        cookie_string: currentXSession.cookieString,
      }),
    });

    if (resp.status === 401 || resp.status === 403) {
      await chrome.storage.local.remove(["syncToken", "lastCookieHash"]);
      await chrome.storage.local.set({ autoSync: false, lastError: "" });
      storedState = { serverUrl: origin };
      showingRepairForm = false;
      renderViews();
      showError("Sync token was revoked on Clean-X. Generate a new pairing code to reconnect.");
      return;
    }

    if (!resp.ok) {
      const errMsg = await parseErrorDetail(resp, "Re-sync failed");
      showError(errMsg);
      return;
    }

    const data = await resp.json();
    const syncedAt = new Date().toISOString();
    const cookieHash = await sha256Hex(`${currentXSession.authToken}:${currentXSession.ct0}`);
    const screenName = String(data.screen_name || storedState.screenName || "").replace(/^@/, "");
    const patch = {
      screenName,
      lastSyncedAt: syncedAt,
      lastCookieHash: cookieHash,
      lastError: "",
    };
    await chrome.storage.local.set(patch);
    Object.assign(storedState, patch);
    renderViews();
    showNotice(screenName ? `Re-synced X cookies for @${screenName}.` : "Re-synced X cookies to Clean-X.");
  } catch {
    showError(`Could not reach ${origin}.`);
  } finally {
    els.resyncBtn.textContent = "Re-sync Now";
    updateActionButtons();
  }
}

async function handleDisconnect() {
  clearBanners();
  const prevServer = storedState.serverUrl || "";
  await chrome.storage.local.remove(STORAGE_KEYS);
  storedState = {};
  showingRepairForm = false;
  els.serverUrlInput.value = prevServer;
  els.quickCodeInput.value = "";
  renderViews();
  showNotice("Disconnected extension. You can also revoke the token in Clean-X Settings → Tokens & App.");
}

function handleQuickCodeInput() {
  const parsed = parsePairBundleOrCode(els.quickCodeInput.value);
  if (parsed.isBundle && parsed.serverUrl && parsed.code) {
    els.serverUrlInput.value = parsed.serverUrl;
    els.quickCodeInput.value = parsed.code;
    els.bundleHint.textContent = "✓ Quick-Connect Bundle detected — Server URL and Pairing Code filled.";
    els.bundleHint.classList.add("field-hint-ok");
  } else {
    els.bundleHint.textContent =
      "Paste the 1-click Quick-Connect Bundle from Clean-X Settings → X Account to fill both fields at once.";
    els.bundleHint.classList.remove("field-hint-ok");
  }
}

async function init() {
  els.openXBtn.addEventListener("click", () => {
    chrome.tabs.create({ url: "https://x.com" });
  });
  els.recheckXBtn.addEventListener("click", () => {
    clearBanners();
    void refreshXStatus();
  });
  els.quickCodeInput.addEventListener("input", handleQuickCodeInput);
  els.quickCodeInput.addEventListener("paste", () => {
    setTimeout(handleQuickCodeInput, 0);
  });
  els.pairForm.addEventListener("submit", (e) => {
    void handlePairSubmit(e);
  });
  els.resyncBtn.addEventListener("click", () => {
    void handleResync();
  });
  els.disconnectBtn.addEventListener("click", () => {
    void handleDisconnect();
  });
  els.connectedAutosync.addEventListener("change", () => {
    const enabled = Boolean(els.connectedAutosync.checked);
    storedState.autoSync = enabled;
    void chrome.storage.local.set({ autoSync: enabled, lastError: "" });
  });
  els.repairToggleBtn.addEventListener("click", () => {
    clearBanners();
    showingRepairForm = true;
    renderViews();
  });
  els.cancelRepairBtn.addEventListener("click", () => {
    clearBanners();
    showingRepairForm = false;
    renderViews();
  });

  storedState = await chrome.storage.local.get(STORAGE_KEYS);
  await refreshXStatus();
  renderViews();
  void verifyStoredConnectionSilently();
}

void init();
