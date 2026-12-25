import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import { api, ApiError } from "./api";
import type {
  AuthStatus,
  CuratedTweet,
  DigestResponse,
  FeedMeta,
  FeedType,
  FilterPreset,
  FilterRule,
  NavSection,
  PeekMode,
  ThemeMode,
  ThreadScoreEvent,
  UserPublic,
} from "./types";
import { evaluateTimeline, nextPeekMode, type LocalFilterPrefs } from "./utils/filterEngine";
import type { InfiniteScrollLoadResult } from "./utils/infiniteScroll";
import { syncThemeColorMeta, usePwaInstall } from "./utils/pwa";
import { LeftRail } from "./components/LeftRail";
import { MobileNav } from "./components/MobileNav";
import { RightSidebar } from "./components/RightSidebar";
import { PresetDrawer } from "./components/PresetDrawer";
import { LightboxModal } from "./components/LightboxModal";
import { ThreadModal } from "./components/ThreadModal";
import { ProfileModal } from "./components/ProfileModal";
import { AuthPage } from "./pages/AuthPage";
import { FeedPage } from "./pages/FeedPage";
import { DigestPage } from "./pages/DigestPage";
import { SearchPage } from "./pages/SearchPage";
import { FiltersPage } from "./pages/FiltersPage";
import { SettingsPage } from "./pages/SettingsPage";

const EMPTY_META: FeedMeta = {
  next_cursor: null,
  last_refresh_at: null,
  last_count: 0,
  cooldown_remaining: 0,
};

