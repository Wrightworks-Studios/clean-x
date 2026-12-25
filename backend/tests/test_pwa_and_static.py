"""Tests for PWA manifest, Service Worker headers/rules, and real PNG icon assets."""

from __future__ import annotations

import struct
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"


def _png_dimensions(raw: bytes) -> tuple[int, int]:
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", "Not a valid PNG signature"
    width, height = struct.unpack(">II", raw[16:24])
    return width, height


def test_pwa_manifest_service_worker_and_icons(app_factory):
    assert FRONTEND_DIST.is_dir(), "Run `npm run build` in frontend/ before testing static PWA serving"
    app = app_factory(static_dir=FRONTEND_DIST)
    client = TestClient(app)

    # 1. Manifest served with exact media type and required PWA fields
    m_resp = client.get("/manifest.webmanifest")
    assert m_resp.status_code == 200
    assert "application/manifest+json" in m_resp.headers["content-type"]
    manifest = m_resp.json()
    assert manifest["name"] == "Clean-X"
    assert manifest["short_name"] == "Clean-X"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["background_color"] == "#000000"
    assert manifest["theme_color"] == "#000000"

    icon_specs = {(i["src"], i["sizes"], i.get("purpose", "any")) for i in manifest["icons"]}
    assert ("/icons/icon-192.png", "192x192", "any") in icon_specs
    assert ("/icons/icon-512.png", "512x512", "any") in icon_specs
    assert ("/icons/icon-512-maskable.png", "512x512", "maskable") in icon_specs

    # 2. Service worker served at root with no-cache & never caches /api/ (both GET & HEAD)
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "javascript" in sw_resp.headers["content-type"]
    assert "no-cache" in sw_resp.headers.get("cache-control", "").lower()
    assert sw_resp.headers.get("service-worker-allowed") == "/"
    assert 'url.pathname.startsWith("/api/")' in sw_resp.text
    assert client.head("/sw.js").status_code == 200
    assert client.head("/manifest.webmanifest").status_code == 200
    assert client.head("/api/health").status_code == 200

    # 3. Verify all real PNG & SVG icons exist, return 200, and have exact PNG dimensions
    expected_pngs = {
        "/icons/icon-192.png": (192, 192),
        "/icons/icon-512.png": (512, 512),
        "/icons/icon-512-maskable.png": (512, 512),
        "/icons/apple-touch-icon.png": (180, 180),
    }
    for path, dims in expected_pngs.items():
        r = client.get(path)
        assert r.status_code == 200, f"Missing icon {path}"
        assert _png_dimensions(r.content) == dims

    svg_resp = client.get("/icons/favicon.svg")
    assert svg_resp.status_code == 200
    assert "<svg" in svg_resp.text

    # 4. Index HTML includes required iOS & Android PWA meta tags
    idx_resp = client.get("/")
    assert idx_resp.status_code == 200
    html = idx_resp.text
    assert 'viewport-fit=cover' in html
    assert 'name="apple-mobile-web-app-capable" content="yes"' in html
    assert 'name="mobile-web-app-capable" content="yes"' in html
    assert 'name="apple-mobile-web-app-status-bar-style" content="black-translucent"' in html
    assert 'name="apple-mobile-web-app-title" content="Clean-X"' in html
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'rel="apple-touch-icon"' in html
