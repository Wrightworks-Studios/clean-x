export type ThemeMode = "lights-out" | "dim" | "light";
export type PeekMode = "clean" | "peek" | "only";
export type FeedType = "for-you" | "following" | "bookmarks";
export type NavSection = "home" | "digest" | "bookmarks" | "search" | "filters" | "settings";
export type TranslateTargetLang =
  | "en"
  | "es"
  | "fr"
  | "de"
  | "ja"
  | "ko"
  | "zh"
  | "pt"
  | "it"
  | "ru"
  | "ar"
  | "hi";

export interface TweetTranslation {
  translated_text: string;
  source_lang: string;
  target_lang: string;
  provider: string;
  model: string;
}

export type TranslationMap = Record<string, TweetTranslation>;

export interface TranslationSettingsInfo {
  auto_translate: boolean;
  target_lang: TranslateTargetLang;
  llm_configured: boolean;
  effective_provider: string | null;
  effective_model: string | null;
  supported_target_langs: TranslateTargetLang[];
}

export interface TranslateBatchResponse {
  translations: TranslationMap;
  cache_hits: number;
  translated_count: number;
  skipped_count: number;
}

export interface UserPublic {
  id: string;
  username: string;
  display_name: string;
  email: string | null;
  role: "admin" | "member";
  is_active: boolean;
  has_oidc: boolean;
  has_password: boolean;
  x_connected: boolean;
  x_screen_name: string | null;
  x_display_name: string | null;
  x_profile_image_url: string | null;
  x_use_local_browser: boolean;
  x_local_browser: string | null;
  x_connected_at: string | null;
  has_personal_typesafe_key: boolean;
  typesafe_model: string | null;
  has_personal_digest_llm_key?: boolean;
  digest_llm_provider?: string | null;
  digest_llm_model?: string | null;
  digest_llm_base_url?: string | null;
  digest_llm_reasoning_effort?: DigestReasoningEffort | null;
  filter_promoted: boolean;
  excluded_langs: string[];
  muted_handles: string[];
  muted_keywords: string[];
  auto_refresh_minutes: number;
  last_active_at?: string | null;
  bg_refresh_last_run_at?: string | null;
  bg_refresh_status?: string | null;
  bg_refresh_note?: string | null;
  bg_refresh_backoff_until?: string | null;
  filter_comments: boolean;
  infinite_scroll: boolean;
  auto_translate?: boolean;
  translate_target_lang?: TranslateTargetLang | string;
  theme: ThemeMode;
  default_peek_mode: PeekMode;
  created_at: string;
}

export interface AuthStatus {
  authenticated: boolean;
  needs_setup: boolean;
  local_auth_enabled: boolean;
  oidc_enabled: boolean;
  oidc_display_name: string;
  trusted_proxy_auth: boolean;
  allow_local_browser_cookies: boolean;
  user: UserPublic | null;
}

export interface TweetAuthor {
  id: string;
  name: string;
  screenName: string;
  profileImageUrl: string;
  verified: boolean;
  followers: number;
  following: number;
}

export interface TweetMetrics {
  likes: number;
  retweets: number;
  replies: number;
  quotes: number;
  views: number;
  bookmarks: number;
}

export interface TweetMedia {
  type: "photo" | "video" | "animated_gif" | string;
  url: string;
  width?: number | null;
  height?: number | null;
  posterUrl?: string | null;
  altText?: string | null;
  durationMs?: number | null;
  adultContent?: boolean;
  graphicViolence?: boolean;
  otherWarning?: boolean;
}

export interface QuotedTweet {
  id: string;
  text: string;
  author: {
    id?: string;
    name: string;
    screenName: string;
    profileImageUrl?: string;
    verified?: boolean;
  };
  possiblySensitive?: boolean;
  media?: TweetMedia[];
  urls?: string[];
  lang?: string;
  createdAt?: string;
  createdAtISO?: string;
  articleTitle?: string | null;
}

export interface TweetScoreBundle {
  filters: Record<string, number>;
  rule_hashes: Record<string, number>;
  digests?: Record<string, number>;
  digest_hashes?: Record<string, number>;
  topic: string | null;
  topic_confidence: number | null;
  topic_probabilities: Record<string, number>;
  signal: number | null;
  signal_normalized: number | null;
  signal_confidence: number | null;
  model: string | null;
}

export interface LocalFilterReason {
  kind: "promoted" | "lang" | "muted_handle" | "muted_keyword" | string;
  label: string;
  color: string;
}

