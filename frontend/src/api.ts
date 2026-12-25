import type {
  ApiTokenInfo,
  AuthStatus,
  BackfillJob,
  CuratedTweet,
  DigestLLMSettingsInfo,
  DigestPreset,
  DigestProfile,
  DigestProfilePostsResponse,
  DigestProfileReasoningEffort,
  DigestReasoningEffort,
  DigestResponse,
  DigestScheduleMode,
  FeedMeta,
  FeedType,
  FilterPreset,
  FilterRule,
  GeneratedAiDigest,
  HouseholdUser,
  InviteRecord,
  ThreadReplyScoringInfo,
  TranslateBatchResponse,
  TranslationMap,
  TranslationSettingsInfo,
  UsageStats,
  UserDigestSettings,
  UserProfileData,
  UserPublic,
  XPairStartResponse,
  XStatusResponse,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export interface JevSettingsInfo {
  configured: boolean;
  has_household_key: boolean;
  has_personal_key: boolean;
  effective_model: string;
  household_model: string;
  personal_model: string | null;
}

export interface UserSettingsResponse {
  user: UserPublic;
  jev: JevSettingsInfo;
  digest_llm?: DigestLLMSettingsInfo;
  translation?: TranslationSettingsInfo;
  usage: UsageStats;
  household_usage_summary: UsageStats;
  allow_local_browser_cookies: boolean;
  allow_background_refresh?: boolean;
}

export interface AdminJevSettingsResponse {
  has_db_api_key: boolean;
  has_env_api_key: boolean;
  jev_configured: boolean;
  typesafe_model: string;
  refresh_cooldown_seconds: number;
  household_usage: UsageStats;
}

export interface AdminDigestLLMSettingsResponse {
  has_db_api_key: boolean;
  has_env_api_key: boolean;
  configured: boolean;
  provider: string;
  model: string;
  base_url: string;
  reasoning_effort: DigestReasoningEffort;
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers || {}),
      },
    });
  } catch (err) {
    const detail = err instanceof Error && err.message ? err.message : "Network error";
    throw new ApiError(
      `Cannot reach Clean-X server (${detail}). Make sure the server is running and try again.`,
      0
    );
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    const rawText = await res.text().catch(() => "");
    if (rawText) {
      try {
        const data = JSON.parse(rawText);
        if (typeof data?.detail === "string") msg = data.detail;
        else if (Array.isArray(data?.detail)) {
          msg = data.detail.map((d: { msg?: string }) => d.msg).filter(Boolean).join(", ") || msg;
        }
      } catch {
        msg = rawText.slice(0, 200);
      }
    }
    throw new ApiError(msg, res.status);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // Auth
  getAuthStatus: () => apiFetch<AuthStatus>("/api/auth/status"),
  setupAdmin: (payload: { username: string; password: string; display_name?: string; email?: string }) =>
    apiFetch<{ user: UserPublic }>("/api/auth/setup", { method: "POST", body: JSON.stringify(payload) }),
  login: (payload: { username: string; password: string }) =>
    apiFetch<{ user: UserPublic }>("/api/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  registerInvite: (payload: {
    invite_code: string;
    username: string;
    password: string;
    display_name?: string;
    email?: string;
  }) => apiFetch<{ user: UserPublic }>("/api/auth/register", { method: "POST", body: JSON.stringify(payload) }),
  validateInvite: (code: string) =>
    apiFetch<{ valid: boolean; role: string; expires_at: string }>(`/api/auth/invite/${encodeURIComponent(code)}`),
  logout: () => apiFetch<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
  changePassword: (payload: { current_password?: string; new_password: string }) =>
    apiFetch<{ ok: boolean }>("/api/auth/password", { method: "POST", body: JSON.stringify(payload) }),

  // Personal API tokens
  listTokens: () => apiFetch<{ tokens: ApiTokenInfo[] }>("/api/auth/tokens"),
  createToken: (name: string) =>
    apiFetch<{ token_info: ApiTokenInfo; token: string }>("/api/auth/tokens", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  revokeToken: (id: string) => apiFetch<{ ok: boolean }>(`/api/auth/tokens/${id}`, { method: "DELETE" }),

  // Twitter / X
  getXStatus: () => apiFetch<XStatusResponse>("/api/twitter/status"),
  startXPairing: () => apiFetch<XPairStartResponse>("/api/twitter/pair/start", { method: "POST" }),
  saveXCredentials: (payload: {
    auth_token?: string;
    ct0?: string;
    cookie_string?: string;
    raw_input?: string;
    use_local_browser?: boolean;
    local_browser?: string;
  }) => apiFetch<{ ok: boolean; user: UserPublic }>("/api/twitter/credentials", { method: "PUT", body: JSON.stringify(payload) }),
  deleteXCredentials: () => apiFetch<{ ok: boolean; user: UserPublic }>("/api/twitter/credentials", { method: "DELETE" }),
  testXConnection: () =>
    apiFetch<{ status: { authenticated: boolean; screenName: string; name: string; followers: number }; user: UserPublic }>(
      "/api/twitter/test",
      { method: "POST" }
    ),
  getFeed: (feedType: FeedType) =>
    apiFetch<{
      feed_type: FeedType;
      tweets: CuratedTweet[];
      filters: FilterRule[];
      meta: FeedMeta;
      jev_configured: boolean;
      jev_model: string;
      translations?: TranslationMap;
      translate_target_lang?: string;
      translation_configured?: boolean;
    }>(`/api/twitter/feed/${feedType}`),
  refreshFeed: (feedType: FeedType, payload?: { count?: number; cursor?: string | null; force?: boolean }) =>
    apiFetch<{
      feed_type: FeedType;
      fetched_count: number;
      next_cursor: string | null;
      tweets: CuratedTweet[];
      filters: FilterRule[];
      meta: FeedMeta;
      scoring: {
        jev_configured: boolean;
        scored_via_api: number;
        cache_hits: number;
        skipped_local: number;
        failed: number;
        input_tokens: number;
        resolved_model: string | null;
      };
      translations?: TranslationMap;
      translate_target_lang?: string;
      translation_configured?: boolean;
    }>(`/api/twitter/feed/${feedType}/refresh`, {
      method: "POST",
      body: JSON.stringify(payload || {}),
    }),
  getThread: (tweetId: string, cursor?: string, force = false) => {
    const qs = new URLSearchParams();
    if (cursor) qs.set("cursor", cursor);
    if (force) qs.set("force", "true");
    const query = qs.toString();
    return apiFetch<{
      tweet_id: string;
      focal_tweet_id: string;
      tweets: CuratedTweet[];
      filters: FilterRule[];
      next_cursor: string | null;
      filter_comments: boolean;
      reply_scoring: ThreadReplyScoringInfo;
      cached?: boolean;
      cached_at?: string | null;
      translations?: TranslationMap;
      translate_target_lang?: string;
      translation_configured?: boolean;
    }>(`/api/twitter/tweet/${encodeURIComponent(tweetId)}${query ? `?${query}` : ""}`);
  },
  scoreThreadReplies: (tweetId: string, tweetIds: string[]) =>
    apiFetch<{
      tweet_id: string;
      tweets: CuratedTweet[];
      reply_scoring: ThreadReplyScoringInfo;
    }>(`/api/twitter/tweet/${encodeURIComponent(tweetId)}/score-replies`, {
      method: "POST",
      body: JSON.stringify({ tweet_ids: tweetIds }),
    }),
  getAuthorProfile: (handle: string, cursor?: string, force = false) => {
    const qs = new URLSearchParams();
    if (cursor) qs.set("cursor", cursor);
    if (force) qs.set("force", "true");
    const query = qs.toString();
    return apiFetch<{
      profile: UserProfileData | null;
      tweets: CuratedTweet[];
      filters?: FilterRule[];
      next_cursor: string | null;
      cached?: boolean;
      cached_at?: string | null;
      translations?: TranslationMap;
      translate_target_lang?: string;
      translation_configured?: boolean;
    }>(
      `/api/twitter/user/${encodeURIComponent(handle.replace(/^@/, ""))}${query ? `?${query}` : ""}`
    );
  },
  searchTweets: (q: string, type = "top", score = true) =>
    apiFetch<{
      query: string;
      type: string;
      tweets: CuratedTweet[];
      filters: FilterRule[];
      translations?: TranslationMap;
      translate_target_lang?: string;
      translation_configured?: boolean;
    }>(
      `/api/twitter/search?q=${encodeURIComponent(q)}&type=${encodeURIComponent(type)}&score=${score}`
    ),

  // Translation
  translateBatch: (payload: {
    tweet_ids: string[];
    target_lang?: string;
    force_single?: boolean;
  }) =>
    apiFetch<TranslateBatchResponse>("/api/translate/batch", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Filters
  listFilters: () =>
    apiFetch<{ filters: FilterRule[]; presets: FilterPreset[]; jobs: BackfillJob[] }>("/api/filters"),
  createFilter: (payload: {
    name: string;
    prompt: string;
    examples?: string[];
    exclusions?: string[];
    threshold?: number;
    color?: string;
    enabled?: boolean;
    include_media?: boolean;
  }) => apiFetch<{ filter: FilterRule; backfill_job: BackfillJob | null }>("/api/filters", { method: "POST", body: JSON.stringify(payload) }),
  quickCreateFilter: (text: string, include_media = false) =>
    apiFetch<{ filter: FilterRule; backfill_job: BackfillJob | null }>("/api/filters/quick", {
      method: "POST",
      body: JSON.stringify({ text, include_media }),
    }),
  addPresetFilter: (presetKey: string) =>
    apiFetch<{ filter: FilterRule; backfill_job: BackfillJob | null; already_existed: boolean }>(
      `/api/filters/preset/${encodeURIComponent(presetKey)}`,
      { method: "POST" }
    ),
  updateFilter: (
    id: string,
    payload: Partial<{
      name: string;
      prompt: string;
      examples: string[];
      exclusions: string[];
      threshold: number;
      color: string;
      enabled: boolean;
      include_media: boolean;
    }>
  ) => apiFetch<{ filter: FilterRule; backfill_job: BackfillJob | null }>(`/api/filters/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteFilter: (id: string) => apiFetch<{ ok: boolean }>(`/api/filters/${id}`, { method: "DELETE" }),
  rescoreCached: () =>
    apiFetch<{
      total_tweets: number;
      jev_configured: boolean;
      scored_via_api: number;
      cache_hits: number;
      resolved_model: string | null;
    }>("/api/filters/rescore", { method: "POST" }),

  // Digest
  getDigest: (params?: { hours?: number; min_signal?: number; profile_id?: string }) => {
    const qs = new URLSearchParams();
    if (params?.hours) qs.set("hours", String(params.hours));
    if (params?.min_signal !== undefined) qs.set("min_signal", String(params.min_signal));
    if (params?.profile_id) qs.set("profile_id", params.profile_id);
    const q = qs.toString();
    return apiFetch<DigestResponse>(`/api/digest${q ? `?${q}` : ""}`);
  },
  scoreDigest: (profileId?: string) =>
    apiFetch<{ scored_via_api: number; cache_hits: number; total_tweets?: number }>(
      `/api/digest/score${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`,
      { method: "POST" }
    ),
  listDigestPresets: () =>
    apiFetch<{ presets: DigestPreset[] }>("/api/digest/presets"),
  addDigestPreset: (
    presetKey: string,
    payload?: {
      schedule_mode?: DigestScheduleMode;
      schedule_time?: string;
      schedule_second_time?: string;
      schedule_timezone?: string;
    }
  ) =>
    apiFetch<{
      profile: DigestProfile;
      profiles: DigestProfile[];
      backfill_job: BackfillJob | null;
      already_existed: boolean;
    }>(`/api/digest/presets/${encodeURIComponent(presetKey)}`, {
      method: "POST",
      body: JSON.stringify(payload || {}),
    }),
  listDigestProfiles: () =>
    apiFetch<{
      profiles: DigestProfile[];
      presets?: DigestPreset[];
      default_instructions: string;
      llm: DigestLLMSettingsInfo;
      allow_background_refresh?: boolean;
      allow_scheduled_digests?: boolean;
    }>("/api/digest/profiles"),
  createDigestProfile: (payload: {
    name: string;
    topic_rule?: string;
    custom_instructions?: string;
    style?: DigestProfile["style"];
    window_hours?: number;
    feed_sources?: DigestProfile["feed_sources"];
    exclude_filtered?: boolean;
    max_posts?: number;
    reasoning_effort?: DigestProfileReasoningEffort;
    enabled?: boolean;
    schedule_mode?: DigestScheduleMode;
    schedule_time?: string;
    schedule_second_time?: string;
    schedule_timezone?: string;
    preset_key?: string | null;
  }) =>
    apiFetch<{
      profile: DigestProfile;
      profiles: DigestProfile[];
      backfill_job?: BackfillJob | null;
    }>("/api/digest/profiles", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateDigestProfile: (
    profileId: string,
    payload: Partial<{
      name: string;
      topic_rule: string;
      custom_instructions: string;
      style: DigestProfile["style"];
      window_hours: number;
      feed_sources: DigestProfile["feed_sources"];
      exclude_filtered: boolean;
      max_posts: number;
      reasoning_effort: DigestProfileReasoningEffort;
      enabled: boolean;
      schedule_mode: DigestScheduleMode;
      schedule_time: string;
      schedule_second_time: string;
      schedule_timezone: string;
      sort_order: number;
    }>
  ) =>
    apiFetch<{
      profile: DigestProfile;
      profiles: DigestProfile[];
      backfill_job?: BackfillJob | null;
    }>(
      `/api/digest/profiles/${encodeURIComponent(profileId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),
  deleteDigestProfile: (profileId: string) =>
    apiFetch<{ ok: boolean; profiles: DigestProfile[] }>(
      `/api/digest/profiles/${encodeURIComponent(profileId)}`,
      { method: "DELETE" }
    ),
  getDigestProfilePosts: (profileId: string, limit = 60) =>
    apiFetch<DigestProfilePostsResponse>(
      `/api/digest/profiles/${encodeURIComponent(profileId)}/posts?limit=${limit}`
    ),
  getDigestSettings: () =>
    apiFetch<{
      settings: UserDigestSettings;
      profiles: DigestProfile[];
      presets?: DigestPreset[];
      default_instructions: string;
      llm: DigestLLMSettingsInfo;
    }>("/api/digest/settings"),
  updateDigestSettings: (payload: Partial<UserDigestSettings>) =>
    apiFetch<{
      settings: UserDigestSettings;
      profiles: DigestProfile[];
      default_instructions: string;
      llm: DigestLLMSettingsInfo;
    }>("/api/digest/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getLatestAiDigest: (profileId?: string) =>
    apiFetch<{
      digest: GeneratedAiDigest | null;
      profile: DigestProfile | null;
      profiles: DigestProfile[];
      settings: UserDigestSettings;
      llm: DigestLLMSettingsInfo;
    }>(`/api/digest/latest${profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ""}`),
  getAiDigestHistory: (profileId?: string, limit = 20) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (profileId) qs.set("profile_id", profileId);
    return apiFetch<{ digests: GeneratedAiDigest[] }>(`/api/digest/history?${qs.toString()}`);
  },
  generateAiDigest: (
    payload?: Partial<UserDigestSettings> & { profile_id?: string }
  ) =>
    apiFetch<{ digest: GeneratedAiDigest; llm: DigestLLMSettingsInfo }>("/api/digest/generate", {
      method: "POST",
      body: JSON.stringify(payload || {}),
    }),
  deleteAiDigest: (id: string) =>
    apiFetch<{ ok: boolean }>(`/api/digest/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // Settings
  getSettings: () => apiFetch<UserSettingsResponse>("/api/settings"),
  updateSettings: (payload: Record<string, unknown>) =>
    apiFetch<UserSettingsResponse>("/api/settings", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  // Admin
  adminListUsers: () => apiFetch<{ users: HouseholdUser[] }>("/api/admin/users"),
  adminCreateUser: (payload: { username: string; password: string; display_name?: string; email?: string; role: "admin" | "member" }) =>
    apiFetch<{ user: UserPublic }>("/api/admin/users", { method: "POST", body: JSON.stringify(payload) }),
  adminUpdateUser: (id: string, payload: { is_active?: boolean; role?: "admin" | "member"; display_name?: string }) =>
    apiFetch<{ user: UserPublic }>(`/api/admin/users/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  adminListInvites: () => apiFetch<{ invites: InviteRecord[] }>("/api/admin/invites"),
  adminCreateInvite: (role: "admin" | "member" = "member", expires_hours = 72) =>
    apiFetch<{ invite: InviteRecord }>("/api/admin/invites", {
      method: "POST",
      body: JSON.stringify({ role, expires_hours }),
    }),
  adminDeleteInvite: (id: string) => apiFetch<{ ok: boolean }>(`/api/admin/invites/${id}`, { method: "DELETE" }),
  adminGetJev: () => apiFetch<AdminJevSettingsResponse>("/api/admin/jev"),
  adminUpdateJev: (payload: {
    typesafe_api_key?: string;
    clear_typesafe_api_key?: boolean;
    typesafe_model?: string;
    refresh_cooldown_seconds?: number;
  }) => apiFetch<AdminJevSettingsResponse>("/api/admin/jev", { method: "PUT", body: JSON.stringify(payload) }),
  adminGetDigestLLM: () => apiFetch<AdminDigestLLMSettingsResponse>("/api/admin/digest-llm"),
  adminUpdateDigestLLM: (payload: {
    provider?: string;
    api_key?: string;
    clear_api_key?: boolean;
    model?: string;
    base_url?: string;
    reasoning_effort?: DigestReasoningEffort;
  }) =>
    apiFetch<AdminDigestLLMSettingsResponse>("/api/admin/digest-llm", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
};
