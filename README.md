# Clean-X

**Self-hosted multi-user X.com browser & AI filter** ([`Wrightworks-Studios/clean-x`](https://github.com/Wrightworks-Studios/clean-x)) powered by [`twitter-cli`](https://github.com/jackwener/twitter-cli) (strictly read-only) and [TypeSafe Jev](https://docs.typesafe.ai) System One models, packaged as a single SWAG-ready Docker container with full mobile installable PWA support.

## Highlights

- **Authentic X.com Experience (Read-Only):** 3-column responsive layout with **Lights Out** (`#000000`), **Dim** (`#15202B`), and **Light** (`#FFFFFF`) themes, rich media grids + lightbox, nested quote-tweet cards, on-demand threads, author profiles, search, and **Open on X ↗** click-outs (zero write actions to keep accounts safe).
- **Custom Natural-Language Jev Filtering + Per-Filter Jev Vision:** Create plain-English filter rules (or pick from **8 one-click Starter Presets**: Rage Bait, Doom & Gloom, AI Slop, Superhero/MCU/DC, Posts from India, Spanish/Spanglish, Partisan Politics, Crypto Shilling) filtering by topic, tone, visual media, or author username/origin. Toggle opt-in **Jev Vision** (`TypeSafe-Danger-Zone-Images: true`) per filter to inspect up to 2 lightweight image/video thumbnails on media posts with automatic text-only fallback.
- **Toggleable Thread Reply Filtering & Safe Infinite Scroll:** Filter thread replies with your active Jev & local rules while keeping the focal post visible, and enable rate-limit-guarded infinite scroll (1 bounded batch per scroll gesture, >=2.5s cooldown, auto-pause on empty filtered batches).
- **Quick Filter Peek Toggle (`F` shortcut):** Switch instantly between **Clean**, **Peek Filtered** (dimmed inline cards with clean filter reason pills), and **Only Filtered**. Toggling filters On/Off updates your feed instantaneously with zero API calls.
- **Bounded Live Backfill & Shared Household Cache:** Adding a filter or toggling Vision ON runs a bounded background backfill (at most 50 recent tweets / 25 recent media tweets) with live SSE progress (`/api/events`). Scores are cached by canonical `(tweet_id, rule_hash, model)` globally in SQLite WAL so household members sharing presets never pay twice for the same tweet.
- **Zero-Cost Local Fast Filters:** Filter promoted posts, X language tags (`es`, `pt`, etc.), muted `@handles`, and muted keywords locally at `$0` before calling Jev.
- **Customizable AI-Generated Digests (BYO LLM) + Bot API:** Dedicated **Digest** tab with both Jev-ranked AI/Tech/Markets feeds and customizable Markdown briefings powered by your own **OpenAI-compatible** (OpenAI, OpenRouter, Groq, Together, Ollama), **DeepSeek** (`deepseek-flash` / `deepseek-v4-pro`), **Anthropic**, or **Google Gemini** API key (`DIGEST_LLM_*` or encrypted in Settings) with configurable **Reasoning Level** (`default` / `none` / `low` / `medium` / `high` / `max`, plus per-profile overrides) and saved history (`GET /api/digest/latest`, `GET /api/digest/history`, `POST /api/digest/generate`) accessible via personal Bearer tokens.
- **Multi-User Household Auth:** Supports **OIDC** (Authelia / Authentik / Pocket ID with PKCE `S256`, `state`, `nonce`, and JWKS verification), **Local Accounts** (first-run admin setup + single-use invite links), optional **Trusted ForwardAuth**, and **Personal Bearer API Tokens**.
- **Mobile Installable PWA:** Full Web App Manifest (`/manifest.webmanifest`), real crisp PNG icons (including maskable & `apple-touch-icon.png`), root-scoped Service Worker (`/sw.js`) that **never** caches `/api/*`, safe-area inset support, and dynamic `theme-color`.

---

## Quick Start with Docker & LinuxServer.io SWAG

1. **Copy environment template and fill in your values:**
   ```bash
   cp .env.example .env
   ```
   Key variables to set in `.env`:
   - `APP_PUBLIC_URL=https://clean-x.yourdomain.com` (**strongly recommended** behind SWAG/Nginx/Caddy so OIDC `redirect_uri` and invite links never rely on request Host headers)
   - `APP_SECRET_KEY=...` (generate with `openssl rand -base64 32`, or leave empty to auto-generate `$DATA_DIR/.secret_key` with `0600` permissions)
   - `TYPESAFE_API_KEY=...` (or configure later inside **Settings → Household Admin**)
   - Optional OIDC settings (`OIDC_ENABLED=true`, `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_ADMIN_GROUP`)
   - For deployments running strictly behind SWAG on `proxynet`, comment out `ports:` in `docker-compose.yml` (by default it binds only to `127.0.0.1`). Never expose the container port directly to untrusted networks if `TRUSTED_PROXY_AUTH=true`.

2. **Start the container (attached to SWAG's `proxynet`):**
   ```bash
   docker compose up -d --build
   ```

3. **Add the SWAG reverse-proxy config:**
   Copy [`swag/clean-x.subdomain.conf.sample`](swag/clean-x.subdomain.conf.sample) into your SWAG container's `/config/nginx/proxy-confs/clean-x.subdomain.conf`, adjust `server_name clean-x.*;` if using another subdomain, and reload SWAG.
   - `/api/events` disables proxy buffering (`proxy_buffering off`) for live SSE updates.
   - `/sw.js` sets `Cache-Control: no-cache, no-store, must-revalidate` and `Service-Worker-Allowed: /` for reliable mobile PWA updates.

4. **First-Run Setup:**
   Visit `https://clean-x.yourdomain.com`:
   - With Local Auth: create the initial household administrator account on the first-run setup screen, then generate single-use invite links for other household members under **Settings → Household Admin**.
   - With OIDC (Authelia): click **Sign in with Authelia**. The first user (or any member of `OIDC_ADMIN_GROUP`) is automatically provisioned as `admin`.

---

## Authelia OIDC Client Configuration Example

Drop this client entry into your Authelia `configuration.yml` under `identity_providers.oidc.clients` (generate a PBKDF2 secret digest with `authelia crypto hash generate pbkdf2 --variant sha512 --random --random.length 72`):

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

Each household member links their own X account under **Settings → X Account** (cookies are encrypted with Fernet at rest in SQLite and never returned to the browser):

- **Option A — Browser DevTools:** Open `https://x.com` → DevTools → **Application → Cookies → `https://x.com`** → paste `auth_token` and `ct0` (or the full `Cookie` header), then click **Test Connection**.
- **Option B — One-Command Brave Cookie Sync (macOS / Linux):**
  1. Generate a personal API token under **Settings → Tokens & App**.
  2. Run (passing your API token via `CLEAN_X_TOKEN` keeps it out of shell history and process listings):
     ```bash
     CLEAN_X_TOKEN="cx_your_token_here" \
       uv run --with browser-cookie3 python scripts/sync_brave_cookies.py \
       --url https://clean-x.yourdomain.com \
       --verify
     ```

---

## Installing on Mobile (PWA)

Clean-X is a full standalone Progressive Web App:

- **iOS (Safari):** Visit `https://clean-x.yourdomain.com` in Safari → tap **Share** → **Add to Home Screen**.
- **Android (Chrome / Brave):** Visit `https://clean-x.yourdomain.com` → tap **Install App** (either via the browser banner or **Settings → Tokens & App → Install App**).

All `/api/*` endpoints (including auth, OIDC callbacks, feeds, and `/api/events` SSE) are strictly network-only and never cached by the service worker.

---

## Digest Bot API (`GET /api/digest` & AI Briefings)

External tools (such as an `x-digest` bot) can pull either the Jev-ranked digest or saved/generated AI briefings using a personal Bearer token:

```bash
# Jev-ranked high-signal digest
curl -sS "https://clean-x.yourdomain.com/api/digest?hours=24&min_signal=1.5&topics=ai,tech,markets" \
  -H "Authorization: Bearer cx_your_token_here" | jq '.stats, .themes'

# Latest cached AI-generated Markdown briefing (optional ?profile_id= for a named Digest profile; zero LLM calls)
curl -sS "https://clean-x.yourdomain.com/api/digest/latest" \
  -H "Authorization: Bearer cx_your_token_here" | jq -r '.digest.markdown'

# List named Digest profiles
curl -sS "https://clean-x.yourdomain.com/api/digest/profiles" \
  -H "Authorization: Bearer cx_your_token_here" | jq '.profiles[].name'

# Trigger a fresh AI briefing for a specific profile (or default profile if omitted)
curl -sS -X POST "https://clean-x.yourdomain.com/api/digest/generate" \
  -H "Authorization: Bearer cx_your_token_here" \
  -H "Content-Type: application/json" \
  -d '{}' | jq -r '.digest.markdown'
```

To configure a default household LLM via environment variables, set `DIGEST_LLM_PROVIDER` (`openai`, `deepseek`, `anthropic`, or `gemini`) along with `DIGEST_LLM_API_KEY` (and optional `DIGEST_LLM_MODEL`, `DIGEST_LLM_BASE_URL`, and `DIGEST_LLM_REASONING_EFFORT` set to `default`, `none`, `low`, `medium`, `high`, or `max`). For example, to use DeepSeek natively:

```env
DIGEST_LLM_PROVIDER=deepseek
DIGEST_LLM_API_KEY=sk-your-deepseek-key
DIGEST_LLM_MODEL=deepseek-flash    # fast/cheap default; or deepseek-v4-pro for flagship reasoning
DIGEST_LLM_REASONING_EFFORT=medium # default | none | low | medium | high | max
```

Provider-specific variables (`OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) are inherited **only** when `DIGEST_LLM_PROVIDER` is explicitly set to that provider. Custom LLM base URLs must use public `https://` endpoints by default; to use a self-hosted local/LAN model (such as Ollama or LM Studio), set `ALLOW_PRIVATE_LLM_BASE_URLS=true` as the administrator. You can also configure household or per-user LLM keys and reasoning levels encrypted at rest in **Settings → Household Admin** or **Settings → AI & Jev**, and override the reasoning level per named Digest profile.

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

### Frontend (React + TypeScript + Vite + Tailwind)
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
- **No affiliation:** Clean-X is an independent open-source project by Wrightworks Studios and is **not affiliated with, endorsed by, or sponsored by X Corp. or TypeSafe**. All trademarks belong to their respective owners.

## License

Clean-X is released under the [MIT License](LICENSE).