export const App: React.FC = () => {
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [user, setUser] = useState<UserPublic | null>(null);
  const [theme, setTheme] = useState<ThemeMode>("lights-out");

  const [section, setSection] = useState<NavSection>("home");
  const [feedType, setFeedType] = useState<FeedType>("for-you");
  const [peekMode, setPeekMode] = useState<PeekMode>("clean");

  const [tweets, setTweets] = useState<CuratedTweet[]>([]);
  const [filters, setFilters] = useState<FilterRule[]>([]);
  const [presets, setPresets] = useState<FilterPreset[]>([]);
  const [meta, setMeta] = useState<FeedMeta>(EMPTY_META);
  const [jevConfigured, setJevConfigured] = useState(true);
  const [digestPreview, setDigestPreview] = useState<DigestResponse | null>(null);

  const [loadingFeed, setLoadingFeed] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [feedError, setFeedError] = useState<string | null>(null);

  const [progressLabel, setProgressLabel] = useState<string | null>(null);
  const [progressPct, setProgressPct] = useState<number | null>(null);

  // Overlays & navigation context
  const [presetOpen, setPresetOpen] = useState(false);
  const [mobileFilterSheetOpen, setMobileFilterSheetOpen] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [activeAuthorHandle, setActiveAuthorHandle] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [lightbox, setLightbox] = useState<{ images: string[]; index: number } | null>(null);
  const [threadScoreEvent, setThreadScoreEvent] = useState<ThreadScoreEvent | null>(null);

  const pwa = usePwaInstall();
  const currentFeedRef = useRef<FeedType>("for-you");
  const threadEventSeqRef = useRef(0);

  // Sync HTML theme attribute & dynamic <meta name="theme-color">
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    syncThemeColorMeta(theme);
  }, [theme]);

  // Initial auth status check
  useEffect(() => {
    api
      .getAuthStatus()
      .then((st) => {
        setAuthStatus(st);
        if (st.authenticated && st.user) {
          setUser(st.user);
          setTheme((st.user.theme as ThemeMode) || "lights-out");
          setPeekMode((st.user.default_peek_mode as PeekMode) || "clean");
        }
      })
      .catch(() => {
        setAuthStatus({
          authenticated: false,
          needs_setup: false,
          local_auth_enabled: true,
          oidc_enabled: false,
          oidc_display_name: "OIDC",
          trusted_proxy_auth: false,
          allow_local_browser_cookies: false,
          user: null,
        });
      });
  }, []);

  const activeFeedType: FeedType = section === "bookmarks" ? "bookmarks" : feedType;
  currentFeedRef.current = activeFeedType;

  const loadFeed = useCallback(async (ft: FeedType) => {
    setLoadingFeed(true);
    setFeedError(null);
    try {
      const res = await api.getFeed(ft);
      setTweets(res.tweets);
      setFilters(res.filters);
      setMeta(res.meta);
      setJevConfigured(res.jev_configured);
    } catch (err) {
      setFeedError(err instanceof ApiError ? err.message : "Failed to load timeline");
    } finally {
      setLoadingFeed(false);
    }
  }, []);

  const loadFiltersAndPresets = useCallback(async () => {
    try {
      const res = await api.listFilters();
      setFilters(res.filters);
      setPresets(res.presets);
    } catch {
      // ignore
    }
  }, []);

  const loadDigestPreview = useCallback(async () => {
    try {
      const res = await api.getDigest({ hours: 48, min_signal: 1.5 });
      setDigestPreview(res);
    } catch {
      // ignore
    }
  }, []);

  // Load user data when authenticated
  useEffect(() => {
    if (!user) return;
    loadFiltersAndPresets();
    loadDigestPreview();
  }, [user?.id, loadFiltersAndPresets, loadDigestPreview]);

  useEffect(() => {
    if (!user) return;
    if (section === "home" || section === "bookmarks") {
      loadFeed(activeFeedType);
    }
  }, [user?.id, section, activeFeedType, loadFeed]);

  // SSE subscription for live fetch + Jev backfill progress
  useEffect(() => {
    if (!user) return;
    const es = new EventSource("/api/events");

    es.addEventListener("refresh_start", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        setProgressLabel(`Fetching ${d.feed_type} from X…`);
        setProgressPct(15);
      } catch {
        // ignore
      }
    });

    es.addEventListener("refresh_fetched", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        setProgressLabel(`Fetched ${d.fetched_count} posts — scoring with TypeSafe Jev…`);
        setProgressPct(35);
      } catch {
        // ignore
      }
    });

    es.addEventListener("scoring_progress", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        const pct = d.total > 0 ? Math.round((d.completed / d.total) * 100) : 100;
        setProgressLabel(`Jev scoring ${d.completed}/${d.total} (${d.cache_hits} cached)`);
        setProgressPct(pct);
      } catch {
        // ignore
      }
    });

    es.addEventListener("refresh_complete", () => {
      setProgressLabel(null);
      setProgressPct(null);
    });

    es.addEventListener("backfill_start", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        const modeTag = d.include_media ? " (Jev Vision)" : "";
        setProgressLabel(`Backfilling "${d.filter_name}"${modeTag} across ${d.total} cached posts…`);
        setProgressPct(10);
      } catch {
        // ignore
      }
    });

    es.addEventListener("backfill_progress", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        const pct = d.total > 0 ? Math.round((d.completed / d.total) * 100) : 100;
        setProgressLabel(`Jev backfill ${d.completed}/${d.total}…`);
        setProgressPct(pct);
      } catch {
        // ignore
      }
    });

    es.addEventListener("backfill_complete", () => {
      setProgressLabel(null);
      setProgressPct(null);
      loadFeed(currentFeedRef.current);
      loadDigestPreview();
    });

    es.addEventListener("backfill_error", () => {
      setProgressLabel(null);
      setProgressPct(null);
    });

    es.addEventListener("thread_scoring_start", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        threadEventSeqRef.current += 1;
        setThreadScoreEvent({
          kind: "start",
          tweet_id: String(d.tweet_id || ""),
          total: typeof d.total === "number" ? d.total : undefined,
          seq: threadEventSeqRef.current,
        });
      } catch {
        // ignore
      }
    });

    es.addEventListener("thread_scores_update", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        threadEventSeqRef.current += 1;
        setThreadScoreEvent({
          kind: "update",
          tweet_id: String(d.tweet_id || ""),
          completed: typeof d.completed === "number" ? d.completed : undefined,
          total: typeof d.total === "number" ? d.total : undefined,
          updates: d.updates || {},
          seq: threadEventSeqRef.current,
        });
      } catch {
        // ignore
      }
    });

    es.addEventListener("thread_scoring_complete", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        threadEventSeqRef.current += 1;
        setThreadScoreEvent({
          kind: "complete",
          tweet_id: String(d.tweet_id || ""),
          updates: d.updates || {},
          seq: threadEventSeqRef.current,
        });
      } catch {
        // ignore
      }
    });

    return () => {
      es.close();
    };
  }, [user?.id, loadFeed, loadDigestPreview]);

  // Keyboard shortcut 'F' to cycle Clean -> Peek Filtered -> Only Filtered
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.key === "f" || e.key === "F") {
        e.preventDefault();
        setPeekMode((prev) => nextPeekMode(prev));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  // Optional auto-refresh timer
  useEffect(() => {
    if (!user || !user.auto_refresh_minutes || user.auto_refresh_minutes <= 0 || !user.x_connected) return;
    const interval = setInterval(() => {
      if (document.visibilityState === "visible" && (section === "home" || section === "bookmarks")) {
        handleRefresh(false);
      }
    }, user.auto_refresh_minutes * 60 * 1000);
    return () => clearInterval(interval);
  }, [user?.auto_refresh_minutes, user?.x_connected, section, activeFeedType]);

  const handleRefresh = async (force = false) => {
    if (refreshing) return;
    setRefreshing(true);
    setFeedError(null);
    try {
      const res = await api.refreshFeed(activeFeedType, { force });
      setTweets(res.tweets);
      setFilters(res.filters);
      setMeta(res.meta);
      setJevConfigured(res.scoring.jev_configured);
      loadDigestPreview();
    } catch (err) {
      setFeedError(err instanceof ApiError ? err.message : "Failed to refresh feed");
    } finally {
      setRefreshing(false);
      setProgressLabel(null);
      setProgressPct(null);
    }
  };

  const handleLoadMore = async (): Promise<InfiniteScrollLoadResult> => {
    if (!meta.next_cursor || loadingMore) {
      return { nextCursor: meta.next_cursor };
    }
    setLoadingMore(true);
    setFeedError(null);
    const prevVisibleIds = new Set(evaluation.visible.map((item) => item.tweet.id));
    try {
      const res = await api.refreshFeed(activeFeedType, {
        count: 25,
        cursor: meta.next_cursor,
        force: true,
      });
      const nextEval = evaluateTimeline(res.tweets, res.filters, localPrefs, peekMode);
      const addedVisibleCount = nextEval.visible.filter((item) => !prevVisibleIds.has(item.tweet.id)).length;
      setTweets(res.tweets);
      setFilters(res.filters);
      setMeta(res.meta);
      return { nextCursor: res.meta.next_cursor, addedVisibleCount };
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Failed to load more posts";
      throw new Error(message);
    } finally {
      setLoadingMore(false);
    }
  };

  const handleToggleFilter = async (filterId: string, enabled: boolean) => {
    setFilters((prev) => prev.map((f) => (f.id === filterId ? { ...f, enabled } : f)));
    try {
      const res = await api.updateFilter(filterId, { enabled });
      setFilters((prev) => prev.map((f) => (f.id === filterId ? res.filter : f)));
    } catch {
      loadFiltersAndPresets();
    }
  };

  const handleToggleFilterMedia = async (filterId: string, includeMedia: boolean) => {
    setFilters((prev) => prev.map((f) => (f.id === filterId ? { ...f, include_media: includeMedia } : f)));
    try {
      const res = await api.updateFilter(filterId, { include_media: includeMedia });
      setFilters((prev) => prev.map((f) => (f.id === filterId ? res.filter : f)));
      if (!res.backfill_job || res.backfill_job.status !== "running") {
        loadFeed(currentFeedRef.current);
      }
    } catch {
      loadFiltersAndPresets();
    }
  };

  const handleToggleFilterComments = async (enabled: boolean) => {
    if (!user) return;
    setUser({ ...user, filter_comments: enabled });
    try {
      const res = await api.updateSettings({ filter_comments: enabled });
      setUser(res.user);
    } catch {
      setUser(user);
    }
  };

  const handleToggleInfiniteScroll = async (enabled: boolean) => {
    if (!user) return;
    setUser({ ...user, infinite_scroll: enabled });
    try {
      const res = await api.updateSettings({ infinite_scroll: enabled });
      setUser(res.user);
    } catch {
      setUser(user);
    }
  };

  const handleDeleteFilter = async (filterId: string) => {
    setFilters((prev) => prev.filter((f) => f.id !== filterId));
    try {
      await api.deleteFilter(filterId);
    } catch {
      loadFiltersAndPresets();
    }
  };

  const handleQuickAddFilter = async (text: string) => {
    const res = await api.quickCreateFilter(text);
    setFilters((prev) => [...prev, res.filter]);
  };

  const handleAddPreset = async (presetKey: string) => {
    const res = await api.addPresetFilter(presetKey);
    setFilters((prev) => {
      const exists = prev.some((f) => f.id === res.filter.id);
      return exists ? prev.map((f) => (f.id === res.filter.id ? res.filter : f)) : [...prev, res.filter];
    });
  };

  const handleToggleLang = async (langCode: string) => {
    if (!user) return;
    const nextLangs = user.excluded_langs.includes(langCode)
      ? user.excluded_langs.filter((l) => l !== langCode)
      : [...user.excluded_langs, langCode];
    setUser({ ...user, excluded_langs: nextLangs });
    try {
      const res = await api.updateSettings({ excluded_langs: nextLangs });
      setUser(res.user);
    } catch {
      // revert on error
    }
  };

  const handleChangeTheme = (nextTheme: ThemeMode) => {
    setTheme(nextTheme);
    if (user) {
      setUser({ ...user, theme: nextTheme });
      api.updateSettings({ theme: nextTheme }).catch(() => {});
    }
  };

  const handleLogout = async () => {
    await api.logout();
    setUser(null);
    const st = await api.getAuthStatus();
    setAuthStatus(st);
  };

  const localPrefs: LocalFilterPrefs = useMemo(
    () => ({
      filterPromoted: user?.filter_promoted ?? true,
      excludedLangs: user?.excluded_langs ?? [],
      mutedHandles: user?.muted_handles ?? [],
      mutedKeywords: user?.muted_keywords ?? [],
    }),
    [user?.filter_promoted, user?.excluded_langs, user?.muted_handles, user?.muted_keywords]
  );

  const evaluation = useMemo(
    () => evaluateTimeline(tweets, filters, localPrefs, peekMode),
    [tweets, filters, localPrefs, peekMode]
  );

  if (!authStatus) {
    return (
      <div className="min-h-screen xc-bg flex items-center justify-center xc-muted text-sm">
        Loading Clean-X…
      </div>
    );
  }

  if (!user) {
    return (
      <AuthPage
        authStatus={authStatus}
        onAuthenticated={(u) => {
          setUser(u);
          setTheme((u.theme as ThemeMode) || "lights-out");
          setPeekMode((u.default_peek_mode as PeekMode) || "clean");
        }}
      />
    );
  }

  const handleSelectSection = (nextSection: NavSection) => {
    const hadOverlay = Boolean(activeThreadId || activeAuthorHandle || mobileFilterSheetOpen);
    setActiveThreadId(null);
    setActiveAuthorHandle(null);
    setMobileFilterSheetOpen(false);
    setSection(nextSection);
    if (!hadOverlay || nextSection !== section) {
      window.scrollTo(0, 0);
    }
  };

  const openSearchWith = (q: string) => {
    setActiveThreadId(null);
    setActiveAuthorHandle(null);
    setMobileFilterSheetOpen(false);
    setSearchQuery(q);
    setSection("search");
    window.scrollTo(0, 0);
  };

  return (
    <div className="min-h-[100dvh] xc-bg xc-text">
      <div className="mx-auto max-w-[1260px] flex justify-center">
        {/* Left Navigation Rail */}
        <LeftRail
          activeSection={section}
          onSelect={handleSelectSection}
          user={user}
          theme={theme}
          onChangeTheme={handleChangeTheme}
          onLogout={handleLogout}
          activeFilterCount={filters.filter((f) => f.enabled).length}
          canPromptInstall={pwa.canPromptInstall}
          onInstallApp={pwa.promptInstall}
        />

        {/* Center ~600px Classic X Column */}
        <main className="w-full max-w-[600px] min-h-[100dvh] xc-bg">
          {(section === "home" || section === "bookmarks") && (
            <FeedPage
              feedType={activeFeedType}
              isBookmarksMode={section === "bookmarks"}
              onSelectFeedType={(ft) => setFeedType(ft)}
              user={user}
              evaluatedTweets={evaluation.visible}
              shownCount={evaluation.shownCount}
              filteredCount={evaluation.filteredCount}
              meta={meta}
              peekMode={peekMode}
              onChangePeekMode={setPeekMode}
              infiniteScroll={user.infinite_scroll}
              onToggleInfiniteScroll={handleToggleInfiniteScroll}
              loading={loadingFeed}
              refreshing={refreshing}
              loadingMore={loadingMore}
              jevConfigured={jevConfigured}
              progressLabel={progressLabel}
              progressPct={progressPct}
              error={feedError}
              onRefresh={handleRefresh}
              onLoadMore={handleLoadMore}
              onOpenThread={setActiveThreadId}
              onOpenAuthor={setActiveAuthorHandle}
              onOpenSearch={openSearchWith}
              onOpenImage={(images, index) => setLightbox({ images, index })}
              onGoToSettings={() => setSection("settings")}
            />
          )}

          {section === "digest" && (
            <DigestPage
              onOpenThread={setActiveThreadId}
              onOpenAuthor={setActiveAuthorHandle}
              onOpenSearch={openSearchWith}
              onOpenImage={(images, index) => setLightbox({ images, index })}
              onGoToSettings={() => setSection("settings")}
            />
          )}

          {section === "search" && (
            <SearchPage
              initialQuery={searchQuery}
              filters={filters}
              localPrefs={localPrefs}
              peekMode={peekMode}
              onChangePeekMode={setPeekMode}
              onOpenThread={setActiveThreadId}
              onOpenAuthor={setActiveAuthorHandle}
              onOpenSearch={openSearchWith}
              onOpenImage={(images, index) => setLightbox({ images, index })}
            />
          )}

          {section === "filters" && (
            <FiltersPage
              user={user}
              filters={filters}
              onRefreshFilters={loadFiltersAndPresets}
              onUpdateUser={setUser}
              onToggleFilter={handleToggleFilter}
              onToggleFilterMedia={handleToggleFilterMedia}
              onDeleteFilter={handleDeleteFilter}
              onOpenPresets={() => setPresetOpen(true)}
            />
          )}

          {section === "settings" && (
            <SettingsPage
              user={user}
              allowLocalBrowserCookies={authStatus.allow_local_browser_cookies}
              onUserUpdated={setUser}
              onJevConfiguredChange={setJevConfigured}
              canPromptInstall={pwa.canPromptInstall}
              isStandalone={pwa.isStandalone}
              isIos={pwa.isIos}
              onInstallApp={pwa.promptInstall}
            />
          )}
        </main>

        {/* Right Sidebar (Desktop) */}
        <RightSidebar
          filters={filters}
          caughtByFilter={evaluation.caughtByFilter}
          caughtByLang={evaluation.caughtByLang}
          excludedLangs={user.excluded_langs}
          infiniteScroll={user.infinite_scroll}
          filterComments={user.filter_comments}
          digestPreview={digestPreview}
          onQuickAddFilter={handleQuickAddFilter}
          onToggleFilter={handleToggleFilter}
          onToggleFilterMedia={handleToggleFilterMedia}
          onDeleteFilter={handleDeleteFilter}
          onToggleLang={handleToggleLang}
          onToggleInfiniteScroll={handleToggleInfiniteScroll}
          onToggleFilterComments={handleToggleFilterComments}
          onOpenPresets={() => setPresetOpen(true)}
          onSearchSubmit={openSearchWith}
          onOpenDigest={() => setSection("digest")}
          onOpenThread={setActiveThreadId}
        />
      </div>

      {/* Mobile Bottom Nav — z-50 keeps Home/tabs tappable even over Thread & Profile overlays */}
      <MobileNav
        activeSection={section}
        onSelect={handleSelectSection}
        onOpenFilterSheet={() => setMobileFilterSheetOpen(true)}
      />

      {/* Mobile Filter Sheet */}
      {mobileFilterSheetOpen && (
        <div
          className="lg:hidden fixed inset-0 z-[60] bg-black/75 flex items-end"
          onClick={() => setMobileFilterSheetOpen(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-h-[82dvh] overflow-y-auto overscroll-contain xc-ios-scroll rounded-t-3xl xc-bg border-t xc-border xc-safe-bottom"
          >
            <div className="sticky top-0 xc-header px-4 py-3 border-b xc-border flex items-center justify-between">
              <span className="text-sm font-extrabold xc-text">Quick Jev Filters</span>
              <button
                type="button"
                onClick={() => setMobileFilterSheetOpen(false)}
                className="p-1.5 rounded-full xc-hover xc-muted cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <RightSidebar
              isMobileSheet
              filters={filters}
              caughtByFilter={evaluation.caughtByFilter}
              caughtByLang={evaluation.caughtByLang}
              excludedLangs={user.excluded_langs}
              infiniteScroll={user.infinite_scroll}
              filterComments={user.filter_comments}
              digestPreview={digestPreview}
              onQuickAddFilter={handleQuickAddFilter}
              onToggleFilter={handleToggleFilter}
              onToggleFilterMedia={handleToggleFilterMedia}
              onDeleteFilter={handleDeleteFilter}
              onToggleLang={handleToggleLang}
              onToggleInfiniteScroll={handleToggleInfiniteScroll}
              onToggleFilterComments={handleToggleFilterComments}
              onOpenPresets={() => {
                setMobileFilterSheetOpen(false);
                setPresetOpen(true);
              }}
              onSearchSubmit={(q) => {
                setMobileFilterSheetOpen(false);
                openSearchWith(q);
              }}
              onOpenDigest={() => {
                setMobileFilterSheetOpen(false);
                setSection("digest");
              }}
              onOpenThread={(id) => {
                setMobileFilterSheetOpen(false);
                setActiveThreadId(id);
              }}
            />
          </div>
        </div>
      )}

      {/* Starter Presets Drawer */}
      <PresetDrawer
        open={presetOpen}
        presets={presets}
        existingFilters={filters}
        onClose={() => setPresetOpen(false)}
        onAddPreset={handleAddPreset}
      />

      {/* On-demand Thread & Author Modals */}
      <ThreadModal
        tweetId={activeThreadId}
        filters={filters}
        localPrefs={localPrefs}
        filterComments={user.filter_comments}
        infiniteScroll={user.infinite_scroll}
        defaultPeekMode={peekMode}
        threadScoreEvent={threadScoreEvent}
        onToggleFilterComments={handleToggleFilterComments}
        onClose={() => setActiveThreadId(null)}
        onOpenAuthor={setActiveAuthorHandle}
        onOpenSearch={openSearchWith}
        onOpenImage={(images, index) => setLightbox({ images, index })}
      />

      <ProfileModal
        handle={activeAuthorHandle}
        filters={filters}
        localPrefs={localPrefs}
        infiniteScroll={user.infinite_scroll}
        onClose={() => setActiveAuthorHandle(null)}
        onOpenThread={setActiveThreadId}
        onOpenSearch={openSearchWith}
        onOpenImage={(images, index) => setLightbox({ images, index })}
      />

      {/* Image Lightbox */}
      {lightbox && (
        <LightboxModal
          images={lightbox.images}
          index={lightbox.index}
          onClose={() => setLightbox(null)}
          onNavigate={(index) => setLightbox((prev) => (prev ? { ...prev, index } : null))}
        />
      )}
    </div>
  );
};

export default App;
