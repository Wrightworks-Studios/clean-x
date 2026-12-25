import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { DigestPage } from "../pages/DigestPage";
import type {
  DigestLLMSettingsInfo,
  DigestPreset,
  DigestProfile,
  DigestProfilePostsResponse,
  GeneratedAiDigest,
  UserPublic,
} from "../types";

const noop = () => {};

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
  auto_refresh_minutes: 30,
  filter_comments: true,
  infinite_scroll: true,
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

const samplePresets: DigestPreset[] = [
  {
    preset_key: "ai_ml",
    name: "AI & Machine Learning",
    category: "Tech & AI",
    description: "Frontier models, AI engineering & agents, research breakthroughs.",
    topic_rule: "Frontier AI models and engineering",
    custom_instructions: "Synthesize AI news.",
    style: "executive",
    window_hours: 24,
    feed_sources: "both",
    exclude_filtered: true,
    max_posts: 45,
    digest_rule_hash: "digest_noul_ai",
  },
  {
    preset_key: "world_news",
    name: "World News & Geopolitics",
    category: "News",
    description: "Major international events, policy shifts, diplomacy.",
    topic_rule: "World news and geopolitics",
    custom_instructions: "Synthesize global news.",
    style: "executive",
    window_hours: 24,
    feed_sources: "both",
    exclude_filtered: true,
    max_posts: 45,
    digest_rule_hash: "digest_noul_world",
  },
  {
    preset_key: "markets_investing",
    name: "Stock Market & Economy",
    category: "Finance",
    description: "Equities, macroeconomics, earnings, Fed policy.",
    topic_rule: "Stock market and economy",
    custom_instructions: "Synthesize market moves.",
    style: "executive",
    window_hours: 24,
    feed_sources: "both",
    exclude_filtered: true,
    max_posts: 45,
    digest_rule_hash: "digest_noul_mkt",
  },
];

const configuredLlm: DigestLLMSettingsInfo = {
  configured: true,
  has_household_key: true,
  has_personal_key: false,
  effective_provider: "deepseek",
  effective_model: "deepseek-flash",
  effective_base_url: "https://api.deepseek.com/v1",
  effective_reasoning_effort: "medium",
  household_provider: "deepseek",
  household_model: "deepseek-flash",
  household_base_url: "https://api.deepseek.com/v1",
  household_reasoning_effort: "medium",
  personal_provider: null,
  personal_model: null,
  personal_base_url: null,
  personal_reasoning_effort: "default",
};

