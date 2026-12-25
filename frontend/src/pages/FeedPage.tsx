import React, { useRef } from "react";
import {
  AlertCircle,
  Infinity as InfinityIcon,
  KeyRound,
  Loader2,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import type {
  EvaluatedTweet,
  FeedMeta,
  FeedType,
  PeekMode,
  TranslationMap,
  UserPublic,
} from "../types";
import { useHeadroom } from "../hooks/useHeadroom";
import { formatRelativeTime } from "../utils/format";
import { useInfiniteScroll, type InfiniteScrollLoadResult } from "../utils/infiniteScroll";
import { PeekControlBar } from "../components/PeekControlBar";
import { StandaloneStatusBarScrim } from "../components/StandaloneStatusBarScrim";
import { TweetCard } from "../components/TweetCard";

interface FeedPageProps {
  feedType: FeedType;
  isBookmarksMode?: boolean;
  onSelectFeedType: (ft: FeedType) => void;
  user: UserPublic;
  evaluatedTweets: EvaluatedTweet[];
  shownCount: number;
  filteredCount: number;
  meta: FeedMeta;
  peekMode: PeekMode;
  onChangePeekMode: (mode: PeekMode) => void;
  infiniteScroll: boolean;
  onToggleInfiniteScroll: (enabled: boolean) => void;
  loading: boolean;
  refreshing: boolean;
  loadingMore: boolean;
  jevConfigured: boolean;
  progressLabel: string | null;
  progressPct: number | null;
  error: string | null;
  onRefresh: (force?: boolean) => void;
  onLoadMore: () => Promise<InfiniteScrollLoadResult>;
  onOpenThread: (tweetId: string) => void;
  onOpenAuthor: (handle: string) => void;
  onOpenSearch: (q: string) => void;
  onOpenImage: (images: string[], idx: number) => void;
  onGoToSettings: () => void;
  translations?: TranslationMap;
  targetLang?: string;
  translatingIds?: Record<string, boolean>;
  translationErrors?: Record<string, string>;
  onTranslateTweet?: (tweetId: string) => void | Promise<void>;
  overlayOpen?: boolean;
  headroomResetKey?: number;
}

export const FeedPage: React.FC<FeedPageProps> = ({
  feedType,
  isBookmarksMode = false,
  onSelectFeedType,
  user,
  evaluatedTweets,
  shownCount,
  filteredCount,
  meta,
  peekMode,
  onChangePeekMode,
  infiniteScroll,
  onToggleInfiniteScroll,
  loading,
  refreshing,
  loadingMore,
  jevConfigured,
  progressLabel,
  progressPct,
  error,
  onRefresh,
  onLoadMore,
  onOpenThread,
  onOpenAuthor,
  onOpenSearch,
  onOpenImage,
  onGoToSettings,
  translations = {},
  targetLang = "en",
  translatingIds = {},
  translationErrors = {},
  onTranslateTweet,
  overlayOpen = false,
  headroomResetKey = 0,
}) => {
  const headerRef = useRef<HTMLElement | null>(null);
  const headroom = useHeadroom({
    headerRef,
    enabled: !overlayOpen,
    resetKey: `${feedType}:${isBookmarksMode ? "bookmarks" : "home"}:${headroomResetKey}`,
  });

  const feedScroll = useInfiniteScroll({
    enabled: infiniteScroll && !loading && !refreshing && evaluatedTweets.length > 0,
    nextCursor: meta.next_cursor,
    loading: loadingMore,
    onLoadMore,
    resetKey: feedType,
  });

  return (
    <div className="flex flex-col min-h-[100dvh] xc-pb-mobile-nav md:pb-8">
      <StandaloneStatusBarScrim visible={headroom.hidden} />
      {/* Sticky Translucent X Header — auto-hides on mobile scroll down, always pinned on desktop */}
      <header
        ref={headerRef}
        className={`sticky top-0 z-20 xc-header xc-safe-top xc-headroom md:translate-y-0${
          headroom.hidden ? " xc-headroom-hidden" : ""
        }`}
        data-headroom-hidden={headroom.hidden ? "true" : "false"}
      >
        <div className="flex items-center justify-between border-b xc-border">
          {isBookmarksMode ? (
            <div className="px-4 py-3.5">
              <h1 className="text-lg font-extrabold xc-text leading-none">Bookmarks</h1>
              {user.x_screen_name && (
                <p className="text-xs xc-muted mt-1">@{user.x_screen_name}</p>
              )}
            </div>
          ) : (
            <div className="flex flex-1">
              {(["for-you", "following"] as FeedType[]).map((tab) => {
                const active = feedType === tab;
                const label = tab === "for-you" ? "For you" : "Following";
                return (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => {
                      headroom.reset();
                      onSelectFeedType(tab);
                    }}
                    className="flex-1 py-3.5 text-center text-[15px] xc-hover transition relative cursor-pointer"
                  >
                    <span className={active ? "font-extrabold xc-text" : "font-medium xc-muted"}>
                      {label}
                    </span>
                    {active && (
                      <span className="absolute bottom-0 left-1/2 -translate-x-1/2 w-16 h-1 rounded-full bg-[#1d9bf0]" />
                    )}
                  </button>
                );
              })}
            </div>
          )}

          <div className="px-3 flex items-center gap-2 shrink-0">
            {meta.last_refresh_at && (
              <span className="hidden sm:inline text-[11px] xc-muted" title={meta.last_refresh_at}>
                {formatRelativeTime(meta.last_refresh_at)}
              </span>
            )}
            <button
              type="button"
              onClick={() => {
                headroom.reset();
                onRefresh(false);
              }}
              disabled={refreshing}
              className="px-3 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 disabled:opacity-50 transition cursor-pointer"
              title="Fetch latest posts from X and score with Jev"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
              <span>{refreshing ? "Syncing…" : "Refresh"}</span>
            </button>
          </div>
        </div>

        {/* Prominent Quick Filter Peek Control */}
        <PeekControlBar
          peekMode={peekMode}
          onChangeMode={onChangePeekMode}
          shownCount={shownCount}
          filteredCount={filteredCount}
          progressLabel={progressLabel}
          progressPct={progressPct}
        />
      </header>

      {/* Banners */}
      {error && (
        <div className="mx-4 mt-3 px-3.5 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span className="flex-1">{error}</span>
          {error.toLowerCase().includes("cooldown") && (
            <button
              type="button"
              onClick={() => onRefresh(true)}
              className="underline font-bold cursor-pointer shrink-0"
            >
              Force refresh
            </button>
          )}
        </div>
      )}

      {!jevConfigured && (
        <div className="mx-4 mt-3 px-3.5 py-2.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <Sparkles className="w-4 h-4 shrink-0 text-amber-400" />
            TypeSafe Jev API key not configured yet — local filters work, add a key in Settings to enable semantic filtering.
          </span>
          <button
            type="button"
            onClick={onGoToSettings}
            className="font-bold text-[#1d9bf0] hover:underline shrink-0 cursor-pointer"
          >
            Configure
          </button>
        </div>
      )}

      {/* Timeline Content */}
      {loading ? (
        <div className="py-16 text-center xc-muted text-sm">Loading timeline…</div>
      ) : !user.x_connected && evaluatedTweets.length === 0 && shownCount + filteredCount === 0 ? (
        <div className="m-6 p-7 rounded-2xl border xc-border xc-elevated text-center">
          <div className="w-12 h-12 mx-auto rounded-full bg-[#1d9bf0]/15 text-[#1d9bf0] flex items-center justify-center mb-3">
            <KeyRound className="w-6 h-6" />
          </div>
          <h2 className="text-lg font-extrabold xc-text">Connect your X account</h2>
          <p className="text-sm xc-muted mt-1.5 max-w-sm mx-auto leading-relaxed">
            Clean-X is strictly read-only. Add your browser cookies in Settings (or run the 1-command Brave sync helper) to fetch your personal timelines.
          </p>
          <button
            type="button"
            onClick={onGoToSettings}
            className="mt-4 px-5 py-2.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white font-bold text-sm cursor-pointer"
          >
            Connect X Account
          </button>
        </div>
      ) : evaluatedTweets.length === 0 ? (
        <div className="m-6 p-8 rounded-2xl border xc-border xc-elevated text-center">
          <h2 className="text-base font-bold xc-text">
            {shownCount + filteredCount === 0
              ? `No cached posts in ${isBookmarksMode ? "Bookmarks" : feedType === "following" ? "Following" : "For You"} yet`
              : peekMode === "only"
                ? "No posts were caught by your active filters"
                : "All posts on this timeline are currently filtered out"}
          </h2>
          <p className="text-xs xc-muted mt-1.5">
            {shownCount + filteredCount === 0
              ? "Click Refresh above to pull your latest timeline from X."
              : peekMode === "clean"
                ? `Switch to Peek Filtered or Only Filtered (press F) to audit the ${filteredCount} hidden posts.`
                : "Toggle filters in the right sidebar, refine rule wording in Filters, or refresh for new posts."}
          </p>
          {shownCount + filteredCount === 0 ? (
            <button
              type="button"
              onClick={() => onRefresh(true)}
              disabled={refreshing}
              className="mt-4 px-5 py-2 rounded-full bg-[#1d9bf0] text-white text-sm font-bold cursor-pointer"
            >
              Fetch Timeline Now
            </button>
          ) : peekMode === "clean" && filteredCount > 0 ? (
            <button
              type="button"
              onClick={() => onChangePeekMode("peek")}
              className="mt-4 px-5 py-2 rounded-full border xc-border xc-text text-sm font-bold xc-hover cursor-pointer"
            >
              Peek {filteredCount} Filtered Posts
            </button>
          ) : null}
        </div>
      ) : (
        <>
          <div>
            {evaluatedTweets.map((item) => (
              <TweetCard
                key={item.tweet.id}
                item={item}
                onOpenThread={onOpenThread}
                onOpenAuthor={onOpenAuthor}
                onOpenSearch={onOpenSearch}
                onOpenImage={onOpenImage}
                translation={translations[item.tweet.id] || null}
                targetLang={targetLang}
                translating={Boolean(translatingIds[item.tweet.id])}
                translationError={translationErrors[item.tweet.id] || null}
                onTranslateTweet={onTranslateTweet}
              />
            ))}
          </div>

          {meta.next_cursor && (
            <div className="p-5 text-center border-b xc-border flex flex-col items-center gap-2.5">
              <div ref={feedScroll.sentinelRef} className="h-1 w-full" aria-hidden="true" />

              {feedScroll.pausedReason ? (
                <div
                  className={`inline-flex flex-wrap items-center justify-center gap-2 px-3.5 py-2 rounded-xl border text-xs max-w-md ${
                    feedScroll.isErrorPause
                      ? "bg-rose-500/15 border-rose-500/30 text-rose-300"
                      : "xc-elevated xc-border xc-muted"
                  }`}
                >
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>
                    {feedScroll.isErrorPause
                      ? `Auto-load paused: ${feedScroll.pausedReason}`
                      : feedScroll.pausedReason}
                  </span>
                  <button
                    type="button"
                    onClick={() => void feedScroll.loadNextBatch()}
                    className="underline font-bold text-[#1d9bf0] cursor-pointer"
                  >
                    {feedScroll.isErrorPause ? "Retry" : "Load next batch"}
                  </button>
                </div>
              ) : loadingMore ? (
                <div className="inline-flex items-center gap-2 text-xs xc-muted py-1.5">
                  <Loader2 className="w-4 h-4 animate-spin text-[#1d9bf0]" />
                  <span>Loading & scoring next batch…</span>
                </div>
              ) : feedScroll.exhausted ? (
                <span className="text-xs xc-muted">Reached the end of this timeline page.</span>
              ) : (
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={() => void feedScroll.loadNextBatch()}
                  className="px-6 py-2.5 rounded-full border xc-border text-sm font-bold text-[#1d9bf0] xc-hover disabled:opacity-50 cursor-pointer"
                >
                  Load next batch
                </button>
              )}

              <button
                type="button"
                onClick={() => onToggleInfiniteScroll(!infiniteScroll)}
                className="inline-flex items-center gap-1.5 text-[11px] xc-muted hover:text-[var(--text-primary)] cursor-pointer"
                title="Toggle automatic loading as you scroll"
              >
                <InfinityIcon className={`w-3.5 h-3.5 ${infiniteScroll ? "text-[#1d9bf0]" : ""}`} />
                <span>Infinite scroll: {infiniteScroll ? "On" : "Off"}</span>
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
};
