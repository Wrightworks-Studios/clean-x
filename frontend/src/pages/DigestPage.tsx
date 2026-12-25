import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  CalendarClock,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  ExternalLink,
  History,
  KeyRound,
  Loader2,
  PauseCircle,
  Pencil,
  Plus,
  Radio,
  RefreshCw,
  Sparkles,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { api, ApiError } from "../api";
import type {
  DigestFeedSource,
  DigestLLMSettingsInfo,
  DigestPreset,
  DigestProfile,
  DigestProfilePostsResponse,
  DigestProfileReasoningEffort,
  DigestScheduleMode,
  DigestStyle,
  GeneratedAiDigest,
  SupportingTweetRef,
  TranslationMap,
  UserPublic,
} from "../types";
import {
  formatReasoningEffortLabel,
  REASONING_LEVEL_OPTIONS,
} from "../utils/digestLlm";
import { formatCompactNumber, formatRelativeTime, tweetUrl } from "../utils/format";
import { decodeHtmlEntities } from "../utils/htmlEntities";
import { useHeadroom } from "../hooks/useHeadroom";
import { SafeMarkdown } from "../components/SafeMarkdown";
import { StandaloneStatusBarScrim } from "../components/StandaloneStatusBarScrim";

interface DigestPageProps {
  user?: UserPublic | null;
  onUserUpdated?: (user: UserPublic) => void;
  allowBackgroundRefresh?: boolean;
  digestRefreshTick?: number;
  onOpenThread: (tweetId: string) => void;
  onOpenAuthor: (handle: string) => void;
  onOpenSearch: (q: string) => void;
  onOpenImage: (images: string[], idx: number) => void;
  onGoToSettings: () => void;
  initialProfiles?: DigestProfile[];
  initialPresets?: DigestPreset[];
  initialHistory?: GeneratedAiDigest[];
  initialLlmInfo?: DigestLLMSettingsInfo | null;
  initialProfilePosts?: DigestProfilePostsResponse | null;
  initialDrawerMode?: "closed" | "edit" | "create";
  translations?: TranslationMap;
  targetLang?: string;
  translatingIds?: Record<string, boolean>;
  translationErrors?: Record<string, string>;
  onMergeTranslations?: (incoming: TranslationMap | undefined, targetLang?: string) => void;
  onTranslateTweet?: (tweetId: string) => void | Promise<void>;
  overlayOpen?: boolean;
  headroomResetKey?: number;
}

const DEFAULT_EDITORIAL_INSTRUCTIONS =
  "Write a cohesive editorial briefing synthesizing the most important developments across these posts. Start with a crisp TL;DR, group related posts into clear themes explaining what happened and why it matters, highlight stories multiple independent accounts converge on, and cite supporting posts inline with [1], [2], etc.";

const COMMON_TIMEZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Phoenix",
  "America/Los_Angeles",
  "America/Anchorage",
  "Pacific/Honolulu",
  "America/Toronto",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Singapore",
  "Australia/Sydney",
];

function detectBrowserTimezone(): string {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return tz && tz.length <= 64 ? tz : "UTC";
  } catch {
    return "UTC";
  }
}

function formatTime12h(hhmm: string | undefined): string {
  if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return hhmm || "7:30 AM";
  const [hStr, mStr] = hhmm.split(":");
  const h24 = Number.parseInt(hStr, 10);
  const period = h24 >= 12 ? "PM" : "AM";
  const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return `${h12}:${mStr} ${period}`;
}

function formatScheduleBadge(profile: DigestProfile): string {
  const mode = profile.schedule_mode || "manual";
  if (mode === "manual") return "Manual";
  if (mode === "every_6h") return "Every 6h";
  if (mode === "daily") return `Daily · ${formatTime12h(profile.schedule_time)}`;
  if (mode === "twice_daily") {
    return `2× Daily · ${formatTime12h(profile.schedule_time)} & ${formatTime12h(profile.schedule_second_time)}`;
  }
  return "Manual";
}

function formatBriefingTime(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return formatRelativeTime(iso);
    return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  } catch {
    return formatRelativeTime(iso);
  }
}

function formatProviderName(provider: string | null | undefined): string {
  const p = (provider || "").toLowerCase();
  if (p === "deepseek") return "DeepSeek";
  if (p === "openai") return "OpenAI";
  if (p === "anthropic") return "Anthropic";
  if (p === "gemini") return "Gemini";
  return provider || "AI";
}

interface ProfileFormDraft {
  name: string;
  topic_rule: string;
  custom_instructions: string;
  style: DigestStyle;
  window_hours: number;
  feed_sources: DigestFeedSource;
  exclude_filtered: boolean;
  max_posts: number;
  reasoning_effort: DigestProfileReasoningEffort;
  enabled: boolean;
  schedule_mode: DigestScheduleMode;
  schedule_time: string;
  schedule_second_time: string;
  schedule_timezone: string;
}

function draftFromProfile(profile: DigestProfile): ProfileFormDraft {
  return {
    name: profile.name,
    topic_rule: profile.topic_rule || "",
    custom_instructions: profile.custom_instructions,
    style: profile.style,
    window_hours: profile.window_hours,
    feed_sources: profile.feed_sources,
    exclude_filtered: profile.exclude_filtered,
    max_posts: profile.max_posts,
    reasoning_effort: profile.reasoning_effort || "inherit",
    enabled: profile.enabled ?? true,
    schedule_mode: profile.schedule_mode || "manual",
    schedule_time: profile.schedule_time || "07:30",
    schedule_second_time: profile.schedule_second_time || "18:00",
    schedule_timezone: profile.schedule_timezone || detectBrowserTimezone(),
  };
}

function emptyDraft(defaultInstructions: string): ProfileFormDraft {
  return {
    name: "",
    topic_rule: "",
    custom_instructions: defaultInstructions,
    style: "executive",
    window_hours: 24,
    feed_sources: "both",
    exclude_filtered: true,
    max_posts: 45,
    reasoning_effort: "inherit",
    enabled: true,
    schedule_mode: "manual",
    schedule_time: "07:30",
    schedule_second_time: "18:00",
    schedule_timezone: detectBrowserTimezone(),
  };
}

interface SourcePostRow {
  index: number;
  id: string;
  authorName: string;
  authorHandle: string;
  text: string;
  url: string;
  digestProb: number | null;
  signal: number | null;
  likes: number;
}

