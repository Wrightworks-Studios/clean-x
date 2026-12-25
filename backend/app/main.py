"""FastAPI application entry point with reverse-proxy support and static SPA serving."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .auth import AuthRateLimiter, is_trusted_proxy_peer
from .background_refresh import BackgroundRefreshScheduler
from .config import Settings, load_settings
from .crypto import CryptoManager
from .db import Database
from .digest_llm import DigestLLMClient
from .digest_scheduler import DigestScheduler
from .events import EventBus
from .filtering import FilterEngine
from .jev_client import JevClient
from .oidc import OIDCClient
from .routes import (
    admin_routes,
    auth_routes,
    digest_routes,
    events_routes,
    filter_routes,
    settings_routes,
    translation_routes,
    twitter_routes,
)
from .twitter_service import TwitterService


DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https://pbs.twimg.com https://abs.twimg.com https://ton.twimg.com; "
    "media-src 'self' https://video.twimg.com; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "worker-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)


class ProxyHeadersMiddleware:
    """ASGI middleware applying X-Forwarded-Proto and X-Forwarded-For ONLY from trusted proxy peers."""

    def __init__(self, app: ASGIApp, *, forwarded_allow_ips: str = "127.0.0.1") -> None:
        self.app = app
        self.forwarded_allow_ips = forwarded_allow_ips

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            peer_host = client[0] if client else None
            trusted = is_trusted_proxy_peer(peer_host, self.forwarded_allow_ips)
            scope.setdefault("state", {})["trusted_proxy"] = trusted
            if trusted:
                headers = dict(scope.get("headers") or [])
                x_proto = headers.get(b"x-forwarded-proto", b"").decode("latin-1").split(",")[0].strip().lower()
                if x_proto in ("http", "https", "ws", "wss"):
                    if scope["type"] == "websocket":
                        scope["scheme"] = "wss" if x_proto in ("https", "wss") else "ws"
                    else:
                        scope["scheme"] = "https" if x_proto in ("https", "wss") else "http"

                x_for = headers.get(b"x-forwarded-for", b"").decode("latin-1").split(",")[0].strip()
                if x_for:
                    port = client[1] if client else 0
                    scope["client"] = (x_for, port)

        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """ASGI middleware adding defense-in-depth HTTP security headers to all responses."""

    def __init__(self, app: ASGIApp, *, skip_csp_paths: tuple[str, ...] = ()) -> None:
        self.app = app
        self.skip_csp_paths = skip_csp_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        apply_csp = not any(path == p or path.startswith(f"{p}/") for p in self.skip_csp_paths)

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                existing_names = {k.lower() for k, _ in headers}
                defaults: list[tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                ]
                if apply_csp:
                    defaults.append((b"content-security-policy", DEFAULT_CSP.encode("latin-1")))
                for key, val in defaults:
                    if key not in existing_names:
                        headers.append((key, val))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(
    settings: Settings | None = None,
    *,
    jev_http_client: httpx.AsyncClient | None = None,
    media_http_client: httpx.AsyncClient | None = None,
    digest_llm_http_client: httpx.AsyncClient | None = None,
    oidc_http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    db = Database(cfg.db_path)
    crypto = CryptoManager(cfg.app_secret_key, cfg.secret_key_file)
    events = EventBus()
    jev_client = JevClient(base_url=cfg.typesafe_base_url, http_client=jev_http_client)
    digest_llm = DigestLLMClient(http_client=digest_llm_http_client)
    filter_engine = FilterEngine(
        cfg,
        db,
        crypto,
        jev_client,
        events,
        media_http_client=media_http_client,
    )
    twitter_service = TwitterService(cfg, db, crypto)
    oidc_client = OIDCClient(cfg, http_client=oidc_http_client)
    background_refresh = BackgroundRefreshScheduler(
        cfg,
        db,
        twitter_service,
        filter_engine,
        events,
    )
    digest_scheduler = DigestScheduler(
        cfg,
        db,
        crypto,
        filter_engine,
        digest_llm,
        events,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        background_refresh.start()
        digest_scheduler.start()
        try:
            yield
        finally:
            await digest_scheduler.stop()
            await background_refresh.stop()
            await jev_client.aclose()
            await filter_engine.aclose()
            twitter_service.close()

    app = FastAPI(
        title="Clean-X",
        version=__version__,
        docs_url="/api/docs" if cfg.enable_api_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if cfg.enable_api_docs else None,
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.db = db
    app.state.crypto = crypto
    app.state.events = events
    app.state.jev_client = jev_client
    app.state.digest_llm = digest_llm
    app.state.filter_engine = filter_engine
    app.state.twitter = twitter_service
    app.state.oidc = oidc_client
    app.state.background_refresh = background_refresh
    app.state.digest_scheduler = digest_scheduler
    app.state.auth_rate_limiter = AuthRateLimiter()

    app.add_middleware(
        SecurityHeadersMiddleware,
        skip_csp_paths=("/api/docs",) if cfg.enable_api_docs else (),
    )
    app.add_middleware(
        ProxyHeadersMiddleware,
        forwarded_allow_ips=cfg.forwarded_allow_ips,
    )

    @app.get("/api/health", tags=["health"])
    def healthcheck() -> dict[str, Any]:
        row = db.fetch_one("SELECT 1 AS ok")
        return {
            "status": "ok" if (row and row["ok"] == 1) else "degraded",
            "version": __version__,
            "db": "ok",
        }

    @app.head("/api/health", include_in_schema=False)
    def healthcheck_head() -> JSONResponse:
        return JSONResponse(healthcheck())

    app.include_router(auth_routes.router)
    app.include_router(admin_routes.router)
    app.include_router(twitter_routes.router)
    app.include_router(filter_routes.router)
    app.include_router(digest_routes.router)
    app.include_router(settings_routes.router)
    app.include_router(translation_routes.router)
    app.include_router(events_routes.router)

    # Serve built Vite SPA & PWA assets if present
    static_dir: Path = cfg.static_dir
    if static_dir.is_dir():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.api_route("/manifest.webmanifest", methods=["GET", "HEAD"], include_in_schema=False)
        def serve_manifest() -> Any:
            manifest_file = static_dir / "manifest.webmanifest"
            if not manifest_file.is_file():
                raise HTTPException(status_code=404, detail="Manifest not found")
            return FileResponse(
                str(manifest_file),
                media_type="application/manifest+json",
                headers={"Cache-Control": "public, max-age=3600"},
            )

        @app.api_route("/sw.js", methods=["GET", "HEAD"], include_in_schema=False)
        def serve_service_worker() -> Any:
            sw_file = static_dir / "sw.js"
            if not sw_file.is_file():
                raise HTTPException(status_code=404, detail="Service worker not found")
            return FileResponse(
                str(sw_file),
                media_type="application/javascript",
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Service-Worker-Allowed": "/",
                },
            )

        @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        def serve_spa(full_path: str, request: Request) -> Any:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API route not found")
            candidate = (static_dir / full_path).resolve()
            try:
                candidate.relative_to(static_dir.resolve())
            except ValueError:
                raise HTTPException(status_code=404, detail="Not found")
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            index_file = static_dir / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file))
            return JSONResponse({"status": "ok", "message": "Clean-X API running; frontend build not found."})

    return app


_default_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
