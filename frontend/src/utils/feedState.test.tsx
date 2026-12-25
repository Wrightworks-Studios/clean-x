import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { LeftRail } from "../components/LeftRail";
import { RightSidebar } from "../components/RightSidebar";
import { SettingsPage } from "../pages/SettingsPage";
import type { CuratedTweet, UserPublic } from "../types";
import {
  applyScoresBatchToTweets,
  closeOverlayRestoringFeed,
  openOverlayPreservingFeed,
  ShortTtlCache,
  type NavigationFeedState,
} from "./feedState";

function makeTweet(id: string, text: string): CuratedTweet {
  return {
    id,
    text,
    author: {
      id: "u1",
      name: "Alice",
      screenName: "alice",
      profileImageUrl: "",
      verified: true,
      followers: 500,
      following: 100,
    },
    metrics: { likes: 10, retweets: 2, replies: 1, quotes: 0, views: 200, bookmarks: 3 },
    createdAt: "",
    createdAtISO: "2026-12-24T18:00:00Z",
    media: [],
    urls: [],
    isRetweet: false,
    retweetedBy: null,
    lang: "en",
    isPromoted: false,
    possiblySensitive: false,
    scores: {
      filters: {},
      rule_hashes: {},
      topic: null,
      topic_confidence: null,
      topic_probabilities: {},
      signal: null,
      signal_normalized: null,
      signal_confidence: null,
      model: null,
    },
    local_reasons: [],
  };
}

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
  auto_refresh_minutes: 15,
  bg_refresh_status: "ok",
  bg_refresh_note: "Pre-warmed 25 posts (10 newly scored, 15 cached).",
  filter_comments: true,
  infinite_scroll: true,
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

