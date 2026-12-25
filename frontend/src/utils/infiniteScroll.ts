import { useCallback, useEffect, useRef, useState } from "react";

export const DEFAULT_INFINITE_SCROLL_COOLDOWN_MS = 2500;
export const DEFAULT_INFINITE_SCROLL_ROOT_MARGIN = "400px";
export const MAX_CONSECUTIVE_AUTO_LOADS = 5;

export interface InfiniteScrollLoadResult {
  nextCursor: string | null;
  addedVisibleCount?: number;
}

export interface InfiniteScrollGuardOptions {
  cooldownMs?: number;
  maxConsecutiveAutoLoads?: number;
  now?: () => number;
}

export type TriggerDecision =
  | { allow: true }
  | {
      allow: false;
      reason:
        | "disabled"
        | "no_cursor"
        | "in_flight"
        | "paused"
        | "exhausted"
        | "duplicate_cursor"
        | "awaiting_scroll"
        | "max_auto_loads"
        | "cooldown";
      retryAfterMs?: number;
    };

/**
 * Pure anti-spam & anti-loop state machine for infinite scroll pagination.
 * Strictly enforces:
 * - Strict in-flight mutex (never fires duplicate concurrent page requests)
 * - No duplicate requests for the same cursor
 * - At most 1 auto-load per user scroll gesture (prevents runaway loops when filtered batches leave sentinel visible!)
 * - Minimum >= 2.5s cooldown between consecutive auto-loads
 * - Immediate auto-pause when a batch yields 0 visible tweets (shows manual "Load next batch")
 * - Hard cap on consecutive auto-loads (default 5, then pauses for manual "Load next batch")
 * - Immediate stop on null/unchanged cursor or error/rate-limit until explicit manual retry/reset
 */
export class InfiniteScrollGuard {
  private readonly cooldownMs: number;
  private readonly maxConsecutiveAutoLoads: number;
  private readonly now: () => number;
  private inFlight = false;
  private lastFinishedAt = 0;
  private lastRequestedCursor: string | null = null;
  private pausedReason: string | null = null;
  private isErrorPause = false;
  private exhausted = false;
  private scrollMovedSinceLastLoad = true;
  private consecutiveAutoLoads = 0;

  constructor(options: InfiniteScrollGuardOptions = {}) {
    this.cooldownMs = options.cooldownMs ?? DEFAULT_INFINITE_SCROLL_COOLDOWN_MS;
    this.maxConsecutiveAutoLoads = options.maxConsecutiveAutoLoads ?? MAX_CONSECUTIVE_AUTO_LOADS;
    this.now = options.now ?? (() => Date.now());
  }

  canTrigger(enabled: boolean, nextCursor: string | null): TriggerDecision {
    if (!enabled) return { allow: false, reason: "disabled" };
    if (!nextCursor) return { allow: false, reason: "no_cursor" };
    if (this.inFlight) return { allow: false, reason: "in_flight" };
    if (this.pausedReason) return { allow: false, reason: "paused" };
    if (this.exhausted) return { allow: false, reason: "exhausted" };
    if (this.consecutiveAutoLoads >= this.maxConsecutiveAutoLoads) {
      return { allow: false, reason: "max_auto_loads" };
    }
    if (!this.scrollMovedSinceLastLoad) {
      return { allow: false, reason: "awaiting_scroll" };
    }
    if (this.lastRequestedCursor === nextCursor) {
      return { allow: false, reason: "duplicate_cursor" };
    }
    if (this.lastFinishedAt > 0) {
      const elapsed = this.now() - this.lastFinishedAt;
      if (elapsed < this.cooldownMs) {
        return { allow: false, reason: "cooldown", retryAfterMs: this.cooldownMs - elapsed };
      }
    }
    return { allow: true };
  }

  /** Record genuine user scroll movement after the previous load finished. */
  noteUserScroll(): void {
    if (!this.inFlight) {
      this.scrollMovedSinceLastLoad = true;
    }
  }

  begin(cursor: string, { auto = true }: { auto?: boolean } = {}): boolean {
    if (this.inFlight) return false;
    this.inFlight = true;
    this.lastRequestedCursor = cursor;
    this.pausedReason = null;
    this.isErrorPause = false;
    this.scrollMovedSinceLastLoad = false;
    if (auto) {
      this.consecutiveAutoLoads += 1;
    } else {
      // Explicit manual click resets the consecutive auto-load counter
      this.consecutiveAutoLoads = 0;
    }
    return true;
  }

