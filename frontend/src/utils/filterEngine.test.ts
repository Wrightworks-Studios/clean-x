import { describe, expect, it } from "vitest";
import {
  DEFAULT_FILTER_THRESHOLD,
  evaluateThread,
  evaluateTimeline,
  nextPeekMode,
  type LocalFilterPrefs,
} from "./filterEngine";
import type { CuratedTweet, FilterRule } from "../types";

function makeTweet(id: string, overrides: Partial<CuratedTweet> = {}): CuratedTweet {
  return {
    id,
    text: "Default tweet text",
    author: {
      id: "u1",
      name: "Alice",
      screenName: "alice",
      profileImageUrl: "",
      verified: true,
      followers: 1000,
      following: 200,
    },
    metrics: { likes: 10, retweets: 2, replies: 1, quotes: 0, views: 500, bookmarks: 1 },
    createdAt: "",
    createdAtISO: "2026-12-24T18:00:00Z",
    media: [],
    urls: [],
    isRetweet: false,
    retweetedBy: null,
    lang: "en",
    isPromoted: false,
    possiblySensitive: false,
    scores: {
      filters: {},
      rule_hashes: {},
      topic: "ai",
      topic_confidence: 0.9,
      topic_probabilities: { ai: 0.9 },
      signal: 2.5,
      signal_normalized: 0.83,
      signal_confidence: 0.8,
      model: "jev-1.16.0",
    },
    local_reasons: [],
    ...overrides,
  };
}

function makeRule(
  id: string,
  name: string,
  enabled = true,
  threshold = DEFAULT_FILTER_THRESHOLD
): FilterRule {
  return {
    id,
    preset_key: null,
    name,
    prompt: `Is this ${name}?`,
    examples: [],
    exclusions: [],
    threshold,
    color: "#ef4444",
    enabled,
    include_media: false,
    rule_hash: `hash_${id}`,
    sort_order: 0,
    created_at: "2026-12-24T00:00:00Z",
    updated_at: "2026-12-24T00:00:00Z",
  };
}

const defaultLocal: LocalFilterPrefs = {
  filterPromoted: true,
  excludedLangs: ["es"],
  mutedHandles: ["spammer"],
  mutedKeywords: ["airdrop"],
};

