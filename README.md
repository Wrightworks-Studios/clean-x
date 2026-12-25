# Clean-X

**A self-hosted, multi-user X.com browser & AI curator** powered by [`twitter-cli`](https://github.com/jackwener/twitter-cli) and [**TypeSafe Jev**](https://docs.typesafe.ai) (fast, calibrated System One filtering), paired with optional BYO-LLM customizable multi-profile AI digests — packaged as a single SWAG-ready Docker container with full iOS & Android PWA support.

---

## Why Clean-X?

Modern X feeds bury high-signal technical and market insights under rage bait, engagement farming, AI slop, promoted posts, and topics you don't want to see. Clean-X gives your household a fast, strictly **read-only** X timeline where plain-English Jev filters clean both your feed and thread replies in real time, and customizable AI briefings summarize what actually mattered while you were away.

## Features

- **Plain-English On/Off Jev Filters + 8 Starter Presets:** Describe what you want filtered in plain English — *rage bait*, *doom & gloom*, *AI slop*, *superheroes/MCU/DC*, *crypto shilling*, *partisan politics*, or *author username/origin* — and toggle rules on/off instantly with zero extra API calls. Includes **8 one-click Starter Presets** plus **$0 local fast filters** for promoted posts, X language tags (`es`, `pt`, etc.), muted `@handles`, and muted keywords.
- **Per-Filter Jev Vision Toggle:** Opt in to visual inspection (`TypeSafe-Danger-Zone-Images: true`) on any individual filter to evaluate up to 2 lightweight image or video thumbnails per media post, with automatic text-only fallback.
- **Toggleable Comment/Reply Filtering & Instant Peek Modes (`F` shortcut):** Filter replies inside post threads with your active Jev & local rules while keeping the focal post visible. Cycle instantly between **Clean**, **Peek Filtered** (dimmed cards with crisp reason badges), and **Only Filtered** using the `F` shortcut or header toggle.
- **Guarded Infinite Scroll & Strict Jev Cost Controls:** Rate-limit-guarded pagination (1 bounded batch per scroll gesture, `>=2.5s` cooldown, auto-pause on empty filtered batches), bounded live backfills (max 50 recent posts / 25 media posts with live SSE progress), and a **shared household SQLite score cache** keyed by `(tweet_id, rule_hash, model)` so members sharing presets never pay twice for the same post.
- **Optional Digest Presets, Cached Background Jev Sorting & Scheduled Editorial Briefings:** Nothing is hardcoded — new users choose from **8 optional Starter Digest Presets** (*AI & Machine Learning*, *Technology & Engineering*, *Stock Market & Economy*, *World News & Geopolitics*, *Startups & Business*, *Science & Space*, *Sports Highlights*, *Gaming & Entertainment*) or create their own custom topic digests. TypeSafe Jev dynamically sorts posts for your enabled digests inside the same single bundled call (zero digest Jev calls if you have 0 digests; shared household `jev_scores` cache keyed by canonical `digest_rule_hash` so multiple household members sharing a preset pay `$0` duplicate spend). Your BYO LLM (**DeepSeek**, **OpenAI / OpenAI-compatible**, **Anthropic**, or **Google Gemini**, with per-profile **Reasoning Level** control) synthesizes matched posts into **newspaper-grade editorial briefings** (TL;DR, themed Top Stories, Worth Reading) with **clickable inline `[1]` citation pills** that open the exact source post & filtered replies inside Clean-X — on demand or on a **timezone-aware schedule** (`Daily`, `Twice daily`, `Every 6h`) with automatic spend guards that skip when zero new matching posts arrived.
- **AI Auto-Translation with Shared Household SQLite Cache:** Opt-in batched auto-translation (plus 1-click inline translate and `Show original` toggle) for allowed non-target-language posts across timelines, threads, profiles, bookmarks, and search. Reuses your configured AI Digest LLM key with **Reasoning forced Off**, skips filtered/same-language/non-text posts, and caches translations in SQLite (`tweet_translations`) so previously translated posts render instantaneously across your household with zero repeat LLM calls.
- **Multi-User Household Accounts & Encrypted Per-User X Sessions:** Supports **OIDC** (Authelia / Authentik / Pocket ID with PKCE `S256`, `state`, `nonce`, and JWKS verification), **Local Accounts** (first-run admin setup + single-use invite links), optional **Trusted ForwardAuth**, and **Personal Bearer API Tokens**. Each household member links their own X session cookies encrypted with Fernet at rest.
- **Installable iOS & Android PWA + Authentic X UI:** 3-column responsive layout with static desktop sidebars and smooth scrolling timeline, **Lights Out** (`#000000`), **Dim** (`#15202B`), and **Light** (`#FFFFFF`) themes, rich media grids + lightbox, **inline video & GIF playback with single most-centered muted autoplay** (`playsInline`, strictly scoped to `https://video.twimg.com`), nested quote-tweet cards, short-TTL cached threads & profiles with instant Back navigation, search, safe-area support for iOS notch/Dynamic Island standalone mode, and **Open on X ↗** click-outs.
- **Fast In-Process Execution & Opt-In Background Pre-Warming:** Eliminates per-request `twitter-cli` subprocess cold-starts via strictly isolated per-user in-process sessions, persistent HTTP/2 Jev connection pooling with progressive SSE score streaming, and opt-in background auto-refresh (`Off`, `15 min`, `30 min`, `60 min`, gated by `ALLOW_BACKGROUND_REFRESH`) with automatic rate-limit and inactivity backoff.
- **Strictly Read-Only by Design:** Zero likes, replies, reposts, DMs, or follows — Clean-X enforces hard read-only guardrails at both the command and transport levels to protect your X account.

---

## Typical Costs

Clean-X is engineered to run for **pennies per month** for a personal or household setup:

- **Timeline, Reply & Digest Sorting (TypeSafe Jev):** Jev System One models evaluate all active filters plus any enabled digest topic rules in a single bundled call (sending zero digest questions when no digests are enabled), and the **shared household SQLite cache** ensures every `(tweet_id, rule_hash, model)` is scored once across your entire household. Promoted posts, language exclusions, and muted handles/keywords are filtered locally at `$0` before calling Jev, and adding/editing a digest runs a strictly bounded backfill of at most 60 recent non-filtered posts.
- **Scheduled & On-Demand Editorial AI Briefings + Auto-Translation (BYO LLM):** With **DeepSeek `deepseek-flash`** (or `gpt-4o-mini` / `gemini-2.5-flash`), synthesizing scheduled or on-demand briefings from bounded Jev-matched posts (skipping automatically when 0 new matching posts arrived) or batch-translating allowed non-English posts (with thinking forced Off) typically costs fractions of a cent, and both past briefings and post translations are cached in SQLite.

---

## Quick Start (Docker Compose + SWAG)

1. **Copy the environment template and customize `.env`:**
   ```bash
   cp .env.example .env
   ```
   Key variables to set in `.env`:
   - `APP_PUBLIC_URL=https://clean-x.yourdomain.com` (**strongly recommended** behind SWAG/Nginx/Caddy so OIDC `redirect_uri` and invite links never rely on request `Host` headers)
   - `APP_SECRET_KEY=...` (generate with `openssl rand -base64 32`, or leave empty to auto-generate `$DATA_DIR/.secret_key` with `0600` permissions)
   - `TYPESAFE_API_KEY=...` (or configure later inside **Settings → Household Admin**)
   - Optional OIDC settings (`OIDC_ENABLED=true`, `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_ADMIN_GROUP`)
   - For deployments running strictly behind SWAG on `proxynet`, comment out `ports:` in [`docker-compose.yml`](docker-compose.yml) (by default it binds only to `127.0.0.1`). Never expose the container port directly to untrusted networks if `TRUSTED_PROXY_AUTH=true`.

2. **Build and start the container:**
   ```bash
   docker compose up -d --build
   ```

3. **Add the SWAG reverse-proxy config:**
   Copy [`swag/clean-x.subdomain.conf.sample`](swag/clean-x.subdomain.conf.sample) into your SWAG container's `/config/nginx/proxy-confs/clean-x.subdomain.conf`, adjust `server_name clean-x.*;` if needed, and reload SWAG.
   - `/api/events` disables proxy buffering (`proxy_buffering off`) for live SSE updates.
   - `/sw.js` sends `Cache-Control: no-cache, no-store, must-revalidate` and `Service-Worker-Allowed: /` for reliable PWA updates.

4. **First-Run Setup:**
   Visit `https://clean-x.yourdomain.com`:
   - **Local Auth:** Create the initial household admin account on the first-run setup screen, then generate single-use invite links under **Settings → Household Admin**.
   - **OIDC (Authelia / Authentik / Pocket ID):** Click **Sign in with Authelia**. The first user (or any member of `OIDC_ADMIN_GROUP`) is automatically provisioned as `admin`.

---

## Authelia OIDC Client Example

Add this client under `identity_providers.oidc.clients` in your Authelia `configuration.yml`:

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: 'clean-x'
        client_name: 'Clean-X'
        # Generate with: authelia crypto hash generate pbkdf2 --variant sha512 --password 'YOUR_RAW_SECRET'
        client_secret: '$pbkdf2-sha512$310000$REPLACE_WITH_AUTHELIA_HASH'
        public: false
        authorization_policy: 'two_factor' # or 'one_factor'
        require_pkce: true
        pkce_challenge_method: 'S256'
        redirect_uris:
          - 'https://clean-x.yourdomain.com/api/auth/oidc/callback'
        scopes:
          - 'openid'
          - 'profile'
          - 'email'
          - 'groups'
        response_types:
          - 'code'
        grant_types:
          - 'authorization_code'
        userinfo_signed_response_alg: 'none'
        token_endpoint_auth_method: 'client_secret_post'
```

Then set in Clean-X's `.env`:

```env
APP_PUBLIC_URL=https://clean-x.yourdomain.com
OIDC_ENABLED=true
OIDC_ISSUER_URL=https://auth.yourdomain.com
OIDC_CLIENT_ID=clean-x
OIDC_CLIENT_SECRET=YOUR_RAW_SECRET
OIDC_SCOPES=openid profile email groups
OIDC_DISPLAY_NAME=Authelia
OIDC_ADMIN_GROUP=admins
OIDC_AUTO_REGISTER=true
```

---

## Connecting Your X.com Account (Per User)

Each household member connects their own X account under **Settings → X Account** (cookies are encrypted with Fernet at rest in SQLite and never returned to the browser):

- **Option A — Companion Browser Extension (1-Click Pairing + Auto-Sync — Recommended):**
  1. Open **Settings → X Account → Browser Extension** and click **Download Extension (.zip)** (`/api/twitter/extension.zip`).
  2. Unzip the archive, open `brave://extensions` or `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, and click **Load unpacked** on the unzipped folder.
  3. While signed into `https://x.com`, click **Generate Pairing Code** in Clean-X Settings, copy the 1-line **Quick-Connect Bundle**, open the **Clean-X Session Sync** extension popup, and paste it to fill both Server URL and Pairing Code automatically.
  4. Leave **"Auto-sync if X rotates my cookies"** checked to mint a least-privilege `cookie_sync` API token (restricted strictly to `PUT /api/twitter/credentials` and `GET /api/twitter/status`; revocable anytime under **Settings → Tokens & App**). The extension enforces HTTPS (except `http://localhost` / `http://127.0.0.1`), never displays or stores raw cookie values, and only syncs when `auth_token` or `ct0` changes.
- **Option B — Paste as cURL / Cookie Header (No Install):**
  Open `https://x.com` → DevTools → **Network** → right-click any authenticated `x.com` request → **Copy → Copy as cURL** (bash or Windows cmd), or copy the raw `Cookie:` header, then paste it into **Settings → X Account → Paste as cURL** and click **Save & Test Connection** (supports `-H 'cookie: ...'`, `-b '...'`, multiline continuations, ANSI-C quoting, Windows `^"` escaping, and `x-csrf-token` fallback for `ct0`).
- **Option C — Manual Tokens or One-Command CLI Sync (macOS / Linux):**
  - **Manual Tokens:** Open `https://x.com` → DevTools → **Application → Cookies → `https://x.com`** → paste `auth_token` and `ct0` under **Settings → X Account → Manual Tokens**.
  - **CLI Sync Script:** Generate a personal API token under **Settings → Tokens & App** and run (passing your API token via `CLEAN_X_TOKEN` keeps it out of shell history and process listings):
    ```bash
    CLEAN_X_TOKEN="cx_your_token_here" \
      uv run --with browser-cookie3 python scripts/sync_brave_cookies.py \
      --url https://clean-x.yourdomain.com \
      --verify
    ```

---

## Installing as a Mobile App (iOS & Android PWA)

- **iOS (Safari):** Visit `https://clean-x.yourdomain.com` in Safari → tap **Share** → **Add to Home Screen**.
- **Android (Chrome / Brave):** Visit `https://clean-x.yourdomain.com` → tap **Install App** (browser banner or **Settings → Tokens & App → Install App**).

All `/api/*` endpoints (including auth, OIDC callbacks, feeds, and `/api/events` SSE) are strictly network-only and never cached by the service worker.

---

## AI Digest Configuration & Bot API

Configure a default household LLM via environment variables — or encrypted at rest in **Settings → Household Admin** / **Settings → AI & Jev** — and override the reasoning level per named Digest profile:

```env
DIGEST_LLM_PROVIDER=deepseek       # openai | deepseek | anthropic | gemini
DIGEST_LLM_API_KEY=sk-your-key
DIGEST_LLM_MODEL=deepseek-flash    # fast/cheap default; or deepseek-v4-pro for flagship reasoning
DIGEST_LLM_REASONING_EFFORT=medium # default | none | low | medium | high | max
```

Provider-specific variables (`OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) are inherited **only** when `DIGEST_LLM_PROVIDER` is explicitly set to that provider. Custom LLM base URLs must use public `https://` endpoints by default; to use a self-hosted LAN/local model (such as Ollama or LM Studio), set `ALLOW_PRIVATE_LLM_BASE_URLS=true` as the administrator.

External bots and scripts can query Jev-ranked digests and saved/generated AI briefings using a personal Bearer token:

```bash
# List optional Starter Digest Presets (8 built-in topics)
curl -sS "https://clean-x.yourdomain.com/api/digest/presets" \
  -H "Authorization: Bearer cx_your_token_here" | jq '.presets[].preset_key'

# 1-click add a Starter Digest Preset (with optional timezone-aware schedule)
curl -sS -X POST "https://clean-x.yourdomain.com/api/digest/presets/world_news" \
  -H "Authorization: Bearer cx_your_token_here" \
  -H "Content-Type: application/json" \
  -d '{"schedule_mode":"daily","schedule_time":"07:30","schedule_timezone":"America/Denver"}' | jq '.profile.name'

# Jev-ranked high-signal digest across your enabled Digest profiles
curl -sS "https://clean-x.yourdomain.com/api/digest?hours=24&min_signal=1.5" \
  -H "Authorization: Bearer cx_your_token_here" | jq '.stats, .themes'

# Latest cached editorial AI briefing (optional ?profile_id=; zero LLM calls)
curl -sS "https://clean-x.yourdomain.com/api/digest/latest" \
  -H "Authorization: Bearer cx_your_token_here" | jq -r '.digest.markdown'

# List your Digest profiles
curl -sS "https://clean-x.yourdomain.com/api/digest/profiles" \
  -H "Authorization: Bearer cx_your_token_here" | jq '.profiles[].name'

# Generate a fresh editorial AI briefing on demand (optional profile_id & reasoning_effort overrides)
curl -sS -X POST "https://clean-x.yourdomain.com/api/digest/generate" \
  -H "Authorization: Bearer cx_your_token_here" \
  -H "Content-Type: application/json" \
  -d '{}' | jq -r '.digest.markdown'
```

---

## Security Highlights

- **Encrypted Secrets at Rest:** Per-user X cookies, TypeSafe Jev keys, and BYO LLM keys are encrypted with Fernet in SQLite (auto-generated `.secret_key` uses atomic `0600` permissions) and are never echoed back by APIs.
- **Least-Privilege Extension Pairing:** Browser extension pairing uses single-use, 5-minute TTL, 60-bit Crockford Base32 codes (stored as SHA-256 hashes, atomically consumed, rate-limited to 5 req/min per IP) and optional `cookie_sync`-scoped tokens restricted strictly to `PUT /api/twitter/credentials` and `GET /api/twitter/status` (`403 Forbidden` on every other API route).
- **Household Key Isolation & SSRF Protection:** Non-admin users inheriting a household LLM key can never redirect it to a custom host or provider; outbound LLM base URLs and Jev Vision media downloads enforce strict HTTPS, public-IP DNS checks, and no open redirects.
- **Read-Only Subprocess Sandboxing:** `twitter-cli` runs strictly allowlisted read-only subcommands with `--` flag separation, validated cursors, and a stripped subprocess environment allowlist (zero backend secrets leaked).
- **Hardened Auth & Headers:** OIDC PKCE (`S256`), JWKS signature verification, `email_verified` linking checks, login CSRF state cookies, Argon2id local passwords, session revocation on password change, auth rate limiting, strict CSP (`default-src 'self'`, `media-src 'self' https://video.twimg.com`, `frame-ancestors 'none'`), and `/api/docs` disabled by default.

---

## Local Development & Testing

### Backend (FastAPI + SQLite + pytest)
```bash
cd backend
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
ALLOW_LOCAL_BROWSER_COOKIES=true .venv/bin/uvicorn app.main:create_app --factory --reload --port 8080
```

### Frontend (React + TypeScript + Vite + Tailwind + Vitest)
```bash
cd frontend
npm install
npm run typecheck
npm test
npm run build
npm run dev
```

---

## Disclaimer & Terms of Service

Clean-X wraps [`twitter-cli`](https://github.com/jackwener/twitter-cli) to access X.com timelines, bookmarks, search results, profiles, and threads using **unofficial cookie-based session authentication** (`auth_token` / `ct0`).

- **Use at your own risk:** Automated or third-party cookie-based access to X.com may violate X's Terms of Service and can trigger rate limits, temporary challenges, or account restrictions/locks. Clean-X enforces strictly **read-only** commands and configurable refresh/pagination guardrails to minimize risk, but makes no warranty against account or API disruption.
- **No affiliation:** Clean-X is an independent open-source project by Wrightworks Studios and is **not affiliated with, endorsed by, or sponsored by X Corp., TypeSafe, or DeepSeek**. All trademarks belong to their respective owners.

## License

Clean-X is released under the [MIT License](LICENSE).
