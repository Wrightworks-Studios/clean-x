"""Tests for OIDC PKCE/state/nonce/JWKS verification and Trusted ForwardAuth security guards."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient


def _generate_rsa_jwk(kid: str = "test-key-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


def test_oidc_full_pkce_jwks_flow_and_tamper_rejection(app_factory):
    issuer = "https://auth.example.com"
    client_id = "clean-x-client"
    client_secret = "super-oidc-secret"
    private_key, public_jwk = _generate_rsa_jwk("authelia-k1")

    captured: dict[str, str] = {}

    def oidc_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{issuer}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/api/oidc/authorization",
                    "token_endpoint": f"{issuer}/api/oidc/token",
                    "userinfo_endpoint": f"{issuer}/api/oidc/userinfo",
                    "jwks_uri": f"{issuer}/jwks.json",
                },
            )
        if url == f"{issuer}/jwks.json":
            return httpx.Response(200, json={"keys": [public_jwk]})
        if url == f"{issuer}/api/oidc/token":
            form = parse_qs(request.content.decode("utf-8"))
            verifier = form["code_verifier"][0]
            # Verify PKCE S256 challenge matches verifier sent during token exchange
            expected_challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                .decode("ascii")
                .rstrip("=")
            )
            assert expected_challenge == captured["code_challenge"]
            assert form["client_secret"][0] == client_secret

            nonce_to_sign = captured.get("override_nonce", captured["nonce"])
            now = int(time.time())
            id_token = jwt.encode(
                {
                    "iss": issuer,
                    "sub": "sub-alex-001",
                    "aud": client_id,
                    "exp": now + 300,
                    "iat": now,
                    "nonce": nonce_to_sign,
                    "preferred_username": "alex",
                    "name": "Alex M",
                    "email": "alex@example.com",
                    "email_verified": True,
                    "groups": ["household", "clean-x-admins"],
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "authelia-k1"},
            )
            return httpx.Response(200, json={"access_token": "tok_123", "id_token": id_token})
        return httpx.Response(404)

    app = app_factory(
        oidc_handler=oidc_handler,
        oidc_enabled=True,
        oidc_issuer_url=issuer,
        oidc_client_id=client_id,
        oidc_client_secret=client_secret,
        oidc_admin_group="clean-x-admins",
        oidc_display_name="Authelia",
    )
    # Simulate browser accessing via HTTPS behind SWAG reverse proxy
    client = TestClient(app, base_url="https://clean-x.example.com")

    # Start OIDC login behind SWAG reverse proxy headers
    login_resp = client.get(
        "/api/auth/oidc/login",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "clean-x.example.com"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    redirect_url = urlparse(login_resp.headers["location"])
    qs = parse_qs(redirect_url.query)
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["redirect_uri"] == ["https://clean-x.example.com/api/auth/oidc/callback"]

    captured["state"] = qs["state"][0]
    captured["nonce"] = qs["nonce"][0]
    captured["code_challenge"] = qs["code_challenge"][0]

    # Complete callback
    cb_resp = client.get(
        f"/api/auth/oidc/callback?code=authcode_1&state={captured['state']}",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "clean-x.example.com"},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    assert cb_resp.headers["location"] == "/"
    assert "Secure" in cb_resp.headers.get("set-cookie", "")

    # User is auto-provisioned as admin (in oidc_admin_group) and session works
    st = client.get("/api/auth/status").json()
    assert st["authenticated"] is True
    assert st["user"]["username"] == "alex"
    assert st["user"]["role"] == "admin"
    assert st["user"]["has_oidc"] is True

    # Replay of used state must fail
    replay = client.get(f"/api/auth/oidc/callback?code=authcode_1&state={captured['state']}")
    assert replay.status_code == 400

    # Nonce mismatch must fail
    login2 = client.get("/api/auth/oidc/login", follow_redirects=False)
    qs2 = parse_qs(urlparse(login2.headers["location"]).query)
    captured["state"] = qs2["state"][0]
    captured["nonce"] = qs2["nonce"][0]
    captured["code_challenge"] = qs2["code_challenge"][0]
    captured["override_nonce"] = "wrong-nonce-value"

    bad_cb = client.get(f"/api/auth/oidc/callback?code=authcode_2&state={captured['state']}")
    assert bad_cb.status_code == 401
    assert "nonce" in bad_cb.json()["detail"].lower()


def test_forward_auth_strictly_disabled_by_default(app_factory):
    # Default TRUSTED_PROXY_AUTH=false MUST ignore Remote-User headers!
    app_disabled = app_factory(trusted_proxy_auth=False)
    c1 = TestClient(app_disabled)
    st1 = c1.get(
        "/api/auth/status",
        headers={"Remote-User": "spoofed_admin", "Remote-Email": "spoof@evil.test"},
    ).json()
    assert st1["authenticated"] is False
    assert c1.get("/api/filters", headers={"Remote-User": "spoofed_admin"}).status_code == 401

    # Explicitly enabled TRUSTED_PROXY_AUTH=true provisions & authenticates user
    app_enabled = app_factory(trusted_proxy_auth=True, trusted_proxy_admin_group="admins")
    c2 = TestClient(app_enabled)
    st2 = c2.get(
        "/api/auth/status",
        headers={
            "Remote-User": "sam",
            "Remote-Name": "Sam R",
            "Remote-Email": "sam@example.com",
            "Remote-Groups": "household,admins",
        },
    ).json()
    assert st2["authenticated"] is True
    assert st2["user"]["username"] == "sam"
    assert st2["user"]["role"] == "admin"
