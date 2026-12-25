import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { SettingsPage } from "../pages/SettingsPage";
import type { CuratedTweet, EvaluatedTweet, TranslationMap, TweetTranslation, UserPublic } from "../types";
import {
  AutoTranslateCoordinator,
  isTranslatableTweet,
  selectAutoTranslateCandidates,
} from "../utils/translation";
import { RightSidebar } from "./RightSidebar";
import { TweetCard, TweetTranslationBar } from "./TweetCard";

const noop = () => {};
const noopAsync = async () => {};

function makeTweet(overrides: Partial<CuratedTweet> = {}): CuratedTweet {
  return {
    id: overrides.id ?? "1001",
    text: overrides.text ?? "新しいAIモデルがリリースされました！ @dev #AI https://example.com/post",
    author: {
      id: "a1",
      name: "Kenji",
      screenName: "kenji_dev",
      profileImageUrl: "https://pbs.twimg.com/profile_images/kenji.jpg",
      verified: true,
      followers: 5000,
      following: 200,
    },
    metrics: { likes: 42, retweets: 8, replies: 3, quotes: 1, views: 1200, bookmarks: 5 },
    createdAt: "",
    createdAtISO: "2026-12-24T20:00:00Z",
    media: [],
    urls: [],
    isRetweet: false,
    retweetedBy: null,
    lang: overrides.lang ?? "ja",
    isPromoted: false,
    possiblySensitive: false,
    scores: {
      filters: {},
      rule_hashes: {},
      topic: "ai",
      topic_confidence: 0.9,
      topic_probabilities: {},
      signal: 2.5,
      signal_normalized: 0.83,
      signal_confidence: 0.9,
      model: "jev-1.16.0",
    },
    local_reasons: [],
    ...overrides,
  };
}

function makeEvaluated(overrides: Partial<CuratedTweet> = {}, filtered = false): EvaluatedTweet {
  return {
    tweet: makeTweet(overrides),
    filtered,
    reasons: filtered ? [{ source: "local", kind: "lang", label: "Lang: ja", color: "#06b6d4" }] : [],
  };
}

