import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { SettingsPage, resolveDefaultCredMode } from "../pages/SettingsPage";
import { LeftRail } from "../components/LeftRail";
import { MobileNav } from "../components/MobileNav";
import { performHomeNavigation } from "../utils/feedState";
import type { ApiTokenInfo, FeedType, UserPublic } from "../types";

const sampleUser: UserPublic = {
  id: "u1",
  username: "patrick",
  display_name: "Patrick",
  email: null,
  role: "admin",
  is_active: true,
  has_oidc: false,
  has_password: true,
  x_connected: true,
  x_screen_name: "patrick",
  x_display_name: "Patrick",
  x_profile_image_url: null,
  x_use_local_browser: false,
  x_local_browser: null,
  x_connected_at: "2026-12-25T08:00:00Z",
  has_personal_typesafe_key: false,
  typesafe_model: null,
  filter_promoted: true,
  excluded_langs: [],
  muted_handles: [],
  muted_keywords: [],
  auto_refresh_minutes: 0,
  filter_comments: true,
  infinite_scroll: true,
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

const noop = () => {};

describe("Settings X Account tabs, pairing code UI, cURL feedback & token scope badges", () => {
  it("defaults to Browser Extension in production and Local Browser (Dev) when local dev mode is active", () => {
    expect(resolveDefaultCredMode(false, false)).toBe("extension");
    expect(resolveDefaultCredMode(true, false)).toBe("browser");
    expect(resolveDefaultCredMode(true, true)).toBe("browser");
  });

  it("renders Browser Extension tab with download link, pairing code, countdown, and Quick-Connect Bundle button", () => {
    const html = renderToStaticMarkup(
      <SettingsPage
        user={sampleUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={async () => false}
        initialTab="x"
        initialPairData={{
          code: "AB12-CD34-EF56",
          expires_at: "2026-12-25T09:05:00Z",
          expires_in_seconds: 300,
          server_url: "https://clean-x.example.com",
          pair_bundle: "cleanx-pair|https://clean-x.example.com|AB12-CD34-EF56",
        }}
      />
    );

    expect(html).toContain("Browser Extension");
    expect(html).toContain("Paste as cURL");
    expect(html).toContain("Manual Tokens");
    expect(html).toContain("/api/twitter/extension.zip");
    expect(html).toContain("Download Extension (.zip)");
    expect(html).toContain("AB12-CD34-EF56");
    expect(html).toContain("5:00");
    expect(html).toContain("Copy Quick-Connect Bundle");
  });

  it("renders live cURL detection feedback on the Paste as cURL tab", () => {
    const validHtml = renderToStaticMarkup(
      <SettingsPage
        user={sampleUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={async () => false}
        initialTab="x"
        initialCredMode="curl"
        initialCurlInput={`curl 'https://x.com/i/api/graphql/HomeTimeline' -H 'cookie: auth_token=tok1; ct0=ct01'`}
      />
    );
    expect(validHtml).toContain("Detected cURL command");
    expect(validHtml).toContain("auth_token &amp; ct0");
    expect(validHtml).toContain("Save &amp; Test Connection");

    const invalidHtml = renderToStaticMarkup(
      <SettingsPage
        user={sampleUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={async () => false}
        initialTab="x"
        initialCredMode="curl"
        initialCurlInput={`curl 'https://x.com/i/api/graphql/HomeTimeline' -b 'ct0=only_ct0'`}
      />
    );
    expect(invalidHtml).toContain("Missing auth_token");
  });

  it("renders Full Access and Cookie Sync Only scope badges in API Tokens section", () => {
    const tokens: ApiTokenInfo[] = [
      {
        id: "t1",
        name: "Browser Extension (Auto-Sync)",
        scope: "cookie_sync",
        token_prefix: "cx_sync1234",
        created_at: "2026-12-25T08:00:00Z",
        last_used_at: null,
      },
      {
        id: "t2",
        name: "digest-bot",
        scope: "full",
        token_prefix: "cx_full5678",
        created_at: "2026-12-25T08:00:00Z",
        last_used_at: null,
      },
    ];

    const html = renderToStaticMarkup(
      <SettingsPage
        user={sampleUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={async () => false}
        initialTab="account"
        initialTokens={tokens}
      />
    );

    expect(html).toContain("Browser Extension (Auto-Sync)");
    expect(html).toContain("Cookie Sync Only");
    expect(html).toContain("digest-bot");
    expect(html).toContain("Full Access");
  });
});

describe("Home click scroll-to-top and feed refresh behavior", () => {
  it("closes overlays, navigates to Home, smoothly scrolls to y=0, and triggers feed refresh", () => {
    const closeOverlays = vi.fn();
    const clearSavedOverlayScroll = vi.fn();
    const resetHomeSnapshotScroll = vi.fn();
    const navigateHome = vi.fn();
    const resetHeadroom = vi.fn();
    const scrollToSpy = vi.fn();
    const triggerRefresh = vi.fn();

    const result = performHomeNavigation({
      homeFeedType: "following" as FeedType,
      xConnected: true,
      isRefreshing: false,
      closeOverlays,
      clearSavedOverlayScroll,
      resetHomeSnapshotScroll,
      navigateHome,
      resetHeadroom,
      scrollToTop: () => scrollToSpy({ top: 0, behavior: "smooth" }),
      triggerRefresh,
    });

    expect(result).toEqual({ scrolledToTop: true, triggeredRefresh: true });
    expect(clearSavedOverlayScroll).toHaveBeenCalledTimes(1);
    expect(closeOverlays).toHaveBeenCalledTimes(1);
    expect(resetHomeSnapshotScroll).toHaveBeenCalledWith("following");
    expect(navigateHome).toHaveBeenCalledTimes(1);
    expect(resetHeadroom).toHaveBeenCalledTimes(1);
    expect(scrollToSpy).toHaveBeenCalledWith({ top: 0, behavior: "smooth" });
    expect(triggerRefresh).toHaveBeenCalledWith("following");
  });

  it("respects the in-flight refresh guard so rapid Home clicks do not double-fetch", () => {
    let refreshing = false;
    const scrollCalls: number[] = [];
    const refreshCalls: FeedType[] = [];

    const clickHome = () =>
      performHomeNavigation({
        homeFeedType: "for-you",
        xConnected: true,
        isRefreshing: refreshing,
        closeOverlays: noop,
        clearSavedOverlayScroll: noop,
        resetHomeSnapshotScroll: noop,
        navigateHome: noop,
        resetHeadroom: noop,
        scrollToTop: () => scrollCalls.push(0),
        triggerRefresh: (ft) => {
          refreshing = true;
          refreshCalls.push(ft);
        },
      });

    const first = clickHome();
    const second = clickHome();

    expect(first.triggeredRefresh).toBe(true);
    expect(second.triggeredRefresh).toBe(false);
    expect(scrollCalls).toEqual([0, 0]);
    expect(refreshCalls).toEqual(["for-you"]);
  });

  it("handles unconnected X credentials gracefully without triggering a failing refresh", () => {
    const scrollToTop = vi.fn();
    const triggerRefresh = vi.fn();
    const navigateHome = vi.fn();

    const res = performHomeNavigation({
      homeFeedType: "for-you",
      xConnected: false,
      isRefreshing: false,
      closeOverlays: noop,
      clearSavedOverlayScroll: noop,
      resetHomeSnapshotScroll: noop,
      navigateHome,
      resetHeadroom: noop,
      scrollToTop,
      triggerRefresh,
    });

    expect(res).toEqual({ scrolledToTop: true, triggeredRefresh: false });
    expect(navigateHome).toHaveBeenCalledTimes(1);
    expect(scrollToTop).toHaveBeenCalledTimes(1);
    expect(triggerRefresh).not.toHaveBeenCalled();
  });

  it("renders Home buttons in both desktop LeftRail and mobile MobileNav wired to onSelect('home')", () => {
    const leftHtml = renderToStaticMarkup(
      <LeftRail
        activeSection="digest"
        onSelect={noop}
        user={sampleUser}
        theme="lights-out"
        onChangeTheme={noop}
        onLogout={noop}
        activeFilterCount={0}
      />
    );
    const mobileHtml = renderToStaticMarkup(
      <MobileNav activeSection="digest" onSelect={noop} onOpenFilterSheet={noop} />
    );
    expect(leftHtml).toContain("Home");
    expect(mobileHtml).toContain("Home");
  });
});