  finishSuccess(
    prevCursor: string,
    nextCursor: string | null,
    addedVisibleCount?: number,
    { auto = true }: { auto?: boolean } = {}
  ): void {
    this.inFlight = false;
    this.lastFinishedAt = this.now();
    this.isErrorPause = false;

    if (!nextCursor || nextCursor === prevCursor) {
      this.exhausted = true;
      this.pausedReason = null;
      return;
    }

    this.exhausted = false;

    if (auto && typeof addedVisibleCount === "number" && addedVisibleCount <= 0) {
      this.pausedReason = "Last batch had 0 visible posts (filtered out).";
      return;
    }

    if (auto && this.consecutiveAutoLoads >= this.maxConsecutiveAutoLoads) {
      this.pausedReason = `Paused after ${this.maxConsecutiveAutoLoads} auto-loaded batches.`;
      return;
    }

    this.pausedReason = null;
  }

  finishError(message: string): void {
    this.inFlight = false;
    this.lastFinishedAt = this.now();
    this.pausedReason = message || "Failed to load more posts";
    this.isErrorPause = true;
    // Allow retrying the same cursor once the user clicks Retry
    this.lastRequestedCursor = null;
  }

  clearForManualLoad(): void {
    this.pausedReason = null;
    this.isErrorPause = false;
    this.exhausted = false;
    this.lastRequestedCursor = null;
    this.lastFinishedAt = 0;
    this.consecutiveAutoLoads = 0;
    this.scrollMovedSinceLastLoad = true;
  }

  reset(): void {
    this.inFlight = false;
    this.lastFinishedAt = 0;
    this.lastRequestedCursor = null;
    this.pausedReason = null;
    this.isErrorPause = false;
    this.exhausted = false;
    this.scrollMovedSinceLastLoad = true;
    this.consecutiveAutoLoads = 0;
  }

  get state() {
    return {
      inFlight: this.inFlight,
      pausedReason: this.pausedReason,
      isErrorPause: this.isErrorPause,
      exhausted: this.exhausted,
      lastRequestedCursor: this.lastRequestedCursor,
      scrollMovedSinceLastLoad: this.scrollMovedSinceLastLoad,
      consecutiveAutoLoads: this.consecutiveAutoLoads,
    };
  }
}

export interface UseInfiniteScrollParams {
  enabled: boolean;
  nextCursor: string | null;
  loading: boolean;
  onLoadMore: () => Promise<InfiniteScrollLoadResult | string | null | void>;
  resetKey?: string;
  rootRef?: React.RefObject<Element | null>;
  rootMargin?: string;
  cooldownMs?: number;
  maxConsecutiveAutoLoads?: number;
}

function normalizeLoadResult(
  result: InfiniteScrollLoadResult | string | null | void,
  fallbackCursor: string | null
): InfiniteScrollLoadResult {
  if (result && typeof result === "object" && "nextCursor" in result) {
    return result;
  }
  return {
    nextCursor: result === undefined ? fallbackCursor : result,
  };
}

