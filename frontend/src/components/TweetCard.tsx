import React, { useEffect, useState } from "react";
import {
  BadgeCheck,
  BarChart2,
  Bookmark,
  ExternalLink,
  Heart,
  Languages,
  Loader2,
  MessageCircle,
  Repeat2,
  Sparkles,
} from "lucide-react";
import type { EvaluatedTweet, FilterMatchReason, TweetTranslation } from "../types";
import {
  formatCompactNumber,
  formatPercent,
  formatRelativeTime,
  tokenizeTweetText,
  tweetUrl,
} from "../utils/format";
import { decodeHtmlEntities } from "../utils/htmlEntities";
import { isTranslatableTweet, NON_TEXT_LANGS, normalizeTargetLang } from "../utils/translation";
import { isSafeTwitterImageUrl } from "../utils/videoAutoplay";
import { MediaGrid } from "./MediaGrid";

export interface TweetTranslationBarProps {
  tweetId: string;
  hasTranslation: boolean;
  showOriginal: boolean;
  sourceLangCode: string;
  canTranslateOnDemand: boolean;
  translateLangCode: string;
  translating: boolean;
  translationError: string | null;
  onToggleOriginal: () => void;
  onTranslateTweet?: (tweetId: string) => void | Promise<void>;
}

export const TweetTranslationBar: React.FC<TweetTranslationBarProps> = ({
  tweetId,
  hasTranslation,
  showOriginal,
  sourceLangCode,
  canTranslateOnDemand,
  translateLangCode,
  translating,
  translationError,
  onToggleOriginal,
  onTranslateTweet,
}) => {
  if (hasTranslation) {
    return (
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs xc-muted">
        <Languages className="w-3.5 h-3.5 text-[#1d9bf0] shrink-0" />
        <span>
          {showOriginal
            ? sourceLangCode
              ? `Original (${sourceLangCode})`
              : "Original"
            : sourceLangCode
              ? `Translated from ${sourceLangCode}`
              : "Translated"}
        </span>
        <span aria-hidden="true">·</span>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onToggleOriginal();
          }}
          className="text-[#1d9bf0] hover:underline font-medium cursor-pointer"
        >
          {showOriginal ? "Show translation" : "Show original"}
        </button>
      </div>
    );
  }

  if (canTranslateOnDemand && onTranslateTweet) {
    return (
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={translating}
          onClick={(e) => {
            e.stopPropagation();
            void onTranslateTweet(tweetId);
          }}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#1d9bf0] hover:underline disabled:opacity-60 cursor-pointer"
        >
          {translating ? (
            <>
              <Loader2 className="w-3 h-3 animate-spin" />
              <span>Translating…</span>
            </>
          ) : (
            <>
              <Languages className="w-3.5 h-3.5" />
              <span>Translate ({translateLangCode})</span>
            </>
          )}
        </button>
        {translationError && (
          <span
            onClick={(e) => e.stopPropagation()}
            className="text-[11px] text-amber-400"
          >
            {translationError}
          </span>
        )}
      </div>
    );
  }

  return null;
};

interface TweetCardProps {
  item: EvaluatedTweet;
  onOpenThread: (tweetId: string) => void;
  onOpenAuthor: (handle: string) => void;
  onOpenSearch: (query: string) => void;
  onOpenImage: (images: string[], idx: number) => void;
  showSignalBadge?: boolean;
  isFocalPost?: boolean;
  translation?: TweetTranslation | null;
  targetLang?: string;
  translating?: boolean;
  translationError?: string | null;
  onTranslateTweet?: (tweetId: string) => void | Promise<void>;
  initialShowOriginal?: boolean;
}

