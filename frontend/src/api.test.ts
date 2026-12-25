import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";

describe("apiFetch and Jev settings requests", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("sends PATCH /api/settings and PUT /api/admin/jev with credentials and JSON content-type", async () => {
    const mockFetch = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          user: { id: "u1", username: "alex" },
          jev: {
            configured: true,
            has_household_key: false,
            has_personal_key: true,
            effective_model: "jev-latest",
            household_model: "jev-latest",
            personal_model: null,
          },
          usage: { api_calls: 0 },
          household_usage_summary: { api_calls: 0 },
          allow_local_browser_cookies: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    const res = await api.updateSettings({
      typesafe_api_key: "ts_unit_test",
      typesafe_model: "jev-latest",
      auto_refresh_minutes: 0,
    });
    expect(res.jev.configured).toBe(true);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe("/api/settings");
    expect(init.method).toBe("PATCH");
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual({
      typesafe_api_key: "ts_unit_test",
      typesafe_model: "jev-latest",
      auto_refresh_minutes: 0,
    });

    mockFetch.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          has_db_api_key: true,
          has_env_api_key: false,
          jev_configured: true,
          typesafe_model: "jev-1.16.0",
          refresh_cooldown_seconds: 30,
          household_usage: { api_calls: 0 },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    const adminRes = await api.adminUpdateJev({
      typesafe_api_key: "ts_shared_test",
      typesafe_model: "jev-1.16.0",
      refresh_cooldown_seconds: 30,
    });
    expect(adminRes.jev_configured).toBe(true);
    const [adminUrl, adminInit] = mockFetch.mock.calls[1];
    expect(adminUrl).toBe("/api/admin/jev");
    expect(adminInit.method).toBe("PUT");
    expect(adminInit.credentials).toBe("include");
  });

  it("wraps network errors in ApiError with an actionable message", async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) as unknown as typeof fetch;

    await expect(api.updateSettings({ typesafe_api_key: "ts_key" })).rejects.toThrow(ApiError);
    await expect(api.updateSettings({ typesafe_api_key: "ts_key" })).rejects.toThrow(
      /Cannot reach Clean-X server.*Failed to fetch/
    );
  });

  it("surfaces both JSON detail and plain-text HTTP error bodies without body-already-read failure", async () => {
    globalThis.fetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Admin privileges required" }), {
          status: 403,
          headers: { "Content-Type": "application/json" },
        })
      )
      .mockResolvedValueOnce(
        new Response("Bad Gateway: upstream unavailable", {
          status: 502,
          headers: { "Content-Type": "text/plain" },
        })
      ) as unknown as typeof fetch;

    await expect(api.adminUpdateJev({ typesafe_model: "jev-latest" })).rejects.toThrow("Admin privileges required");
    await expect(api.updateSettings({ typesafe_model: "jev-latest" })).rejects.toThrow(
      "Bad Gateway: upstream unavailable"
    );
  });

  it("sends AI Digest settings, generate, history, and admin LLM config requests cleanly", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            settings: {
              custom_instructions: "Focus on AI",
              style: "brief",
              window_hours: 24,
              feed_sources: "both",
              exclude_filtered: true,
              max_posts: 40,
              updated_at: "2026-12-24T20:00:00Z",
            },
            default_instructions: "Default",
            llm: { configured: true },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            digest: {
              id: "d1",
              provider: "openai",
              model: "gpt-4o-mini",
              prompt_summary: "Brief",
              markdown: "## Summary",
              post_count: 10,
              supporting_tweets: [],
              created_at: "2026-12-24T20:00:00Z",
            },
            llm: { configured: true },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            has_db_api_key: true,
            has_env_api_key: false,
            configured: true,
            provider: "anthropic",
            model: "claude-3-5-haiku-latest",
            base_url: "https://api.anthropic.com",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    const prefRes = await api.updateDigestSettings({ style: "brief", max_posts: 40 });
    expect(prefRes.settings.style).toBe("brief");
    expect(mockFetch.mock.calls[0][0]).toBe("/api/digest/settings");
    expect(mockFetch.mock.calls[0][1].method).toBe("PUT");

    const genRes = await api.generateAiDigest({ style: "brief" });
    expect(genRes.digest.id).toBe("d1");
    expect(mockFetch.mock.calls[1][0]).toBe("/api/digest/generate");
    expect(mockFetch.mock.calls[1][1].method).toBe("POST");

    const adminLlm = await api.adminUpdateDigestLLM({ provider: "anthropic", api_key: "sk-ant" });
    expect(adminLlm.configured).toBe(true);
    expect(mockFetch.mock.calls[2][0]).toBe("/api/admin/digest-llm");
    expect(mockFetch.mock.calls[2][1].method).toBe("PUT");
  });

  it("supports multi-profile Digest CRUD and profile-scoped history/generation calls", async () => {
    const sampleProfile = {
      id: "prof_2",
      name: "Homelab & Dev Tools",
      custom_instructions: "Focus on homelab & Docker.",
      style: "brief",
      window_hours: 48,
      feed_sources: "both",
      exclude_filtered: true,
      max_posts: 30,
      sort_order: 1,
      created_at: "2026-12-24T20:00:00Z",
      updated_at: "2026-12-24T20:00:00Z",
    };

    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ profile: sampleProfile, profiles: [sampleProfile] }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ profile: { ...sampleProfile, name: "Homelab Weekly" }, profiles: [sampleProfile] }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ digests: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true, profiles: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    const created = await api.createDigestProfile({ name: "Homelab & Dev Tools", style: "brief" });
    expect(created.profile.id).toBe("prof_2");
    expect(mockFetch.mock.calls[0][0]).toBe("/api/digest/profiles");
    expect(mockFetch.mock.calls[0][1].method).toBe("POST");

    const updated = await api.updateDigestProfile("prof_2", { name: "Homelab Weekly" });
    expect(updated.profile.name).toBe("Homelab Weekly");
    expect(mockFetch.mock.calls[1][0]).toBe("/api/digest/profiles/prof_2");
    expect(mockFetch.mock.calls[1][1].method).toBe("PATCH");

    await api.getAiDigestHistory("prof_2", 15);
    expect(mockFetch.mock.calls[2][0]).toBe("/api/digest/history?limit=15&profile_id=prof_2");

    const deleted = await api.deleteDigestProfile("prof_2");
    expect(deleted.ok).toBe(true);
    expect(mockFetch.mock.calls[3][0]).toBe("/api/digest/profiles/prof_2");
    expect(mockFetch.mock.calls[3][1].method).toBe("DELETE");
  });

  it("sends POST /api/filters/quick without threshold sliders so backend applies standardized 0.65 default", async () => {
    const mockFetch = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          filter: { id: "f1", name: "Superhero posts", threshold: 0.65, enabled: true, include_media: false },
          backfill_job: null,
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      )
    );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    const res = await api.quickCreateFilter("hide superhero posts");
    expect(res.filter.threshold).toBe(0.65);
    expect(mockFetch.mock.calls[0][0]).toBe("/api/filters/quick");
    expect(mockFetch.mock.calls[0][1].method).toBe("POST");
    expect(JSON.parse(mockFetch.mock.calls[0][1].body as string)).toEqual({
      text: "hide superhero posts",
      include_media: false,
    });
  });

  it("sends DeepSeek provider and reasoning_effort across admin LLM, user settings, and Digest profiles", async () => {
    const mockFetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            has_db_api_key: true,
            has_env_api_key: false,
            configured: true,
            provider: "deepseek",
            model: "deepseek-flash",
            base_url: "https://api.deepseek.com/v1",
            reasoning_effort: "high",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            profile: {
              id: "prof_ds",
              name: "Deep Weekly",
              custom_instructions: "Deep synthesis.",
              style: "detailed",
              window_hours: 168,
              feed_sources: "both",
              exclude_filtered: true,
              max_posts: 45,
              reasoning_effort: "max",
              sort_order: 1,
              created_at: "2026-12-24T20:00:00Z",
              updated_at: "2026-12-24T20:00:00Z",
            },
            profiles: [],
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        )
      );
    globalThis.fetch = mockFetch as unknown as typeof fetch;

    const adminRes = await api.adminUpdateDigestLLM({
      provider: "deepseek",
      api_key: "sk-ds",
      model: "deepseek-flash",
      reasoning_effort: "high",
    });
    expect(adminRes.provider).toBe("deepseek");
    expect(adminRes.reasoning_effort).toBe("high");
    expect(JSON.parse(mockFetch.mock.calls[0][1].body as string)).toEqual({
      provider: "deepseek",
      api_key: "sk-ds",
      model: "deepseek-flash",
      reasoning_effort: "high",
    });

    const profRes = await api.createDigestProfile({
      name: "Deep Weekly",
      style: "detailed",
      reasoning_effort: "max",
    });
    expect(profRes.profile.reasoning_effort).toBe("max");
    expect(JSON.parse(mockFetch.mock.calls[1][1].body as string)).toEqual({
      name: "Deep Weekly",
      style: "detailed",
      reasoning_effort: "max",
    });
  });
});
