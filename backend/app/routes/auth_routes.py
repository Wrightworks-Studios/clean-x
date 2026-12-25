"""Authentication routes: local setup/login, invites, OIDC PKCE flow, and personal API tokens."""

from __future__ import annotations

import secrets
import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from ..auth import (
    AuthRateLimiter,
    count_users,
    create_api_token,
    create_session,
    delete_session,
    extract_session_cookie_token,
    get_client_ip,
    get_current_user,
    get_public_base_url,
    get_user_by_id,
    get_user_by_username,
    hash_password,
    hash_token,
    is_https_request,
    normalize_username,
    resolve_optional_user,
    user_row_to_public,
    verify_password,
)
from ..config import Settings
from ..db import Database, utc_now_iso
from ..models import (
    AuthStatusResponse,
    CreateApiTokenRequest,
    LoginRequest,
    PasswordChangeRequest,
    RegisterInviteRequest,
    SetupRequest,
)
from ..oidc import OIDCClient

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _oidc_state_cookie_name(settings: Settings) -> str:
    return f"{settings.session_cookie_name}_oidc_state"


def _rate_limit(request: Request, bucket: str, *, limit: int, window_seconds: int = 60) -> None:
    limiter: AuthRateLimiter | None = getattr(request.app.state, "auth_rate_limiter", None)
    if limiter is not None:
        limiter.check(bucket, get_client_ip(request), limit=limit, window_seconds=window_seconds)


@router.get("/status", response_model=AuthStatusResponse)
def auth_status(request: Request) -> AuthStatusResponse:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    user = resolve_optional_user(request)
    total_users = count_users(db)
    return AuthStatusResponse(
        authenticated=user is not None,
        needs_setup=(total_users == 0 and settings.local_auth_enabled),
        local_auth_enabled=settings.local_auth_enabled,
        oidc_enabled=settings.oidc_configured,
        oidc_display_name=settings.oidc_display_name,
        trusted_proxy_auth=settings.trusted_proxy_auth,
        allow_local_browser_cookies=settings.allow_local_browser_cookies,
        user=user_row_to_public(user) if user else None,
    )


@router.post("/setup")
def first_run_setup(body: SetupRequest, request: Request, response: Response) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    if not settings.local_auth_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Local authentication is disabled")

    username = normalize_username(body.username)
    pw_hash = hash_password(body.password)
    now_iso = utc_now_iso()
    user_id = str(uuid.uuid4())
    clean_display = (body.display_name or "").strip() or username
    clean_email = body.email.strip() if body.email else None

    with db.write() as conn:
        cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        if cnt_row and int(cnt_row["cnt"]) > 0:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Initial setup has already been completed")
        conn.execute(
            """
            INSERT INTO users (
                id, username, display_name, email, password_hash, role, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'admin', 1, ?, ?)
            """,
            (user_id, username, clean_display, clean_email, pw_hash, now_iso, now_iso),
        )

    user = get_user_by_id(db, user_id)
    assert user is not None
    create_session(db, settings, user["id"], request, response)
    return {"user": user_row_to_public(user)}