export function useInfiniteScroll({
  enabled,
  nextCursor,
  loading,
  onLoadMore,
  resetKey = "",
  rootRef,
  rootMargin = DEFAULT_INFINITE_SCROLL_ROOT_MARGIN,
  cooldownMs = DEFAULT_INFINITE_SCROLL_COOLDOWN_MS,
  maxConsecutiveAutoLoads = MAX_CONSECUTIVE_AUTO_LOADS,
}: UseInfiniteScrollParams) {
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const guardRef = useRef<InfiniteScrollGuard>(
    new InfiniteScrollGuard({ cooldownMs, maxConsecutiveAutoLoads })
  );
  const isIntersectingRef = useRef(false);
  const lastScrollPosRef = useRef<number>(0);

  const [pausedReason, setPausedReason] = useState<string | null>(null);
  const [isErrorPause, setIsErrorPause] = useState(false);
  const [exhausted, setExhausted] = useState(false);

  const enabledRef = useRef(enabled);
  const cursorRef = useRef(nextCursor);
  const loadingRef = useRef(loading);
  const onLoadMoreRef = useRef(onLoadMore);

  enabledRef.current = enabled;
  cursorRef.current = nextCursor;
  loadingRef.current = loading;
  onLoadMoreRef.current = onLoadMore;

  const syncStateFromGuard = useCallback(() => {
    const st = guardRef.current.state;
    setPausedReason(st.pausedReason);
    setIsErrorPause(st.isErrorPause);
    setExhausted(st.exhausted);
  }, []);

  const reset = useCallback(() => {
    guardRef.current.reset();
    syncStateFromGuard();
  }, [syncStateFromGuard]);

  // Reset guard cleanly when feed/profile/thread context changes
  useEffect(() => {
    reset();
  }, [resetKey, reset]);

  // If a fresh cursor arrives externally (e.g., manual Refresh), clear exhausted state
  useEffect(() => {
    if (nextCursor && guardRef.current.state.exhausted) {
      guardRef.current.reset();
      syncStateFromGuard();
    }
  }, [nextCursor, syncStateFromGuard]);

  const attemptAutoLoad = useCallback(async () => {
    if (loadingRef.current) return;
    const cursor = cursorRef.current;
    const decision = guardRef.current.canTrigger(enabledRef.current, cursor);
    if (!decision.allow) {
      return;
    }
    if (!cursor || !guardRef.current.begin(cursor, { auto: true })) return;

    try {
      const raw = await onLoadMoreRef.current();
      const { nextCursor: nextC, addedVisibleCount } = normalizeLoadResult(raw, cursorRef.current);
      guardRef.current.finishSuccess(cursor, nextC ?? null, addedVisibleCount, { auto: true });
      syncStateFromGuard();
    } catch (err) {
      const msg = err instanceof Error && err.message ? err.message : "Failed to load more posts";
      guardRef.current.finishError(msg);
      syncStateFromGuard();
    }
  }, [syncStateFromGuard]);

  const loadManual = useCallback(async () => {
    guardRef.current.clearForManualLoad();
    syncStateFromGuard();
    const cursor = cursorRef.current;
    if (!cursor || loadingRef.current) return;
    if (!guardRef.current.begin(cursor, { auto: false })) return;
    try {
      const raw = await onLoadMoreRef.current();
      const { nextCursor: nextC, addedVisibleCount } = normalizeLoadResult(raw, cursorRef.current);
      guardRef.current.finishSuccess(cursor, nextC ?? null, addedVisibleCount, { auto: false });
      syncStateFromGuard();
    } catch (err) {
      const msg = err instanceof Error && err.message ? err.message : "Failed to load more posts";
      guardRef.current.finishError(msg);
      syncStateFromGuard();
    }
  }, [syncStateFromGuard]);

  // Track genuine user scroll movement (strictly prevents back-to-back auto-fetch loops!)
  useEffect(() => {
    if (!enabled || !nextCursor || pausedReason || exhausted) return;
    const rootEl = rootRef?.current ?? null;
    const getPos = () => (rootEl ? rootEl.scrollTop : window.scrollY);
    lastScrollPosRef.current = getPos();

    const onUserScroll = () => {
      const pos = getPos();
      if (Math.abs(pos - lastScrollPosRef.current) >= 12) {
        lastScrollPosRef.current = pos;
        guardRef.current.noteUserScroll();
        if (isIntersectingRef.current && enabledRef.current) {
          void attemptAutoLoad();
        }
      }
    };

    const target: EventTarget = rootEl || window;
    target.addEventListener("scroll", onUserScroll, { passive: true });
    return () => {
      target.removeEventListener("scroll", onUserScroll);
    };
  }, [enabled, nextCursor, pausedReason, exhausted, rootRef, attemptAutoLoad]);

  useEffect(() => {
    if (!enabled || !nextCursor || pausedReason || exhausted) {
      return;
    }
    const target = sentinelRef.current;
    if (!target || typeof IntersectionObserver === "undefined") {
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        isIntersectingRef.current = Boolean(entry?.isIntersecting);
        if (entry?.isIntersecting) {
          void attemptAutoLoad();
        }
      },
      {
        root: rootRef?.current ?? null,
        rootMargin,
        threshold: 0,
      }
    );

    observer.observe(target);
    return () => {
      isIntersectingRef.current = false;
      observer.disconnect();
    };
  }, [enabled, nextCursor, pausedReason, exhausted, rootRef, rootMargin, attemptAutoLoad]);

  return {
    sentinelRef,
    pausedReason,
    pausedError: isErrorPause ? pausedReason : null,
    isErrorPause,
    exhausted,
    retry: loadManual,
    loadNextBatch: loadManual,
    reset,
  };
}
