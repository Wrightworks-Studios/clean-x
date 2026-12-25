import React, { useEffect, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  ChevronDown,
  ChevronUp,
  Cpu,
  ExternalLink,
  Flame,
  History,
  KeyRound,
  LineChart,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Sparkles,
  Terminal,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { api, ApiError } from "../api";
import type {
  DigestFeedSource,
  DigestLLMSettingsInfo,
  DigestProfile,
  DigestProfileReasoningEffort,
  DigestResponse,
  DigestStyle,
  GeneratedAiDigest,
  TranslationMap,
} from "../types";
import {
  formatReasoningEffortLabel,
  REASONING_LEVEL_OPTIONS,
} from "../utils/digestLlm";
import { formatCompactNumber, formatRelativeTime, tweetUrl } from "../utils/format";
import { SafeMarkdown } from "../components/SafeMarkdown";
import { TweetCard } from "../components/TweetCard";

interface DigestPageProps {
  onOpenThread: (tweetId: string) => void;
  onOpenAuthor: (handle: string) => void;
  onOpenSearch: (q: string) => void;
  onOpenImage: (images: string[], idx: number) => void;
  onGoToSettings: () => void;
  initialProfiles?: DigestProfile[];
  initialHistory?: GeneratedAiDigest[];
  initialLlmInfo?: DigestLLMSettingsInfo | null;
  initialDrawerMode?: "closed" | "edit" | "create";
  translations?: TranslationMap;
  targetLang?: string;
  translatingIds?: Record<string, boolean>;
  translationErrors?: Record<string, string>;
  onMergeTranslations?: (incoming: TranslationMap | undefined, targetLang?: string) => void;
  onTranslateTweet?: (tweetId: string) => void | Promise<void>;
}

const TOPIC_META: Record<string, { label: string; icon: React.ReactNode; accent: string }> = {
  ai: { label: "AI & Models", icon: <Cpu className="w-4 h-4" />, accent: "#1d9bf0" },
  tech: { label: "Tech & Engineering", icon: <Terminal className="w-4 h-4" />, accent: "#10b981" },
  markets: { label: "Markets & Macro", icon: <LineChart className="w-4 h-4" />, accent: "#f59e0b" },
};

const DEFAULT_INSTRUCTIONS =
  "Focus on AI, technology, and market updates. Synthesize major developments that multiple accounts are discussing or that come from noteworthy sources so I stay on top of the fast-moving AI cycle. Group by theme—do not list individual accounts one by one.";

interface ProfileFormDraft {
  name: string;
  custom_instructions: string;
  style: DigestStyle;
  window_hours: number;
  feed_sources: DigestFeedSource;
  exclude_filtered: boolean;
  max_posts: number;
  reasoning_effort: DigestProfileReasoningEffort;
}

function draftFromProfile(profile: DigestProfile): ProfileFormDraft {
  return {
    name: profile.name,
    custom_instructions: profile.custom_instructions,
    style: profile.style,
    window_hours: profile.window_hours,
    feed_sources: profile.feed_sources,
    exclude_filtered: profile.exclude_filtered,
    max_posts: profile.max_posts,
    reasoning_effort: profile.reasoning_effort || "inherit",
  };
}

export const DigestPage: React.FC<DigestPageProps> = ({
  onOpenThread,
  onOpenAuthor,
  onOpenSearch,
  onOpenImage,
  onGoToSettings,
  initialProfiles = [],
  initialHistory = [],
  initialLlmInfo = null,
  initialDrawerMode = "closed",
  translations = {},
  targetLang = "en",
  translatingIds = {},
  translationErrors = {},
  onMergeTranslations,
  onTranslateTweet,
}) => {
  const [hours, setHours] = useState(24);
  const [minSignal, setMinSignal] = useState(1.5);
  const [activeTopic, setActiveTopic] = useState<string>("all");
  const [digest, setDigest] = useState<DigestResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [scoring, setScoring] = useState(false);

  // Multi-profile AI Digest state
  const [llmInfo, setLlmInfo] = useState<DigestLLMSettingsInfo | null>(initialLlmInfo);
  const [profiles, setProfiles] = useState<DigestProfile[]>(initialProfiles);
  const [activeProfileId, setActiveProfileId] = useState<string | null>(
    initialProfiles[0]?.id ?? null
  );
  const [defaultInstructions, setDefaultInstructions] = useState(DEFAULT_INSTRUCTIONS);

  const [drawerMode, setDrawerMode] = useState<"closed" | "edit" | "create">(initialDrawerMode);
  const [draft, setDraft] = useState<ProfileFormDraft>(
    initialProfiles[0]
      ? draftFromProfile(initialProfiles[0])
      : {
          name: "",
          custom_instructions: DEFAULT_INSTRUCTIONS,
          style: "executive",
          window_hours: 24,
          feed_sources: "both",
          exclude_filtered: true,
          max_posts: 45,
          reasoning_effort: "inherit",
        }
  );

  const [savingProfile, setSavingProfile] = useState(false);
  const [deletingProfile, setDeletingProfile] = useState(false);
  const [generatingAi, setGeneratingAi] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiNotice, setAiNotice] = useState<string | null>(null);
  const [history, setHistory] = useState<GeneratedAiDigest[]>(initialHistory);
  const [selectedDigestId, setSelectedDigestId] = useState<string | null>(
    initialHistory[0]?.id ?? null
  );
  const [sourcesExpanded, setSourcesExpanded] = useState(false);
  const [highlightedCitation, setHighlightedCitation] = useState<number | null>(null);

  const activeProfile =
    profiles.find((p) => p.id === activeProfileId) ?? profiles[0] ?? null;

  const loadDigest = async () => {
    setLoading(true);
    try {
      const data = await api.getDigest({ hours, min_signal: minSignal });
      setDigest(data);
      onMergeTranslations?.(data.translations, data.translate_target_lang);
    } finally {
      setLoading(false);
    }
  };

  const loadProfileHistory = async (profileId: string) => {
    setLoadingHistory(true);
    try {
      const histRes = await api.getAiDigestHistory(profileId, 20);
      setHistory(histRes.digests);
      setSelectedDigestId(histRes.digests[0]?.id ?? null);
      setHighlightedCitation(null);
      setSourcesExpanded(false);
    } catch {
      // ignore transient error
    } finally {
      setLoadingHistory(false);
    }
  };

  const loadInitialProfiles = async () => {
    try {
      const res = await api.listDigestProfiles();
      setProfiles(res.profiles);
      setDefaultInstructions(res.default_instructions);
      setLlmInfo(res.llm);
      if (res.profiles.length > 0) {
        const first = res.profiles[0];
        setActiveProfileId(first.id);
        setDraft(draftFromProfile(first));
        await loadProfileHistory(first.id);
      }
    } catch {
      // ignore transient error
    }
  };

  useEffect(() => {
    loadDigest();
  }, [hours, minSignal]);

  useEffect(() => {
    loadInitialProfiles();
  }, []);

  const handleSelectProfile = async (profile: DigestProfile) => {
    setActiveProfileId(profile.id);
    setAiError(null);
    setAiNotice(null);
    if (drawerMode === "edit") {
      setDraft(draftFromProfile(profile));
    } else if (drawerMode === "create") {
      setDrawerMode("closed");
    }
    await loadProfileHistory(profile.id);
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
    setDraft({
      name: "",
      custom_instructions: "",
      style: "executive",
      window_hours: 24,
      feed_sources: "both",
      exclude_filtered: true,
      max_posts: 45,
      reasoning_effort: "inherit",
    });
    setDrawerMode("create");
  };

  const handleScoreMissing = async () => {
    setScoring(true);
    try {
      await api.scoreDigest();
      await loadDigest();
    } finally {
      setScoring(false);
    }
  };

  const handleSaveProfileForm = async (e?: React.FormEvent, generateAfter = false) => {
    e?.preventDefault();
    if (!draft.name.trim()) {
      setAiError("Give this Digest profile a name (e.g. Homelab & Dev Tools).");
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
          custom_instructions: draft.custom_instructions.trim() || defaultInstructions,
          style: draft.style,
          window_hours: draft.window_hours,
          feed_sources: draft.feed_sources,
          exclude_filtered: draft.exclude_filtered,
          max_posts: draft.max_posts,
          reasoning_effort: draft.reasoning_effort,
        });
        savedProfile = res.profile;
        setProfiles(res.profiles);
        setActiveProfileId(savedProfile.id);
        setHistory([]);
        setSelectedDigestId(null);
        setAiNotice(`Digest profile "${savedProfile.name}" created.`);
      } else {
        if (!activeProfile) return;
        const res = await api.updateDigestProfile(activeProfile.id, {
          name: draft.name.trim(),
          custom_instructions: draft.custom_instructions.trim() || defaultInstructions,
          style: draft.style,
          window_hours: draft.window_hours,
          feed_sources: draft.feed_sources,
          exclude_filtered: draft.exclude_filtered,
          max_posts: draft.max_posts,
          reasoning_effort: draft.reasoning_effort,
        });
        savedProfile = res.profile;
        setProfiles(res.profiles);
        setAiNotice(`Saved changes to "${savedProfile.name}".`);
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
    if (!activeProfile || profiles.length <= 1 || deletingProfile) return;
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
        await loadProfileHistory(next.id);
      } else {
        setHistory([]);
        setSelectedDigestId(null);
      }
      setAiNotice(`Deleted Digest profile "${removedName}".`);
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
    } catch (err) {
      setAiError(err instanceof ApiError ? err.message : "Failed to generate AI digest");
    } finally {
      setGeneratingAi(false);
    }
  };

  const activeAiDigest =
    history.find((d) => d.id === selectedDigestId) ?? history[0] ?? null;

  const handleCitationClick = (citationIndex: number) => {
    setSourcesExpanded(true);
    setHighlightedCitation(citationIndex);
  };

  const topicsToShow =
    activeTopic === "all" ? ["ai", "tech", "markets"] : [activeTopic];

  return (
    <div className="flex flex-col min-h-[100dvh] xc-pb-mobile-nav md:pb-8">
      <header className="sticky top-0 z-20 xc-header xc-safe-top border-b xc-border">
        <div className="px-4 py-3.5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h1 className="text-lg font-extrabold xc-text flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-[#1d9bf0]" />
              Digests
            </h1>
            <p className="text-xs xc-muted mt-0.5">
              Multiple named AI briefings + Jev-ranked AI, Tech & Markets signal
            </p>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {activeProfile && (
              <button
                type="button"
                onClick={openEditDrawer}
                className={`px-3 py-1.5 rounded-full border text-xs font-bold flex items-center gap-1 cursor-pointer transition ${
                  drawerMode === "edit"
                    ? "bg-[#1d9bf0]/15 border-[#1d9bf0]/40 text-[#1d9bf0]"
                    : "xc-border xc-hover xc-text"
                }`}
                title="Edit active Digest profile"
              >
                <Pencil className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">Edit</span>
              </button>
            )}
            <button
              type="button"
              disabled={generatingAi || !activeProfile}
              onClick={() => activeProfile && void runGenerateForProfile(activeProfile.id)}
              className="px-3.5 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 disabled:opacity-50 cursor-pointer transition"
            >
              {generatingAi ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Wand2 className="w-3.5 h-3.5" />
              )}
              <span>{generatingAi ? "Generating…" : "Generate AI Digest"}</span>
            </button>
          </div>
        </div>

        {/* Named Digest Profile Switcher + New Digest Button */}
        <div className="mt-3 flex items-center gap-1.5 overflow-x-auto pb-0.5" role="tablist" aria-label="Digest profiles">
          {profiles.map((prof) => {
            const active = activeProfile?.id === prof.id;
            return (
              <button
                key={prof.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => void handleSelectProfile(prof)}
                className={`px-3 py-1.5 rounded-full text-xs font-bold whitespace-nowrap border transition cursor-pointer ${
                  active
                    ? "bg-[#1d9bf0] border-[#1d9bf0] text-white shadow-xs"
                    : "xc-elevated xc-border xc-muted hover:text-[var(--text-primary)]"
                }`}
              >
                {prof.name}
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

        {/* Create / Edit Digest Profile Drawer */}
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
                    New Named Digest Profile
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
                  Use default prompt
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

            <div>
              <label className="block text-[11px] font-semibold xc-muted mb-1">Digest Name</label>
              <input
                type="text"
                required
                maxLength={80}
                value={draft.name}
                onChange={(e) => setDraft((prev) => ({ ...prev, name: e.target.value }))}
                placeholder='e.g. "AI, Tech & Markets", "Homelab & Dev Tools", "Weekend Catch-up"'
                className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
              />
            </div>

            <div>
              <label className="block text-[11px] font-semibold xc-muted mb-1">
                Topics & Synthesis Instructions
              </label>
              <textarea
                rows={3}
                value={draft.custom_instructions}
                onChange={(e) =>
                  setDraft((prev) => ({ ...prev, custom_instructions: e.target.value }))
                }
                placeholder="Describe what topics, signals, or questions this Digest should synthesize by theme…"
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

            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs xc-text cursor-pointer">
                <input
                  type="checkbox"
                  checked={draft.exclude_filtered}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, exclude_filtered: e.target.checked }))
                  }
                  className="accent-[#1d9bf0] w-3.5 h-3.5"
                />
                <span>Exclude posts caught by my active Jev & local filters</span>
              </label>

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
                      ? "Create Profile"
                      : "Save Changes"}
                </button>
                <button
                  type="button"
                  disabled={generatingAi || savingProfile}
                  onClick={() => void handleSaveProfileForm(undefined, true)}
                  className="px-4 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold cursor-pointer disabled:opacity-50"
                >
                  {generatingAi
                    ? "Generating…"
                    : drawerMode === "create"
                      ? "Create & Generate"
                      : "Save & Generate"}
                </button>
              </div>

              {drawerMode === "edit" && profiles.length > 1 && (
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

        {/* Ranked Digest Controls */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            {["all", "ai", "tech", "markets"].map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setActiveTopic(t)}
                className={`px-3 py-1 rounded-full text-xs font-bold transition cursor-pointer ${
                  activeTopic === t
                    ? "bg-[#1d9bf0] text-white"
                    : "xc-elevated border xc-border xc-muted hover:text-[var(--text-primary)]"
                }`}
              >
                {t === "all" ? "All" : TOPIC_META[t].label.split(" ")[0]}
                {digest && t !== "all" ? ` (${digest.stats.counts_by_topic[t] || 0})` : ""}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2 text-xs">
            <select
              value={hours}
              onChange={(e) => setHours(Number(e.target.value))}
              className="px-2.5 py-1 rounded-lg xc-elevated border xc-border xc-text text-xs"
            >
              <option value={12}>Last 12h</option>
              <option value={24}>Last 24h</option>
              <option value={48}>Last 48h</option>
              <option value={168}>Last 7d</option>
            </select>
            <select
              value={minSignal}
              onChange={(e) => setMinSignal(Number(e.target.value))}
              className="px-2.5 py-1 rounded-lg xc-elevated border xc-border xc-text text-xs"
            >
              <option value={1.0}>Signal ≥ 1.0</option>
              <option value={1.5}>Signal ≥ 1.5</option>
              <option value={2.0}>Signal ≥ 2.0 (High)</option>
              <option value={2.5}>Signal ≥ 2.5 (Major)</option>
            </select>
            <button
              type="button"
              disabled={scoring}
              onClick={handleScoreMissing}
              className="px-2.5 py-1 rounded-lg border xc-border xc-hover text-xs font-bold xc-text flex items-center gap-1 cursor-pointer"
              title="Score unscored feed tweets with TypeSafe Jev"
            >
              <RefreshCw className={`w-3 h-3 ${scoring ? "animate-spin" : ""}`} />
              <span className="hidden sm:inline">{scoring ? "Scoring…" : "Score"}</span>
            </button>
          </div>
        </div>
        </div>
      </header>

      {/* AI Digest Notices / Errors */}
      {aiNotice && (
        <div className="mx-4 mt-3 px-3.5 py-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-xs">
          {aiNotice}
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

      {/* Per-Profile AI-Synthesized Digest Section */}
      <section className="px-4 py-4 border-b xc-border">
        {!llmInfo?.configured ? (
          <div className="p-4 rounded-2xl border xc-border xc-elevated flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0 flex-1">
              <div className="w-9 h-9 rounded-full bg-[#1d9bf0]/15 text-[#1d9bf0] flex items-center justify-center shrink-0">
                <KeyRound className="w-4 h-4" />
              </div>
              <div>
                <h2 className="text-sm font-extrabold xc-text">Bring Your Own AI Digest Provider</h2>
                <p className="text-xs xc-muted mt-0.5 leading-relaxed">
                  Add an OpenAI-compatible (OpenAI, OpenRouter, Groq, Ollama), DeepSeek, Anthropic, or Google Gemini API key in Settings to synthesize briefings for each of your named Digest profiles. Your Jev-ranked digest below works right away.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onGoToSettings}
              className="px-4 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold shrink-0 cursor-pointer"
            >
              Configure AI Key
            </button>
          </div>
        ) : loadingHistory ? (
          <div className="p-6 rounded-2xl border xc-border xc-elevated text-center text-xs xc-muted">
            Loading saved runs for “{activeProfile?.name}”…
          </div>
        ) : activeAiDigest ? (
          <div className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b xc-border">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="inline-flex items-center gap-1 text-xs font-extrabold xc-text">
                  <BookOpen className="w-4 h-4 text-[#1d9bf0]" />
                  {activeProfile?.name || activeAiDigest.profile_name}
                </span>
                <span className="px-2 py-0.5 rounded-full text-[10.5px] font-mono bg-[#1d9bf0]/15 text-[#1d9bf0]">
                  {activeAiDigest.provider} · {activeAiDigest.model}
                </span>
                <span
                  className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/25"
                  title={`Reasoning level: ${activeAiDigest.reasoning_effort || "default"}`}
                >
                  Reasoning: {formatReasoningEffortLabel(activeAiDigest.reasoning_effort)}
                </span>
                <span className="text-[11px] xc-muted">
                  {activeAiDigest.post_count} posts · {formatRelativeTime(activeAiDigest.created_at)}
                </span>
              </div>

              {history.length > 0 && (
                <div className="flex items-center gap-1.5 text-xs">
                  <History className="w-3.5 h-3.5 xc-muted" />
                  <select
                    aria-label="Past runs for this Digest profile"
                    value={activeAiDigest.id}
                    onChange={(e) => {
                      setSelectedDigestId(e.target.value);
                      setHighlightedCitation(null);
                    }}
                    className="px-2 py-1 rounded-lg xc-bg border xc-border text-[11px] xc-text max-w-[260px]"
                  >
                    {history.map((d, idx) => (
                      <option key={d.id} value={d.id}>
                        {idx === 0 ? "Latest" : `Run #${history.length - idx}`} · {formatRelativeTime(d.created_at)} · {d.model} · {formatReasoningEffortLabel(d.reasoning_effort)} ({d.post_count} posts)
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            <SafeMarkdown
              markdown={activeAiDigest.markdown}
              onCitationClick={handleCitationClick}
            />

            {/* Expandable Supporting Source Posts */}
            {activeAiDigest.supporting_tweets.length > 0 && (
              <div className="pt-2 border-t xc-border">
                <button
                  type="button"
                  onClick={() => setSourcesExpanded((prev) => !prev)}
                  className="w-full flex items-center justify-between text-xs font-bold xc-muted hover:text-[var(--text-primary)] cursor-pointer py-1"
                >
                  <span>Supporting Source Posts ({activeAiDigest.supporting_tweets.length})</span>
                  {sourcesExpanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
                </button>

                {sourcesExpanded && (
                  <div className="mt-2 flex flex-col gap-2 max-h-80 overflow-y-auto pr-1">
                    {activeAiDigest.supporting_tweets.map((src) => {
                      const isHighlighted = highlightedCitation === src.index;
                      return (
                        <div
                          key={`${src.index}-${src.id}`}
                          className={`p-2.5 rounded-xl border text-xs transition ${
                            isHighlighted
                              ? "border-[#1d9bf0] bg-[#1d9bf0]/10"
                              : "xc-border xc-bg"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="px-1.5 py-0.5 rounded bg-[#1d9bf0]/15 text-[#1d9bf0] font-bold text-[10px]">
                                [{src.index}]
                              </span>
                              <button
                                type="button"
                                onClick={() => onOpenAuthor(src.author_handle)}
                                className="font-bold xc-text hover:underline truncate cursor-pointer"
                              >
                                {src.author_name}
                              </button>
                              <span className="xc-muted truncate">@{src.author_handle}</span>
                            </div>
                            <div className="flex items-center gap-2 shrink-0 text-[11px] xc-muted">
                              {src.signal !== null && (
                                <span className="text-[#1d9bf0] font-semibold">{src.signal.toFixed(1)}/3</span>
                              )}
                              <span>♥ {formatCompactNumber(src.likes)}</span>
                              <button
                                type="button"
                                onClick={() => onOpenThread(src.id)}
                                className="text-[#1d9bf0] font-semibold hover:underline cursor-pointer"
                              >
                                Thread
                              </button>
                              <a
                                href={tweetUrl(src.author_handle, src.id)}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="xc-muted hover:text-[#1d9bf0]"
                                title="Open on X"
                              >
                                <ExternalLink className="w-3 h-3" />
                              </a>
                            </div>
                          </div>
                          <p className="mt-1 xc-text leading-snug">{src.text}</p>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="p-4 rounded-2xl border xc-border xc-elevated flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5 flex-wrap">
                <Wand2 className="w-4 h-4 text-[#1d9bf0]" />
                <span>
                  {activeProfile?.name || "AI Briefing"} ({llmInfo.effective_provider} · {llmInfo.effective_model})
                </span>
                <span className="px-2 py-0.5 rounded-full text-[10.5px] font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/25">
                  Reasoning:{" "}
                  {formatReasoningEffortLabel(
                    activeProfile?.reasoning_effort && activeProfile.reasoning_effort !== "inherit"
                      ? activeProfile.reasoning_effort
                      : llmInfo.effective_reasoning_effort
                  )}
                </span>
              </h2>
              <p className="text-xs xc-muted mt-0.5 leading-relaxed">
                {activeProfile ? (
                  <>
                    <strong className="xc-text capitalize">{activeProfile.style}</strong> · last{" "}
                    {activeProfile.window_hours}h · up to {activeProfile.max_posts} posts ·{" "}
                    {activeProfile.exclude_filtered ? "excludes filtered posts" : "includes filtered posts"}.
                  </>
                ) : (
                  "Generate an AI briefing from your top posts."
                )}{" "}
                Past runs are saved per profile so reloading never re-runs LLM calls.
              </p>
            </div>
            <button
              type="button"
              disabled={generatingAi || !activeProfile}
              onClick={() => activeProfile && void runGenerateForProfile(activeProfile.id)}
              className="px-4 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold shrink-0 cursor-pointer disabled:opacity-50"
            >
              {generatingAi ? "Generating…" : "Generate Now"}
            </button>
          </div>
        )}
      </section>

      {loading ? (
        <div className="py-16 text-center xc-muted text-sm">Building ranked digest…</div>
      ) : !digest ? null : (
        <>
          {/* Stats strip */}
          <div className="px-4 py-2.5 border-b xc-border xc-elevated flex flex-wrap items-center gap-4 text-xs xc-muted">
            <span>
              Scanned <strong className="xc-text">{digest.stats.scanned_tweets}</strong> posts
            </span>
            <span>
              Filtered out <strong className="text-amber-400">{digest.stats.excluded_by_filters}</strong>
            </span>
            <span>
              Surfaced <strong className="text-[#1d9bf0]">{digest.stats.digest_items}</strong> high-signal items
            </span>
            {digest.stats.unscored_tweets > 0 && (
              <span className="text-amber-300">
                {digest.stats.unscored_tweets} unscored
              </span>
            )}
          </div>

          {/* Repeated Themes across Multiple Accounts */}
          {digest.themes.length > 0 && (
            <section className="px-4 py-3.5 border-b xc-border">
              <h2 className="text-xs font-extrabold uppercase tracking-wider xc-muted flex items-center gap-1.5 mb-2.5">
                <Flame className="w-3.5 h-3.5 text-orange-400" />
                Converging Themes Across Accounts
              </h2>
              <div className="flex flex-wrap gap-2">
                {digest.themes.map((th) => (
                  <button
                    key={`${th.label}-${th.topic}`}
                    type="button"
                    onClick={() => onOpenSearch(th.label)}
                    className="px-3 py-1.5 rounded-xl border xc-border xc-elevated xc-hover text-left cursor-pointer"
                  >
                    <div className="text-xs font-bold xc-text">{th.label}</div>
                    <div className="text-[11px] xc-muted">
                      {th.author_count} accounts · avg {th.avg_signal.toFixed(1)}/3 · {th.topic.toUpperCase()}
                    </div>
                  </button>
                ))}
              </div>
            </section>
          )}

          {/* Grouped Topics */}
          {digest.stats.digest_items === 0 ? (
            <div className="m-6 p-8 rounded-2xl border xc-border xc-elevated text-center">
              <p className="text-sm font-bold xc-text">No high-signal items in this window yet</p>
              <p className="text-xs xc-muted mt-1">
                Refresh your For You or Following feed (with a TypeSafe Jev key configured) or lower the Signal threshold.
              </p>
            </div>
          ) : (
            topicsToShow.map((topicKey) => {
              const items = digest.topics[topicKey] || [];
              if (items.length === 0) return null;
              const meta = TOPIC_META[topicKey];
              return (
                <section key={topicKey}>
                  <div className="px-4 py-2.5 border-b xc-border xc-elevated flex items-center gap-2">
                    <span style={{ color: meta.accent }}>{meta.icon}</span>
                    <h2 className="text-sm font-extrabold xc-text">{meta.label}</h2>
                    <span className="text-xs xc-muted ml-auto">{items.length} posts</span>
                  </div>
                  {items.map((tweet) => (
                    <TweetCard
                      key={tweet.id}
                      item={{ tweet, filtered: false, reasons: [] }}
                      showSignalBadge
                      onOpenThread={onOpenThread}
                      onOpenAuthor={onOpenAuthor}
                      onOpenSearch={onOpenSearch}
                      onOpenImage={onOpenImage}
                      translation={translations[tweet.id] || null}
                      targetLang={targetLang}
                      translating={Boolean(translatingIds[tweet.id])}
                      translationError={translationErrors[tweet.id] || null}
                      onTranslateTweet={onTranslateTweet}
                    />
                  ))}
                </section>
              );
            })
          )}
        </>
      )}
    </div>
  );
};
