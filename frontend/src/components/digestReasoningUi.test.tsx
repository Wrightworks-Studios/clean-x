import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DigestPage } from "../pages/DigestPage";
import { SettingsPage } from "../pages/SettingsPage";
import type {
  DigestLLMSettingsInfo,
  DigestProfile,
  GeneratedAiDigest,
  UserPublic,
} from "../types";

const sampleAdminUser: UserPublic = {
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
  has_personal_digest_llm_key: true,
  digest_llm_provider: "deepseek",
  digest_llm_model: "deepseek-flash",
  digest_llm_base_url: "https://api.deepseek.com/v1",
  digest_llm_reasoning_effort: "high",
  filter_promoted: true,
  excluded_langs: [],
  muted_handles: [],
  muted_keywords: [],
  auto_refresh_minutes: 0,
  filter_comments: true,
  infinite_scroll: true,
  theme: "lights-out",
  default_peek_mode: "clean",
  created_at: "2026-12-24T00:00:00Z",
};

const noop = () => {};
const noopInstall = async () => false;

describe("DeepSeek provider and Reasoning Level UI controls", () => {
  it("renders DeepSeek provider option, model hint, and Reasoning Level dropdown in personal AI & Jev settings", () => {
    const html = renderToStaticMarkup(
      <SettingsPage
        user={sampleAdminUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={noopInstall}
        initialTab="jev"
      />
    );

    expect(html).toContain('<option value="deepseek" selected="">DeepSeek</option>');
    expect(html).toContain("deepseek-flash");
    expect(html).toContain("deepseek-v4-pro");
    expect(html).toContain("deepseek-chat");
    expect(html).toContain("Reasoning Level");
    expect(html).toContain('<option value="default">Auto (Model default)</option>');
    expect(html).toContain('<option value="none">Off (None)</option>');
    expect(html).toContain('<option value="low">Low</option>');
    expect(html).toContain('<option value="medium">Medium</option>');
    expect(html).toContain('<option value="high" selected="">High</option>');
    expect(html).toContain('<option value="max">Max</option>');
  });

  it("renders DeepSeek provider option and Household Reasoning Level dropdown in Household Admin settings", () => {
    const html = renderToStaticMarkup(
      <SettingsPage
        user={sampleAdminUser}
        allowLocalBrowserCookies={false}
        onUserUpdated={noop}
        canPromptInstall={false}
        isStandalone={false}
        isIos={false}
        onInstallApp={noopInstall}
        initialTab="admin"
      />
    );

    expect(html).toContain("Shared Household AI Digest LLM");
    expect(html).toContain('<option value="deepseek">DeepSeek</option>');
    expect(html).toContain("Reasoning Level (Household Default)");
    expect(html).toContain('<option value="default" selected="">Auto (Model default)</option>');
    expect(html).toContain('<option value="none">Off (None)</option>');
    expect(html).toContain('<option value="low">Low</option>');
    expect(html).toContain('<option value="medium">Medium</option>');
    expect(html).toContain('<option value="high">High</option>');
    expect(html).toContain('<option value="max">Max</option>');
  });

  it("renders Reasoning Level dropdown in Digest Profile editor and resolved model/reasoning badges in run metadata & history", () => {
    const sampleProfiles: DigestProfile[] = [
      {
        id: "prof-1",
        name: "Deep Weekly",
        custom_instructions: "Synthesize major AI model developments.",
        style: "detailed",
        window_hours: 168,
        feed_sources: "both",
        exclude_filtered: true,
        max_posts: 45,
        reasoning_effort: "max",
        sort_order: 0,
        created_at: "2026-12-24T00:00:00Z",
        updated_at: "2026-12-24T00:00:00Z",
      },
    ];
    const sampleLlm: DigestLLMSettingsInfo = {
      configured: true,
      has_household_key: true,
      has_personal_key: false,
      effective_provider: "deepseek",
      effective_model: "deepseek-v4-pro",
      effective_base_url: "https://api.deepseek.com/v1",
      effective_reasoning_effort: "medium",
      household_provider: "deepseek",
      household_model: "deepseek-v4-pro",
      household_base_url: "https://api.deepseek.com/v1",
      household_reasoning_effort: "medium",
      personal_provider: null,
      personal_model: null,
      personal_base_url: null,
      personal_reasoning_effort: "default",
    };
    const sampleHistory: GeneratedAiDigest[] = [
      {
        id: "dig-1",
        profile_id: "prof-1",
        profile_name: "Deep Weekly",
        provider: "deepseek",
        model: "deepseek-v4-pro",
        reasoning_effort: "max",
        prompt_summary: "Deep Weekly · Detailed · 168h",
        markdown: "## Weekly Briefing\n- Major release [1].",
        post_count: 18,
        supporting_tweets: [],
        created_at: "2026-12-24T22:00:00Z",
      },
    ];

    const html = renderToStaticMarkup(
      <DigestPage
        onOpenThread={noop}
        onOpenAuthor={noop}
        onOpenSearch={noop}
        onOpenImage={noop}
        onGoToSettings={noop}
        initialProfiles={sampleProfiles}
        initialHistory={sampleHistory}
        initialLlmInfo={sampleLlm}
        initialDrawerMode="edit"
      />
    );

    // Profile editor Reasoning Level dropdown with inherit + all 6 explicit options
    expect(html).toContain("Reasoning Level");
    expect(html).toContain('<option value="inherit">Use account default (Medium)</option>');
    expect(html).toContain('<option value="default">Auto (Model default)</option>');
    expect(html).toContain('<option value="none">Off (None)</option>');
    expect(html).toContain('<option value="low">Low</option>');
    expect(html).toContain('<option value="medium">Medium</option>');
    expect(html).toContain('<option value="high">High</option>');
    expect(html).toContain('<option value="max" selected="">Max</option>');

    // Digest run metadata & history badges display resolved provider, model, and reasoning level
    expect(html).toContain("deepseek · deepseek-v4-pro");
    expect(html).toContain("Reasoning: Max");
    expect(html).toContain("deepseek-v4-pro · Max (18 posts)");
  });
});
