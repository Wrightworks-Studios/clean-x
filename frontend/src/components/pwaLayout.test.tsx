import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthPage } from "../pages/AuthPage";
import { DigestPage } from "../pages/DigestPage";
import { FeedPage } from "../pages/FeedPage";
import { FiltersPage } from "../pages/FiltersPage";
import { SearchPage } from "../pages/SearchPage";
import { SettingsPage } from "../pages/SettingsPage";
import type { UserPublic } from "../types";
import { detectStandalone, syncStandaloneClass } from "../utils/pwa";
import { LightboxModal } from "./LightboxModal";
import { MobileNav } from "./MobileNav";
import { PresetDrawer } from "./PresetDrawer";
import { ProfileModal } from "./ProfileModal";
import { ThreadModal } from "./ThreadModal";

const noop = () => {};
const noopAsync = async () => {};
const emptyLocalPrefs = {
  filterPromoted: true,
  excludedLangs: [],
  mutedHandles: [],
  mutedKeywords: [],
};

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
  x_connected_at: "2026-12-24T18:00:00Z",
  has_personal_typesafe_key: false,
  typesafe_model: null,
  filter_promoted: true,
  excluded_langs: [],
  muted_handles: [],
  muted_keywords: [],
  auto_refresh_minutes: 0,
  bg_refresh_status: null,
  bg_refresh_note: null,
  filter_comments: true,
  infinite_scroll: true,
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

