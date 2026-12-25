import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ExternalLink,
  Eye,
  EyeOff,
  Filter,
  Loader2,
  RefreshCw,
  Shield,
  ShieldOff,
  Sparkles,
} from "lucide-react";
import { api, ApiError } from "../api";
import type {
  CuratedTweet,
  EvaluatedTweet,
  FilterRule,
  PeekMode,
  ThreadScoreEvent,
  TranslationMap,
} from "../types";
import { useAutoTranslate } from "../hooks/useAutoTranslate";
import { useHeadroom } from "../hooks/useHeadroom";
import { useSwipeBack } from "../hooks/useSwipeBack";
import { evaluateThread, evaluateTimeline, type LocalFilterPrefs } from "../utils/filterEngine";
import { useInfiniteScroll, type InfiniteScrollLoadResult } from "../utils/infiniteScroll";
import { tweetUrl } from "../utils/format";
import { threadClientCache } from "../utils/feedState";
import { VideoSurfaceProvider } from "../utils/videoAutoplay";
import { StandaloneStatusBarScrim } from "./StandaloneStatusBarScrim";
import { TweetCard } from "./TweetCard";

interface ThreadModalProps {
  tweetId: string | null;
  filters: FilterRule[];
  localPrefs: LocalFilterPrefs;
  filterComments: boolean;
  infiniteScroll: boolean;
  defaultPeekMode: PeekMode;
  threadScoreEvent: ThreadScoreEvent | null;
  onToggleFilterComments: (enabled: boolean) => Promise<void>;
  onClose: () => void;
  onOpenThread?: (tweetId: string) => void;
  onOpenAuthor: (handle: string) => void;
  onOpenSearch: (q: string) => void;
  onOpenImage: (images: string[], idx: number) => void;
  autoTranslate?: boolean;
  translationConfigured?: boolean;
  targetLang?: string;
  translations?: TranslationMap;
  translatingIds?: Record<string, boolean>;
  translationErrors?: Record<string, string>;
  onMergeTranslations?: (incoming: TranslationMap | undefined, targetLang?: string) => void;
  onTranslateTweet?: (tweetId: string) => void | Promise<void>;
}