export const DigestPage: React.FC<DigestPageProps> = ({
  user = null,
  onUserUpdated,
  allowBackgroundRefresh = true,
  digestRefreshTick = 0,
  onOpenThread,
  onOpenAuthor,
  onGoToSettings,
  initialProfiles = [],
  initialPresets = [],
  initialHistory = [],
  initialLlmInfo = null,
  initialProfilePosts = null,
  initialDrawerMode = "closed",
  onMergeTranslations,
  overlayOpen = false,
  headroomResetKey = 0,
}) => {
  const headerRef = useRef<HTMLElement | null>(null);
  const [llmInfo, setLlmInfo] = useState<DigestLLMSettingsInfo | null>(initialLlmInfo);
  const [profiles, setProfiles] = useState<DigestProfile[]>(initialProfiles);
  const [presets, setPresets] = useState<DigestPreset[]>(initialPresets);
  const [activeProfileId, setActiveProfileId] = useState<string | null>(
    initialProfiles[0]?.id ?? null
  );
  const [defaultInstructions, setDefaultInstructions] = useState(DEFAULT_EDITORIAL_INSTRUCTIONS);
  const [bgRefreshAllowed, setBgRefreshAllowed] = useState(allowBackgroundRefresh);

  const [loadingProfiles, setLoadingProfiles] = useState(
    initialProfiles.length === 0 && initialPresets.length === 0
  );
  const [drawerMode, setDrawerMode] = useState<"closed" | "edit" | "create">(initialDrawerMode);
  const [draft, setDraft] = useState<ProfileFormDraft>(
    initialProfiles[0]
      ? draftFromProfile(initialProfiles[0])
      : emptyDraft(DEFAULT_EDITORIAL_INSTRUCTIONS)
  );

  const [addingPresetKey, setAddingPresetKey] = useState<string | null>(null);
  const [savingProfile, setSavingProfile] = useState(false);
  const [deletingProfile, setDeletingProfile] = useState(false);
  const [generatingAi, setGeneratingAi] = useState(false);
  const [scoringProfile, setScoringProfile] = useState(false);
  const [updatingBgCollect, setUpdatingBgCollect] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);

  const [aiError, setAiError] = useState<string | null>(null);
  const [aiNotice, setAiNotice] = useState<string | null>(null);

  const [history, setHistory] = useState<GeneratedAiDigest[]>(initialHistory);
  const [selectedDigestId, setSelectedDigestId] = useState<string | null>(
    initialHistory[0]?.id ?? null
  );
  const [profilePosts, setProfilePosts] = useState<DigestProfilePostsResponse | null>(
    initialProfilePosts
  );
  const [sourcesExpanded, setSourcesExpanded] = useState(false);
  const [highlightedCitation, setHighlightedCitation] = useState<number | null>(null);

  const activeProfile =
    profiles.find((p) => p.id === activeProfileId) ?? profiles[0] ?? null;

  const browserTz = useMemo(() => detectBrowserTimezone(), []);
  const timezoneOptions = useMemo(() => {
    const set = new Set(COMMON_TIMEZONES);
    set.add(browserTz);
    if (draft.schedule_timezone) set.add(draft.schedule_timezone);
    return Array.from(set);
  }, [browserTz, draft.schedule_timezone]);

  const loadProfileData = async (profileId: string) => {
    setLoadingHistory(true);
    try {
      const [histRes, postsRes] = await Promise.all([
        api.getAiDigestHistory(profileId, 20),
        api.getDigestProfilePosts(profileId, 60).catch(() => null),
      ]);
      setHistory(histRes.digests);
      setSelectedDigestId(histRes.digests[0]?.id ?? null);
      setProfilePosts(postsRes);
      if (postsRes?.translations) {
        onMergeTranslations?.(postsRes.translations, postsRes.translate_target_lang);
      }
      setHighlightedCitation(null);
      setSourcesExpanded(false);
    } catch {
      // ignore transient error
    } finally {
      setLoadingHistory(false);
    }
  };

  const loadInitial = async () => {
    try {
      const res = await api.listDigestProfiles();
      setProfiles(res.profiles);
      if (res.presets) {
        setPresets(res.presets);
      } else {
        const pr = await api.listDigestPresets().catch(() => null);
        if (pr) setPresets(pr.presets);
      }
      setDefaultInstructions(res.default_instructions || DEFAULT_EDITORIAL_INSTRUCTIONS);
      setLlmInfo(res.llm);
      if (typeof res.allow_background_refresh === "boolean") {
        setBgRefreshAllowed(res.allow_background_refresh);
      }
      if (res.profiles.length > 0) {
        const target =
          res.profiles.find((p) => p.id === activeProfileId) ?? res.profiles[0];
        setActiveProfileId(target.id);
        setDraft(draftFromProfile(target));
        await loadProfileData(target.id);
      } else {
        setActiveProfileId(null);
        setHistory([]);
        setSelectedDigestId(null);
        setProfilePosts(null);
      }
    } catch {
      // ignore transient error
    } finally {
      setLoadingProfiles(false);
    }
  };

  useEffect(() => {
    void loadInitial();
  }, []);

  useEffect(() => {
    if (digestRefreshTick > 0 && activeProfileId) {
      void loadProfileData(activeProfileId);
    }
  }, [digestRefreshTick]);

  const handleSelectProfile = async (profile: DigestProfile) => {
    setActiveProfileId(profile.id);
    setAiError(null);
    setAiNotice(null);
    if (drawerMode === "edit") {
      setDraft(draftFromProfile(profile));
    } else if (drawerMode === "create") {
      setDrawerMode("closed");
    }
    await loadProfileData(profile.id);
  };

  const openEditDrawer = () => {
    if (!activeProfile) return;
    setAiError(null);
    setAiNotice(null);
    if (drawerMode === "edit") {
      setDrawerMode("closed");
      return;
    }
    setDraft(draftFromProfile(activeProfile));
    setDrawerMode("edit");
  };

  const openCreateDrawer = () => {
    setAiError(null);
    setAiNotice(null);
    if (drawerMode === "create") {
      setDrawerMode("closed");
      return;
    }
    setDraft(emptyDraft(defaultInstructions));
    setDrawerMode("create");
  };

  const handleAddPreset = async (preset: DigestPreset) => {
    if (addingPresetKey) return;
    setAddingPresetKey(preset.preset_key);
    setAiError(null);
    setAiNotice(null);
    try {
      const res = await api.addDigestPreset(preset.preset_key, {
        schedule_timezone: browserTz,
      });
      setProfiles(res.profiles);
      setActiveProfileId(res.profile.id);
      setDrawerMode("closed");
      const job = res.backfill_job;
      const sortNote =
        job && job.status === "running"
          ? ` Sorting up to ${job.total} recent posts with Jev in the background.`
          : "";
      setAiNotice(
        res.already_existed
          ? `"${res.profile.name}" is already in your digests and enabled.${sortNote}`
          : `Added "${res.profile.name}".${sortNote}`
      );
      await loadProfileData(res.profile.id);
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to add digest preset");
    } finally {
      setAddingPresetKey(null);
    }
  };

  const handleSaveProfileForm = async (e?: React.FormEvent, generateAfter = false) => {
    e?.preventDefault();
    if (!draft.name.trim()) {
      setAiError("Give this Digest profile a name (e.g. World News or Homelab & Dev Tools).");
      return;
    }
    setSavingProfile(true);
    setAiError(null);
    setAiNotice(null);
    try {
      let savedProfile: DigestProfile;
      if (drawerMode === "create") {
        const res = await api.createDigestProfile({
          name: draft.name.trim(),
          topic_rule: draft.topic_rule.trim() || draft.name.trim(),
          custom_instructions: draft.custom_instructions.trim() || defaultInstructions,
          style: draft.style,
          window_hours: draft.window_hours,
          feed_sources: draft.feed_sources,
          exclude_filtered: draft.exclude_filtered,
          max_posts: draft.max_posts,
          reasoning_effort: draft.reasoning_effort,
          enabled: draft.enabled,
          schedule_mode: draft.schedule_mode,
          schedule_time: draft.schedule_time,
          schedule_second_time: draft.schedule_second_time,
          schedule_timezone: draft.schedule_timezone,
        });
        savedProfile = res.profile;
        setProfiles(res.profiles);
        setActiveProfileId(savedProfile.id);
        setHistory([]);
        setSelectedDigestId(null);
        setAiNotice(`Digest "${savedProfile.name}" created.`);
        await loadProfileData(savedProfile.id);
      } else {
        if (!activeProfile) return;
        const res = await api.updateDigestProfile(activeProfile.id, {
          name: draft.name.trim(),
          topic_rule: draft.topic_rule.trim() || draft.name.trim(),
          custom_instructions: draft.custom_instructions.trim() || defaultInstructions,
          style: draft.style,
          window_hours: draft.window_hours,
          feed_sources: draft.feed_sources,
          exclude_filtered: draft.exclude_filtered,
          max_posts: draft.max_posts,
          reasoning_effort: draft.reasoning_effort,
          enabled: draft.enabled,
          schedule_mode: draft.schedule_mode,
          schedule_time: draft.schedule_time,
          schedule_second_time: draft.schedule_second_time,
          schedule_timezone: draft.schedule_timezone,
        });
        savedProfile = res.profile;
        setProfiles(res.profiles);
        setAiNotice(`Saved changes to "${savedProfile.name}".`);
        await loadProfileData(savedProfile.id);
      }
      setDrawerMode("closed");
      if (generateAfter) {
        await runGenerateForProfile(savedProfile.id);
      }
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to save Digest profile");
    } finally {
      setSavingProfile(false);
    }
  };

  const handleDeleteActiveProfile = async () => {
    if (!activeProfile || deletingProfile) return;
    setDeletingProfile(true);
    setAiError(null);
    setAiNotice(null);
    try {
      const removedName = activeProfile.name;
      const res = await api.deleteDigestProfile(activeProfile.id);
      setProfiles(res.profiles);
      setDrawerMode("closed");
      const next = res.profiles[0] ?? null;
      setActiveProfileId(next?.id ?? null);
      if (next) {
        await loadProfileData(next.id);
      } else {
        setHistory([]);
        setSelectedDigestId(null);
        setProfilePosts(null);
      }
      setAiNotice(`Removed Digest "${removedName}".`);
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to delete Digest profile");
    } finally {
      setDeletingProfile(false);
    }
  };

  const runGenerateForProfile = async (profileId: string) => {
    if (generatingAi) return;
    setGeneratingAi(true);
    setAiError(null);
    setAiNotice(null);
    try {
      const res = await api.generateAiDigest({ profile_id: profileId });
      setLlmInfo(res.llm);
      setHistory((prev) => [res.digest, ...prev.filter((d) => d.id !== res.digest.id)]);
      setSelectedDigestId(res.digest.id);
      setDrawerMode("closed");
      setHighlightedCitation(null);
      setSourcesExpanded(false);
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to generate AI briefing");
    } finally {
      setGeneratingAi(false);
    }
  };

  const handleScoreActiveProfile = async () => {
    if (!activeProfile || scoringProfile) return;
    setScoringProfile(true);
    setAiError(null);
    try {
      const res = await api.scoreDigest(activeProfile.id);
      setAiNotice(
        `Jev sorted ${res.scored_via_api} new posts (${res.cache_hits} cached hits).`
      );
      await loadProfileData(activeProfile.id);
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to sort posts with Jev");
    } finally {
      setScoringProfile(false);
    }
  };

  const handleBackgroundCollectionChange = async (minutes: number) => {
    if (updatingBgCollect) return;
    setUpdatingBgCollect(true);
    setAiError(null);
    try {
      const res = await api.updateSettings({ auto_refresh_minutes: minutes });
      onUserUpdated?.(res.user);
      setAiNotice(
        minutes > 0
          ? `Background collection enabled: checking feeds & sorting with Jev every ${minutes} min.`
          : "Background collection turned off."
      );
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to update background collection");
    } finally {
      setUpdatingBgCollect(false);
    }
  };

  const activeAiDigest =
    history.find((d) => d.id === selectedDigestId) ?? history[0] ?? null;

  const handleCitationClick = (citationIndex: number) => {
    const match = activeAiDigest?.supporting_tweets.find(
      (s) => (s.citation_index ?? s.index) === citationIndex
    );
    if (match?.id) {
      onOpenThread(match.id);
      return;
    }
    setSourcesExpanded(true);
    setHighlightedCitation(citationIndex);
  };

  // Build unified source posts list for the collapsed bottom drawer
  const sourceRows: SourcePostRow[] = useMemo(() => {
    if (activeAiDigest && activeAiDigest.supporting_tweets.length > 0) {
      return activeAiDigest.supporting_tweets.map((src: SupportingTweetRef, idx: number) => {
        const handle = src.author?.handle || src.author_handle || "";
        return {
          index: src.citation_index ?? src.index ?? idx + 1,
          id: src.id,
          authorName: decodeHtmlEntities(src.author?.name || src.author_name || handle),
          authorHandle: handle,
          text: decodeHtmlEntities(src.text),
          url: src.url || tweetUrl(handle, src.id),
          digestProb: src.digest_prob ?? null,
          signal: src.signal_score ?? src.signal ?? null,
          likes: src.metrics?.likes ?? src.likes ?? 0,
        };
      });
    }
    if (profilePosts && profilePosts.posts.length > 0) {
      return profilePosts.posts.map((tw, idx) => ({
        index: idx + 1,
        id: tw.id,
        authorName: decodeHtmlEntities(tw.author?.name || tw.author?.screenName || ""),
        authorHandle: tw.author?.screenName || "",
        text: decodeHtmlEntities(tw.text),
        url: tweetUrl(tw.author?.screenName || "", tw.id),
        digestProb: tw.digest_prob ?? null,
        signal: tw.digest_signal ?? tw.scores?.signal ?? null,
        likes: tw.metrics?.likes ?? 0,
      }));
    }
    return [];
  }, [activeAiDigest, profilePosts]);

  const addedPresetKeys = useMemo(
    () => new Set(profiles.map((p) => p.preset_key).filter(Boolean) as string[]),
    [profiles]
  );
  const availablePresets = useMemo(
    () => presets.filter((p) => !addedPresetKeys.has(p.preset_key)),
    [presets, addedPresetKeys]
  );

  const autoRefreshMinutes = user?.auto_refresh_minutes ?? 0;

  const headroom = useHeadroom({
    headerRef,
    enabled: !overlayOpen,
    pinned: drawerMode !== "closed",
    resetKey: `${activeProfileId ?? "none"}:${drawerMode}:${headroomResetKey}`,
  });

  return (
    <div className="flex flex-col min-h-[100dvh] xc-pb-mobile-nav md:pb-8">
      <StandaloneStatusBarScrim visible={headroom.hidden} />
      {/* Sticky Header — auto-hides on mobile scroll down, stays pinned while editing/creating or on desktop */}
      <header
        ref={headerRef}
        className={`sticky top-0 z-20 xc-header xc-safe-top border-b xc-border xc-headroom md:translate-y-0${
          headroom.hidden ? " xc-headroom-hidden" : ""
        }`}
        data-headroom-hidden={headroom.hidden ? "true" : "false"}
      >
        <div className="px-4 py-3.5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h1 className="text-lg font-extrabold xc-text flex items-center gap-2">
                <Sparkles className="w-5 h-5 text-[#1d9bf0]" />
                Digests
              </h1>
              <p className="text-xs xc-muted mt-0.5">
                Editorial AI briefings synthesized from Jev-sorted timeline posts
              </p>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              {activeProfile && (
                <>
                  <button
                    type="button"
                    onClick={openEditDrawer}
                    className={`px-3 py-1.5 rounded-full border text-xs font-bold flex items-center gap-1 cursor-pointer transition ${
                      drawerMode === "edit"
                        ? "bg-[#1d9bf0]/15 border-[#1d9bf0]/40 text-[#1d9bf0]"
                        : "xc-border xc-hover xc-text"
                    }`}
                    title="Edit profile, Jev topic rule, and schedule"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    <span className="hidden sm:inline">Edit / Schedule</span>
                  </button>
                  <button
                    type="button"
                    disabled={generatingAi}
                    onClick={() => {
                      headroom.reset();
                      void runGenerateForProfile(activeProfile.id);
                    }}
                    className="px-3.5 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 disabled:opacity-50 cursor-pointer transition"
                  >
                    {generatingAi ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Wand2 className="w-3.5 h-3.5" />
                    )}
                    <span>{generatingAi ? "Synthesizing…" : "Generate Now"}</span>
                  </button>
                </>
              )}
              {!activeProfile && (
                <button
                  type="button"
                  onClick={openCreateDrawer}
                  className="px-3.5 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer transition"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Create Custom Digest</span>
                </button>
              )}
            </div>
          </div>

          {/* Profile Tabs Strip (when user has >= 1 profile) */}
          {profiles.length > 0 && (
            <div
              className="mt-3 flex items-center gap-1.5 overflow-x-auto pb-0.5"
              role="tablist"
              aria-label="Digest profiles"
            >
              {profiles.map((prof) => {
                const active = activeProfile?.id === prof.id;
                const isScheduled = prof.schedule_mode && prof.schedule_mode !== "manual";
                const isPaused = prof.enabled === false;
                return (
                  <button
                    key={prof.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => void handleSelectProfile(prof)}
                    className={`px-3 py-1.5 rounded-full text-xs font-bold whitespace-nowrap border flex items-center gap-1.5 transition cursor-pointer ${
                      active
                        ? "bg-[#1d9bf0] border-[#1d9bf0] text-white shadow-xs"
                        : "xc-elevated xc-border xc-muted hover:text-[var(--text-primary)]"
                    } ${isPaused ? "opacity-65" : ""}`}
                  >
                    {isPaused && <PauseCircle className="w-3 h-3 shrink-0" />}
                    <span>{prof.name}</span>
                    {isScheduled && !isPaused && (
                      <Clock className="w-3 h-3 opacity-80 shrink-0" />
                    )}
                  </button>
                );
              })}
              <button
                type="button"
                onClick={openCreateDrawer}
                className={`px-3 py-1.5 rounded-full text-xs font-bold whitespace-nowrap border border-dashed flex items-center gap-1 transition cursor-pointer ${
                  drawerMode === "create"
                    ? "bg-[#1d9bf0]/15 border-[#1d9bf0] text-[#1d9bf0]"
                    : "xc-border xc-muted hover:text-[var(--text-primary)] hover:border-[#1d9bf0]/60"
                }`}
              >
                <Plus className="w-3.5 h-3.5" />
                <span>New Digest</span>
              </button>
            </div>
          )}

          {/* Create / Edit / Schedule Drawer */}
          {drawerMode !== "closed" && (
            <form
              onSubmit={(e) => void handleSaveProfileForm(e, false)}
              className="mt-3 p-3.5 rounded-2xl border xc-border xc-elevated flex flex-col gap-3"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-extrabold xc-text flex items-center gap-1.5">
                  {drawerMode === "create" ? (
                    <>
                      <Plus className="w-3.5 h-3.5 text-[#1d9bf0]" />
                      Create Custom Digest
                    </>
                  ) : (
                    <>
                      <Pencil className="w-3.5 h-3.5 text-[#1d9bf0]" />
                      Edit “{activeProfile?.name}”
                    </>
                  )}
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      setDraft((prev) => ({
                        ...prev,
                        custom_instructions: defaultInstructions,
                      }))
                    }
                    className="text-[11px] text-[#1d9bf0] hover:underline cursor-pointer"
                  >
                    Reset editorial prompt
                  </button>
                  <button
                    type="button"
                    onClick={() => setDrawerMode("closed")}
                    className="p-1 rounded-full xc-hover xc-muted cursor-pointer"
                    aria-label="Close profile editor"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {/* Quick-add remaining starter presets inside Create drawer */}
              {drawerMode === "create" && availablePresets.length > 0 && (
                <div className="p-2.5 rounded-xl xc-bg border xc-border">
                  <div className="text-[11px] font-bold xc-muted mb-1.5">
                    Or add a 1-click Starter Preset (shared household Jev cache):
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {availablePresets.map((preset) => (
                      <button
                        key={preset.preset_key}
                        type="button"
                        disabled={addingPresetKey !== null}
                        onClick={() => void handleAddPreset(preset)}
                        className="px-2.5 py-1 rounded-full border xc-border xc-elevated hover:border-[#1d9bf0] text-[11px] font-semibold xc-text flex items-center gap-1 cursor-pointer disabled:opacity-50"
                      >
                        {addingPresetKey === preset.preset_key ? (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                          <Plus className="w-3 h-3 text-[#1d9bf0]" />
                        )}
                        <span>{preset.name}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <label htmlFor="digest-name-input" className="block text-[11px] font-semibold xc-muted mb-1">
                  Digest Name
                </label>
                <input
                  id="digest-name-input"
                  type="text"
                  required
                  maxLength={80}
                  value={draft.name}
                  onChange={(e) => setDraft((prev) => ({ ...prev, name: e.target.value }))}
                  placeholder='e.g. "World News", "Stock Market & Macro", "Homelab & Dev Tools"'
                  className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
                />
              </div>

              <div>
                <label htmlFor="digest-topic-rule" className="block text-[11px] font-semibold xc-muted mb-1">
                  Topic Rule (used by TypeSafe Jev to sort matching posts)
                </label>
                <textarea
                  id="digest-topic-rule"
                  rows={2}
                  value={draft.topic_rule}
                  onChange={(e) => setDraft((prev) => ({ ...prev, topic_rule: e.target.value }))}
                  placeholder="Describe in plain English which posts belong in this digest (e.g. 'Major spaceflight launches, NASA/SpaceX missions, astronomy discoveries')…"
                  className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
                />
              </div>

              <div>
                <label htmlFor="digest-custom-instructions" className="block text-[11px] font-semibold xc-muted mb-1">
                  Editorial Synthesis Instructions (for AI summarizer)
                </label>
                <textarea
                  id="digest-custom-instructions"
                  rows={2}
                  value={draft.custom_instructions}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, custom_instructions: e.target.value }))
                  }
                  placeholder="How should the AI organize, frame, and summarize the matched posts?"
                  className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-semibold xc-muted mb-1">Style</label>
                  <div className="flex rounded-xl border xc-border xc-bg p-0.5">
                    {(["brief", "executive", "detailed"] as DigestStyle[]).map((st) => (
                      <button
                        key={st}
                        type="button"
                        onClick={() => setDraft((prev) => ({ ...prev, style: st }))}
                        className={`flex-1 py-1 rounded-lg text-[11px] font-bold capitalize cursor-pointer transition ${
                          draft.style === st
                            ? "bg-[#1d9bf0] text-white"
                            : "xc-muted hover:text-[var(--text-primary)]"
                        }`}
                      >
                        {st}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <label htmlFor="profile-window-hours" className="block text-[11px] font-semibold xc-muted mb-1">
                    Time Window
                  </label>
                  <select
                    id="profile-window-hours"
                    value={draft.window_hours}
                    onChange={(e) =>
                      setDraft((prev) => ({ ...prev, window_hours: Number(e.target.value) }))
                    }
                    className="w-full px-2.5 py-1.5 rounded-xl xc-bg border xc-border text-xs xc-text"
                  >
                    <option value={6}>Last 6 hours</option>
                    <option value={12}>Last 12 hours</option>
                    <option value={24}>Last 24 hours</option>
                    <option value={48}>Last 48 hours</option>
                    <option value={168}>Last 7 days</option>
                  </select>
                </div>

                <div>
                  <label htmlFor="profile-feed-sources" className="block text-[11px] font-semibold xc-muted mb-1">
                    Feed Sources
                  </label>
                  <select
                    id="profile-feed-sources"
                    value={draft.feed_sources}
                    onChange={(e) =>
                      setDraft((prev) => ({
                        ...prev,
                        feed_sources: e.target.value as DigestFeedSource,
                      }))
                    }
                    className="w-full px-2.5 py-1.5 rounded-xl xc-bg border xc-border text-xs xc-text"
                  >
                    <option value="both">For You + Following</option>
                    <option value="for-you">For You only</option>
                    <option value="following">Following only</option>
                  </select>
                </div>

                <div>
                  <label htmlFor="profile-reasoning-effort" className="block text-[11px] font-semibold xc-muted mb-1">
                    Reasoning Level
                  </label>
                  <select
                    id="profile-reasoning-effort"
                    value={draft.reasoning_effort}
                    onChange={(e) =>
                      setDraft((prev) => ({
                        ...prev,
                        reasoning_effort: e.target.value as DigestProfileReasoningEffort,
                      }))
                    }
                    className="w-full px-2.5 py-1.5 rounded-xl xc-bg border xc-border text-xs xc-text"
                  >
                    <option value="inherit">
                      Use account default ({formatReasoningEffortLabel(llmInfo?.effective_reasoning_effort)})
                    </option>
                    {REASONING_LEVEL_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Automatic Schedule Settings */}
              <div className="p-2.5 rounded-xl xc-bg border xc-border flex flex-col gap-2">
                <div className="text-[11px] font-bold xc-text flex items-center gap-1.5">
                  <CalendarClock className="w-3.5 h-3.5 text-[#1d9bf0]" />
                  Automatic Briefing Schedule
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <div>
                    <label htmlFor="profile-schedule-mode" className="block text-[10.5px] font-semibold xc-muted mb-1">
                      Cadence
                    </label>
                    <select
                      id="profile-schedule-mode"
                      value={draft.schedule_mode}
                      onChange={(e) =>
                        setDraft((prev) => ({
                          ...prev,
                          schedule_mode: e.target.value as DigestScheduleMode,
                        }))
                      }
                      className="w-full px-2.5 py-1.5 rounded-lg xc-elevated border xc-border text-xs xc-text"
                    >
                      <option value="manual">Manual only</option>
                      <option value="daily">Daily</option>
                      <option value="twice_daily">Twice daily</option>
                      <option value="every_6h">Every 6 hours</option>
                    </select>
                  </div>

                  {draft.schedule_mode !== "manual" && (
                    <div>
                      <label htmlFor="profile-schedule-time" className="block text-[10.5px] font-semibold xc-muted mb-1">
                        {draft.schedule_mode === "twice_daily" ? "First Briefing" : "Time"}
                      </label>
                      <input
                        id="profile-schedule-time"
                        type="time"
                        value={draft.schedule_time}
                        onChange={(e) =>
                          setDraft((prev) => ({ ...prev, schedule_time: e.target.value || "07:30" }))
                        }
                        className="w-full px-2.5 py-1.5 rounded-lg xc-elevated border xc-border text-xs xc-text font-mono"
                      />
                    </div>
                  )}

                  {draft.schedule_mode === "twice_daily" && (
                    <div>
                      <label htmlFor="profile-schedule-second-time" className="block text-[10.5px] font-semibold xc-muted mb-1">
                        Second Briefing
                      </label>
                      <input
                        id="profile-schedule-second-time"
                        type="time"
                        value={draft.schedule_second_time}
                        onChange={(e) =>
                          setDraft((prev) => ({
                            ...prev,
                            schedule_second_time: e.target.value || "18:00",
                          }))
                        }
                        className="w-full px-2.5 py-1.5 rounded-lg xc-elevated border xc-border text-xs xc-text font-mono"
                      />
                    </div>
                  )}

                  {draft.schedule_mode !== "manual" && (
                    <div className={draft.schedule_mode === "twice_daily" ? "sm:col-span-3" : ""}>
                      <label htmlFor="profile-schedule-tz" className="block text-[10.5px] font-semibold xc-muted mb-1">
                        Timezone
                      </label>
                      <select
                        id="profile-schedule-tz"
                        value={draft.schedule_timezone}
                        onChange={(e) =>
                          setDraft((prev) => ({ ...prev, schedule_timezone: e.target.value }))
                        }
                        className="w-full px-2.5 py-1.5 rounded-lg xc-elevated border xc-border text-xs xc-text"
                      >
                        {timezoneOptions.map((tz) => (
                          <option key={tz} value={tz}>
                            {tz}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>
                {draft.schedule_mode !== "manual" && (
                  <p className="text-[10.5px] xc-muted">
                    Spend guard: skips automatically when 0 new matching posts arrived since your last briefing.
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-col gap-1.5">
                  <label className="flex items-center gap-2 text-xs xc-text cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, enabled: e.target.checked }))
                      }
                      className="accent-[#1d9bf0] w-3.5 h-3.5"
                    />
                    <span>Active (sort matching posts with Jev &amp; run schedule)</span>
                  </label>
                  <label className="flex items-center gap-2 text-xs xc-text cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.exclude_filtered}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, exclude_filtered: e.target.checked }))
                      }
                      className="accent-[#1d9bf0] w-3.5 h-3.5"
                    />
                    <span>Exclude posts caught by my active Jev &amp; local filters</span>
                  </label>
                </div>

                <label className="flex items-center gap-2 text-xs xc-muted">
                  <span>Max posts:</span>
                  <input
                    type="number"
                    min={5}
                    max={80}
                    value={draft.max_posts}
                    onChange={(e) =>
                      setDraft((prev) => ({
                        ...prev,
                        max_posts: Math.max(5, Math.min(80, Number(e.target.value) || 45)),
                      }))
                    }
                    className="w-16 px-2 py-1 rounded-lg xc-bg border xc-border text-xs xc-text font-mono"
                  />
                </label>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="submit"
                    disabled={savingProfile}
                    className="px-4 py-1.5 rounded-full border xc-border xc-hover text-xs font-bold xc-text cursor-pointer disabled:opacity-50"
                  >
                    {savingProfile
                      ? "Saving…"
                      : drawerMode === "create"
                        ? "Create Digest"
                        : "Save Changes"}
                  </button>
                  <button
                    type="button"
                    disabled={generatingAi || savingProfile}
                    onClick={() => void handleSaveProfileForm(undefined, true)}
                    className="px-4 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold cursor-pointer disabled:opacity-50"
                  >
                    {generatingAi
                      ? "Synthesizing…"
                      : drawerMode === "create"
                        ? "Create & Generate"
                        : "Save & Generate"}
                  </button>
                </div>

                {drawerMode === "edit" && activeProfile && (
                  <button
                    type="button"
                    disabled={deletingProfile}
                    onClick={() => void handleDeleteActiveProfile()}
                    className="px-3 py-1.5 rounded-full border border-rose-500/40 text-rose-400 hover:bg-rose-500/10 text-xs font-bold flex items-center gap-1 cursor-pointer disabled:opacity-50"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>{deletingProfile ? "Deleting…" : "Delete"}</span>
                  </button>
                )}
              </div>
            </form>
          )}
        </div>
      </header>

      {/* Background Collection + Active Schedule Status Strip */}
      {bgRefreshAllowed && (
        <div className="px-4 py-2.5 border-b xc-border xc-elevated flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2 min-w-0">
            <Radio
              className={`w-3.5 h-3.5 shrink-0 ${
                autoRefreshMinutes > 0 ? "text-emerald-400" : "xc-muted"
              }`}
            />
            {autoRefreshMinutes > 0 ? (
              <span className="xc-text">
                <strong className="text-emerald-400">Auto-collecting</strong> every {autoRefreshMinutes} min
              </span>
            ) : (
              <span className="xc-muted">
                Enable background collection (every 30–60 min) so digests cover your whole day
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {autoRefreshMinutes === 0 && (
              <button
                type="button"
                disabled={updatingBgCollect}
                onClick={() => void handleBackgroundCollectionChange(30)}
                className="px-2.5 py-1 rounded-full bg-[#1d9bf0]/15 hover:bg-[#1d9bf0]/25 text-[#1d9bf0] border border-[#1d9bf0]/30 text-[11px] font-bold cursor-pointer disabled:opacity-50"
              >
                Enable (30m)
              </button>
            )}
            <select
              aria-label="Background collection cadence"
              value={autoRefreshMinutes}
              disabled={updatingBgCollect}
              onChange={(e) => void handleBackgroundCollectionChange(Number(e.target.value))}
              className="px-2 py-1 rounded-lg xc-bg border xc-border text-[11px] xc-text"
            >
              <option value={0}>Collect: Off</option>
              <option value={15}>Every 15m</option>
              <option value={30}>Every 30m</option>
              <option value={60}>Every 60m</option>
            </select>

            {activeProfile && (
              <button
                type="button"
                onClick={openEditDrawer}
                className="px-2.5 py-1 rounded-full xc-bg border xc-border hover:border-[#1d9bf0]/50 text-[11px] font-semibold xc-text flex items-center gap-1 cursor-pointer"
                title={`Schedule (${activeProfile.schedule_timezone || "UTC"})`}
              >
                <Clock className="w-3 h-3 text-[#1d9bf0]" />
                <span>{formatScheduleBadge(activeProfile)}</span>
              </button>
            )}
          </div>
        </div>
      )}

      {/* Notices & Errors */}
      {aiNotice && (
        <div className="mx-4 mt-3 px-3.5 py-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-xs flex items-center justify-between gap-2">
          <span>{aiNotice}</span>
          <button
            type="button"
            onClick={() => setAiNotice(null)}
            className="opacity-70 hover:opacity-100 cursor-pointer"
            aria-label="Dismiss notice"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
      {aiError && (
        <div className="mx-4 mt-3 px-3.5 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-between gap-2">
          <span className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            {aiError}
          </span>
          {!llmInfo?.configured && (
            <button
              type="button"
              onClick={onGoToSettings}
              className="font-bold text-[#1d9bf0] hover:underline shrink-0 cursor-pointer"
            >
              Open Settings →
            </button>
          )}
        </div>
      )}

      {/* Main Content Area */}
      <div className="px-4 py-4 flex flex-col gap-4">
        {loadingProfiles ? (
          <div className="py-16 text-center xc-muted text-sm flex items-center justify-center gap-2">
            <Loader2 className="w-4 h-4 animate-spin text-[#1d9bf0]" />
            <span>Loading your digests…</span>
          </div>
        ) : profiles.length === 0 ? (
          /* EMPTY STATE: 0 Profiles — Optional Starter Digest Preset Library + Custom CTA */
          <section className="flex flex-col gap-4" aria-label="Choose optional starter digests">
            <div className="p-5 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <h2 className="text-base font-extrabold xc-text flex items-center gap-2">
                    <BookOpen className="w-4 h-4 text-[#1d9bf0]" />
                    Choose Your Curated Digests
                  </h2>
                  <p className="text-xs xc-muted mt-1 leading-relaxed">
                    Nothing is hardcoded — pick any optional starter digest below or create your own custom topic.
                    TypeSafe Jev sorts matching posts in the background (cached across your household), and your AI turns them into a concise briefing with clickable post citations.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={openCreateDrawer}
                  className="px-4 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 shrink-0 cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Create Custom Digest</span>
                </button>
              </div>
            </div>

            <div>
              <h3 className="text-xs font-extrabold uppercase tracking-wider xc-muted mb-2.5">
                Optional Starter Digest Presets ({presets.length})
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {presets.map((preset) => {
                  const busy = addingPresetKey === preset.preset_key;
                  return (
                    <div
                      key={preset.preset_key}
                      className="p-3.5 rounded-2xl border xc-border xc-elevated flex flex-col justify-between gap-3"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-extrabold xc-text">{preset.name}</span>
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold xc-bg border xc-border xc-muted shrink-0">
                            {preset.category}
                          </span>
                        </div>
                        <p className="text-xs xc-muted mt-1 leading-relaxed">
                          {preset.description}
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={addingPresetKey !== null}
                        onClick={() => void handleAddPreset(preset)}
                        className="self-start px-3 py-1.5 rounded-full bg-[#1d9bf0]/15 hover:bg-[#1d9bf0] text-[#1d9bf0] hover:text-white border border-[#1d9bf0]/30 text-xs font-bold flex items-center gap-1.5 transition cursor-pointer disabled:opacity-50"
                      >
                        {busy ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Plus className="w-3.5 h-3.5" />
                        )}
                        <span>{busy ? "Adding…" : "Add Digest"}</span>
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          </section>
        ) : (
          /* BRIEFING-FIRST VIEW FOR ACTIVE PROFILE */
          <>
            {/* Hero Editorial Briefing Card */}
            <section aria-label="Editorial AI Briefing">
              {loadingHistory ? (
                <div className="p-8 rounded-2xl border xc-border xc-elevated text-center text-xs xc-muted flex items-center justify-center gap-2">
                  <Loader2 className="w-4 h-4 animate-spin text-[#1d9bf0]" />
                  <span>Loading briefing for “{activeProfile?.name}”…</span>
                </div>
              ) : activeAiDigest ? (
                <article className="p-5 sm:p-6 rounded-2xl border xc-border xc-elevated flex flex-col gap-4">
                  {/* Editorial Masthead */}
                  <div className="flex flex-col gap-2.5 pb-3.5 border-b xc-border">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-base sm:text-lg font-extrabold tracking-tight xc-text flex items-center gap-1.5">
                            <BookOpen className="w-4 h-4 text-[#1d9bf0]" />
                            {activeProfile?.name || activeAiDigest.profile_name}
                          </h2>
                          {activeAiDigest.trigger_source === "scheduled" && (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/25">
                              Scheduled
                            </span>
                          )}
                        </div>
                        <p className="text-xs xc-muted mt-1 leading-snug">
                          Generated {formatBriefingTime(activeAiDigest.created_at)} ({formatRelativeTime(activeAiDigest.created_at)})
                          {" · "}Synthesized from{" "}
                          <strong className="xc-text">
                            {activeAiDigest.matched_count && activeAiDigest.matched_count > 0
                              ? `${activeAiDigest.matched_count} matched`
                              : `${activeAiDigest.post_count}`} posts
                          </strong>
                          {activeAiDigest.collected_count && activeAiDigest.collected_count > 0
                            ? ` out of ${activeAiDigest.collected_count} collected`
                            : ""}
                          {activeProfile ? ` over ${activeProfile.window_hours}h` : ""}
                          {" · "}
                          {formatProviderName(activeAiDigest.provider)} (<code className="font-mono text-[11px]">{activeAiDigest.model}</code>)
                        </p>
                      </div>

                      {history.length > 0 && (
                        <div className="flex items-center gap-1.5 text-xs shrink-0">
                          <History className="w-3.5 h-3.5 xc-muted" />
                          <select
                            aria-label="Past runs for this Digest profile"
                            value={activeAiDigest.id}
                            onChange={(e) => {
                              setSelectedDigestId(e.target.value);
                              setHighlightedCitation(null);
                            }}
                            className="px-2 py-1 rounded-lg xc-bg border xc-border text-[11px] xc-text max-w-[240px]"
                          >
                            {history.map((d, idx) => (
                              <option key={d.id} value={d.id}>
                                {idx === 0 ? "Latest" : `Briefing #${history.length - idx}`} · {formatRelativeTime(d.created_at)} · {d.model} · {formatReasoningEffortLabel(d.reasoning_effort)} ({d.post_count} posts)
                              </option>
                            ))}
                          </select>
                        </div>
                      )}
                    </div>

                    {/* Technical Metadata Pills */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="px-2 py-0.5 rounded-full text-[10.5px] font-mono bg-[#1d9bf0]/15 text-[#1d9bf0]">
                        {activeAiDigest.provider} · {activeAiDigest.model}
                      </span>
                      <span
                        className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/25"
                        title={`Reasoning level: ${activeAiDigest.reasoning_effort || "default"}`}
                      >
                        Reasoning: {formatReasoningEffortLabel(activeAiDigest.reasoning_effort)}
                      </span>
                      {activeProfile?.last_scheduled_status === "skipped_no_new_posts" && (
                        <span className="px-2 py-0.5 rounded-full text-[10.5px] xc-bg border xc-border xc-muted">
                          Last scheduled run skipped (no new posts)
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Editorial Markdown Body with Inline Clickable Citation Pills */}
                  <SafeMarkdown
                    markdown={activeAiDigest.markdown}
                    supportingTweets={activeAiDigest.supporting_tweets}
                    onOpenTweet={onOpenThread}
                    onCitationClick={handleCitationClick}
                  />

                  {activeAiDigest.supporting_tweets.length > 0 && (
                    <div className="pt-2 border-t xc-border flex items-center justify-between gap-2 text-[11px] xc-muted">
                      <span>Click any numbered citation pill to open the source post &amp; replies inside Clean-X.</span>
                    </div>
                  )}
                </article>
              ) : !llmInfo?.configured ? (
                /* No AI Key Configured Yet */
                <div className="p-5 rounded-2xl border xc-border xc-elevated flex flex-wrap items-center justify-between gap-4">
                  <div className="flex items-start gap-3 min-w-0 flex-1">
                    <div className="w-10 h-10 rounded-full bg-[#1d9bf0]/15 text-[#1d9bf0] flex items-center justify-center shrink-0">
                      <KeyRound className="w-5 h-5" />
                    </div>
                    <div>
                      <h2 className="text-sm font-extrabold xc-text">
                        Add an AI Key to Enable Editorial Briefings
                      </h2>
                      <p className="text-xs xc-muted mt-1 leading-relaxed">
                        Connect your own <strong>DeepSeek</strong>, <strong>OpenAI</strong>, <strong>Anthropic</strong>, or{" "}
                        <strong>Google Gemini</strong> API key in Settings so Clean-X can synthesize your Jev-sorted{" "}
                        <strong>{activeProfile?.name}</strong> posts into crisp briefings with clickable citations.
                      </p>
                      {profilePosts && (
                        <p className="text-[11px] text-[#1d9bf0] font-semibold mt-1.5">
                          {profilePosts.stats.matched_count} Jev-matched posts ready out of{" "}
                          {profilePosts.stats.collected_count} collected over the last {profilePosts.window_hours}h.
                        </p>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={onGoToSettings}
                    className="px-4 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold shrink-0 cursor-pointer"
                  >
                    Open AI Settings
                  </button>
                </div>
              ) : (
                /* AI Key Configured, No Briefing Generated Yet -> Crisp CTA */
                <div className="p-6 rounded-2xl border xc-border xc-elevated flex flex-col gap-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-base font-extrabold xc-text flex items-center gap-2">
                          <Wand2 className="w-4 h-4 text-[#1d9bf0]" />
                          Generate Your First “{activeProfile?.name}” Briefing
                        </h2>
                        <span className="px-2 py-0.5 rounded-full text-[10.5px] font-mono bg-[#1d9bf0]/15 text-[#1d9bf0]">
                          {llmInfo.effective_provider} · {llmInfo.effective_model}
                        </span>
                        <span className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/25">
                          Reasoning:{" "}
                          {formatReasoningEffortLabel(
                            activeProfile?.reasoning_effort && activeProfile.reasoning_effort !== "inherit"
                              ? activeProfile.reasoning_effort
                              : llmInfo.effective_reasoning_effort
                          )}
                        </span>
                      </div>

                      <p className="text-xs xc-muted mt-1.5 leading-relaxed">
                        {profilePosts ? (
                          profilePosts.stats.matched_count > 0 ? (
                            <>
                              <strong className="text-[#1d9bf0]">
                                {profilePosts.stats.matched_count} Jev-matched posts
                              </strong>{" "}
                              ready out of <strong className="xc-text">{profilePosts.stats.collected_count}</strong>{" "}
                              collected over the last {profilePosts.window_hours}h
                              {profilePosts.stats.excluded_by_filters > 0
                                ? ` (${profilePosts.stats.excluded_by_filters} filtered out)`
                                : ""}
                              .
                            </>
                          ) : profilePosts.stats.unscored_count > 0 ? (
                            <>
                              <strong className="xc-text">{profilePosts.stats.collected_count}</strong> posts collected over the last{" "}
                              {profilePosts.window_hours}h ({profilePosts.stats.unscored_count} awaiting Jev sorting).
                            </>
                          ) : (
                            <>
                              {profilePosts.stats.collected_count} posts collected over the last {profilePosts.window_hours}h. Refresh your timeline or widen the window to gather more matching posts.
                            </>
                          )
                        ) : (
                          <>
                            <strong className="xc-text capitalize">{activeProfile?.style}</strong> briefing · last{" "}
                            {activeProfile?.window_hours}h · up to {activeProfile?.max_posts} posts.
                          </>
                        )}
                      </p>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={generatingAi || !activeProfile}
                      onClick={() => activeProfile && void runGenerateForProfile(activeProfile.id)}
                      className="px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      {generatingAi ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="w-3.5 h-3.5" />
                      )}
                      <span>{generatingAi ? "Synthesizing Briefing…" : "Generate Your First Briefing"}</span>
                    </button>

                    {profilePosts && profilePosts.stats.unscored_count > 0 && (
                      <button
                        type="button"
                        disabled={scoringProfile}
                        onClick={() => void handleScoreActiveProfile()}
                        className="px-3.5 py-2 rounded-full border xc-border xc-hover text-xs font-bold xc-text flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${scoringProfile ? "animate-spin" : ""}`} />
                        <span>{scoringProfile ? "Sorting with Jev…" : "Sort Posts with Jev"}</span>
                      </button>
                    )}
                  </div>
                </div>
              )}
            </section>

            {/* Collapsed by Default: Jev-Sorted Source Posts Accordion */}
            {sourceRows.length > 0 && (
              <section
                aria-label="Jev-sorted source posts"
                className="rounded-2xl border xc-border xc-elevated overflow-hidden"
              >
                <button
                  type="button"
                  aria-expanded={sourcesExpanded}
                  onClick={() => setSourcesExpanded((prev) => !prev)}
                  className="w-full px-4 py-3 flex items-center justify-between gap-2 text-xs font-bold xc-muted hover:text-[var(--text-primary)] xc-hover transition cursor-pointer"
                >
                  <span className="flex items-center gap-2">
                    {sourcesExpanded ? (
                      <ChevronDown className="w-4 h-4 text-[#1d9bf0]" />
                    ) : (
                      <ChevronRight className="w-4 h-4 text-[#1d9bf0]" />
                    )}
                    <span>View {sourceRows.length} Jev-sorted source posts</span>
                  </span>
                  {profilePosts && (
                    <span className="text-[11px] font-normal xc-muted">
                      {profilePosts.stats.matched_count} matched / {profilePosts.stats.collected_count} collected
                    </span>
                  )}
                </button>

                {sourcesExpanded && (
                  <div className="px-4 pb-4 pt-1 border-t xc-border flex flex-col gap-2 max-h-[460px] overflow-y-auto">
                    {sourceRows.map((src) => {
                      const isHighlighted = highlightedCitation === src.index;
                      return (
                        <div
                          key={`${src.index}-${src.id}`}
                          className={`p-3 rounded-xl border text-xs transition ${
                            isHighlighted
                              ? "border-[#1d9bf0] bg-[#1d9bf0]/10"
                              : "xc-border xc-bg"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="inline-flex items-center justify-center min-w-[20px] h-5 px-1.5 rounded-full bg-[#1d9bf0]/15 text-[#1d9bf0] font-extrabold text-[10px]">
                                {src.index}
                              </span>
                              <button
                                type="button"
                                onClick={() => onOpenAuthor(src.authorHandle)}
                                className="font-bold xc-text hover:underline truncate cursor-pointer"
                              >
                                {src.authorName}
                              </button>
                              <span className="xc-muted truncate">@{src.authorHandle}</span>
                            </div>
                            <div className="flex items-center gap-2 shrink-0 text-[11px] xc-muted">
                              {src.digestProb !== null && (
                                <span
                                  className="inline-flex items-center gap-0.5 text-emerald-400 font-semibold"
                                  title="Jev topic match confidence"
                                >
                                  <Check className="w-3 h-3" />
                                  {Math.round(src.digestProb * 100)}%
                                </span>
                              )}
                              {src.signal !== null && (
                                <span className="text-[#1d9bf0] font-semibold">
                                  {src.signal.toFixed(1)}/3
                                </span>
                              )}
                              <span>♥ {formatCompactNumber(src.likes)}</span>
                              <button
                                type="button"
                                onClick={() => onOpenThread(src.id)}
                                className="text-[#1d9bf0] font-semibold hover:underline cursor-pointer"
                              >
                                Open Post
                              </button>
                              <a
                                href={src.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="xc-muted hover:text-[#1d9bf0]"
                                title="Open on X"
                              >
                                <ExternalLink className="w-3 h-3" />
                              </a>
                            </div>
                          </div>
                          <p className="mt-1.5 xc-text leading-snug">{src.text}</p>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </div>
  );
};