function extractHeaderClass(html: string): string {
  const match = html.match(/<header\s+class="([^"]+)"/);
  return match?.[1] ?? "";
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("iOS standalone PWA safe-area & navigation layout", () => {
  it("renders ThreadModal with a sticky headroom safe-area top bar, 44px Back button, standalone scrim, and isolated scroll body", () => {
    const html = renderToStaticMarkup(
      <ThreadModal
        tweetId="1234567890"
        filters={[]}
        localPrefs={emptyLocalPrefs}
        filterComments={true}
        infiniteScroll={true}
        defaultPeekMode="clean"
        threadScoreEvent={null}
        onToggleFilterComments={noopAsync}
        onClose={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );

    const headerClass = extractHeaderClass(html);
    expect(html).toContain("h-[100dvh]");
    expect(headerClass).toContain("sticky top-0 z-30 xc-header xc-safe-top");
    expect(headerClass).toContain("xc-headroom");
    expect(headerClass).toContain("md:translate-y-0");
    expect(headerClass).not.toMatch(/(?:^|\s)(?:p|pt|py)-/);
    expect(html).toContain("xc-status-bar-scrim");
    expect(html).toContain('aria-label="Back to timeline"');
    expect(html).toContain("min-h-[44px] min-w-[44px]");
    expect(html).toContain(">Post</span>");
    expect(html).toContain("flex-1 min-h-0 overflow-y-auto overscroll-contain xc-ios-scroll xc-pb-mobile-nav");
    expect(html).toContain("xc-swipe-sheet touch-pan-y");
    expect(html).toContain('data-swipe-sheet="thread"');
  });

  it("renders ProfileModal with a sticky headroom safe-area top bar, 44px Back button, standalone scrim, and isolated scroll body", () => {
    const html = renderToStaticMarkup(
      <ProfileModal
        handle="karpathy"
        filters={[]}
        localPrefs={emptyLocalPrefs}
        infiniteScroll={true}
        onClose={noop}
        onOpenThread={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );

    const headerClass = extractHeaderClass(html);
    expect(html).toContain("h-[100dvh]");
    expect(headerClass).toContain("sticky top-0 z-30 xc-header xc-safe-top");
    expect(headerClass).toContain("xc-headroom");
    expect(headerClass).toContain("md:translate-y-0");
    expect(headerClass).not.toMatch(/(?:^|\s)(?:p|pt|py)-/);
    expect(html).toContain("xc-status-bar-scrim");
    expect(html).toContain('aria-label="Back from profile"');
    expect(html).toContain("min-h-[44px] min-w-[44px]");
    expect(html).toContain("flex-1 min-h-0 overflow-y-auto overscroll-contain xc-ios-scroll xc-pb-mobile-nav");
    expect(html).toContain("xc-swipe-sheet touch-pan-y");
    expect(html).toContain('data-swipe-sheet="profile"');
  });

  it("keeps MobileNav above Thread/Profile overlays with bottom safe-area inset and 44px touch targets", () => {
    const html = renderToStaticMarkup(
      <MobileNav activeSection="home" onSelect={noop} onOpenFilterSheet={noop} />
    );

    expect(html).toContain("z-50");
    expect(html).toContain("xc-safe-bottom-nav");
    expect(html).toContain("min-h-[44px] min-w-[44px]");
    expect(html).toContain(">Home</span>");
    expect(html).toContain(">Digest</span>");
    expect(html).toContain(">Filters</span>");
  });

  it("offsets LightboxModal close button below the iOS safe-area top inset plus standalone clearance", () => {
    const html = renderToStaticMarkup(
      <LightboxModal
        images={["https://pbs.twimg.com/media/example.jpg"]}
        index={0}
        onClose={noop}
        onNavigate={noop}
      />
    );

    expect(html).toContain("z-[60]");
    expect(html).toContain("top-[calc(1rem+var(--xc-safe-top)+var(--xc-safe-top-extra))]");
    expect(html).toContain("min-w-[44px] min-h-[44px]");
  });

  it("adds xc-standalone on <html> when window.navigator.standalone === true and clears it otherwise", () => {
    const classes = new Set<string>();
    const mockDoc = {
      documentElement: {
        classList: {
          toggle: (name: string, force?: boolean) => {
            if (force === undefined) {
              if (classes.has(name)) {
                classes.delete(name);
                return false;
              }
              classes.add(name);
              return true;
            }
            if (force) classes.add(name);
            else classes.delete(name);
            return force;
          },
          contains: (name: string) => classes.has(name),
        },
      },
    };

    vi.stubGlobal("document", mockDoc);
    vi.stubGlobal("window", {
      matchMedia: () => ({ matches: false }),
      navigator: { standalone: true },
    });

    expect(detectStandalone()).toBe(true);
    expect(syncStandaloneClass()).toBe(true);
    expect(classes.has("xc-standalone")).toBe(true);

    vi.stubGlobal("window", {
      matchMedia: () => ({ matches: false }),
      navigator: { standalone: false },
    });

    expect(detectStandalone()).toBe(false);
    expect(syncStandaloneClass()).toBe(false);
    expect(classes.has("xc-standalone")).toBe(false);

    vi.stubGlobal("window", {
      matchMedia: (query: string) => ({ matches: query === "(display-mode: standalone)" }),
      navigator: { standalone: false },
    });

    expect(detectStandalone()).toBe(true);
    expect(syncStandaloneClass()).toBe(true);
    expect(classes.has("xc-standalone")).toBe(true);
  });

  it("defines extra standalone top clearance below env(safe-area-inset-top) in index.css and bumps sw.js cache", async () => {
    const fsModuleName = ["node", "fs"].join(":");
    const fs = (await import(/* @vite-ignore */ fsModuleName)) as {
      readFileSync: (path: URL, encoding: "utf8") => string;
    };
    const indexCss = fs.readFileSync(new URL("../index.css", import.meta.url), "utf8");
    const swJs = fs.readFileSync(new URL("../../public/sw.js", import.meta.url), "utf8");

    expect(indexCss).toContain("--xc-safe-top: env(safe-area-inset-top, 0px);");
    expect(indexCss).toContain("--xc-safe-top-extra: 0px;");
    expect(indexCss).toMatch(/@media\s*\(display-mode:\s*standalone\)\s*\{[\s\S]*--xc-safe-top-extra:\s*16px;/);
    expect(indexCss).toMatch(/html\.xc-standalone\s*\{[\s\S]*--xc-safe-top-extra:\s*16px;/);
    expect(indexCss).toMatch(/\.xc-safe-top\s*\{[\s\S]*padding-top:\s*calc\(var\(--xc-safe-top\)\s*\+\s*var\(--xc-safe-top-extra\)\);/);
    expect(indexCss).toMatch(/\.xc-headroom\s*\{[\s\S]*transition:\s*transform 220ms cubic-bezier\(0\.22, 1, 0\.36, 1\);/);
    expect(indexCss).toMatch(/\.xc-headroom-hidden\s*\{[\s\S]*transform:\s*translateY\(-100%\);/);
    expect(indexCss).toMatch(/\.xc-status-bar-scrim\s*\{[\s\S]*height:\s*var\(--xc-safe-top\);/);
    expect(indexCss).toMatch(/@media\s*\(min-width:\s*768px\)\s*\{[\s\S]*\.xc-headroom-hidden\s*\{[\s\S]*transform:\s*translateY\(0\);/);
    expect(indexCss).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*\.xc-headroom[\s\S]*transition:\s*none;/);
    expect(indexCss).toMatch(/\.xc-swipe-sheet\s*\{[\s\S]*touch-action:\s*pan-y;/);
    expect(swJs).toContain('const CACHE_NAME = "clean-x-shell-v8";');
  });

  it("applies xc-safe-top without overriding padding utilities across all page headers and top overlays", () => {
    vi.stubGlobal("window", { location: { search: "" } });

    const pageHtmls = [
      renderToStaticMarkup(
        <FeedPage
          feedType="for-you"
          onSelectFeedType={noop}
          user={sampleUser}
          evaluatedTweets={[]}
          shownCount={0}
          filteredCount={0}
          meta={{ next_cursor: null, last_refresh_at: null, last_count: 0, cooldown_remaining: 0 }}
          peekMode="clean"
          onChangePeekMode={noop}
          infiniteScroll={true}
          onToggleInfiniteScroll={noop}
          loading={false}
          refreshing={false}
          loadingMore={false}
          jevConfigured={true}
          progressLabel={null}
          progressPct={null}
          error={null}
          onRefresh={noop}
          onLoadMore={async () => ({ nextCursor: null })}
          onOpenThread={noop}
          onOpenAuthor={noop}
          onOpenSearch={noop}
          onOpenImage={noop}
          onGoToSettings={noop}
        />
      ),
      renderToStaticMarkup(
        <DigestPage
          onOpenThread={noop}
          onOpenAuthor={noop}
          onOpenSearch={noop}
          onOpenImage={noop}
          onGoToSettings={noop}
        />
      ),
      renderToStaticMarkup(
        <FiltersPage
          user={sampleUser}
          filters={[]}
          onRefreshFilters={noopAsync}
          onUpdateUser={noop}
          onToggleFilter={noop}
          onToggleFilterMedia={noop}
          onDeleteFilter={noop}
          onOpenPresets={noop}
        />
      ),
      renderToStaticMarkup(
        <SearchPage
          initialQuery=""
          filters={[]}
          localPrefs={emptyLocalPrefs}
          peekMode="clean"
          onChangePeekMode={noop}
          onOpenThread={noop}
          onOpenAuthor={noop}
          onOpenSearch={noop}
          onOpenImage={noop}
        />
      ),
      renderToStaticMarkup(
        <SettingsPage
          user={sampleUser}
          allowLocalBrowserCookies={false}
          onUserUpdated={noop}
          canPromptInstall={false}
          isStandalone={true}
          isIos={true}
          onInstallApp={async () => false}
        />
      ),
    ];

    for (const html of pageHtmls) {
      const headerClass = extractHeaderClass(html);
      expect(headerClass).toContain("sticky top-0");
      expect(headerClass).toContain("xc-header");
      expect(headerClass).toContain("xc-safe-top");
      expect(headerClass).toContain("xc-headroom");
      expect(headerClass).toContain("md:translate-y-0");
      expect(headerClass).not.toMatch(/(?:^|\s)(?:p|pt|py)-/);
      expect(html).toContain("xc-status-bar-scrim");
      expect(html).toContain("pointer-events-none");
    }

    const authHtml = renderToStaticMarkup(
      <AuthPage
        authStatus={{
          authenticated: false,
          needs_setup: false,
          local_auth_enabled: true,
          oidc_enabled: false,
          oidc_display_name: "OIDC",
          trusted_proxy_auth: false,
          allow_local_browser_cookies: false,
          user: null,
        }}
        onAuthenticated={noop}
      />
    );
    expect(authHtml).toContain("pt-[calc(1rem+var(--xc-safe-top)+var(--xc-safe-top-extra))]");

    const presetHtml = renderToStaticMarkup(
      <PresetDrawer open={true} presets={[]} existingFilters={[]} onClose={noop} onAddPreset={noopAsync} />
    );
    expect(presetHtml).toContain("pt-[calc(1rem+var(--xc-safe-top)+var(--xc-safe-top-extra))]");
  });
});
