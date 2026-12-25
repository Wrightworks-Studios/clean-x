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
  ScoresBatchEvent,
  ThemeMode,
  ThreadScoreEvent,
  TranslationMap,
  UserPublic,
} from "./types";
import { useAutoTranslate } from "./hooks/useAutoTranslate";
import { normalizeTargetLang } from "./utils/translation";
import { evaluateTimeline, nextPeekMode, type LocalFilterPrefs } from "./utils/filterEngine";
import {
  applyScoresBatchToTweets,
  performHomeNavigation,
  profileClientCache,
  threadClientCache,
  type FeedSnapshot,
} from "./utils/feedState";
import type { InfiniteScrollLoadResult } from "./utils/infiniteScroll";
import { syncThemeColorMeta, usePwaInstall } from "./utils/pwa";
import { VideoAutoplayProvider } from "./utils/videoAutoplay";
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
  const [translationConfigured, setTranslationConfigured] = useState(false);
  const [translations, setTranslations] = useState<TranslationMap>({});
  const [translatingIds, setTranslatingIds] = useState<Record<string, boolean>>({});
  const [translationErrors, setTranslationErrors] = useState<Record<string, string>>({});
  const [settingsTab, setSettingsTab] = useState<"x" | "jev" | "account" | "admin">("x");
  const [digestPreview, setDigestPreview] = useState<DigestResponse | null>(null);
  const [digestRefreshTick, setDigestRefreshTick] = useState(0);
  const [allowBackgroundRefresh, setAllowBackgroundRefresh] = useState(true);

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
  const [headroomResetTick, setHeadroomResetTick] = useState(0);
  const [xCredentialsTick, setXCredentialsTick] = useState(0);

  const pwa = usePwaInstall();
  const currentFeedRef = useRef<FeedType>("for-you");
  const refreshInFlightRef = useRef(false);
  const targetLang = normalizeTargetLang(user?.translate_target_lang);
  const targetLangRef = useRef(targetLang);
  targetLangRef.current = targetLang;
  const prevTargetLangRef = useRef(targetLang);
  const threadEventSeqRef = useRef(0);
  const feedCacheRef = useRef<Partial<Record<FeedType, FeedSnapshot>>>({});
  const savedOverlayScrollYRef = useRef<number | null>(null);
  const prevOverlayOpenRef = useRef(false);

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

  const saveCurrentFeedScroll = useCallback((ft: FeedType) => {
    const existing = feedCacheRef.current[ft];
    if (existing && typeof window !== "undefined") {
      existing.scrollY = window.scrollY;
    }
  }, []);

  const mergeTranslations = useCallback(
    (incoming: TranslationMap | undefined | null, incomingTargetLang?: string) => {
      if (!incoming || Object.keys(incoming).length === 0) return;
      if (incomingTargetLang && normalizeTargetLang(incomingTargetLang) !== targetLangRef.current) {
        return;
      }
      setTranslations((prev) => ({ ...prev, ...incoming }));
    },
    []
  );

  const loadFeed = useCallback(async (ft: FeedType, opts?: { silent?: boolean }) => {
    const silent = Boolean(opts?.silent);
    if (!silent) {
      setLoadingFeed(true);
    }
    setFeedError(null);
    try {
      const res = await api.getFeed(ft);
      const prevScroll = feedCacheRef.current[ft]?.scrollY ?? 0;
      feedCacheRef.current[ft] = {
        feedType: ft,
        tweets: res.tweets,
        meta: res.meta,
        scrollY: prevScroll,
        loadedAt: Date.now(),
      };
      if (res.translations) {
        mergeTranslations(res.translations, res.translate_target_lang);
      }
      if (typeof res.translation_configured === "boolean") {
        setTranslationConfigured(res.translation_configured);
      }
      if (currentFeedRef.current === ft) {
        setTweets(res.tweets);
        setFilters(res.filters);
        setMeta(res.meta);
        setJevConfigured(res.jev_configured);
      }
    } catch (err) {
      if (!silent) {
        setFeedError(err instanceof ApiError ? err.message : "Failed to load timeline");
      }
    } finally {
      if (!silent) {
        setLoadingFeed(false);
      }
    }
  }, [mergeTranslations]);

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

  // Load user data when authenticated (and clear client caches when switching accounts)
  useEffect(() => {
    feedCacheRef.current = {};
    threadClientCache.clear();
    profileClientCache.clear();
    setTranslations({});
    setTranslatingIds({});
    setTranslationErrors({});
    setTranslationConfigured(false);
    if (!user) return;
    loadFiltersAndPresets();
    loadDigestPreview();
    api
      .getSettings()
      .then((s) => {
        setTranslationConfigured(Boolean(s.translation?.llm_configured ?? s.digest_llm?.configured));
        if (typeof s.allow_background_refresh === "boolean") {
          setAllowBackgroundRefresh(s.allow_background_refresh);
        }
      })
      .catch(() => {
        // ignore transient error; feed responses also update translationConfigured
      });
  }, [user?.id, loadFiltersAndPresets, loadDigestPreview]);

  // Reset cached translation map whenever target language changes and reload SQLite cached entries
  useEffect(() => {
    if (prevTargetLangRef.current !== targetLang) {
      prevTargetLangRef.current = targetLang;
      setTranslations({});
      setTranslationErrors({});
      if (user && (section === "home" || section === "bookmarks")) {
        void loadFeed(activeFeedType, { silent: true });
      }
    }
  }, [targetLang, user, section, activeFeedType, loadFeed]);

  // Instant restoration from in-memory feed cache on tab/section switches; zero reload flash
  useEffect(() => {
    if (!user) return;
    if (section !== "home" && section !== "bookmarks") return;

    const cached = feedCacheRef.current[activeFeedType];
    if (cached) {
      setTweets(cached.tweets);
      setMeta(cached.meta);
      setLoadingFeed(false);
      const targetScroll = cached.scrollY;
      if (typeof window !== "undefined") {
        requestAnimationFrame(() => {
          window.scrollTo(0, targetScroll);
          setHeadroomResetTick((n) => n + 1);
        });
      }
      // Silently sync from SQLite if older than 60s without flashing a spinner
      if (Date.now() - cached.loadedAt > 60_000) {
        void loadFeed(activeFeedType, { silent: true });
      }
      return;
    }

    void loadFeed(activeFeedType);
  }, [user?.id, section, activeFeedType, loadFeed]);

  // Open/close helpers that preserve Home feed state & exact scroll offset across Post/Profile -> Back
  const openThreadOverlay = useCallback(
    (tweetId: string) => {
      if (!activeThreadId && !activeAuthorHandle && typeof window !== "undefined") {
        savedOverlayScrollYRef.current = window.scrollY;
        saveCurrentFeedScroll(currentFeedRef.current);
      }
      setActiveAuthorHandle(null);
      setActiveThreadId(tweetId);
    },
    [activeThreadId, activeAuthorHandle, saveCurrentFeedScroll]
  );

  const openAuthorOverlay = useCallback(
    (handle: string) => {
      if (!activeThreadId && !activeAuthorHandle && typeof window !== "undefined") {
        savedOverlayScrollYRef.current = window.scrollY;
        saveCurrentFeedScroll(currentFeedRef.current);
      }
      setActiveThreadId(null);
      setActiveAuthorHandle(handle);
    },
    [activeThreadId, activeAuthorHandle, saveCurrentFeedScroll]
  );

  const closeOverlays = useCallback(() => {
    setActiveThreadId(null);
    setActiveAuthorHandle(null);
  }, []);

  // Restore exact Home scroll offset instantaneously when closing Thread/Profile modal
  useEffect(() => {
    const isOverlayOpen = Boolean(activeThreadId || activeAuthorHandle);
    if (prevOverlayOpenRef.current && !isOverlayOpen && savedOverlayScrollYRef.current !== null) {
      const targetY = savedOverlayScrollYRef.current;
      savedOverlayScrollYRef.current = null;
      if (typeof window !== "undefined") {
        window.scrollTo(0, targetY);
        requestAnimationFrame(() => {
          window.scrollTo(0, targetY);
          setHeadroomResetTick((n) => n + 1);
        });
      }
    }
    prevOverlayOpenRef.current = isOverlayOpen;
  }, [activeThreadId, activeAuthorHandle]);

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

    es.addEventListener("scores_batch", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data) as ScoresBatchEvent;
        if (d.updates && Object.keys(d.updates).length > 0) {
          setTweets((prev) => applyScoresBatchToTweets(prev, d.updates));
          for (const key of Object.keys(feedCacheRef.current) as FeedType[]) {
            const snap = feedCacheRef.current[key];
            if (snap) {
              feedCacheRef.current[key] = {
                ...snap,
                tweets: applyScoresBatchToTweets(snap.tweets, d.updates),
              };
            }
          }
        }
        if (
          !d.tweet_id &&
          typeof d.completed === "number" &&
          typeof d.total === "number" &&
          d.total > 0
        ) {
          const pct = Math.round((d.completed / d.total) * 100);
          const prefix = d.source === "backfill" ? "Jev backfill" : "Jev scoring";
          setProgressLabel(`${prefix} ${d.completed}/${d.total}…`);
          setProgressPct(pct);
        }
      } catch {
        // ignore
      }
    });

    es.addEventListener("background_refresh_complete", () => {
      // Pre-warmed background auto-refresh completed on server; silently sync cached SQLite feed
      void loadFeed(currentFeedRef.current, { silent: true });
      void loadDigestPreview();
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
      void loadFeed(currentFeedRef.current, { silent: true });
      void loadDigestPreview();
    });

    es.addEventListener("backfill_error", () => {
      setProgressLabel(null);
      setProgressPct(null);
    });

    es.addEventListener("digest_backfill_start", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        setProgressLabel(`Jev sorting "${d.profile_name}" across ${d.total} recent posts…`);
        setProgressPct(15);
      } catch {
        // ignore
      }
    });

    es.addEventListener("digest_backfill_progress", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        const pct = d.total > 0 ? Math.round((d.completed / d.total) * 100) : 100;
        setProgressLabel(`Jev digest sorting ${d.completed}/${d.total}…`);
        setProgressPct(pct);
      } catch {
        // ignore
      }
    });

    es.addEventListener("digest_backfill_complete", () => {
      setProgressLabel(null);
      setProgressPct(null);
      setDigestRefreshTick((n) => n + 1);
      void loadDigestPreview();
    });

    es.addEventListener("digest_backfill_error", () => {
      setProgressLabel(null);
      setProgressPct(null);
    });

    es.addEventListener("digest_generated", () => {
      setDigestRefreshTick((n) => n + 1);
      void loadDigestPreview();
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

    es.addEventListener("x_credentials_updated", (ev) => {
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        setUser((prev) =>
          prev
            ? {
                ...prev,
                x_connected: typeof d.x_connected === "boolean" ? d.x_connected : prev.x_connected,
                x_screen_name: d.screen_name ?? prev.x_screen_name,
                x_connected_at: d.x_connected_at ?? prev.x_connected_at,
              }
            : prev
        );
        setXCredentialsTick((n) => n + 1);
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

  const handleRefresh = async (force = false, targetFeedType?: FeedType) => {
    if (refreshInFlightRef.current || refreshing) return;
    if (!user?.x_connected) return;
    const ft = targetFeedType ?? activeFeedType;
    refreshInFlightRef.current = true;
    setRefreshing(true);
    setFeedError(null);
    try {
      const res = await api.refreshFeed(ft, { force });
      feedCacheRef.current[ft] = {
        feedType: ft,
        tweets: res.tweets,
        meta: res.meta,
        scrollY: 0,
        loadedAt: Date.now(),
      };
      if (currentFeedRef.current === ft) {
        setTweets(res.tweets);
        setFilters(res.filters);
        setMeta(res.meta);
        setJevConfigured(res.scoring.jev_configured);
      }
      if (res.translations) {
        mergeTranslations(res.translations, res.translate_target_lang);
      }
      if (typeof res.translation_configured === "boolean") {
        setTranslationConfigured(res.translation_configured);
      }
      loadDigestPreview();
    } catch (err) {
      setFeedError(err instanceof ApiError ? err.message : "Failed to refresh feed");
    } finally {
      refreshInFlightRef.current = false;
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
      feedCacheRef.current[activeFeedType] = {
        feedType: activeFeedType,
        tweets: res.tweets,
        meta: res.meta,
        scrollY: typeof window !== "undefined" ? window.scrollY : 0,
        loadedAt: Date.now(),
      };
      setTweets(res.tweets);
      setFilters(res.filters);
      setMeta(res.meta);
      if (res.translations) {
        mergeTranslations(res.translations, res.translate_target_lang);
      }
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

  const handleToggleAutoTranslate = async (enabled: boolean) => {
    if (!user) return;
    setUser({ ...user, auto_translate: enabled });
    try {
      const res = await api.updateSettings({ auto_translate: enabled });
      setUser(res.user);
      setTranslationConfigured(Boolean(res.translation?.llm_configured ?? res.digest_llm?.configured));
    } catch {
      setUser(user);
    }
  };

  const handleTranslateTweet = useCallback(
    async (tweetId: string) => {
      const activeTarget = targetLangRef.current;
      setTranslatingIds((prev) => ({ ...prev, [tweetId]: true }));
      setTranslationErrors((prev) => {
        if (!prev[tweetId]) return prev;
        const next = { ...prev };
        delete next[tweetId];
        return next;
      });
      try {
        const res = await api.translateBatch({
          tweet_ids: [tweetId],
          target_lang: activeTarget,
          force_single: true,
        });
        if (res.translations && Object.keys(res.translations).length > 0) {
          mergeTranslations(res.translations, activeTarget);
        } else {
          setTranslationErrors((prev) => ({
            ...prev,
            [tweetId]: "Nothing to translate.",
          }));
        }
      } catch (err) {
        const message = err instanceof ApiError ? err.message : "Translation failed";
        setTranslationErrors((prev) => ({ ...prev, [tweetId]: message }));
      } finally {
        setTranslatingIds((prev) => {
          if (!prev[tweetId]) return prev;
          const next = { ...prev };
          delete next[tweetId];
          return next;
        });
      }
    },
    [mergeTranslations]
  );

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

  // Automatic cost-controlled batching for visible, non-filtered timeline tweets
  useAutoTranslate({
    items: evaluation.visible,
    enabled: Boolean(
      user &&
        user.auto_translate &&
        translationConfigured &&
        (section === "home" || section === "bookmarks") &&
        !activeThreadId &&
        !activeAuthorHandle &&
        !loadingFeed
    ),
    targetLang,
    translations,
    onTranslationsReceived: mergeTranslations,
  });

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
    if (nextSection === "home") {
      performHomeNavigation({
        homeFeedType: feedType,
        xConnected: Boolean(user.x_connected),
        isRefreshing: refreshInFlightRef.current || refreshing,
        clearSavedOverlayScroll: () => {
          savedOverlayScrollYRef.current = null;
        },
        closeOverlays: () => {
          setActiveThreadId(null);
          setActiveAuthorHandle(null);
          setMobileFilterSheetOpen(false);
        },
        resetHomeSnapshotScroll: (ft) => {
          const snap = feedCacheRef.current[ft];
          if (snap) {
            snap.scrollY = 0;
          }
        },
        navigateHome: () => {
          currentFeedRef.current = feedType;
          setSection("home");
        },
        resetHeadroom: () => {
          setHeadroomResetTick((n) => n + 1);
        },
        scrollToTop: () => {
          if (typeof window !== "undefined") {
            window.scrollTo({ top: 0, behavior: "smooth" });
          }
        },
        triggerRefresh: (ft) => {
          void handleRefresh(false, ft);
        },
      });
      return;
    }

    const hadOverlay = Boolean(activeThreadId || activeAuthorHandle || mobileFilterSheetOpen);
    if (section === "home" || section === "bookmarks") {
      saveCurrentFeedScroll(activeFeedType);
    }
    setActiveThreadId(null);
    setActiveAuthorHandle(null);
    setMobileFilterSheetOpen(false);
    if (nextSection === "settings" && section !== "settings") {
      setSettingsTab("x");
    }
    setSection(nextSection);
    setHeadroomResetTick((n) => n + 1);
    if (!hadOverlay && nextSection !== section && nextSection !== "bookmarks") {
      window.scrollTo(0, 0);
    }
  };

  const openAiSettings = () => {
    if (section === "home" || section === "bookmarks") {
      saveCurrentFeedScroll(activeFeedType);
    }
    setActiveThreadId(null);
    setActiveAuthorHandle(null);
    setMobileFilterSheetOpen(false);
    setSettingsTab("jev");
    setSection("settings");
    window.scrollTo(0, 0);
  };

  const handleSelectFeedType = (nextFt: FeedType) => {
    if (nextFt === feedType) return;
    saveCurrentFeedScroll(activeFeedType);
    setFeedType(nextFt);
    setHeadroomResetTick((n) => n + 1);
  };

  const openSearchWith = (q: string) => {
    if (section === "home" || section === "bookmarks") {
      saveCurrentFeedScroll(activeFeedType);
    }
    setActiveThreadId(null);
    setActiveAuthorHandle(null);
    setMobileFilterSheetOpen(false);
    setSearchQuery(q);
    setSection("search");
    window.scrollTo(0, 0);
  };

  const overlayOpen = Boolean(activeThreadId || activeAuthorHandle);
  const activeVideoSurface = overlayOpen ? "modal" : "timeline";

  return (
    <VideoAutoplayProvider activeSurface={activeVideoSurface}>
    <div className="min-h-[100dvh] xc-bg xc-text">
      <div className="mx-auto max-w-[1260px] flex justify-center items-start">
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
              onSelectFeedType={handleSelectFeedType}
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
              onOpenThread={openThreadOverlay}
              onOpenAuthor={openAuthorOverlay}
              onOpenSearch={openSearchWith}
              onOpenImage={(images, index) => setLightbox({ images, index })}
              onGoToSettings={() => handleSelectSection("settings")}
              translations={translations}
              targetLang={targetLang}
              translatingIds={translatingIds}
              translationErrors={translationErrors}
              onTranslateTweet={handleTranslateTweet}
              overlayOpen={overlayOpen}
              headroomResetKey={headroomResetTick}
            />
          )}

          {section === "digest" && (
            <DigestPage
              user={user}
              onUserUpdated={setUser}
              allowBackgroundRefresh={allowBackgroundRefresh}
              digestRefreshTick={digestRefreshTick}
              onOpenThread={openThreadOverlay}
              onOpenAuthor={openAuthorOverlay}
              onOpenSearch={openSearchWith}
              onOpenImage={(images, index) => setLightbox({ images, index })}
              onGoToSettings={openAiSettings}
              translations={translations}
              targetLang={targetLang}
              translatingIds={translatingIds}
              translationErrors={translationErrors}
              onMergeTranslations={mergeTranslations}
              onTranslateTweet={handleTranslateTweet}
              overlayOpen={overlayOpen}
              headroomResetKey={headroomResetTick}
            />
          )}

          {section === "search" && (
            <SearchPage
              initialQuery={searchQuery}
              filters={filters}
              localPrefs={localPrefs}
              peekMode={peekMode}
              onChangePeekMode={setPeekMode}
              onOpenThread={openThreadOverlay}
              onOpenAuthor={openAuthorOverlay}
              onOpenSearch={openSearchWith}
              onOpenImage={(images, index) => setLightbox({ images, index })}
              autoTranslate={Boolean(user.auto_translate)}
              translationConfigured={translationConfigured}
              targetLang={targetLang}
              translations={translations}
              translatingIds={translatingIds}
              translationErrors={translationErrors}
              onMergeTranslations={mergeTranslations}
              onTranslateTweet={handleTranslateTweet}
              overlayOpen={overlayOpen}
              headroomResetKey={headroomResetTick}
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
              overlayOpen={overlayOpen}
              headroomResetKey={headroomResetTick}
            />
          )}

          {section === "settings" && (
            <SettingsPage
              user={user}
              allowLocalBrowserCookies={authStatus.allow_local_browser_cookies}
              onUserUpdated={setUser}
              onJevConfiguredChange={setJevConfigured}
              onTranslationConfiguredChange={setTranslationConfigured}
              canPromptInstall={pwa.canPromptInstall}
              isStandalone={pwa.isStandalone}
              isIos={pwa.isIos}
              onInstallApp={pwa.promptInstall}
              initialTab={settingsTab}
              overlayOpen={overlayOpen}
              headroomResetKey={headroomResetTick}
              xCredentialsTick={xCredentialsTick}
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
          autoTranslate={Boolean(user.auto_translate)}
          translateTargetLang={targetLang}
          translationLlmConfigured={translationConfigured}
          digestPreview={digestPreview}
          onQuickAddFilter={handleQuickAddFilter}
          onToggleFilter={handleToggleFilter}
          onToggleFilterMedia={handleToggleFilterMedia}
          onDeleteFilter={handleDeleteFilter}
          onToggleLang={handleToggleLang}
          onToggleInfiniteScroll={handleToggleInfiniteScroll}
          onToggleFilterComments={handleToggleFilterComments}
          onToggleAutoTranslate={handleToggleAutoTranslate}
          onOpenTranslationSettings={openAiSettings}
          onOpenPresets={() => setPresetOpen(true)}
          onSearchSubmit={openSearchWith}
          onOpenDigest={() => handleSelectSection("digest")}
          onOpenThread={openThreadOverlay}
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
          className="lg:hidden fixed inset-0 z-[60] bg-black/75 flex items-end pt-[calc(var(--xc-safe-top)+var(--xc-safe-top-extra)+0.75rem)]"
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
              autoTranslate={Boolean(user.auto_translate)}
              translateTargetLang={targetLang}
              translationLlmConfigured={translationConfigured}
              digestPreview={digestPreview}
              onQuickAddFilter={handleQuickAddFilter}
              onToggleFilter={handleToggleFilter}
              onToggleFilterMedia={handleToggleFilterMedia}
              onDeleteFilter={handleDeleteFilter}
              onToggleLang={handleToggleLang}
              onToggleInfiniteScroll={handleToggleInfiniteScroll}
              onToggleFilterComments={handleToggleFilterComments}
              onToggleAutoTranslate={handleToggleAutoTranslate}
              onOpenTranslationSettings={() => {
                setMobileFilterSheetOpen(false);
                openAiSettings();
              }}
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
                handleSelectSection("digest");
              }}
              onOpenThread={(id) => {
                setMobileFilterSheetOpen(false);
                openThreadOverlay(id);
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
        onClose={closeOverlays}
        onOpenThread={openThreadOverlay}
        onOpenAuthor={openAuthorOverlay}
        onOpenSearch={openSearchWith}
        onOpenImage={(images, index) => setLightbox({ images, index })}
        autoTranslate={Boolean(user.auto_translate)}
        translationConfigured={translationConfigured}
        targetLang={targetLang}
        translations={translations}
        translatingIds={translatingIds}
        translationErrors={translationErrors}
        onMergeTranslations={mergeTranslations}
        onTranslateTweet={handleTranslateTweet}
      />

      <ProfileModal
        handle={activeAuthorHandle}
        filters={filters}
        localPrefs={localPrefs}
        infiniteScroll={user.infinite_scroll}
        onClose={closeOverlays}
        onOpenThread={openThreadOverlay}
        onOpenSearch={openSearchWith}
        onOpenImage={(images, index) => setLightbox({ images, index })}
        autoTranslate={Boolean(user.auto_translate)}
        translationConfigured={translationConfigured}
        targetLang={targetLang}
        translations={translations}
        translatingIds={translatingIds}
        translationErrors={translationErrors}
        onMergeTranslations={mergeTranslations}
        onTranslateTweet={handleTranslateTweet}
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
    </VideoAutoplayProvider>
  );
};

export default App;
