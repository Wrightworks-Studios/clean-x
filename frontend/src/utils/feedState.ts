import type {
  CuratedTweet,
  FeedMeta,
  FeedType,
  PeekMode,
  ThreadScoreUpdateEntry,
  UserProfileData,
} from "../types";

export interface FeedSnapshot {
  feedType: FeedType;
  tweets: CuratedTweet[];
  meta: FeedMeta;
  scrollY: number;
  loadedAt: number;
}

export interface NavigationFeedState {
  activeTab: FeedType;
  peekMode: PeekMode;
  snapshots: Partial<Record<FeedType, FeedSnapshot>>;
  openThreadId: string | null;
  openAuthorHandle: string | null;
  returnScrollY: number;
}

/**
 * Merge progressive SSE `scores_batch` updates into an array of tweets without
 * disturbing tweet order, untouched references, or UI scroll position.
 */
export function applyScoresBatchToTweets(
  tweets: CuratedTweet[],
  updates: Record<string, ThreadScoreUpdateEntry> | null | undefined
): CuratedTweet[] {
  if (!updates || tweets.length === 0) return tweets;
  const keys = Object.keys(updates);
  if (keys.length === 0) return tweets;

  let changed = false;
  const next = tweets.map((tweet) => {
    const patch = updates[tweet.id];
    if (!patch) return tweet;
    changed = true;
    return {
      ...tweet,
      scores: {
        ...tweet.scores,
        ...patch.scores,
        filters: {
          ...(tweet.scores?.filters || {}),
          ...(patch.scores?.filters || {}),
        },
        rule_hashes: {
          ...(tweet.scores?.rule_hashes || {}),
          ...(patch.scores?.rule_hashes || {}),
        },
        topic_probabilities: {
          ...(tweet.scores?.topic_probabilities || {}),
          ...(patch.scores?.topic_probabilities || {}),
        },
      },
      local_reasons: patch.local_reasons ?? tweet.local_reasons,
      matches: patch.matches ?? tweet.matches,
    };
  });
  return changed ? next : tweets;
}

/**
 * Pure state helpers for preserving Home feed state (tweets, filter mode, active tab,
 * pagination cursor, and scroll offset) across Post/Thread & Profile open -> Back transitions.
 */
export function openOverlayPreservingFeed(
  state: NavigationFeedState,
  overlay: { kind: "thread"; tweetId: string } | { kind: "profile"; handle: string },
  currentScrollY: number
): NavigationFeedState {
  const existing = state.snapshots[state.activeTab];
  const updatedSnapshots = existing
    ? {
        ...state.snapshots,
        [state.activeTab]: { ...existing, scrollY: currentScrollY },
      }
    : state.snapshots;

  return {
    ...state,
    snapshots: updatedSnapshots,
    returnScrollY: currentScrollY,
    openThreadId: overlay.kind === "thread" ? overlay.tweetId : null,
    openAuthorHandle: overlay.kind === "profile" ? overlay.handle : null,
  };
}

export function closeOverlayRestoringFeed(
  state: NavigationFeedState
): { nextState: NavigationFeedState; restoreScrollY: number } {
  const snapshotScroll = state.snapshots[state.activeTab]?.scrollY;
  const restoreScrollY =
    typeof state.returnScrollY === "number"
      ? state.returnScrollY
      : typeof snapshotScroll === "number"
        ? snapshotScroll
        : 0;
  return {
    nextState: {
      ...state,
      openThreadId: null,
      openAuthorHandle: null,
    },
    restoreScrollY,
  };
}

export interface HomeNavigationParams {
  homeFeedType: FeedType;
  xConnected: boolean;
  isRefreshing: boolean;
  closeOverlays: () => void;
  clearSavedOverlayScroll: () => void;
  resetHomeSnapshotScroll: (ft: FeedType) => void;
  navigateHome: () => void;
  resetHeadroom: () => void;
  scrollToTop: () => void;
  triggerRefresh: (ft: FeedType) => void;
}

/**
 * Unified Home click action for LeftRail & MobileNav:
 * closes any open post/profile/filter overlay, navigates to Home, smoothly scrolls to y=0,
 * and triggers a feed refresh when X is connected and no refresh is already in flight.
 */
export function performHomeNavigation(params: HomeNavigationParams): {
  scrolledToTop: boolean;
  triggeredRefresh: boolean;
} {
  params.clearSavedOverlayScroll();
  params.closeOverlays();
  params.resetHomeSnapshotScroll(params.homeFeedType);
  params.navigateHome();
  params.resetHeadroom();
  params.scrollToTop();
  if (params.xConnected && !params.isRefreshing) {
    params.triggerRefresh(params.homeFeedType);
    return { scrolledToTop: true, triggeredRefresh: true };
  }
  return { scrolledToTop: true, triggeredRefresh: false };
}

/**
 * Lightweight bounded in-memory short-TTL cache for instant thread & profile re-opens.
 */
export class ShortTtlCache<T> {
  private readonly store = new Map<string, { value: T; expiresAt: number }>();
  private readonly ttlMs: number;
  private readonly maxEntries: number;

  constructor(ttlMs: number, maxEntries = 40) {
    this.ttlMs = ttlMs;
    this.maxEntries = maxEntries;
  }

  get(key: string, now = Date.now()): T | null {
    const entry = this.store.get(key);
    if (!entry) return null;
    if (now >= entry.expiresAt) {
      this.store.delete(key);
      return null;
    }
    // Refresh LRU order
    this.store.delete(key);
    this.store.set(key, entry);
    return entry.value;
  }

  set(key: string, value: T, now = Date.now()): void {
    this.store.delete(key);
    this.store.set(key, { value, expiresAt: now + this.ttlMs });
    while (this.store.size > this.maxEntries) {
      const oldestKey = this.store.keys().next().value;
      if (oldestKey !== undefined) {
        this.store.delete(oldestKey);
      } else {
        break;
      }
    }
  }

  delete(key: string): void {
    this.store.delete(key);
  }

  clear(): void {
    this.store.clear();
  }
}

export interface CachedThreadEntry {
  tweetId: string;
  focalTweetId: string;
  tweets: CuratedTweet[];
  nextCursor: string | null;
  deferredReplyIds: string[];
}

export interface CachedProfileEntry {
  handle: string;
  profile: UserProfileData | null;
  tweets: CuratedTweet[];
  nextCursor: string | null;
}

// 3-minute client-side instant cache for recently opened threads & profiles (bypassed on Force Refresh)
export const threadClientCache = new ShortTtlCache<CachedThreadEntry>(180_000, 40);
export const profileClientCache = new ShortTtlCache<CachedProfileEntry>(240_000, 30);
