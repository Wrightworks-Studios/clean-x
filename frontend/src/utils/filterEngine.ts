import type {
  CuratedTweet,
  EvaluatedTweet,
  FilterMatchReason,
  FilterRule,
  PeekMode,
} from "../types";
import { decodeHtmlEntities } from "./htmlEntities";

export const DEFAULT_FILTER_THRESHOLD = 0.65;

export interface LocalFilterPrefs {
  filterPromoted: boolean;
  excludedLangs: string[];
  mutedHandles: string[];
  mutedKeywords: string[];
}

export interface TimelineEvaluation {
  all: EvaluatedTweet[];
  visible: EvaluatedTweet[];
  shownCount: number;
  filteredCount: number;
  caughtByFilter: Record<string, number>;
  caughtByLang: Record<string, number>;
}

/**
 * Pure, instant client-side evaluation of both zero-cost local filters and
 * TypeSafe Jev Noul rules (pure On/Off at DEFAULT_FILTER_THRESHOLD = 0.65).
 * Toggling rules or switching Clean / Peek Filtered / Only Filtered runs here with zero API calls.
 */
export function evaluateTweet(
  tweet: CuratedTweet,
  filters: FilterRule[],
  localPrefs: LocalFilterPrefs
): EvaluatedTweet {
  const reasons: FilterMatchReason[] = [];

  // 1. Local zero-cost fast filters
  if (localPrefs.filterPromoted && tweet.isPromoted) {
    reasons.push({
      source: "local",
      kind: "promoted",
      label: "Promoted",
      color: "#64748b",
    });
  }

  const excludedLangSet = new Set(localPrefs.excludedLangs.map((l) => l.trim().toLowerCase()).filter(Boolean));
  const tweetLang = (tweet.lang || "").trim().toLowerCase();
  if (tweetLang && excludedLangSet.has(tweetLang)) {
    reasons.push({
      source: "local",
      kind: "lang",
      label: `Lang: ${tweetLang}`,
      color: "#06b6d4",
    });
  }

  const mutedHandles = new Set(
    localPrefs.mutedHandles.map((h) => h.trim().replace(/^@/, "").toLowerCase()).filter(Boolean)
  );
  if (mutedHandles.size > 0) {
    const candidates = [
      tweet.author?.screenName,
      tweet.retweetedBy,
      tweet.quotedTweet?.author?.screenName,
    ]
      .filter((x): x is string => Boolean(x))
      .map((x) => x.replace(/^@/, "").toLowerCase());
    const matched = candidates.find((c) => mutedHandles.has(c));
    if (matched) {
      reasons.push({
        source: "local",
        kind: "muted_handle",
        label: `Muted @${matched}`,
        color: "#71717a",
      });
    }
  }

  const mutedKeywords = localPrefs.mutedKeywords.map((k) => k.trim().toLowerCase()).filter(Boolean);
  if (mutedKeywords.length > 0) {
    const haystack = decodeHtmlEntities(
      `${tweet.text || ""}\n${tweet.quotedTweet?.text || ""}`
    ).toLowerCase();
    const matchedKw = mutedKeywords.find((kw) => haystack.includes(kw));
    if (matchedKw) {
      reasons.push({
        source: "local",
        kind: "muted_keyword",
        label: `Keyword: "${matchedKw}"`,
        color: "#71717a",
      });
    }
  }

  // 2. TypeSafe Jev Noul filters (pure On/Off evaluated consistently at DEFAULT_FILTER_THRESHOLD)
  const filterScores = tweet.scores?.filters || {};
  const hashScores = tweet.scores?.rule_hashes || {};

  for (const rule of filters) {
    if (!rule.enabled) continue;
    const prob = filterScores[rule.id] ?? hashScores[rule.rule_hash];
    if (typeof prob === "number" && prob >= DEFAULT_FILTER_THRESHOLD) {
      reasons.push({
        source: "jev",
        filterId: rule.id,
        label: rule.name,
        color: rule.color || "#ef4444",
        probability: prob,
        threshold: DEFAULT_FILTER_THRESHOLD,
      });
    }
  }

  // Sort Jev reasons highest-probability first so strongest signal leads
  reasons.sort((a, b) => (b.probability ?? 1) - (a.probability ?? 1));

  return {
    tweet,
    filtered: reasons.length > 0,
    reasons,
  };
}

export function evaluateTimeline(
  tweets: CuratedTweet[],
  filters: FilterRule[],
  localPrefs: LocalFilterPrefs,
  peekMode: PeekMode
): TimelineEvaluation {
  const all: EvaluatedTweet[] = [];
  const caughtByFilter: Record<string, number> = {};
  const caughtByLang: Record<string, number> = {};
  let filteredCount = 0;
  let shownCount = 0;

  for (const tweet of tweets) {
    const evaluated = evaluateTweet(tweet, filters, localPrefs);
    all.push(evaluated);
    if (evaluated.filtered) {
      filteredCount += 1;
      for (const reason of evaluated.reasons) {
        if (reason.source === "jev" && reason.filterId) {
          caughtByFilter[reason.filterId] = (caughtByFilter[reason.filterId] || 0) + 1;
        }
        if (reason.source === "local" && reason.kind === "lang" && tweet.lang) {
          const code = tweet.lang.toLowerCase();
          caughtByLang[code] = (caughtByLang[code] || 0) + 1;
        }
      }
    } else {
      shownCount += 1;
    }
  }

  const visible =
    peekMode === "clean"
      ? all.filter((item) => !item.filtered)
      : peekMode === "only"
        ? all.filter((item) => item.filtered)
        : all;

  return {
    all,
    visible,
    shownCount,
    filteredCount,
    caughtByFilter,
    caughtByLang,
  };
}

export function nextPeekMode(current: PeekMode): PeekMode {
  if (current === "clean") return "peek";
  if (current === "peek") return "only";
  return "clean";
}

export interface ThreadEvaluation {
  focal: EvaluatedTweet | null;
  replies: TimelineEvaluation;
}

/**
 * Evaluate a tweet thread while ALWAYS keeping the focal post visible at the top.
 * When `filterComments` is false, all replies remain visible unfiltered.
 * When `filterComments` is true, replies are evaluated against live filter rules & peekMode.
 */
export function evaluateThread(
  tweets: CuratedTweet[],
  focalTweetId: string | null,
  filters: FilterRule[],
  localPrefs: LocalFilterPrefs,
  filterComments: boolean,
  peekMode: PeekMode
): ThreadEvaluation {
  if (tweets.length === 0) {
    return {
      focal: null,
      replies: {
        all: [],
        visible: [],
        shownCount: 0,
        filteredCount: 0,
        caughtByFilter: {},
        caughtByLang: {},
      },
    };
  }

  const focalTweet =
    (focalTweetId ? tweets.find((t) => t.id === focalTweetId) : undefined) ?? tweets[0];
  const replyTweets = tweets.filter((t) => t.id !== focalTweet.id);

  // Focal post is evaluated for optional non-blocking context badges, NEVER hidden
  const focal = evaluateTweet(focalTweet, filters, localPrefs);

  if (!filterComments) {
    const unfilteredAll: EvaluatedTweet[] = replyTweets.map((tweet) => ({
      tweet,
      filtered: false,
      reasons: [],
    }));
    return {
      focal,
      replies: {
        all: unfilteredAll,
        visible: unfilteredAll,
        shownCount: unfilteredAll.length,
        filteredCount: 0,
        caughtByFilter: {},
        caughtByLang: {},
      },
    };
  }

  return {
    focal,
    replies: evaluateTimeline(replyTweets, filters, localPrefs, peekMode),
  };
}