const sampleUser: UserPublic = {
  id: "u1",
  username: "patrick",
  display_name: "Patrick",
  email: null,
  role: "admin",
  is_active: true,
  has_oidc: false,
  has_password: true,
  x_connected: true,
  x_screen_name: "patrick",
  x_display_name: "Patrick",
  x_profile_image_url: null,
  x_use_local_browser: false,
  x_local_browser: null,
  x_connected_at: "2026-12-24T00:00:00Z",
  has_personal_typesafe_key: false,
  typesafe_model: null,
  filter_promoted: true,
  excluded_langs: [],
  muted_handles: [],
  muted_keywords: [],
  auto_refresh_minutes: 0,
  filter_comments: true,
  infinite_scroll: true,
  auto_translate: true,
  translate_target_lang: "en",
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

/** Helper to recursively find React elements inside a rendered element tree. */
function findElements(
  node: React.ReactNode,
  predicate: (el: React.ReactElement<Record<string, unknown>>) => boolean
): React.ReactElement<Record<string, unknown>>[] {
  const matches: React.ReactElement<Record<string, unknown>>[] = [];
  const walk = (n: React.ReactNode): void => {
    if (Array.isArray(n)) {
      for (const child of n) walk(child);
      return;
    }
    if (!React.isValidElement(n)) return;
    const el = n as React.ReactElement<Record<string, unknown>>;
    if (predicate(el)) matches.push(el);
    if (el.props && el.props.children !== undefined) {
      walk(el.props.children as React.ReactNode);
    }
  };
  walk(node);
  return matches;
}

/** Collect visible text content from a React element subtree. */
function extractText(node: React.ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (React.isValidElement(node)) {
    const props = node.props as Record<string, unknown>;
    return extractText(props.children as React.ReactNode);
  }
  return "";
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("TweetCard inline translation UI", () => {
  const sampleTranslation: TweetTranslation = {
    translated_text: "A new AI model just launched! @dev #AI https://example.com/post <script>alert(1)</script>",
    source_lang: "ja",
    target_lang: "en",
    provider: "deepseek",
    model: "deepseek-flash",
  };

  it("renders translated text safely via tokenizeTweetText with attribution bar and Show original toggle", () => {
    const evaluated = makeEvaluated({ id: "ja1", lang: "ja" });

    const translatedHtml = renderToStaticMarkup(
      <TweetCard
        item={evaluated}
        translation={sampleTranslation}
        targetLang="en"
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );

    // Safe tokenized translation: clickable mention/hashtag/link, raw HTML escaped (zero <script> tag!)
    expect(translatedHtml).toContain("A new AI model just launched!");
    expect(translatedHtml).toContain(">@dev</button>");
    expect(translatedHtml).toContain(">#AI</button>");
    expect(translatedHtml).toContain('href="https://example.com/post"');
    expect(translatedHtml).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(translatedHtml).not.toContain("<script>");

    // Subtle attribution bar + Show original toggle
    expect(translatedHtml).toContain("Translated from JA");
    expect(translatedHtml).toContain("Show original");
    expect(translatedHtml).not.toContain("Translate (JA)");

    // Toggled to original text shows original Japanese text & Show translation button
    const originalHtml = renderToStaticMarkup(
      <TweetCard
        item={evaluated}
        translation={sampleTranslation}
        targetLang="en"
        initialShowOriginal={true}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );
    expect(originalHtml).toContain("新しいAIモデルがリリースされました！");
    expect(originalHtml).toContain("Original (JA)");
    expect(originalHtml).toContain("Show translation");
  });

  it("calls stopPropagation when clicking Show original and Translate (JA) buttons so the thread never opens", () => {
    let showOriginal = false;
    const onToggleOriginal = vi.fn(() => {
      showOriginal = !showOriginal;
    });
    const onTranslateTweet = vi.fn();

    // 1. With translation: Show original button calls stopPropagation & toggles showOriginal
    const translatedBar = TweetTranslationBar({
      tweetId: "ja_click",
      hasTranslation: true,
      showOriginal,
      sourceLangCode: "JA",
      canTranslateOnDemand: false,
      translateLangCode: "JA",
      translating: false,
      translationError: null,
      onToggleOriginal,
      onTranslateTweet,
    }) as React.ReactNode;
    const showOrigButtons = findElements(
      translatedBar,
      (el) => el.type === "button" && extractText(el) === "Show original"
    );
    expect(showOrigButtons).toHaveLength(1);
    const stopProp1 = vi.fn();
    (showOrigButtons[0].props.onClick as (e: { stopPropagation: () => void }) => void)({
      stopPropagation: stopProp1,
    });
    expect(stopProp1).toHaveBeenCalledTimes(1);
    expect(onToggleOriginal).toHaveBeenCalledTimes(1);
    expect(showOriginal).toBe(true);

    // Re-render toggled state -> button flips to Show translation & calls stopPropagation again
    const toggledBar = TweetTranslationBar({
      tweetId: "ja_click",
      hasTranslation: true,
      showOriginal,
      sourceLangCode: "JA",
      canTranslateOnDemand: false,
      translateLangCode: "JA",
      translating: false,
      translationError: null,
      onToggleOriginal,
      onTranslateTweet,
    }) as React.ReactNode;
    const showTransButtons = findElements(
      toggledBar,
      (el) => el.type === "button" && extractText(el) === "Show translation"
    );
    expect(showTransButtons).toHaveLength(1);
    const stopPropToggleBack = vi.fn();
    (showTransButtons[0].props.onClick as (e: { stopPropagation: () => void }) => void)({
      stopPropagation: stopPropToggleBack,
    });
    expect(stopPropToggleBack).toHaveBeenCalledTimes(1);
    expect(showOriginal).toBe(false);

    // 2. Without translation: 1-click Translate (JA) button calls stopPropagation & onTranslateTweet(id)
    const untranslatedBar = TweetTranslationBar({
      tweetId: "ja_click",
      hasTranslation: false,
      showOriginal: false,
      sourceLangCode: "JA",
      canTranslateOnDemand: true,
      translateLangCode: "JA",
      translating: false,
      translationError: null,
      onToggleOriginal,
      onTranslateTweet,
    }) as React.ReactNode;
    const translateButtons = findElements(
      untranslatedBar,
      (el) => el.type === "button" && extractText(el).includes("Translate (JA)")
    );
    expect(translateButtons).toHaveLength(1);
    const stopProp2 = vi.fn();
    (translateButtons[0].props.onClick as (e: { stopPropagation: () => void }) => void)({
      stopPropagation: stopProp2,
    });
    expect(stopProp2).toHaveBeenCalledTimes(1);
    expect(onTranslateTweet).toHaveBeenCalledWith("ja_click");
  });

  it("shows 1-click Translate button on non-target/peeked posts with loading state, and hides it on same-lang or und posts", () => {
    const jaItem = makeEvaluated({ id: "ja2", lang: "ja" }, true); // peeked filtered tweet
    const htmlIdle = renderToStaticMarkup(
      <TweetCard
        item={jaItem}
        targetLang="en"
        onTranslateTweet={noop}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );
    expect(htmlIdle).toContain("Translate (JA)");

    const htmlLoading = renderToStaticMarkup(
      <TweetCard
        item={jaItem}
        targetLang="en"
        translating={true}
        onTranslateTweet={noop}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );
    expect(htmlLoading).toContain("Translating…");

    const enItem = makeEvaluated({ id: "en1", lang: "en", text: "Hello English timeline post" });
    const undItem = makeEvaluated({ id: "und1", lang: "und", text: "Some text with unknown lang tag" });
    const urlOnlyItem = makeEvaluated({ id: "url1", lang: "ja", text: "@alice https://t.co/abc" });

    for (const skipItem of [enItem, undItem, urlOnlyItem]) {
      const htmlSkip = renderToStaticMarkup(
        <TweetCard
          item={skipItem}
          targetLang="en"
          onTranslateTweet={noop}
          onOpenThread={noop}
          onOpenAuthor={noop}
          onOpenSearch={noop}
          onOpenImage={noop}
        />
      );
      expect(htmlSkip).not.toContain("Translate (");
    }
  });
});

describe("Auto-translate eligibility & debounced batch coordinator", () => {
  it("skips hidden/filtered tweets, same-lang tweets, und/non-text tweets, URL-only tweets, and already-translated tweets", () => {
    expect(isTranslatableTweet({ lang: "en", text: "Already English" }, "en")).toBe(false);
    expect(isTranslatableTweet({ lang: "und", text: "Unknown language" }, "en")).toBe(false);
    expect(isTranslatableTweet({ lang: "zxx", text: "No linguistic content" }, "en")).toBe(false);
    expect(isTranslatableTweet({ lang: "ja", text: "@bob https://example.com" }, "en")).toBe(false);
    expect(isTranslatableTweet({ lang: "ja", text: "日本語のテスト投稿です" }, "en")).toBe(true);

    const items: EvaluatedTweet[] = [
      makeEvaluated({ id: "filtered_ja", lang: "ja" }, true),
      makeEvaluated({ id: "same_en", lang: "en", text: "English post" }, false),
      makeEvaluated({ id: "und_post", lang: "und", text: "Undetermined language post" }, false),
      makeEvaluated({ id: "url_only", lang: "es", text: "@foo https://x.com/bar" }, false),
      makeEvaluated({ id: "already_done", lang: "fr", text: "Bonjour tout le monde" }, false),
      makeEvaluated({ id: "valid_ja", lang: "ja", text: "新しいモデルが公開されました" }, false),
      makeEvaluated({ id: "valid_es", lang: "es", text: "Hola mundo desde Madrid" }, false),
      makeEvaluated({ id: "valid_ja", lang: "ja", text: "重複ID" }, false),
    ];

    const existing: TranslationMap = {
      already_done: {
        translated_text: "Hello everyone",
        source_lang: "fr",
        target_lang: "en",
        provider: "deepseek",
        model: "deepseek-flash",
      },
    };

    const candidates = selectAutoTranslateCandidates(items, "en", existing, new Set(), 15);
    expect(candidates).toEqual(["valid_ja", "valid_es"]);
  });

  it("debounces (~250ms), batches up to 15 per request, deduplicates attempted IDs, and never retries failed batches in a loop", async () => {
    vi.useFakeTimers();

    const calls: Array<{ tweet_ids: string[]; target_lang?: string }> = [];
    const received: TranslationMap[] = [];

    const translateBatch = vi.fn(async (payload: { tweet_ids: string[]; target_lang?: string }) => {
      calls.push(payload);
      const translations: TranslationMap = {};
      for (const tid of payload.tweet_ids) {
        translations[tid] = {
          translated_text: `EN(${tid})`,
          source_lang: "ja",
          target_lang: payload.target_lang || "en",
          provider: "deepseek",
          model: "deepseek-flash",
        };
      }
      return {
        translations,
        cache_hits: 0,
        translated_count: payload.tweet_ids.length,
        skipped_count: 0,
      };
    });

    const coordinator = new AutoTranslateCoordinator({
      translateBatch,
      onTranslationsReceived: (incoming) => received.push(incoming),
      debounceMs: 250,
      maxBatchSize: 15,
    });

    // 18 eligible Japanese tweets + 2 filtered Japanese tweets + 1 English tweet
    const items: EvaluatedTweet[] = [
      ...Array.from({ length: 18 }, (_, i) =>
        makeEvaluated({ id: `ja_${i + 1}`, lang: "ja", text: `日本語の投稿ナンバー ${i + 1}` }, false)
      ),
      makeEvaluated({ id: "hidden_1", lang: "ja", text: "隠された投稿です" }, true),
      makeEvaluated({ id: "hidden_2", lang: "es", text: "Publicación filtrada" }, true),
      makeEvaluated({ id: "en_1", lang: "en", text: "English post ignored" }, false),
    ];

    // Rapid repeated syncs coalesce into ONE debounced batch of 15
    coordinator.sync({ items, enabled: true, targetLang: "en", translations: {} });
    coordinator.sync({ items, enabled: true, targetLang: "en", translations: {} });
    expect(translateBatch).not.toHaveBeenCalled();

    // Advance 250ms -> fires first batch of 15
    await vi.advanceTimersByTimeAsync(250);
    expect(calls).toHaveLength(1);
    expect(calls[0].tweet_ids).toHaveLength(15);
    expect(calls[0].tweet_ids).not.toContain("hidden_1");
    expect(calls[0].tweet_ids).not.toContain("hidden_2");
    expect(calls[0].tweet_ids).not.toContain("en_1");

    // Advance another 250ms -> fires follow-up batch for remaining 3 tweets (16..18)
    await vi.advanceTimersByTimeAsync(250);
    expect(calls).toHaveLength(2);
    expect(calls[1].tweet_ids).toEqual(["ja_16", "ja_17", "ja_18"]);
    expect(received).toHaveLength(2);

    // Further syncs with the same items MUST NOT fire duplicate requests
    coordinator.sync({ items, enabled: true, targetLang: "en", translations: {} });
    await vi.advanceTimersByTimeAsync(1000);
    expect(calls).toHaveLength(2);

    // Failed batch marks IDs attempted and never retries in a loop
    translateBatch.mockRejectedValueOnce(new Error("Rate limited"));
    const failingItems = [...items, makeEvaluated({ id: "ja_fail", lang: "ja", text: "失敗テスト投稿" }, false)];
    coordinator.sync({ items: failingItems, enabled: true, targetLang: "en", translations: {} });
    await vi.advanceTimersByTimeAsync(300);
    expect(translateBatch).toHaveBeenCalledTimes(3);

    // Re-syncing after error does NOT loop on ja_fail
    coordinator.sync({ items: failingItems, enabled: true, targetLang: "en", translations: {} });
    await vi.advanceTimersByTimeAsync(2000);
    expect(translateBatch).toHaveBeenCalledTimes(3);

    coordinator.dispose();
  });
});

describe("Auto-translation settings, sidebar controls, and API client", () => {
  it("renders RightSidebar quick Auto-Translate toggle near Hide Languages and SettingsPage controls", () => {
    const sidebarHtml = renderToStaticMarkup(
      <RightSidebar
        filters={[]}
        caughtByFilter={{}}
        caughtByLang={{}}
        excludedLangs={[]}
        infiniteScroll={true}
        filterComments={true}
        autoTranslate={true}
        translateTargetLang="es"
        translationLlmConfigured={false}
        digestPreview={null}
        onQuickAddFilter={noopAsync}
        onToggleFilter={noop}
        onToggleFilterMedia={noop}
        onDeleteFilter={noop}
        onToggleLang={noop}
        onToggleInfiniteScroll={noop}
        onToggleFilterComments={noop}
        onToggleAutoTranslate={noop}
        onOpenTranslationSettings={noop}
        onOpenPresets={noop}
        onSearchSubmit={noop}
        onOpenDigest={noop}
        onOpenThread={noop}
      />
    );
    expect(sidebarHtml).toContain("Hide Languages");
    expect(sidebarHtml).toContain("Auto-translate → ES");
    expect(sidebarHtml).toContain('aria-label="Toggle Auto-Translate"');
    expect(sidebarHtml).toContain("AI Digest key required");
    expect(sidebarHtml).toContain("Configure →");

    const settingsHtml = renderToStaticMarkup(
      <SettingsPage
        user={sampleUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={async () => false}
        initialTab="jev"
      />
    );
    expect(settingsHtml).toContain("AI Auto-Translation");
    expect(settingsHtml).toContain("Auto-Translate Allowed Posts");
    expect(settingsHtml).toContain('id="translate-target-lang"');
    expect(settingsHtml).toContain('<option value="en" selected="">English (EN)</option>');
    expect(settingsHtml).toContain('<option value="ja">Japanese (JA)</option>');
    expect(settingsHtml).toContain('<option value="hi">Hindi (HI)</option>');
  });

  it("sends POST /api/translate/batch via api.translateBatch", async () => {
    const originalFetch = globalThis.fetch;
    const mockFetch = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          translations: {
            "42": {
              translated_text: "Hello!",
              source_lang: "ja",
              target_lang: "en",
              provider: "deepseek",
              model: "deepseek-flash",
            },
          },
          cache_hits: 0,
          translated_count: 1,
          skipped_count: 0,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    try {
      const res = await api.translateBatch({
        tweet_ids: ["42"],
        target_lang: "en",
        force_single: true,
      });
      expect(res.translated_count).toBe(1);
      expect(res.translations["42"].translated_text).toBe("Hello!");
      const [url, init] = mockFetch.mock.calls[0];
      expect(url).toBe("/api/translate/batch");
      expect(init.method).toBe("POST");
      expect(init.credentials).toBe("include");
      expect(JSON.parse(init.body as string)).toEqual({
        tweet_ids: ["42"],
        target_lang: "en",
        force_single: true,
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
