import React, { useEffect, useMemo, useRef, useState } from "react";
import { Search as SearchIcon } from "lucide-react";
import { api, ApiError } from "../api";
import type { CuratedTweet, FilterRule, PeekMode, TranslationMap } from "../types";
import { useAutoTranslate } from "../hooks/useAutoTranslate";
import { useHeadroom } from "../hooks/useHeadroom";
import { evaluateTimeline, type LocalFilterPrefs } from "../utils/filterEngine";
import { PeekControlBar } from "../components/PeekControlBar";
import { StandaloneStatusBarScrim } from "../components/StandaloneStatusBarScrim";
import { TweetCard } from "../components/TweetCard";

interface SearchPageProps {
  initialQuery: string;
  filters: FilterRule[];
  localPrefs: LocalFilterPrefs;
  peekMode: PeekMode;
  onChangePeekMode: (mode: PeekMode) => void;
  onOpenThread: (tweetId: string) => void;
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
  overlayOpen?: boolean;
  headroomResetKey?: number;
}

export const SearchPage: React.FC<SearchPageProps> = ({
  initialQuery,
  filters,
  localPrefs,
  peekMode,
  onChangePeekMode,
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
  overlayOpen = false,
  headroomResetKey = 0,
}) => {
  const [query, setQuery] = useState(initialQuery);
  const [tab, setTab] = useState<"top" | "latest" | "photos" | "videos">("top");
  const [results, setResults] = useState<CuratedTweet[]>([]);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hasSearched, setHasSearched] = useState(false);

  const headerRef = useRef<HTMLElement | null>(null);
  const headroom = useHeadroom({
    headerRef,
    enabled: !overlayOpen,
    resetKey: `${tab}:${initialQuery}:${headroomResetKey}`,
  });

  const runSearch = async (q: string, searchTab: string) => {
    const clean = q.trim();
    if (!clean) return;
    setSearching(true);
    setError(null);
    setHasSearched(true);
    try {
      const res = await api.searchTweets(clean, searchTab, true);
      setResults(res.tweets);
      onMergeTranslations?.(res.translations, res.translate_target_lang);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Search failed");
    } finally {
      setSearching(false);
    }
  };

  useEffect(() => {
    if (initialQuery) {
      setQuery(initialQuery);
      runSearch(initialQuery, tab);
    }
  }, [initialQuery]);

  const evaluated = useMemo(
    () => evaluateTimeline(results, filters, localPrefs, peekMode),
    [results, filters, localPrefs, peekMode]
  );

  useAutoTranslate({
    items: evaluated.visible,
    enabled: Boolean(autoTranslate && translationConfigured && !searching),
    targetLang,
    translations,
    onTranslationsReceived: (incoming, lang) => onMergeTranslations?.(incoming, lang),
  });

  return (
    <div className="flex flex-col min-h-[100dvh] xc-pb-mobile-nav md:pb-8">
      <StandaloneStatusBarScrim visible={headroom.hidden} />
      <header
        ref={headerRef}
        className={`sticky top-0 z-20 xc-header xc-safe-top xc-headroom md:translate-y-0${
          headroom.hidden ? " xc-headroom-hidden" : ""
        }`}
        data-headroom-hidden={headroom.hidden ? "true" : "false"}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            headroom.reset();
            runSearch(query, tab);
          }}
          className="px-4 py-3 border-b xc-border flex items-center gap-2"
        >
          <div className="relative flex-1">
            <SearchIcon className="w-4 h-4 xc-muted absolute left-3.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search X posts (e.g. TypeSafe Jev, OpenAI, from:karpathy)…"
              className="w-full pl-10 pr-4 py-2 rounded-full xc-elevated border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
            />
          </div>
          <button
            type="submit"
            disabled={searching || !query.trim()}
            className="px-4 py-2 rounded-full bg-[#1d9bf0] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
          >
            {searching ? "Searching…" : "Search"}
          </button>
        </form>

        <div className="flex border-b xc-border">
          {(["top", "latest", "photos", "videos"] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => {
                headroom.reset();
                setTab(t);
                if (query.trim()) runSearch(query, t);
              }}
              className="flex-1 py-2.5 text-center text-xs font-bold uppercase tracking-wider xc-hover relative cursor-pointer"
            >
              <span className={tab === t ? "xc-text" : "xc-muted"}>{t}</span>
              {tab === t && (
                <span className="absolute bottom-0 left-1/2 -translate-x-1/2 w-12 h-1 rounded-full bg-[#1d9bf0]" />
              )}
            </button>
          ))}
        </div>

        {results.length > 0 && (
          <PeekControlBar
            peekMode={peekMode}
            onChangeMode={onChangePeekMode}
            shownCount={evaluated.shownCount}
            filteredCount={evaluated.filteredCount}
          />
        )}
      </header>

      {error && (
        <div className="m-4 px-3.5 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs">
          {error}
        </div>
      )}

      {searching ? (
        <div className="py-16 text-center xc-muted text-sm">Searching X and scoring with Jev…</div>
      ) : !hasSearched ? (
        <div className="m-6 p-8 rounded-2xl border xc-border xc-elevated text-center">
          <p className="text-sm font-bold xc-text">Search X with your custom Jev filters applied</p>
          <p className="text-xs xc-muted mt-1">
            Results are automatically scored against your active rules so rage bait & noise stay out of the way.
          </p>
        </div>
      ) : evaluated.visible.length === 0 ? (
        <div className="m-6 p-8 rounded-2xl border xc-border xc-elevated text-center">
          <p className="text-sm font-bold xc-text">No matching posts to display</p>
          <p className="text-xs xc-muted mt-1">
            {evaluated.filteredCount > 0
              ? `${evaluated.filteredCount} results were hidden by your filters. Press F to peek.`
              : "Try another query."}
          </p>
        </div>
      ) : (
        evaluated.visible.map((item) => (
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
        ))
      )}
    </div>
  );
};