describe("Digest v2 Overhaul UI: optional presets, briefing-first layout, collapsed sources & schedule", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("renders empty-state optional starter preset picker and custom digest creation drawer when user has 0 profiles", () => {
    const html = renderToStaticMarkup(
      <DigestPage
        user={{ ...sampleUser, auto_refresh_minutes: 0 }}
        allowBackgroundRefresh={true}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
        onGoToSettings={noop}
        initialProfiles={[]}
        initialPresets={samplePresets}
        initialLlmInfo={configuredLlm}
        initialDrawerMode="create"
      />
    );

    // Optional starter presets presented cleanly with 1-click Add Digest buttons (no hardcoded profile tab!)
    expect(html).toContain("Choose Your Curated Digests");
    expect(html).toContain("Optional Starter Digest Presets (3)");
    expect(html).toContain("AI &amp; Machine Learning");
    expect(html).toContain("World News &amp; Geopolitics");
    expect(html).toContain("Stock Market &amp; Economy");
    expect(html).toContain("Add Digest");
    expect(html).toContain("Create Custom Digest");

    // Create Custom Digest drawer includes Jev Topic Rule + Schedule cadence selector
    expect(html).toContain("Topic Rule (used by TypeSafe Jev to sort matching posts)");
    expect(html).toContain("Automatic Briefing Schedule");
    expect(html).toContain('<option value="daily">Daily</option>');
    expect(html).toContain('<option value="twice_daily">Twice daily</option>');
    expect(html).toContain('<option value="every_6h">Every 6 hours</option>');

    // Background collection prompt banner shown when auto_refresh_minutes === 0
    expect(html).toContain("Enable background collection (every 30–60 min)");
    expect(html).toContain("Enable (30m)");
  });

  it("renders briefing-first editorial summary with clickable citations and raw Jev-sorted source posts collapsed by default", () => {
    const profile: DigestProfile = {
      id: "prof-world",
      preset_key: "world_news",
      name: "World News & Geopolitics",
      topic_rule: "Major international news and diplomacy",
      digest_rule_hash: "digest_noul_world",
      custom_instructions: "Synthesize major world events.",
      style: "executive",
      window_hours: 24,
      feed_sources: "both",
      exclude_filtered: true,
      max_posts: 45,
      reasoning_effort: "inherit",
      enabled: true,
      schedule_mode: "daily",
      schedule_time: "07:30",
      schedule_second_time: "18:00",
      schedule_timezone: "America/Denver",
      sort_order: 0,
      created_at: "2026-12-24T00:00:00Z",
      updated_at: "2026-12-24T00:00:00Z",
    };

    const briefing: GeneratedAiDigest = {
      id: "dig-world-1",
      profile_id: "prof-world",
      profile_name: "World News & Geopolitics",
      provider: "deepseek",
      model: "deepseek-flash",
      reasoning_effort: "medium",
      trigger_source: "scheduled",
      prompt_summary: "World News · Executive · 24h",
      markdown:
        "## TL;DR\nDiplomats reached a breakthrough trade accord overnight [1].\n\n## Top Stories & Themes\n### Geneva Summit\nDelegates finalized terms across 14 nations [1].",
      post_count: 1,
      collected_count: 312,
      matched_count: 38,
      supporting_tweets: [
        {
          citation_index: 1,
          index: 1,
          id: "tw_geneva_1",
          author: { name: "Global Desk", handle: "globaldesk" },
          author_name: "Global Desk",
          author_handle: "globaldesk",
          text: "RAW_SOURCE_TWEET_BODY_HIDDEN_WHEN_COLLAPSED",
          url: "https://x.com/globaldesk/status/tw_geneva_1",
          created_at_iso: "2026-12-25T06:00:00Z",
          topic: "World News & Geopolitics",
          digest_prob: 0.95,
          signal_score: 2.9,
          signal: 2.9,
          likes: 4100,
          retweets: 820,
          views: 150000,
        },
      ],
      created_at: "2026-12-25T14:30:00Z",
    };

    const html = renderToStaticMarkup(
      <DigestPage
        user={sampleUser}
        allowBackgroundRefresh={true}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
        onGoToSettings={noop}
        initialProfiles={[profile]}
        initialPresets={samplePresets}
        initialHistory={[briefing]}
        initialLlmInfo={configuredLlm}
      />
    );

    // Centerpiece editorial briefing rendered prominently with counts, provider/model, scheduled & schedule badges
    expect(html).toContain("Diplomats reached a breakthrough trade accord overnight");
    expect(html).toContain("38 matched");
    expect(html).toContain("out of 312 collected");
    expect(html).toContain("DeepSeek");
    expect(html).toContain("deepseek-flash");
    expect(html).toContain("Scheduled");
    expect(html).toContain("Daily · 7:30 AM");
    expect(html).toContain("Auto-collecting");
    expect(html).toContain("every 30 min");

    // Inline citation pill points directly to tw_geneva_1 with hover tooltip
    expect(html).toContain('data-citation-index="1"');
    expect(html).toContain('data-tweet-id="tw_geneva_1"');

    // Source posts drawer exists at bottom and is strictly COLLAPSED by default!
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("View 1 Jev-sorted source posts");
    // The raw source tweet card list is NOT dumped open on the page (only appears inside citation tooltip attribute)
    expect(html).not.toContain(">RAW_SOURCE_TWEET_BODY_HIDDEN_WHEN_COLLAPSED</p>");
  });

  it("renders Generate Your First Briefing CTA when AI key is configured and no briefing exists yet", () => {
    const profile: DigestProfile = {
      id: "prof-mkt",
      preset_key: "markets_investing",
      name: "Stock Market & Economy",
      topic_rule: "Stock market and macro",
      digest_rule_hash: "digest_noul_mkt",
      custom_instructions: "Synthesize markets.",
      style: "executive",
      window_hours: 24,
      feed_sources: "both",
      exclude_filtered: true,
      max_posts: 45,
      reasoning_effort: "inherit",
      enabled: true,
      schedule_mode: "manual",
      sort_order: 0,
      created_at: "2026-12-24T00:00:00Z",
      updated_at: "2026-12-24T00:00:00Z",
    };
    const postsSummary: DigestProfilePostsResponse = {
      generated_at: "2026-12-25T10:00:00Z",
      profile_id: "prof-mkt",
      profile_name: "Stock Market & Economy",
      window_hours: 24,
      feeds: ["for-you", "following"],
      stats: {
        collected_count: 210,
        matched_count: 24,
        excluded_by_filters: 18,
        unscored_count: 0,
        using_unscored_fallback: false,
      },
      themes: [],
      posts: [],
    };

    const html = renderToStaticMarkup(
      <DigestPage
        user={sampleUser}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
        onGoToSettings={noop}
        initialProfiles={[profile]}
        initialPresets={samplePresets}
        initialHistory={[]}
        initialLlmInfo={configuredLlm}
        initialProfilePosts={postsSummary}
      />
    );

    expect(html).toContain("Generate Your First Briefing");
    expect(html).toContain("24 Jev-matched posts");
    expect(html).toContain("210");
  });

  it("calls GET /api/digest/presets, POST /api/digest/presets/{key}, and GET /api/digest/profiles/{id}/posts cleanly", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ presets: samplePresets }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            profile: { id: "p_world", name: "World News & Geopolitics", preset_key: "world_news" },
            profiles: [{ id: "p_world", name: "World News & Geopolitics", preset_key: "world_news" }],
            backfill_job: null,
            already_existed: false,
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            profile_id: "p_world",
            profile_name: "World News & Geopolitics",
            stats: { collected_count: 50, matched_count: 8, excluded_by_filters: 4, unscored_count: 0, using_unscored_fallback: false },
            themes: [],
            posts: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    const presetsRes = await api.listDigestPresets();
    expect(presetsRes.presets).toHaveLength(3);
    expect(mockFetch.mock.calls[0][0]).toBe("/api/digest/presets");

    const added = await api.addDigestPreset("world_news", { schedule_timezone: "America/Denver" });
    expect(added.profile.id).toBe("p_world");
    expect(mockFetch.mock.calls[1][0]).toBe("/api/digest/presets/world_news");
    expect(mockFetch.mock.calls[1][1].method).toBe("POST");

    const posts = await api.getDigestProfilePosts("p_world", 40);
    expect(posts.stats.matched_count).toBe(8);
    expect(mockFetch.mock.calls[2][0]).toBe("/api/digest/profiles/p_world/posts?limit=40");
  });
});