@router.post("/login")
def local_login(body: LoginRequest, request: Request, response: Response) -> dict:
    _rate_limit(request, "login", limit=10, window_seconds=60)
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    if not settings.local_auth_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Local authentication is disabled")

    user = get_user_by_username(db, body.username)
    if not user:
        user = db.fetch_one("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (body.username.strip(),))
    if not user or not verify_password(user.get("password_hash"), body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    if not user.get("is_active"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")

    create_session(db, settings, user["id"], request, response)
    return {"user": user_row_to_public(user)}


@router.post("/register")
def register_with_invite(body: RegisterInviteRequest, request: Request, response: Response) -> dict:
    _rate_limit(request, "register", limit=10, window_seconds=60)
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    if not settings.local_auth_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Local registration is disabled")

    username = normalize_username(body.username)
    pw_hash = hash_password(body.password)
    clean_display = (body.display_name or "").strip() or username
    clean_email = body.email.strip() if body.email else None
    code = body.invite_code.strip()
    user_id = str(uuid.uuid4())
    now_iso = utc_now_iso()

    with db.write() as conn:
        invite = conn.execute("SELECT * FROM invites WHERE code = ?", (code,)).fetchone()
        if not invite or invite["used_by"] or invite["expires_at"] < now_iso:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invite link is invalid or expired")

        taken = conn.execute("SELECT 1 FROM users WHERE LOWER(username) = LOWER(?)", (username,)).fetchone()
        if taken:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username is already taken")

        conn.execute(
            """
            INSERT INTO users (
                id, username, display_name, email, password_hash, role, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (user_id, username, clean_display, clean_email, pw_hash, invite["role"], now_iso, now_iso),
        )
        cur = conn.execute(
            "UPDATE invites SET used_by = ?, used_at = ? WHERE id = ? AND used_by IS NULL AND expires_at >= ?",
            (user_id, now_iso, invite["id"], now_iso),
        )
        if cur.rowcount != 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invite link is invalid or expired")

    user = get_user_by_id(db, user_id)
    assert user is not None
    create_session(db, settings, user["id"], request, response)
    return {"user": user_row_to_public(user)}


@router.get("/invite/{code}")
def validate_invite(code: str, request: Request) -> dict:
    _rate_limit(request, "invite", limit=20, window_seconds=60)
    db: Database = request.app.state.db
    invite = db.fetch_one("SELECT id, role, expires_at, used_by FROM invites WHERE code = ?", (code.strip(),))
    if not invite or invite.get("used_by") or invite["expires_at"] < utc_now_iso():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite link is invalid or expired")
    return {"valid": True, "role": invite["role"], "expires_at": invite["expires_at"]}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    delete_session(db, settings, request, response)
    return {"ok": True}


@router.post("/password")
def change_password(
    body: PasswordChangeRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    if user.get("password_hash"):
        if not body.current_password or not verify_password(user["password_hash"], body.current_password):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    new_hash = hash_password(body.new_password)
    raw_current_token = extract_session_cookie_token(settings, request)
    current_token_hash = hash_token(raw_current_token) if raw_current_token else None
    with db.write() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (new_hash, utc_now_iso(), user["id"]),
        )
        # Revoke all other active sessions on password change
        if current_token_hash:
            conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (user["id"], current_token_hash),
            )
        else:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
    return {"ok": True}


@router.get("/oidc/login")
async def oidc_login(
    request: Request,
    next: str = Query(default="/"),
) -> RedirectResponse:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    oidc: OIDCClient = request.app.state.oidc
    if not settings.oidc_configured:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OIDC is not enabled")
    base_url = get_public_base_url(request, settings)
    redirect_uri = f"{base_url}/api/auth/oidc/callback"
    auth_url, state = await oidc.start_authorization(db, redirect_uri=redirect_uri, next_url=next)
    resp = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    # Bind OIDC state to a short-lived HttpOnly SameSite=Lax cookie to prevent Login CSRF
    resp.set_cookie(
        key=_oidc_state_cookie_name(settings),
        value=hash_token(state),
        httponly=True,
        samesite="lax",
        secure=is_https_request(request, settings),
        max_age=600,
        path="/api/auth/oidc/callback",
    )
    return resp


@router.get("/oidc/callback")
async def oidc_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    error_description: str | None = Query(default=None),
) -> RedirectResponse:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    oidc: OIDCClient = request.app.state.oidc
    state_cookie_name = _oidc_state_cookie_name(settings)

    if error:
        msg = error_description or error
        resp = RedirectResponse(
            url=f"/?{urlencode({'auth_error': msg})}",
            status_code=status.HTTP_302_FOUND,
        )
        resp.delete_cookie(key=state_cookie_name, path="/api/auth/oidc/callback", samesite="lax")
        return resp
    if not code or not state:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing OIDC code or state")

    expected_state_hash = request.cookies.get(state_cookie_name) or ""
    if not expected_state_hash or not secrets.compare_digest(expected_state_hash, hash_token(state)):
        with db.write() as conn:
            conn.execute("DELETE FROM oidc_states WHERE state = ?", (state,))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or missing OIDC session state. Please try signing in again.",
        )

    user, next_url = await oidc.handle_callback(db, code=code, state=state)
    resp = RedirectResponse(url=next_url, status_code=status.HTTP_302_FOUND)
    resp.delete_cookie(key=state_cookie_name, path="/api/auth/oidc/callback", samesite="lax")
    create_session(db, settings, user["id"], request, resp)
    return resp


@router.get("/tokens")
def list_api_tokens(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    rows = db.fetch_all(
        """
        SELECT id, name, COALESCE(scope, 'full') AS scope, token_prefix, created_at, last_used_at, revoked_at
        FROM api_tokens
        WHERE user_id = ? AND revoked_at IS NULL
        ORDER BY created_at DESC
        """,
        (user["id"],),
    )
    return {"tokens": rows}


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
def generate_api_token(
    body: CreateApiTokenRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    record, raw_token = create_api_token(db, user["id"], body.name)
    return {"token_info": record, "token": raw_token}


@router.delete("/tokens/{token_id}")
def revoke_api_token(
    token_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    with db.write() as conn:
        cur = conn.execute(
            "UPDATE api_tokens SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (utc_now_iso(), token_id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API token not found")
    return {"ok": True}