describe("Preserved Home feed state across Post/Profile open -> Back & progressive SSE score batches", () => {
  it("preserves tweets, active tab, peek mode, pagination cursor, and exact scrollY on Post open -> Back", () => {
    const initialTweets = [makeTweet("t1", "First post"), makeTweet("t2", "Second post")];
    const initialState: NavigationFeedState = {
      activeTab: "following",
      peekMode: "peek",
      snapshots: {
        following: {
          feedType: "following",
          tweets: initialTweets,
          meta: {
            next_cursor: "CUR_FOLLOWING_2",
            last_refresh_at: "2026-12-24T19:00:00Z",
            last_count: 25,
            cooldown_remaining: 0,
          },
          scrollY: 0,
          loadedAt: 1000,
        },
      },
      openThreadId: null,
      openAuthorHandle: null,
      returnScrollY: 0,
    };

    // User scrolled to 1480px and clicked into tweet t2
    const opened = openOverlayPreservingFeed(initialState, { kind: "thread", tweetId: "t2" }, 1480);
    expect(opened.openThreadId).toBe("t2");
    expect(opened.returnScrollY).toBe(1480);
    expect(opened.snapshots.following?.scrollY).toBe(1480);
    expect(opened.snapshots.following?.tweets).toEqual(initialTweets);
    expect(opened.snapshots.following?.meta.next_cursor).toBe("CUR_FOLLOWING_2");

    // Tapping Back closes overlay and restores exact scroll position & feed state untouched
    const { nextState, restoreScrollY } = closeOverlayRestoringFeed(opened);
    expect(nextState.openThreadId).toBeNull();
    expect(nextState.openAuthorHandle).toBeNull();
    expect(nextState.activeTab).toBe("following");
    expect(nextState.peekMode).toBe("peek");
    expect(nextState.snapshots.following?.tweets).toEqual(initialTweets);
    expect(nextState.snapshots.following?.meta.next_cursor).toBe("CUR_FOLLOWING_2");
    expect(restoreScrollY).toBe(1480);
  });

  it("merges progressive SSE scores_batch updates immutably into existing timeline tweets", () => {
    const t1 = makeTweet("t1", "Rage post");
    const t2 = makeTweet("t2", "Clean post");
    const t3 = makeTweet("t3", "Unscored yet");
    const list = [t1, t2, t3];

    const updated = applyScoresBatchToTweets(list, {
      t1: {
        scores: {
          filters: { f_rage: 0.94 },
          rule_hashes: { h_rage: 0.94 },
          topic: "other",
          topic_confidence: 0.88,
          topic_probabilities: { other: 0.88 },
          signal: 0.4,
          signal_normalized: 0.13,
          signal_confidence: 0.8,
          model: "jev-1.16.0",
        },
        local_reasons: [],
        matches: [{ source: "jev", filterId: "f_rage", label: "Rage Bait", color: "#ef4444", probability: 0.94 }],
      },
      t2: {
        scores: {
          filters: { f_rage: 0.04 },
          rule_hashes: { h_rage: 0.04 },
          topic: "ai",
          topic_confidence: 0.95,
          topic_probabilities: { ai: 0.95 },
          signal: 2.8,
          signal_normalized: 0.93,
          signal_confidence: 0.9,
          model: "jev-1.16.0",
        },
        local_reasons: [],
        matches: [],
      },
    });

    expect(updated).not.toBe(list);
    expect(updated[0].scores.filters.f_rage).toBe(0.94);
    expect(updated[1].scores.topic).toBe("ai");
    expect(updated[1].scores.signal).toBe(2.8);
    // Untouched tweet preserves exact object identity
    expect(updated[2]).toBe(t3);
  });

  it("expires entries in ShortTtlCache and enforces bounded maxEntries LRU cap", () => {
    const cache = new ShortTtlCache<string>(1000, 2);
    cache.set("a", "alpha", 100);
    cache.set("b", "beta", 200);
    expect(cache.get("a", 500)).toBe("alpha");
    // Adding "c" evicts LRU "b" (since "a" was just touched)
    cache.set("c", "gamma", 600);
    expect(cache.get("b", 700)).toBeNull();
    expect(cache.get("a", 700)).toBe("alpha");
    // Expires past TTL
    expect(cache.get("a", 1200)).toBeNull();
  });

  it("renders static sticky desktop LeftRail & RightSidebar columns and Settings auto-refresh dropdown", () => {
    const leftHtml = renderToStaticMarkup(
      <LeftRail
        activeSection="home"
        onSelect={vi.fn()}
        user={sampleUser}
        theme="lights-out"
        onChangeTheme={vi.fn()}
        onLogout={vi.fn()}
        activeFilterCount={2}
      />
    );
    expect(leftHtml).toContain("sticky top-0 h-[100dvh] self-start overflow-y-auto");
    expect(leftHtml).toContain("xc-subtle-scroll");

    const rightHtml = renderToStaticMarkup(
      <RightSidebar
        filters={[]}
        caughtByFilter={{}}
        caughtByLang={{}}
        excludedLangs={[]}
        infiniteScroll={true}
        filterComments={true}
        digestPreview={null}
        onQuickAddFilter={vi.fn()}
        onToggleFilter={vi.fn()}
        onToggleFilterMedia={vi.fn()}
        onDeleteFilter={vi.fn()}
        onToggleLang={vi.fn()}
        onToggleInfiniteScroll={vi.fn()}
        onToggleFilterComments={vi.fn()}
        onOpenPresets={vi.fn()}
        onSearchSubmit={vi.fn()}
        onOpenDigest={vi.fn()}
        onOpenThread={vi.fn()}
      />
    );
    expect(rightHtml).toContain("sticky top-0 h-[100dvh] self-start overflow-y-auto");
    expect(rightHtml).toContain("xc-subtle-scroll");

    const settingsHtml = renderToStaticMarkup(
      <SettingsPage
        user={sampleUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={vi.fn()}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={async () => false}
        initialTab="jev"
      />
    );
    expect(settingsHtml).toContain('id="auto-refresh-select"');
    expect(settingsHtml).toContain("Off (Manual refresh only)");
    expect(settingsHtml).toContain("Every 15 min");
    expect(settingsHtml).toContain("Every 30 min");
    expect(settingsHtml).toContain("Every 60 min");
    expect(settingsHtml).toContain("Pre-warmed 25 posts");
  });
});
