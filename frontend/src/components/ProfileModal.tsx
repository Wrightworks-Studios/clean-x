import React, { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowLeft, BadgeCheck, ExternalLink, Loader2, MapPin } from "lucide-react";
import { api, ApiError } from "../api";
import type { CuratedTweet, FilterRule, UserProfileData } from "../types";
import { evaluateTweet, type LocalFilterPrefs } from "../utils/filterEngine";
import { useInfiniteScroll, type InfiniteScrollLoadResult } from "../utils/infiniteScroll";
import { formatCompactNumber } from "../utils/format";
import { TweetCard } from "./TweetCard";

interface ProfileModalProps {
  handle: string | null;
  filters: FilterRule[];
  localPrefs: LocalFilterPrefs;
  infiniteScroll: boolean;
  onClose: () => void;
  onOpenThread: (tweetId: string) => void;
  onOpenSearch: (q: string) => void;
  onOpenImage: (images: string[], idx: number) => void;
}

export const ProfileModal: React.FC<ProfileModalProps> = ({
  handle,
  filters,
  localPrefs,
  infiniteScroll,
  onClose,
  onOpenThread,
  onOpenSearch,
  onOpenImage,
}) => {
  const [profile, setProfile] = useState<UserProfileData | null>(null);
  const [tweets, setTweets] = useState<CuratedTweet[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  // Reset scroll to top whenever opening/switching profiles and allow Escape to close
  useEffect(() => {
    if (!handle) return;
    if (scrollContainerRef.current) {
      scrollContainerRef.current.scrollTop = 0;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handle, onClose]);

  useEffect(() => {
    if (!handle) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setProfile(null);
    setTweets([]);
    setNextCursor(null);
    api
      .getAuthorProfile(handle)
      .then((res) => {
        if (cancelled) return;
        setProfile(res.profile);
        setTweets(res.tweets);
        setNextCursor(res.next_cursor ?? null);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : "Failed to load profile");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [handle]);

  const loadMorePosts = useCallback(async (): Promise<InfiniteScrollLoadResult> => {
    if (!handle || !nextCursor || loadingMore) return { nextCursor };
    setLoadingMore(true);
    try {
      const prevIds = new Set(tweets.map((t) => t.id));
      const res = await api.getAuthorProfile(handle, nextCursor);
      const added = res.tweets.filter((t) => !prevIds.has(t.id));
      setTweets((prev) => [...prev, ...added]);
      const updatedCursor = res.next_cursor ?? null;
      setNextCursor(updatedCursor);
      return { nextCursor: updatedCursor, addedVisibleCount: added.length };
    } finally {
      setLoadingMore(false);
    }
  }, [handle, nextCursor, loadingMore, tweets]);

  const profileScroll = useInfiniteScroll({
    enabled: Boolean(handle) && infiniteScroll && !loading,
    nextCursor,
    loading: loadingMore,
    onLoadMore: loadMorePosts,
    resetKey: handle || "",
    rootRef: scrollContainerRef,
  });

  if (!handle) return null;

  return (
    <div
      className="fixed inset-0 z-40 bg-black/70 backdrop-blur-xs flex justify-center overflow-hidden"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[620px] h-[100dvh] xc-bg md:border-x xc-border flex flex-col overflow-hidden"
      >
        {/* Pinned non-scrolling header: stays below Dynamic Island / notch and never scrolls off-screen on iOS PWA */}
        <header className="shrink-0 z-30 xc-header xc-safe-top border-b xc-border">
          <div className="px-3 py-2 flex items-center justify-between gap-2 min-h-[52px]">
            <div className="flex items-center gap-2 min-w-0">
              <button
                type="button"
                onClick={onClose}
                className="min-h-[44px] min-w-[44px] px-2 -ml-1 rounded-full xc-hover xc-text inline-flex items-center justify-center cursor-pointer shrink-0"
                aria-label="Back from profile"
              >
                <ArrowLeft className="w-5 h-5" />
              </button>
              <div className="min-w-0">
                <h2 className="text-base font-extrabold xc-text leading-tight truncate">
                  {profile?.name || `@${handle}`}
                </h2>
                {profile && (
                  <span className="text-xs xc-muted">{formatCompactNumber(profile.tweets)} posts</span>
                )}
              </div>
            </div>
            <a
              href={`https://x.com/${handle.replace(/^@/, "")}`}
              target="_blank"
              rel="noopener noreferrer"
              className="min-h-[44px] px-1.5 text-xs font-bold text-[#1d9bf0] inline-flex items-center gap-1 hover:underline shrink-0"
            >
              <span className="hidden sm:inline">Open on X</span>
              <ExternalLink className="w-3.5 h-3.5" />
            </a>
          </div>
        </header>

        <div
          ref={scrollContainerRef}
          className="flex-1 min-h-0 overflow-y-auto overscroll-contain xc-ios-scroll xc-pb-mobile-nav md:pb-8"
        >
          {loading ? (
            <div className="py-16 text-center xc-muted text-sm">Loading @{handle}…</div>
          ) : error ? (
            <div className="m-4 p-4 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs">
              {error}
            </div>
          ) : (
            <>
            {profile && (
              <div className="p-5 border-b xc-border">
                <div className="flex items-center gap-3.5">
                  <div className="w-16 h-16 rounded-full overflow-hidden bg-[#1d9bf0]/20 text-[#1d9bf0] font-extrabold text-xl flex items-center justify-center shrink-0">
                    {profile.profileImageUrl ? (
                      <img
                        src={profile.profileImageUrl}
                        alt={profile.name}
                        referrerPolicy="no-referrer"
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      profile.name.slice(0, 1).toUpperCase()
                    )}
                  </div>
                  <div>
                    <div className="flex items-center gap-1.5">
                      <h3 className="text-lg font-extrabold xc-text">{profile.name}</h3>
                      {profile.verified && <BadgeCheck className="w-4 h-4 text-[#1d9bf0]" />}
                    </div>
                    <div className="text-sm xc-muted">@{profile.screenName}</div>
                  </div>
                </div>
                {profile.bio && <p className="mt-3 text-sm xc-text whitespace-pre-wrap">{profile.bio}</p>}
                <div className="mt-3 flex flex-wrap items-center gap-4 text-xs xc-muted">
                  {profile.location && (
                    <span className="flex items-center gap-1">
                      <MapPin className="w-3.5 h-3.5" />
                      {profile.location}
                    </span>
                  )}
                  <span>
                    <strong className="xc-text">{formatCompactNumber(profile.following)}</strong> Following
                  </span>
                  <span>
                    <strong className="xc-text">{formatCompactNumber(profile.followers)}</strong> Followers
                  </span>
                </div>
              </div>
            )}

            <div>
              {tweets.map((t) => (
                <TweetCard
                  key={t.id}
                  item={evaluateTweet(t, filters, localPrefs)}
                  onOpenThread={(id) => {
                    onClose();
                    onOpenThread(id);
                  }}
                  onOpenAuthor={() => {}}
                  onOpenSearch={(q) => {
                    onClose();
                    onOpenSearch(q);
                  }}
                  onOpenImage={onOpenImage}
                />
              ))}
            </div>

            {nextCursor && (
              <div className="p-4 text-center border-t xc-border">
                <div ref={profileScroll.sentinelRef} className="h-1 w-full" aria-hidden="true" />
                {profileScroll.pausedReason ? (
                  <div
                    className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border text-xs ${
                      profileScroll.isErrorPause
                        ? "bg-rose-500/10 border-rose-500/30 text-rose-300"
                        : "xc-elevated xc-border xc-muted"
                    }`}
                  >
                    <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                    <span>{profileScroll.pausedReason}</span>
                    <button
                      type="button"
                      onClick={() => void profileScroll.loadNextBatch()}
                      className="underline font-bold text-[#1d9bf0] cursor-pointer"
                    >
                      {profileScroll.isErrorPause ? "Retry" : "Load next batch"}
                    </button>
                  </div>
                ) : loadingMore ? (
                  <div className="inline-flex items-center gap-2 text-xs xc-muted py-1">
                    <Loader2 className="w-3.5 h-3.5 animate-spin text-[#1d9bf0]" />
                    <span>Loading next batch…</span>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={loadingMore}
                    onClick={() => void profileScroll.loadNextBatch()}
                    className="px-5 py-2 rounded-full border xc-border text-xs font-bold text-[#1d9bf0] xc-hover cursor-pointer"
                  >
                    Load next batch
                  </button>
                )}
              </div>
            )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