export const TweetCard: React.FC<TweetCardProps> = ({
  item,
  onOpenThread,
  onOpenAuthor,
  onOpenSearch,
  onOpenImage,
  showSignalBadge = false,
  isFocalPost = false,
  translation = null,
  targetLang = "en",
  translating = false,
  translationError = null,
  onTranslateTweet,
  initialShowOriginal = false,
}) => {
  const { tweet, filtered, reasons } = item;
  const [imgFailed, setImgFailed] = useState(false);
  const [showOriginal, setShowOriginal] = useState(initialShowOriginal);

  const resolvedTargetLang = normalizeTargetLang(targetLang);
  const tweetLang = (tweet.lang || "").trim().toLowerCase();
  const baseTweetLang = tweetLang.split("-")[0];
  const hasTranslation = Boolean(
    translation &&
      translation.translated_text &&
      translation.target_lang.toLowerCase() === resolvedTargetLang &&
      baseTweetLang !== resolvedTargetLang
  );

  useEffect(() => {
    setShowOriginal(initialShowOriginal);
  }, [tweet.id, translation?.target_lang, initialShowOriginal]);

  const href = tweetUrl(tweet.author.screenName, tweet.id);
  const decodedAuthorName = decodeHtmlEntities(tweet.author.name);
  const rawDisplayedText =
    hasTranslation && !showOriginal && translation ? translation.translated_text : tweet.text || "";
  const displayedText = decodeHtmlEntities(rawDisplayedText);
  const segments = tokenizeTweetText(displayedText);
  const quotedAuthorName = tweet.quotedTweet
    ? decodeHtmlEntities(tweet.quotedTweet.author.name)
    : "";
  const quotedText = tweet.quotedTweet ? decodeHtmlEntities(tweet.quotedTweet.text) : "";
  const quotedHref = tweet.quotedTweet
    ? tweetUrl(tweet.quotedTweet.author.screenName, tweet.quotedTweet.id)
    : href;
  const sourceLangCode = ((translation?.source_lang || tweetLang || "").split("-")[0] || "").toUpperCase();
  const canTranslateOnDemand =
    !hasTranslation &&
    Boolean(onTranslateTweet) &&
    isTranslatableTweet(tweet, resolvedTargetLang);

  const renderReasonPill = (reason: FilterMatchReason, idx: number) => {
    const isJev = reason.source === "jev";
    const tooltip =
      isJev && typeof reason.probability === "number"
        ? `Matched filter "${reason.label}" (${formatPercent(reason.probability)})`
        : "Local zero-cost filter";

    return (
      <span
        key={`${reason.label}-${idx}`}
        style={{
          borderColor: `${reason.color}66`,
          backgroundColor: `${reason.color}1c`,
          color: reason.color,
        }}
        className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border"
        title={tooltip}
      >
        {reason.label}
      </span>
    );
  };

  return (
    <article
      onClick={() => onOpenThread(tweet.id)}
      className={`px-4 py-3 border-b xc-border transition cursor-pointer relative ${
        filtered && !isFocalPost
          ? "opacity-65 hover:opacity-90 border-l-2 border-l-amber-500/60 border-dashed bg-[var(--bg-card-subtle)]"
          : "xc-hover"
      }`}
    >
      {/* Filtered Peek Reasons Banner (or non-blocking context tag on focal post) */}
      {filtered && reasons.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 mb-2 pl-12">
          <span className="text-[10px] uppercase tracking-wider font-bold xc-muted mr-0.5">
            {isFocalPost ? "Matched filter (focal post shown):" : "Filtered:"}
          </span>
          {reasons.map(renderReasonPill)}
        </div>
      )}

      {/* Repost Header */}
      {tweet.isRetweet && tweet.retweetedBy && (
        <div className="flex items-center gap-2 text-xs xc-muted font-semibold mb-1.5 pl-7">
          <Repeat2 className="w-3.5 h-3.5" />
          <span>{tweet.retweetedBy} reposted</span>
        </div>
      )}

      <div className="flex gap-3">
        {/* Avatar */}
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            if (tweet.author.screenName) onOpenAuthor(tweet.author.screenName);
          }}
          className="shrink-0 w-10 h-10 rounded-full overflow-hidden bg-[#1d9bf0]/20 flex items-center justify-center font-bold text-sm text-[#1d9bf0] cursor-pointer"
        >
          {tweet.author.profileImageUrl && !imgFailed ? (
            <img
              src={tweet.author.profileImageUrl}
              alt={decodedAuthorName}
              referrerPolicy="no-referrer"
              onError={() => setImgFailed(true)}
              className="w-full h-full object-cover"
              loading="lazy"
            />
          ) : (
            <span>{(decodedAuthorName || tweet.author.screenName || "?").slice(0, 1).toUpperCase()}</span>
          )}
        </button>

        {/* Body */}
        <div className="flex-1 min-w-0">
          {/* Author Row */}
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1 min-w-0 text-[15px] leading-tight">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  if (tweet.author.screenName) onOpenAuthor(tweet.author.screenName);
                }}
                className="font-bold xc-text hover:underline truncate cursor-pointer"
              >
                {decodedAuthorName || tweet.author.screenName}
              </button>
              {tweet.author.verified && (
                <BadgeCheck className="w-4 h-4 text-[#1d9bf0] shrink-0 fill-[#1d9bf0]/15" />
              )}
              <span className="xc-muted truncate text-[14px]">@{tweet.author.screenName}</span>
              <span className="xc-muted">·</span>
              <span className="xc-muted text-[14px] shrink-0" title={tweet.createdAtISO || tweet.createdAt}>
                {formatRelativeTime(tweet.createdAtISO, tweet.createdAt)}
              </span>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              {showSignalBadge && typeof tweet.scores?.signal === "number" && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#1d9bf0]/15 text-[#1d9bf0]">
                  <Sparkles className="w-3 h-3" />
                  {tweet.scores.signal.toFixed(1)}/3
                </span>
              )}
              {tweetLang && baseTweetLang !== resolvedTargetLang && !NON_TEXT_LANGS.has(tweetLang) && (
                <span className="px-1.5 py-0.5 rounded text-[10px] font-mono uppercase xc-elevated xc-muted border xc-border">
                  {tweet.lang}
                </span>
              )}
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => e.stopPropagation()}
                title="Open on X"
                className="p-1.5 rounded-full xc-muted hover:text-[#1d9bf0] hover:bg-[#1d9bf0]/10 transition"
              >
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
            </div>
          </div>

          {tweet.inReplyToScreenName && (
            <div className="text-xs xc-muted mt-0.5">
              Replying to{" "}
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenAuthor(tweet.inReplyToScreenName!);
                }}
                className="text-[#1d9bf0] hover:underline cursor-pointer"
              >
                @{tweet.inReplyToScreenName}
              </button>
            </div>
          )}

          {/* Rich Tweet Text */}
          <div className="mt-1 text-[15px] leading-[1.42] whitespace-pre-wrap break-words xc-text">
            {segments.map((seg, i) => {
              if (seg.type === "url") {
                return (
                  <a
                    key={i}
                    href={seg.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={(e) => e.stopPropagation()}
                    className="text-[#1d9bf0] hover:underline"
                  >
                    {seg.value}
                  </a>
                );
              }
              if (seg.type === "mention") {
                return (
                  <button
                    key={i}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenAuthor(seg.value.slice(1));
                    }}
                    className="text-[#1d9bf0] hover:underline cursor-pointer"
                  >
                    {seg.value}
                  </button>
                );
              }
              if (seg.type === "hashtag" || seg.type === "cashtag") {
                return (
                  <button
                    key={i}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenSearch(seg.value);
                    }}
                    className="text-[#1d9bf0] hover:underline cursor-pointer"
                  >
                    {seg.value}
                  </button>
                );
              }
              return <React.Fragment key={i}>{seg.value}</React.Fragment>;
            })}
          </div>

          {/* Inline Translation Attribution / On-Demand Translate Control */}
          <TweetTranslationBar
            tweetId={tweet.id}
            hasTranslation={hasTranslation}
            showOriginal={showOriginal}
            sourceLangCode={sourceLangCode}
            canTranslateOnDemand={canTranslateOnDemand}
            translateLangCode={(baseTweetLang || tweetLang).toUpperCase()}
            translating={translating}
            translationError={translationError}
            onToggleOriginal={() => setShowOriginal((prev) => !prev)}
            onTranslateTweet={onTranslateTweet}
          />

          {/* Media Grid */}
          <MediaGrid media={tweet.media} tweetHref={href} onOpenImage={onOpenImage} />

          {/* Nested Quote Tweet */}
          {tweet.quotedTweet && (
            <div
              data-quoted-tweet-id={tweet.quotedTweet.id}
              onClick={(e) => {
                e.stopPropagation();
                if (tweet.quotedTweet?.id) onOpenThread(tweet.quotedTweet.id);
              }}
              className="mt-2.5 p-3 rounded-2xl border xc-border xc-hover transition"
            >
              <div className="flex items-center gap-1.5 text-[13px] min-w-0">
                {isSafeTwitterImageUrl(tweet.quotedTweet.author.profileImageUrl) && (
                  <img
                    src={tweet.quotedTweet.author.profileImageUrl}
                    alt={quotedAuthorName || tweet.quotedTweet.author.screenName}
                    referrerPolicy="no-referrer"
                    className="w-4 h-4 rounded-full object-cover shrink-0"
                    loading="lazy"
                  />
                )}
                <span className="font-bold xc-text truncate">
                  {quotedAuthorName || tweet.quotedTweet.author.screenName}
                </span>
                {tweet.quotedTweet.author.verified && (
                  <BadgeCheck className="w-3.5 h-3.5 text-[#1d9bf0] shrink-0 fill-[#1d9bf0]/15" />
                )}
                <span className="xc-muted truncate">@{tweet.quotedTweet.author.screenName}</span>
              </div>
              {quotedText && (
                <p className="mt-1 text-[14px] leading-snug xc-text whitespace-pre-wrap break-words">
                  {quotedText}
                </p>
              )}
              {tweet.quotedTweet.media && tweet.quotedTweet.media.length > 0 && (
                <MediaGrid
                  media={tweet.quotedTweet.media}
                  tweetHref={quotedHref}
                  onOpenImage={onOpenImage}
                  compact
                />
              )}
            </div>
          )}

          {/* Read-only Engagement Bar */}
          <div className="mt-2.5 flex items-center justify-between gap-2 max-w-[460px] xc-muted text-xs select-none">
            <span className="inline-flex items-center gap-1" title="Replies">
              <MessageCircle className="w-4 h-4" />
              <span>{formatCompactNumber(tweet.metrics.replies)}</span>
            </span>
            <span className="inline-flex items-center gap-1" title="Reposts">
              <Repeat2 className="w-4 h-4" />
              <span>{formatCompactNumber(tweet.metrics.retweets)}</span>
            </span>
            <span className="inline-flex items-center gap-1" title="Likes">
              <Heart className="w-4 h-4" />
              <span>{formatCompactNumber(tweet.metrics.likes)}</span>
            </span>
            <span className="inline-flex items-center gap-1" title="Views">
              <BarChart2 className="w-4 h-4" />
              <span>{formatCompactNumber(tweet.metrics.views)}</span>
            </span>
            <span className="inline-flex items-center gap-1" title="Bookmarks">
              <Bookmark className="w-4 h-4" />
              <span>{formatCompactNumber(tweet.metrics.bookmarks)}</span>
            </span>
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => e.stopPropagation()}
              className="hidden sm:inline-flex items-center gap-1 text-[#1d9bf0] hover:underline font-medium"
            >
              <span>Open on X</span>
              <ExternalLink className="w-3 h-3" />
            </a>
          </div>
        </div>
      </div>
    </article>
  );
};