export interface CuratedTweet {
  id: string;
  text: string;
  author: TweetAuthor;
  metrics: TweetMetrics;
  createdAt: string;
  createdAtISO: string;
  media: TweetMedia[];
  urls: string[];
  isRetweet: boolean;
  retweetedBy: string | null;
  lang: string;
  isPromoted: boolean;
  possiblySensitive: boolean;
  conversationId?: string | null;
  inReplyToStatusId?: string | null;
  inReplyToScreenName?: string | null;
  articleTitle?: string | null;
  quotedTweet?: QuotedTweet | null;
  scores: TweetScoreBundle;
  local_reasons: LocalFilterReason[];
  matches?: FilterMatchReason[];
  digest_rank?: number;
  digest_prob?: number | null;
  digest_topic?: string;
  digest_signal?: number | null;
  feed_sources?: string[];
}

export interface FilterRule {
  id: string;
  preset_key: string | null;
  name: string;
  prompt: string;
  examples: string[];
  exclusions: string[];
  threshold: number;
  color: string;
  enabled: boolean;
  include_media: boolean;
  rule_hash: string;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface FilterPreset {
  preset_key: string;
  name: string;
  category: string;
  description: string;
  prompt: string;
  examples: string[];
  exclusions: string[];
  threshold: number;
  color: string;
  include_media?: boolean;
}

export interface FilterMatchReason {
  source: "jev" | "local";
  filterId?: string;
  label: string;
  color: string;
  probability?: number;
  threshold?: number;
  kind?: string;
}

export interface EvaluatedTweet {
  tweet: CuratedTweet;
  filtered: boolean;
  reasons: FilterMatchReason[];
}

export interface FeedMeta {
  next_cursor: string | null;
  last_refresh_at: string | null;
  last_count: number;
  cooldown_remaining: number;
}

export interface BackfillJob {
  job_id: string;
  filter_id: string;
  filter_name: string;
  status: string;
  total: number;
  completed: number;
  scored: number;
  cache_hits: number;
  failed: number;
  model: string;
  started_at: string;
  finished_at: string | null;
}

export interface DigestTheme {
  label: string;
  topic: string;
  author_count: number;
  tweet_count: number;
  authors: string[];
  tweet_ids: string[];
  avg_signal: number;
}

export interface DigestResponse {
  generated_at: string;
  user: string;
  window_hours: number;
  min_signal: number;
  feeds: string[];
  stats: {
    scanned_tweets: number;
    collected_count?: number;
    excluded_by_filters: number;
    unscored_tweets: number;
    digest_items: number;
    counts_by_topic: Record<string, number>;
  };
  themes: DigestTheme[];
  topics: Record<string, CuratedTweet[]>;
  items?: CuratedTweet[];
  translations?: TranslationMap;
  translate_target_lang?: string;
}

export type DigestLLMProvider = "" | "openai" | "deepseek" | "anthropic" | "gemini";
export type DigestReasoningEffort = "default" | "none" | "low" | "medium" | "high" | "max";
export type DigestProfileReasoningEffort = "inherit" | DigestReasoningEffort;
export type DigestStyle = "brief" | "executive" | "detailed";
export type DigestFeedSource = "both" | "for-you" | "following";
export type DigestScheduleMode = "manual" | "every_6h" | "daily" | "twice_daily";

export interface DigestPreset {
  preset_key: string;
  name: string;
  category: string;
  description: string;
  topic_rule: string;
  custom_instructions: string;
  style: DigestStyle;
  window_hours: number;
  feed_sources: DigestFeedSource;
  exclude_filtered: boolean;
  max_posts: number;
  digest_rule_hash: string;
}

export interface DigestProfilePostsResponse {
  generated_at: string;
  profile_id: string;
  profile_name: string;
  window_hours: number;
  feeds: string[];
  stats: {
    collected_count: number;
    matched_count: number;
    excluded_by_filters: number;
    unscored_count: number;
    using_unscored_fallback: boolean;
  };
  themes: DigestTheme[];
  posts: CuratedTweet[];
  translations?: TranslationMap;
  translate_target_lang?: string;
}

export interface DigestLLMSettingsInfo {
  configured: boolean;
  has_household_key: boolean;
  has_personal_key: boolean;
  effective_provider: string | null;
  effective_model: string | null;
  effective_base_url: string | null;
  effective_reasoning_effort?: DigestReasoningEffort;
  household_provider: string | null;
  household_model: string | null;
  household_base_url: string | null;
  household_reasoning_effort?: DigestReasoningEffort;
  personal_provider: string | null;
  personal_model: string | null;
  personal_base_url: string | null;
  personal_reasoning_effort?: DigestReasoningEffort;
}

export interface DigestProfile {
  id: string;
  preset_key?: string | null;
  name: string;
  topic_rule?: string;
  digest_rule_hash?: string;
  custom_instructions: string;
  style: DigestStyle;
  window_hours: number;
  feed_sources: DigestFeedSource;
  exclude_filtered: boolean;
  max_posts: number;
  reasoning_effort?: DigestProfileReasoningEffort;
  enabled?: boolean;
  schedule_mode?: DigestScheduleMode;
  schedule_time?: string;
  schedule_second_time?: string;
  schedule_timezone?: string;
  last_scheduled_run_at?: string | null;
  last_scheduled_status?: string | null;
  last_scheduled_note?: string | null;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface UserDigestSettings {
  profile_id?: string | null;
  name?: string;
  topic_rule?: string;
  custom_instructions: string;
  style: DigestStyle;
  window_hours: number;
  feed_sources: DigestFeedSource;
  exclude_filtered: boolean;
  max_posts: number;
  reasoning_effort?: DigestProfileReasoningEffort;
  updated_at: string | null;
}

export interface SupportingTweetRef {
  citation_index?: number;
  index: number;
  id: string;
  author?: {
    name: string;
    handle: string;
    profile_image_url?: string;
  };
  author_name: string;
  author_handle: string;
  text: string;
  url?: string;
  created_at_iso: string;
  metrics?: {
    likes: number;
    retweets: number;
    replies?: number;
    bookmarks?: number;
    views: number;
  };
  topic: string | null;
  digest_prob?: number | null;
  signal_score?: number | null;
  signal: number | null;
  likes: number;
  retweets: number;
  views: number;
}

export interface GeneratedAiDigest {
  id: string;
  profile_id: string | null;
  profile_name: string;
  provider: string;
  model: string;
  reasoning_effort?: DigestReasoningEffort;
  trigger_source?: "manual" | "scheduled";
  prompt_summary: string;
  markdown: string;
  post_count: number;
  collected_count?: number;
  matched_count?: number;
  supporting_tweets: SupportingTweetRef[];
  created_at: string;
}

export interface UsageStats {
  api_calls: number;
  input_tokens: number;
  output_tokens: number;
  questions_evaluated: number;
  cache_hits: number;
  cache_hit_rate: number;
  cached_scores_total: number;
  avg_latency_ms: number;
  estimated_cost_usd: number;
  models: Array<{ model: string; calls: number; input_tokens: number }>;
}

export interface UserProfileData {
  id: string;
  name: string;
  screenName: string;
  bio: string;
  location: string;
  url: string;
  followers: number;
  following: number;
  tweets: number;
  likes: number;
  verified: boolean;
  profileImageUrl: string;
  createdAt: string;
}

export interface ApiTokenInfo {
  id: string;
  name: string;
  scope?: "full" | "cookie_sync" | string;
  token_prefix: string;
  created_at: string;
  last_used_at: string | null;
}

export interface XPairStartResponse {
  code: string;
  expires_at: string;
  expires_in_seconds: number;
  server_url: string;
  pair_bundle: string;
}

export interface XStatusResponse {
  connected: boolean;
  x_connected: boolean;
  screen_name: string | null;
  x_screen_name: string | null;
  x_display_name: string | null;
  x_profile_image_url: string | null;
  x_connected_at: string | null;
  x_use_local_browser: boolean;
  x_local_browser: string | null;
}

export interface HouseholdUser extends UserPublic {
  stats: {
    filters_count: number;
    cached_tweets_count: number;
    jev_api_calls: number;
    jev_input_tokens: number;
    jev_cache_hits: number;
  };
}

export interface ThreadReplyScoringInfo {
  enabled: boolean;
  jev_configured: boolean;
  total_replies: number;
  scored_inline: number;
  cache_hits: number;
  pending_async: number;
  deferred_manual?: number;
  deferred_reply_ids?: string[];
  job_id: string | null;
}

export interface ThreadScoreUpdateEntry {
  scores: TweetScoreBundle;
  local_reasons: LocalFilterReason[];
  matches: FilterMatchReason[];
}

export interface ThreadScoreEvent {
  kind: "start" | "update" | "complete";
  tweet_id: string;
  completed?: number;
  total?: number;
  updates?: Record<string, ThreadScoreUpdateEntry>;
  seq: number;
}

export interface ScoresBatchEvent {
  source?: string;
  job_id?: string | null;
  feed_type?: FeedType | string;
  tweet_id?: string;
  completed?: number;
  total?: number;
  scored?: number;
  cache_hits?: number;
  model?: string | null;
  updates: Record<string, ThreadScoreUpdateEntry>;
}

export interface InviteRecord {
  id: string;
  code: string;
  role: "admin" | "member";
  invite_url: string;
  expires_at: string;
  created_at: string;
  used_by?: string | null;
  used_at?: string | null;
}
