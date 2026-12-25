import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PresetDrawer } from "./PresetDrawer";
import { RightSidebar } from "./RightSidebar";
import { TweetCard } from "./TweetCard";
import { FiltersPage } from "../pages/FiltersPage";
import type { EvaluatedTweet, FilterPreset, FilterRule, UserPublic } from "../types";

const sampleUser: UserPublic = {
  id: "u1",
  username: "alex",
  display_name: "Alex",
  email: null,
  role: "admin",
  is_active: true,
  has_oidc: false,
  has_password: true,
  x_connected: true,
  x_screen_name: "alex",
  x_display_name: "Alex",
  x_profile_image_url: null,
  x_use_local_browser: false,
  x_local_browser: null,
  x_connected_at: "2026-12-24T00:00:00Z",
  has_personal_typesafe_key: false,
  typesafe_model: null,
  filter_promoted: true,
  excluded_langs: ["es"],
  muted_handles: [],
  muted_keywords: [],
  auto_refresh_minutes: 0,
  filter_comments: true,
  infinite_scroll: true,
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

const sampleRules: FilterRule[] = [
  {
    id: "f1",
    preset_key: "superhero_mcu",
    name: "Superhero / MCU / DC",
    prompt: "Is this post about Marvel/DC or superhero movies?",
    examples: ["New #AvengersDoomsday teaser"],
    exclusions: [],
    threshold: 0.65,
    color: "#f97316",
    enabled: true,
    include_media: true,
    rule_hash: "hash_f1",
    sort_order: 0,
    created_at: "2026-12-24T00:00:00Z",
    updated_at: "2026-12-24T00:00:00Z",
  },
  {
    id: "f2",
    preset_key: "rage_bait",
    name: "Rage Bait & Outrage",
    prompt: "Is this post rage bait or outrage farming?",
    examples: [],
    exclusions: [],
    threshold: 0.65,
    color: "#ef4444",
    enabled: false,
    include_media: false,
    rule_hash: "hash_f2",
    sort_order: 1,
    created_at: "2026-12-24T00:00:00Z",
    updated_at: "2026-12-24T00:00:00Z",
  },
];

const samplePresets: FilterPreset[] = [
  {
    preset_key: "superhero_mcu",
    name: "Superhero / MCU / DC",
    category: "Topics",
    description: "Marvel, DC, Avengers, Spider-Man, Batman, comic lore.",
    prompt: "Is this post about superhero movies?",
    examples: [],
    exclusions: [],
    threshold: 0.65,
    color: "#f97316",
    include_media: false,
  },
];

const noop = () => {};
const noopAsync = async () => {};

describe("pure On/Off simplified filter UI", () => {
  it("renders RightSidebar filter rows with dot, name, caught count, Vision toggle, and On/Off switch — zero sliders or percentages", () => {
    const html = renderToStaticMarkup(
      <RightSidebar
        filters={sampleRules}
        caughtByFilter={{ f1: 4, f2: 0 }}
        caughtByLang={{ es: 2 }}
        excludedLangs={["es"]}
        infiniteScroll={true}
        filterComments={true}
        digestPreview={null}
        onQuickAddFilter={noopAsync}
        onToggleFilter={noop}
        onToggleFilterMedia={noop}
        onDeleteFilter={noop}
        onToggleLang={noop}
        onToggleInfiniteScroll={noop}
        onToggleFilterComments={noop}
        onOpenPresets={noop}
        onSearchSubmit={noop}
        onOpenDigest={noop}
        onOpenThread={noop}
      />
    );

    expect(html).toContain("Superhero / MCU / DC");
    expect(html).toContain("Rage Bait &amp; Outrage");
    expect(html).toContain('role="switch"');
    expect(html).toContain('aria-label="Toggle Superhero / MCU / DC filter"');
    expect(html).toContain('aria-label="Toggle Jev Vision for Superhero / MCU / DC"');
    expect(html).toContain(">4<");
    expect(html).not.toContain('type="range"');
    expect(html).not.toContain("65%");
    expect(html).not.toContain("70%");
    expect(html).not.toContain("Threshold");
  });

  it("renders FiltersPage with Name, plain-English rule + refinement hint, Vision toggle, On/Off switch, and zero threshold sliders", () => {
    const html = renderToStaticMarkup(
      <FiltersPage
        user={sampleUser}
        filters={sampleRules}
        onRefreshFilters={noopAsync}
        onUpdateUser={noop}
        onToggleFilter={noop}
        onToggleFilterMedia={noop}
        onDeleteFilter={noop}
        onOpenPresets={noop}
      />
    );

    expect(html).toContain("What to filter out (plain-English rule)");
    expect(html).toContain("catches too much or too little");
    expect(html).toContain("Evaluate images &amp; video thumbnails (Jev Vision)");
    expect(html).toContain('role="switch"');
    expect(html).toContain('aria-label="Edit Superhero / MCU / DC"');
    expect(html).not.toContain('type="range"');
    expect(html).not.toContain("Threshold");
    expect(html).not.toContain("65%");
    expect(html).not.toContain("70%");
  });

  it("renders PresetDrawer without default threshold percentage readouts", () => {
    const html = renderToStaticMarkup(
      <PresetDrawer
        open={true}
        presets={samplePresets}
        existingFilters={[]}
        onClose={noop}
        onAddPreset={noopAsync}
      />
    );

    expect(html).toContain("Superhero / MCU / DC");
    expect(html).not.toContain("Default:");
    expect(html).not.toContain("65%");
    expect(html).not.toContain("%");
  });

  it("renders TweetCard filtered peek pills cleanly without raw percentage clutter or threshold popover controls", () => {
    const evaluated: EvaluatedTweet = {
      tweet: {
        id: "t99",
        text: "New Avengers trailer breakdown!",
        author: {
          id: "a1",
          name: "Movie News",
          screenName: "movienews",
          profileImageUrl: "https://pbs.twimg.com/profile_images/movienews.jpg",
          verified: false,
          followers: 100,
          following: 10,
        },
        metrics: { likes: 12, retweets: 3, replies: 1, quotes: 0, views: 200, bookmarks: 0 },
        createdAt: "",
        createdAtISO: "2026-12-24T19:00:00Z",
        media: [],
        urls: [],
        isRetweet: false,
        retweetedBy: null,
        lang: "es",
        isPromoted: false,
        possiblySensitive: false,
        scores: {
          filters: { f1: 0.91 },
          rule_hashes: { hash_f1: 0.91 },
          topic: "other",
          topic_confidence: 0.9,
          topic_probabilities: {},
          signal: 0.5,
          signal_normalized: 0.16,
          signal_confidence: 0.8,
          model: "jev-1.16.0",
        },
        local_reasons: [{ kind: "lang", label: "Lang: es", color: "#06b6d4" }],
      },
      filtered: true,
      reasons: [
        {
          source: "jev",
          filterId: "f1",
          label: "Superhero / MCU / DC",
          color: "#f97316",
          probability: 0.91,
          threshold: 0.65,
        },
        {
          source: "local",
          kind: "lang",
          label: "Lang: es",
          color: "#06b6d4",
        },
      ],
    };

    const html = renderToStaticMarkup(
      <TweetCard
        item={evaluated}
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
      />
    );

    // Crisp pill text has only the filter name / local label — no percentage clutter inside badge text
    expect(html).toContain(">Superhero / MCU / DC</span>");
    expect(html).toContain(">Lang: es</span>");
    // Raw percentage kept only in native hover title tooltip for debugging
    expect(html).toContain('title="Matched filter &quot;Superhero / MCU / DC&quot; (91%)"');
    // External avatar image sets referrerPolicy="no-referrer"
    expect(html).toContain('referrerPolicy="no-referrer"');
    // Zero threshold adjustment popovers or sliders
    expect(html).not.toContain('type="range"');
    expect(html).not.toContain("Stricter");
    expect(html).not.toContain("Looser");
    expect(html).not.toContain("adjust this Jev filter");
  });
});