describe("client-side filterEngine", () => {
  const tweets: CuratedTweet[] = [
    makeTweet("clean", { text: "Great SQLite WAL article" }),
    makeTweet("rage", {
      text: "Outrage bait post",
      scores: {
        filters: { f_rage: 0.82 },
        rule_hashes: { hash_f_rage: 0.82 },
        topic: "other",
        topic_confidence: 0.9,
        topic_probabilities: {},
        signal: 0.3,
        signal_normalized: 0.1,
        signal_confidence: 0.9,
        model: "jev-1.16.0",
      },
    }),
    makeTweet("spanish", { text: "Hola amigos", lang: "es" }),
    makeTweet("promoted", { text: "Buy mattresses", isPromoted: true }),
    makeTweet("muted_kw", { text: "Claim your free AIRDROP now" }),
  ];

  it("filters cleanly in clean, peek, and only modes at standardized 0.65 default", () => {
    expect(DEFAULT_FILTER_THRESHOLD).toBe(0.65);
    const rules = [makeRule("f_rage", "Rage Bait")];

    const clean = evaluateTimeline(tweets, rules, defaultLocal, "clean");
    expect(clean.shownCount).toBe(1);
    expect(clean.filteredCount).toBe(4);
    expect(clean.visible.map((v) => v.tweet.id)).toEqual(["clean"]);
    expect(clean.caughtByFilter["f_rage"]).toBe(1);
    expect(clean.caughtByLang["es"]).toBe(1);

    const peek = evaluateTimeline(tweets, rules, defaultLocal, "peek");
    expect(peek.visible).toHaveLength(5);

    const only = evaluateTimeline(tweets, rules, defaultLocal, "only");
    expect(only.visible.map((v) => v.tweet.id)).toEqual(["rage", "spanish", "promoted", "muted_kw"]);
  });

  it("evaluates consistently at 0.65 regardless of stale legacy per-filter threshold values", () => {
    const borderlineTweets: CuratedTweet[] = [
      makeTweet("just_below", {
        text: "Mild opinion",
        scores: {
          filters: { f_rage: 0.64 },
          rule_hashes: { hash_f_rage: 0.64 },
          topic: "other",
          topic_confidence: 0.8,
          topic_probabilities: {},
          signal: 1.0,
          signal_normalized: 0.33,
          signal_confidence: 0.8,
          model: "jev-1.16.0",
        },
      }),
      makeTweet("at_default", {
        text: "Clearly rage bait",
        scores: {
          filters: { f_rage: 0.65 },
          rule_hashes: { hash_f_rage: 0.65 },
          topic: "other",
          topic_confidence: 0.8,
          topic_probabilities: {},
          signal: 0.4,
          signal_normalized: 0.13,
          signal_confidence: 0.8,
          model: "jev-1.16.0",
        },
      }),
    ];

    // Even if a legacy DB row has threshold 0.90 or 0.40, simplified evaluation stays predictable at 0.65
    const withHighLegacy = evaluateTimeline(
      borderlineTweets,
      [makeRule("f_rage", "Rage Bait", true, 0.9)],
      defaultLocal,
      "clean"
    );
    expect(withHighLegacy.visible.map((v) => v.tweet.id)).toEqual(["just_below"]);
    expect(withHighLegacy.caughtByFilter["f_rage"]).toBe(1);

    const withLowLegacy = evaluateTimeline(
      borderlineTweets,
      [makeRule("f_rage", "Rage Bait", true, 0.4)],
      defaultLocal,
      "clean"
    );
    expect(withLowLegacy.visible.map((v) => v.tweet.id)).toEqual(["just_below"]);
    expect(withLowLegacy.caughtByFilter["f_rage"]).toBe(1);
  });

  it("updates visibility instantaneously when toggling a filter On/Off and cycles peek mode", () => {
    const enabled = evaluateTimeline(tweets, [makeRule("f_rage", "Rage Bait", true)], defaultLocal, "clean");
    expect(enabled.visible.map((v) => v.tweet.id)).toEqual(["clean"]);

    const disabled = evaluateTimeline(tweets, [makeRule("f_rage", "Rage Bait", false)], defaultLocal, "clean");
    expect(disabled.visible.map((v) => v.tweet.id)).toEqual(["clean", "rage"]);
    expect(disabled.caughtByFilter["f_rage"]).toBeUndefined();

    expect(nextPeekMode("clean")).toBe("peek");
    expect(nextPeekMode("peek")).toBe("only");
    expect(nextPeekMode("only")).toBe("clean");
  });

  it("evaluates thread replies while keeping the focal post always visible and honoring On/Off & filterComments toggles", () => {
    const rules = [makeRule("f_rage", "Rage Bait")];
    const focalTweet = makeTweet("focal", {
      text: "Focal post that itself triggers a filter",
      scores: {
        filters: { f_rage: 0.92 },
        rule_hashes: { hash_f_rage: 0.92 },
        topic: "other",
        topic_confidence: 0.9,
        topic_probabilities: {},
        signal: 1.0,
        signal_normalized: 0.33,
        signal_confidence: 0.8,
        model: "jev-1.16.0",
      },
    });
    const cleanReply = makeTweet("r_clean", { text: "Thoughtful response" });
    const toxicReply = makeTweet("r_toxic", {
      text: "Outrage reply",
      scores: {
        filters: { f_rage: 0.85 },
        rule_hashes: { hash_f_rage: 0.85 },
        topic: "other",
        topic_confidence: 0.8,
        topic_probabilities: {},
        signal: 0.2,
        signal_normalized: 0.06,
        signal_confidence: 0.8,
        model: "jev-1.16.0",
      },
    });
    const spanishReply = makeTweet("r_es", { text: "Hola!", lang: "es" });
    const thread = [focalTweet, cleanReply, toxicReply, spanishReply];

    // With filterComments ON in Clean mode: focal stays visible (with context reasons), 2 replies filtered
    const clean = evaluateThread(thread, "focal", rules, defaultLocal, true, "clean");
    expect(clean.focal?.tweet.id).toBe("focal");
    expect(clean.focal?.filtered).toBe(true);
    expect(clean.replies.shownCount).toBe(1);
    expect(clean.replies.filteredCount).toBe(2);
    expect(clean.replies.visible.map((v) => v.tweet.id)).toEqual(["r_clean"]);

    // Peek mode shows all 3 replies; Only mode shows the 2 filtered replies
    const peek = evaluateThread(thread, "focal", rules, defaultLocal, true, "peek");
    expect(peek.replies.visible).toHaveLength(3);
    const only = evaluateThread(thread, "focal", rules, defaultLocal, true, "only");
    expect(only.replies.visible.map((v) => v.tweet.id)).toEqual(["r_toxic", "r_es"]);

    // Toggling the filter Off immediately reveals toxicReply
    const ruleOff = evaluateThread(
      thread,
      "focal",
      [makeRule("f_rage", "Rage Bait", false)],
      defaultLocal,
      true,
      "clean"
    );
    expect(ruleOff.replies.visible.map((v) => v.tweet.id)).toEqual(["r_clean", "r_toxic"]);

    // With filterComments OFF: all 3 replies remain visible unfiltered
    const off = evaluateThread(thread, "focal", rules, defaultLocal, false, "clean");
    expect(off.focal?.tweet.id).toBe("focal");
    expect(off.replies.shownCount).toBe(3);
    expect(off.replies.filteredCount).toBe(0);
    expect(off.replies.visible).toHaveLength(3);
  });
});