export const ThreadModal: React.FC<ThreadModalProps> = ({
  tweetId,
  filters,
  localPrefs,
  filterComments,
  infiniteScroll,
  defaultPeekMode,
  threadScoreEvent,
  onToggleFilterComments,
  onClose,
  onOpenThread,
  onOpenAuthor,
  onOpenSearch,
  onOpenImage,
  autoTranslate = false,
  translationConfigured = false,
  targetLang = "en",
  translations = {},
  translatingIds = {},
  translationErrors = {},
  onMergeTranslations,
  onTranslateTweet,
}) => {
  const [tweets, setTweets] = useState<CuratedTweet[]>([]);
  const [focalTweetId, setFocalTweetId] = useState<string | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [togglingComments, setTogglingComments] = useState(false);
  const [scoringProgress, setScoringProgress] = useState<{ completed: number; total: number } | null>(null);
  const [deferredReplyIds, setDeferredReplyIds] = useState<string[]>([]);
  const [scoringMoreReplies, setScoringMoreReplies] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [replyPeekMode, setReplyPeekMode] = useState<PeekMode>(defaultPeekMode);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const headerRef = useRef<HTMLElement | null>(null);
  const headroom = useHeadroom({
    scrollRef: scrollContainerRef,
    headerRef,
    enabled: Boolean(tweetId),
    resetKey: tweetId ?? "",
  });
  const swipeBack = useSwipeBack({
    enabled: Boolean(tweetId),
    onClose,
    resetKey: tweetId ?? "",
  });

  useEffect(() => {
    setReplyPeekMode(defaultPeekMode);
  }, [tweetId, defaultPeekMode]);

  // Reset scroll to top whenever opening/switching posts and allow Escape to close
  useEffect(() => {
    if (!tweetId) return;
    if (scrollContainerRef.current) {
      scrollContainerRef.current.scrollTop = 0;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tweetId, onClose]);

  const fetchThreadData = useCallback(
    async (id: string, force = false, isCancelled?: () => boolean) => {
      if (!force) {
        const cached = threadClientCache.get(id);
        if (cached) {
          setTweets(cached.tweets);
          setFocalTweetId(cached.focalTweetId);
          setNextCursor(cached.nextCursor);
          setDeferredReplyIds(cached.deferredReplyIds);
          setError(null);
          setLoading(false);
          setScoringProgress(null);
          return;
        }
      }

      if (force) {
        setRefreshing(true);
      } else {
        setLoading(true);
        setTweets([]);
        setFocalTweetId(id);
        setNextCursor(null);
        setDeferredReplyIds([]);
      }
      setError(null);
      setScoringProgress(null);

      try {
        const res = await api.getThread(id, undefined, force);
        if (isCancelled?.()) return;
        const resolvedFocal = res.focal_tweet_id || id;
        const deferred = res.reply_scoring?.deferred_reply_ids || [];
        setTweets(res.tweets);
        setFocalTweetId(resolvedFocal);
        setNextCursor(res.next_cursor);
        setDeferredReplyIds(deferred);
        onMergeTranslations?.(res.translations, res.translate_target_lang);
        threadClientCache.set(id, {
          tweetId: id,
          focalTweetId: resolvedFocal,
          tweets: res.tweets,
          nextCursor: res.next_cursor,
          deferredReplyIds: deferred,
        });
        if (res.reply_scoring && res.reply_scoring.pending_async > 0) {
          setScoringProgress({
            completed: 0,
            total: res.reply_scoring.pending_async,
          });
        }
      } catch (err) {
        if (!isCancelled?.()) {
          setError(err instanceof ApiError ? err.message : "Failed to load thread");
        }
      } finally {
        if (!isCancelled?.()) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    []
  );

  useEffect(() => {
    if (!tweetId) return;
    let cancelled = false;
    void fetchThreadData(tweetId, false, () => cancelled);
    return () => {
      cancelled = true;
    };
  }, [tweetId, fetchThreadData]);

  // Apply real-time SSE score updates for this thread's replies
  useEffect(() => {
    if (!tweetId || !threadScoreEvent || threadScoreEvent.tweet_id !== tweetId) return;

    if (threadScoreEvent.kind === "start") {
      if (typeof threadScoreEvent.total === "number" && threadScoreEvent.total > 0) {
        setScoringProgress({ completed: 0, total: threadScoreEvent.total });
      }
      return;
    }

    if (threadScoreEvent.updates && Object.keys(threadScoreEvent.updates).length > 0) {
      const updates = threadScoreEvent.updates;
      setTweets((prev) => {
        const updated = prev.map((t) => {
          const patch = updates[t.id];
          if (!patch) return t;
          return {
            ...t,
            scores: patch.scores,
            local_reasons: patch.local_reasons,
            matches: patch.matches,
          };
        });
        const existingCache = threadClientCache.get(tweetId);
        if (existingCache) {
          threadClientCache.set(tweetId, { ...existingCache, tweets: updated });
        }
        return updated;
      });
    }

    if (threadScoreEvent.kind === "update") {
      if (typeof threadScoreEvent.total === "number" && threadScoreEvent.total > 0) {
        setScoringProgress({
          completed: threadScoreEvent.completed ?? 0,
          total: threadScoreEvent.total,
        });
      }
    } else if (threadScoreEvent.kind === "complete") {
      setScoringProgress(null);
    }
  }, [tweetId, threadScoreEvent]);

  const loadMoreReplies = useCallback(async (): Promise<InfiniteScrollLoadResult> => {
    if (!tweetId || !nextCursor || loadingMore) {
      return { nextCursor };
    }
    setLoadingMore(true);
    try {
      const prevIds = new Set(tweets.map((t) => t.id));
      const res = await api.getThread(tweetId, nextCursor);
      const added = res.tweets.filter((t) => !prevIds.has(t.id));
      const nextTweets = [...tweets, ...added];
      setTweets(nextTweets);
      setNextCursor(res.next_cursor);
      onMergeTranslations?.(res.translations, res.translate_target_lang);
      const nextDeferred = res.reply_scoring?.deferred_reply_ids?.length
        ? Array.from(new Set([...deferredReplyIds, ...res.reply_scoring.deferred_reply_ids]))
        : deferredReplyIds;
      if (res.reply_scoring?.deferred_reply_ids?.length) {
        setDeferredReplyIds(nextDeferred);
      }
      threadClientCache.set(tweetId, {
        tweetId,
        focalTweetId: focalTweetId || tweetId,
        tweets: nextTweets,
        nextCursor: res.next_cursor,
        deferredReplyIds: nextDeferred,
      });
      if (res.reply_scoring && res.reply_scoring.pending_async > 0) {
        setScoringProgress({
          completed: 0,
          total: res.reply_scoring.pending_async,
        });
      }
      const visibleAddedCount = !filterComments
        ? added.length
        : evaluateTimeline(added, filters, localPrefs, replyPeekMode).visible.length;
      return { nextCursor: res.next_cursor, addedVisibleCount: visibleAddedCount };
    } finally {
      setLoadingMore(false);
    }
  }, [tweetId, focalTweetId, nextCursor, loadingMore, tweets, deferredReplyIds, filters, localPrefs, filterComments, replyPeekMode]);

  const handleScoreDeferredReplies = async () => {
    if (!tweetId || scoringMoreReplies || deferredReplyIds.length === 0) return;
    const batch = deferredReplyIds.slice(0, 20);
    setScoringMoreReplies(true);
    try {
      const res = await api.scoreThreadReplies(tweetId, batch);
      if (res.tweets.length > 0) {
        const byId = new Map(res.tweets.map((t) => [t.id, t]));
        setTweets((prev) => prev.map((t) => byId.get(t.id) ?? t));
      }
      setDeferredReplyIds((prev) => prev.slice(batch.length));
      if (res.reply_scoring && res.reply_scoring.pending_async > 0) {
        setScoringProgress({ completed: 0, total: res.reply_scoring.pending_async });
      }
    } finally {
      setScoringMoreReplies(false);
    }
  };

  const replyScroll = useInfiniteScroll({
    enabled: Boolean(tweetId) && infiniteScroll && !loading,
    nextCursor,
    loading: loadingMore,
    onLoadMore: loadMoreReplies,
    resetKey: tweetId || "",
    rootRef: scrollContainerRef,
  });

  const handleToggleCommentsClick = async () => {
    if (!tweetId || togglingComments) return;
    const nextEnabled = !filterComments;
    setTogglingComments(true);
    try {
      await onToggleFilterComments(nextEnabled);
      if (nextEnabled) {
        const replyIds = tweets.filter((t) => t.id !== (focalTweetId || tweetId)).map((t) => t.id);
        if (replyIds.length > 0) {
          const res = await api.scoreThreadReplies(tweetId, replyIds);
          if (res.tweets.length > 0) {
            const byId = new Map(res.tweets.map((t) => [t.id, t]));
            setTweets((prev) => prev.map((t) => byId.get(t.id) ?? t));
          }
          if (res.reply_scoring && res.reply_scoring.pending_async > 0) {
            setScoringProgress({
              completed: 0,
              total: res.reply_scoring.pending_async,
            });
          }
        }
      }
    } finally {
      setTogglingComments(false);
    }
  };

  const threadEval = useMemo(
    () => evaluateThread(tweets, focalTweetId, filters, localPrefs, filterComments, replyPeekMode),
    [tweets, focalTweetId, filters, localPrefs, filterComments, replyPeekMode]
  );

  const visibleThreadItems = useMemo(() => {
    const items: EvaluatedTweet[] = [];
    if (threadEval.focal) items.push(threadEval.focal);
    items.push(...threadEval.replies.visible);
    return items;
  }, [threadEval.focal, threadEval.replies.visible]);

  useAutoTranslate({
    items: visibleThreadItems,
    enabled: Boolean(tweetId && autoTranslate && translationConfigured && !loading),
    targetLang,
    translations,
    onTranslationsReceived: (incoming, lang) => onMergeTranslations?.(incoming, lang),
  });

  if (!tweetId) return null;

  const root = threadEval.focal?.tweet ?? tweets[0];
  const totalReplies = threadEval.replies.all.length;
  const peekButtons: Array<{ mode: PeekMode; label: string; icon: React.ReactNode }> = [
    { mode: "clean", label: "Clean", icon: <EyeOff className="w-3 h-3" /> },
    { mode: "peek", label: "Peek Filtered", icon: <Eye className="w-3 h-3" /> },
    { mode: "only", label: "Only Filtered", icon: <Filter className="w-3 h-3" /> },
  ];

  return (
    <div
      className="fixed inset-0 z-40 bg-black/70 backdrop-blur-xs flex justify-center overflow-hidden"
      style={swipeBack.backdropStyle}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={swipeBack.sheetStyle}
        data-swipe-sheet="thread"
        data-swiping={swipeBack.isSwiping ? "true" : "false"}
        {...swipeBack.touchHandlers}
        className="relative w-full max-w-[620px] h-[100dvh] xc-bg md:border-x xc-border flex flex-col overflow-hidden xc-swipe-sheet touch-pan-y"
      >
        <StandaloneStatusBarScrim visible={headroom.hidden} contained />
        <div
          ref={scrollContainerRef}
          className="flex-1 min-h-0 overflow-y-auto overscroll-contain xc-ios-scroll xc-pb-mobile-nav md:pb-8"
        >
          {/* Sticky safe-area top bar: auto-hides on mobile scroll down, slides right back on scroll up, always pinned on desktop */}
          <header
            ref={headerRef}
            className={`sticky top-0 z-30 xc-header xc-safe-top border-b xc-border xc-headroom md:translate-y-0${
              headroom.hidden ? " xc-headroom-hidden" : ""
            }`}
            data-headroom-hidden={headroom.hidden ? "true" : "false"}
          >
            <div className="px-3 py-2 flex items-center justify-between gap-2 min-h-[52px]">
              <div className="flex items-center gap-1.5 min-w-0">
                <button
                  type="button"
                  onClick={onClose}
                  className="min-h-[44px] min-w-[44px] px-2.5 -ml-1 rounded-full xc-hover xc-text inline-flex items-center gap-2 cursor-pointer shrink-0"
                  aria-label="Back to timeline"
                >
                  <ArrowLeft className="w-5 h-5 shrink-0" />
                  <span className="text-base font-extrabold">Post</span>
                </button>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  disabled={togglingComments}
                  onClick={handleToggleCommentsClick}
                  aria-pressed={filterComments}
                  title="Toggle Jev & local filtering for replies in threads"
                  className={`min-h-[36px] px-2.5 py-1 rounded-full text-[11px] font-bold border flex items-center gap-1.5 transition cursor-pointer disabled:opacity-60 ${
                    filterComments
                      ? "bg-[#1d9bf0]/15 border-[#1d9bf0]/40 text-[#1d9bf0]"
                      : "xc-elevated xc-border xc-muted hover:text-[var(--text-primary)]"
                  }`}
                >
                  {filterComments ? <Shield className="w-3 h-3" /> : <ShieldOff className="w-3 h-3" />}
                  <span>Filter replies: {filterComments ? "On" : "Off"}</span>
                </button>

                <button
                  type="button"
                  disabled={loading || refreshing}
                  onClick={() => {
                    headroom.reset();
                    if (tweetId) void fetchThreadData(tweetId, true);
                  }}
                  aria-label="Refresh thread"
                  title="Force refresh conversation from X"
                  className="min-h-[36px] min-w-[36px] p-2 rounded-full xc-hover xc-muted hover:text-[var(--text-primary)] inline-flex items-center justify-center cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin text-[#1d9bf0]" : ""}`} />
                </button>

                {root && (
                  <a
                    href={tweetUrl(root.author.screenName, root.id)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="min-h-[44px] min-w-[36px] px-1.5 text-xs font-bold text-[#1d9bf0] inline-flex items-center justify-center gap-1 hover:underline"
                    aria-label="Open post on X"
                  >
                    <span className="hidden sm:inline">Open on X</span>
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
              </div>
            </div>
          </header>

          <VideoSurfaceProvider surface="modal" scrollRootRef={scrollContainerRef}>
          {loading ? (
            <div className="py-16 text-center xc-muted text-sm">Loading conversation…</div>
          ) : error ? (
            <div className="m-4 p-4 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs">
              {error}
            </div>
          ) : (
            <div>
            {/* Focal Post — Always Visible */}
            {threadEval.focal && (
              <div className="border-b-4 xc-border">
                <TweetCard
                  item={threadEval.focal}
                  isFocalPost
                  onOpenThread={(id) => {
                    if (id && id !== threadEval.focal?.tweet.id && id !== tweetId) {
                      onOpenThread?.(id);
                    }
                  }}
                  onOpenAuthor={(h) => {
                    onClose();
                    onOpenAuthor(h);
                  }}
                  onOpenSearch={(q) => {
                    onClose();
                    onOpenSearch(q);
                  }}
                  onOpenImage={onOpenImage}
                  translation={translations[threadEval.focal.tweet.id] || null}
                  targetLang={targetLang}
                  translating={Boolean(translatingIds[threadEval.focal.tweet.id])}
                  translationError={translationErrors[threadEval.focal.tweet.id] || null}
                  onTranslateTweet={onTranslateTweet}
                />
              </div>
            )}

            {/* Replies Filter Bar */}
            <div className="px-4 py-2.5 border-b xc-border xc-elevated flex flex-col gap-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                {filterComments ? (
                  <div
                    className="inline-flex items-center p-0.5 rounded-full border xc-border xc-bg"
                    role="group"
                    aria-label="Reply filter visibility mode"
                  >
                    {peekButtons.map((btn) => {
                      const active = replyPeekMode === btn.mode;
                      return (
                        <button
                          key={btn.mode}
                          type="button"
                          onClick={() => setReplyPeekMode(btn.mode)}
                          className={`px-2.5 py-1 rounded-full text-[11px] font-semibold flex items-center gap-1 transition cursor-pointer ${
                            active
                              ? "bg-[#1d9bf0] text-white shadow-sm"
                              : "xc-muted hover:text-[var(--text-primary)]"
                          }`}
                        >
                          {btn.icon}
                          <span>{btn.label}</span>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <span className="text-xs font-bold xc-muted">Replies (filtering paused)</span>
                )}

                <span className="text-xs xc-muted font-medium">
                  {filterComments ? (
                    <>
                      <strong className="xc-text">{threadEval.replies.shownCount}</strong> replies shown ·{" "}
                      <strong className={threadEval.replies.filteredCount > 0 ? "text-amber-400" : "xc-text"}>
                        {threadEval.replies.filteredCount}
                      </strong>{" "}
                      filtered
                    </>
                  ) : (
                    <>
                      <strong className="xc-text">{totalReplies}</strong> replies
                    </>
                  )}
                </span>
              </div>

              {scoringProgress && (
                <div className="flex items-center gap-2 text-[11px] text-[#1d9bf0]">
                  <Sparkles className="w-3.5 h-3.5 animate-pulse shrink-0" />
                  <span>
                    Jev filtering replies ({scoringProgress.completed}/{scoringProgress.total})…
                  </span>
                </div>
              )}

              {filterComments && deferredReplyIds.length > 0 && !scoringProgress && (
                <div className="flex items-center justify-between gap-2 text-[11px] xc-muted">
                  <span>
                    Scored first batch ({deferredReplyIds.length} additional{" "}
                    {deferredReplyIds.length === 1 ? "reply" : "replies"} unscored to save tokens).
                  </span>
                  <button
                    type="button"
                    disabled={scoringMoreReplies}
                    onClick={() => void handleScoreDeferredReplies()}
                    className="font-bold text-[#1d9bf0] hover:underline shrink-0 cursor-pointer disabled:opacity-50"
                  >
                    {scoringMoreReplies
                      ? "Scoring…"
                      : `Score next ${Math.min(20, deferredReplyIds.length)}`}
                  </button>
                </div>
              )}
            </div>

            {/* Replies List */}
            {totalReplies === 0 ? (
              <div className="py-10 text-center text-xs xc-muted">No replies loaded for this post yet.</div>
            ) : threadEval.replies.visible.length === 0 ? (
              <div className="m-4 p-6 rounded-2xl border xc-border xc-elevated text-center">
                <p className="text-sm font-bold xc-text">
                  {replyPeekMode === "only"
                    ? "No replies were caught by your active filters"
                    : "All loaded replies are hidden by your active filters"}
                </p>
                {replyPeekMode === "clean" && threadEval.replies.filteredCount > 0 && (
                  <button
                    type="button"
                    onClick={() => setReplyPeekMode("peek")}
                    className="mt-3 px-4 py-1.5 rounded-full border xc-border xc-text text-xs font-bold xc-hover cursor-pointer"
                  >
                    Peek {threadEval.replies.filteredCount} Filtered Replies
                  </button>
                )}
              </div>
            ) : (
              threadEval.replies.visible.map((item) => (
                <TweetCard
                  key={item.tweet.id}
                  item={item}
                  onOpenThread={(id) => {
                    if (id && id !== item.tweet.id && id !== tweetId) {
                      onOpenThread?.(id);
                    }
                  }}
                  onOpenAuthor={(h) => {
                    onClose();
                    onOpenAuthor(h);
                  }}
                  onOpenSearch={(q) => {
                    onClose();
                    onOpenSearch(q);
                  }}
                  onOpenImage={onOpenImage}
                  translation={translations[item.tweet.id] || null}
                  targetLang={targetLang}
                  translating={Boolean(translatingIds[item.tweet.id])}
                  translationError={translationErrors[item.tweet.id] || null}
                  onTranslateTweet={onTranslateTweet}
                />
              ))
            )}

            {/* Infinite scroll sentinel & Load more fallback for replies */}
            {nextCursor && (
              <div className="p-4 text-center border-t xc-border">
                <div ref={replyScroll.sentinelRef} className="h-1 w-full" aria-hidden="true" />
                {replyScroll.pausedReason ? (
                  <div
                    className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border text-xs ${
                      replyScroll.isErrorPause
                        ? "bg-rose-500/10 border-rose-500/30 text-rose-300"
                        : "xc-elevated xc-border xc-muted"
                    }`}
                  >
                    <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                    <span>{replyScroll.pausedReason}</span>
                    <button
                      type="button"
                      onClick={() => void replyScroll.loadNextBatch()}
                      className="underline font-bold text-[#1d9bf0] cursor-pointer"
                    >
                      {replyScroll.isErrorPause ? "Retry" : "Load next batch"}
                    </button>
                  </div>
                ) : loadingMore ? (
                  <div className="inline-flex items-center gap-2 text-xs xc-muted py-1">
                    <Loader2 className="w-3.5 h-3.5 animate-spin text-[#1d9bf0]" />
                    <span>Loading & filtering next batch…</span>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={loadingMore}
                    onClick={() => void replyScroll.loadNextBatch()}
                    className="px-5 py-2 rounded-full border xc-border text-xs font-bold text-[#1d9bf0] xc-hover cursor-pointer"
                  >
                    Load next batch of replies
                  </button>
                )}
              </div>
            )}
            </div>
          )}
          </VideoSurfaceProvider>
        </div>
      </div>
    </div>
  );
};
