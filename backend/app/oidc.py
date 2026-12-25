"""OIDC Authorization Code + PKCE (S256) authentication with JWKS verification."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
import jwt
from fastapi import HTTPException, status

from .auth import count_users, create_user, ensure_unique_username, get_user_by_id
from .config import Settings
from .db import Database, utc_now_iso

logger = logging.getLogger(__name__)
_SUPPORTED_ALGS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "EdDSA"]


def sanitize_next_url(next_url: str) -> str:
    """Strictly allow relative same-origin paths; reject open redirects, backslashes, and control chars."""
    raw = str(next_url or "")
    if not raw or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return "/"
    if not raw.startswith("/") or raw.startswith("//") or raw.startswith("/\\") or "\\" in raw:
        return "/"
    parsed = urlparse(raw)
    if parsed.scheme or parsed.netloc:
        return "/"
    return raw


def _b64url_no_pad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def generate_pkce_pair() -> tuple[str, str]:
    verifier = _b64url_no_pad(secrets.token_bytes(48))
    challenge = _b64url_no_pad(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


class OIDCClient:
    """Async OIDC client supporting Authelia, Authentik, Pocket ID, and standard IdPs."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._external_client = http_client
        self._discovery_cache: dict[str, Any] | None = None
        self._discovery_fetched_at: float = 0.0
        self._jwks_cache: list[dict[str, Any]] | None = None
        self._jwks_fetched_at: float = 0.0

    def _client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        return httpx.AsyncClient(timeout=15.0)

    async def get_discovery(self, force_refresh: bool = False) -> dict[str, Any]:
        if not self.settings.oidc_configured:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OIDC is not enabled")

        now = time.monotonic()
        if not force_refresh and self._discovery_cache and (now - self._discovery_fetched_at) < 3600:
            return self._discovery_cache

        well_known_url = f"{self.settings.oidc_issuer_url.rstrip('/')}/.well-known/openid-configuration"
        close_after = self._external_client is None
        client = self._client()
        try:
            resp = await client.get(well_known_url)
            resp.raise_for_status()
            doc = resp.json()
        except Exception as exc:
            logger.warning("Failed to fetch OIDC discovery metadata from %s: %s", well_known_url, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to fetch OIDC discovery metadata",
            ) from exc
        finally:
            if close_after:
                await client.aclose()

        for required in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not doc.get(required):
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"OIDC discovery document missing '{required}'",
                )

        # OIDC Discovery §4.3: returned issuer MUST exactly match the configured issuer URL
        discovered_issuer = str(doc["issuer"]).strip().rstrip("/")
        configured_issuer = self.settings.oidc_issuer_url.strip().rstrip("/")
        if discovered_issuer != configured_issuer:
            logger.warning(
                "OIDC discovery issuer mismatch: discovered=%r configured=%r",
                discovered_issuer,
                configured_issuer,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="OIDC discovery issuer mismatch",
            )

        self._discovery_cache = doc
        self._discovery_fetched_at = now
        return doc

    async def _get_jwks(self, jwks_uri: str, force_refresh: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if not force_refresh and self._jwks_cache is not None and (now - self._jwks_fetched_at) < 3600:
            return self._jwks_cache

        close_after = self._external_client is None
        client = self._client()
        try:
            resp = await client.get(jwks_uri)
            resp.raise_for_status()
            data = resp.json()
            keys = data.get("keys")
            if not isinstance(keys, list) or not keys:
                raise ValueError("JWKS contains no keys")
        except Exception as exc:
            logger.warning("Failed to fetch OIDC JWKS from %s: %s", jwks_uri, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to fetch OIDC JWKS",
            ) from exc
        finally:
            if close_after:
                await client.aclose()

        self._jwks_cache = keys
        self._jwks_fetched_at = now
        return keys

    async def start_authorization(
        self,
        db: Database,
        redirect_uri: str,
        next_url: str = "/",
    ) -> tuple[str, str]:
        discovery = await self.get_discovery()
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        code_verifier, code_challenge = generate_pkce_pair()

        safe_next = sanitize_next_url(next_url)
        now = datetime.now(timezone.utc).replace(microsecond=0)
        expires = now + timedelta(minutes=10)
        now_iso = now.isoformat().replace("+00:00", "Z")
        expires_iso = expires.isoformat().replace("+00:00", "Z")

        with db.write() as conn:
            conn.execute("DELETE FROM oidc_states WHERE expires_at < ?", (now_iso,))
            conn.execute(
                """
                INSERT INTO oidc_states (state, nonce, code_verifier, redirect_uri, next_url, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (state, nonce, code_verifier, redirect_uri, safe_next, expires_iso, now_iso),
            )

        params = {
            "response_type": "code",
            "client_id": self.settings.oidc_client_id,
            "redirect_uri": redirect_uri,
            "scope": self.settings.oidc_scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{discovery['authorization_endpoint']}?{urlencode(params)}", state

    async def _verify_id_token(
        self,
        id_token: str,
        discovery: dict[str, Any],
        expected_nonce: str,
    ) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.InvalidTokenError as exc:
            logger.warning("Invalid OIDC ID token header: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid OIDC ID token header",
            ) from exc

        kid = header.get("kid")
        alg = header.get("alg")
        if alg not in _SUPPORTED_ALGS:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unsupported ID token signing algorithm",
            )

        jwks_uri = discovery["jwks_uri"]
        keys = await self._get_jwks(jwks_uri, force_refresh=False)
        jwk_match = self._find_jwk(keys, kid)
        if jwk_match is None:
            keys = await self._get_jwks(jwks_uri, force_refresh=True)
            jwk_match = self._find_jwk(keys, kid)
        if jwk_match is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="No matching JWKS key found to verify ID token",
            )

        signing_key = jwt.PyJWK.from_dict(jwk_match).key
        expected_issuer = discovery["issuer"]

        try:
            claims = jwt.decode(
                id_token,
                key=signing_key,
                algorithms=[alg],
                audience=self.settings.oidc_client_id,
                issuer=expected_issuer,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.InvalidTokenError as exc:
            logger.warning("OIDC ID token verification failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="ID token verification failed",
            ) from exc

        token_nonce = claims.get("nonce")
        if not token_nonce or not secrets.compare_digest(str(token_nonce), expected_nonce):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OIDC nonce mismatch",
            )
        return claims

    @staticmethod
    def _find_jwk(keys: list[dict[str, Any]], kid: str | None) -> dict[str, Any] | None:
        if kid:
            for k in keys:
                if k.get("kid") == kid:
                    return k
        if len(keys) == 1:
            return keys[0]
        return None

    async def handle_callback(
        self,
        db: Database,
        *,
        code: str,
        state: str,
    ) -> tuple[dict[str, Any], str]:
        state_row = db.fetch_one("SELECT * FROM oidc_states WHERE state = ?", (state,))
        if not state_row:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired OIDC state",
            )

        # Single-use state: delete immediately
        with db.write() as conn:
            conn.execute("DELETE FROM oidc_states WHERE state = ?", (state,))

        if state_row["expires_at"] < utc_now_iso():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="OIDC authentication request expired. Please try signing in again.",
            )

        discovery = await self.get_discovery()
        token_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": state_row["redirect_uri"],
            "client_id": self.settings.oidc_client_id,
            "code_verifier": state_row["code_verifier"],
        }
        if self.settings.oidc_client_secret:
            token_data["client_secret"] = self.settings.oidc_client_secret

        close_after = self._external_client is None
        client = self._client()
        try:
            token_resp = await client.post(
                discovery["token_endpoint"],
                data=token_data,
                headers={"Accept": "application/json"},
            )
            if token_resp.status_code >= 400:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"OIDC token exchange failed (HTTP {token_resp.status_code})",
                )
            token_json = token_resp.json()
            id_token = token_json.get("id_token")
            if not id_token:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="OIDC provider did not return an id_token",
                )
            claims = await self._verify_id_token(id_token, discovery, state_row["nonce"])

            # Optionally supplement profile/groups from userinfo if missing from ID token
            access_token = token_json.get("access_token")
            userinfo_endpoint = discovery.get("userinfo_endpoint")
            if access_token and userinfo_endpoint and (
                not claims.get("preferred_username") or not claims.get("groups")
            ):
                try:
                    ui_resp = await client.get(
                        userinfo_endpoint,
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                    if ui_resp.status_code == 200:
                        ui_data = ui_resp.json()
                        if isinstance(ui_data, dict):
                            for key in ("preferred_username", "email", "email_verified", "name", "groups"):
                                if key not in claims and key in ui_data:
                                    claims[key] = ui_data[key]
                except Exception as exc:
                    logger.warning("OIDC userinfo request failed: %s", exc)
        finally:
            if close_after:
                await client.aclose()

        user = self._provision_or_update_user(db, claims, discovery.get("issuer") or self.settings.oidc_issuer_url)
        return user, sanitize_next_url(state_row["next_url"])

    def _provision_or_update_user(
        self,
        db: Database,
        claims: dict[str, Any],
        issuer: str,
    ) -> dict[str, Any]:
        sub = str(claims["sub"])
        preferred_username = str(claims.get("preferred_username") or "").strip()
        email = str(claims.get("email") or "").strip() or None
        display_name = str(claims.get("name") or preferred_username or (email.split("@")[0] if email else "Member")).strip()

        raw_groups = claims.get("groups") or []
        if isinstance(raw_groups, str):
            groups = {g.strip().lower() for g in raw_groups.split(",") if g.strip()}
        elif isinstance(raw_groups, list):
            groups = {str(g).strip().lower() for g in raw_groups if str(g).strip()}
        else:
            groups = set()

        admin_group = self.settings.oidc_admin_group.strip().lower()
        is_group_admin = bool(admin_group and admin_group in groups)

        existing = db.fetch_one("SELECT * FROM users WHERE oidc_sub = ?", (sub,))
        if not existing and email and claims.get("email_verified") is True:
            existing = db.fetch_one(
                "SELECT * FROM users WHERE LOWER(email) = LOWER(?) AND oidc_sub IS NULL",
                (email,),
            )

        if existing:
            if not existing.get("is_active"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This account has been deactivated by an administrator.",
                )
            new_role = "admin" if (existing.get("role") == "admin" or is_group_admin) else "member"
            with db.write() as conn:
                conn.execute(
                    """
                    UPDATE users
                    SET oidc_sub = ?, oidc_issuer = ?, email = COALESCE(?, email),
                        display_name = COALESCE(NULLIF(?, ''), display_name),
                        role = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (sub, issuer, email, display_name, new_role, utc_now_iso(), existing["id"]),
                )
            updated = get_user_by_id(db, existing["id"])
            assert updated is not None
            return updated

        if not self.settings.oidc_auto_register:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Automatic OIDC user registration is disabled. Ask an admin to create your account.",
            )

        is_first = count_users(db) == 0
        role = "admin" if (is_first or is_group_admin) else "member"
        username_seed = preferred_username or (email.split("@")[0] if email else f"user_{sub[:8]}")
        username = ensure_unique_username(db, username_seed)
        return create_user(
            db,
            username=username,
            display_name=display_name,
            email=email,
            role=role,
            oidc_sub=sub,
            oidc_issuer=issuer,
        )
