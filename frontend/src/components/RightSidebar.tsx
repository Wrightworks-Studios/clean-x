import React, { useState } from "react";
import {
  Filter,
  Globe,
  Image as ImageIcon,
  Infinity as InfinityIcon,
  Languages,
  MessageSquareOff,
  Plus,
  Search,
  Sparkles,
  Trash2,
  TrendingUp,
} from "lucide-react";
import type { DigestResponse, FilterRule } from "../types";
import { COMMON_LANGUAGES } from "../utils/format";
import { decodeHtmlEntities } from "../utils/htmlEntities";

interface RightSidebarProps {
  filters: FilterRule[];
  caughtByFilter: Record<string, number>;
  caughtByLang: Record<string, number>;
  excludedLangs: string[];
  infiniteScroll: boolean;
  filterComments: boolean;
  autoTranslate?: boolean;
  translateTargetLang?: string;
  translationLlmConfigured?: boolean;
  digestPreview: DigestResponse | null;
  onQuickAddFilter: (text: string) => Promise<void>;
  onToggleFilter: (filterId: string, enabled: boolean) => void;
  onToggleFilterMedia: (filterId: string, includeMedia: boolean) => void;
  onDeleteFilter: (filterId: string) => void;
  onToggleLang: (langCode: string) => void;
  onToggleInfiniteScroll: (enabled: boolean) => void;
  onToggleFilterComments: (enabled: boolean) => void;
  onToggleAutoTranslate?: (enabled: boolean) => void;
  onOpenTranslationSettings?: () => void;
  onOpenPresets: () => void;
  onSearchSubmit: (q: string) => void;
  onOpenDigest: () => void;
  onOpenThread: (tweetId: string) => void;
  isMobileSheet?: boolean;
}

export const RightSidebar: React.FC<RightSidebarProps> = ({
  filters,
  caughtByFilter,
  caughtByLang,
  excludedLangs,
  infiniteScroll,
  filterComments,
  autoTranslate = false,
  translateTargetLang = "en",
  translationLlmConfigured = false,
  digestPreview,
  onQuickAddFilter,
  onToggleFilter,
  onToggleFilterMedia,
  onDeleteFilter,
  onToggleLang,
  onToggleInfiniteScroll,
  onToggleFilterComments,
  onToggleAutoTranslate,
  onOpenTranslationSettings,
  onOpenPresets,
  onSearchSubmit,
  onOpenDigest,
  onOpenThread,
  isMobileSheet = false,
}) => {
  const [searchText, setSearchText] = useState("");
  const [quickFilterText, setQuickFilterText] = useState("");
  const [addingQuick, setAddingQuick] = useState(false);

  const handleQuickSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = quickFilterText.trim();
    if (!trimmed || addingQuick) return;
    setAddingQuick(true);
    try {
      await onQuickAddFilter(trimmed);
      setQuickFilterText("");
    } finally {
      setAddingQuick(false);
    }
  };

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (searchText.trim()) {
      onSearchSubmit(searchText.trim());
    }
  };

  const excludedSet = new Set(excludedLangs.map((l) => l.toLowerCase()));
  const anyVisionEnabled = filters.some((f) => f.enabled && f.include_media);
  const pulseItems = digestPreview
    ? (
        digestPreview.items && digestPreview.items.length > 0
          ? digestPreview.items
          : Object.values(digestPreview.topics || {}).flat()
      ).slice(0, 3)
    : [];

  return (
    <aside
      className={
        isMobileSheet
          ? "flex flex-col gap-4 p-4"
          : "hidden lg:flex flex-col gap-4 sticky top-0 h-[100dvh] self-start overflow-y-auto overscroll-contain xc-subtle-scroll w-[350px] px-5 py-3 shrink-0 border-l xc-border"
      }
    >
      {/* Search Bar */}
      {!isMobileSheet && (
        <form onSubmit={handleSearch} className="relative">
          <Search className="w-4 h-4 xc-muted absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Search X…"
            className="w-full pl-10 pr-4 py-2.5 rounded-full xc-elevated border xc-border text-sm xc-text placeholder:text-[var(--text-secondary)] focus:outline-none focus:border-[#1d9bf0]"
          />
        </form>
      )}

      {/* Quick Jev Filter Panel */}
      <section className="rounded-2xl border xc-border xc-elevated p-4">
        <div className="flex items-center justify-between mb-2.5">
          <h2 className="text-[15px] font-extrabold xc-text flex items-center gap-1.5">
            <Filter className="w-4 h-4 text-[#1d9bf0]" />
            Jev Live Filters
          </h2>
          <button
            type="button"
            onClick={onOpenPresets}
            className="text-xs font-bold text-[#1d9bf0] hover:underline flex items-center gap-1 cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            Presets
          </button>
        </div>

        {/* Instant "+ Add filter" bar */}
        <form onSubmit={handleQuickSubmit} className="flex items-center gap-1.5 mb-1.5">
          <input
            type="text"
            value={quickFilterText}
            onChange={(e) => setQuickFilterText(e.target.value)}
            placeholder='e.g. "Accounts with usernames from [country]"'
            className="flex-1 min-w-0 px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text placeholder:text-[var(--text-secondary)] focus:outline-none focus:border-[#1d9bf0]"
          />
          <button
            type="submit"
            disabled={addingQuick || quickFilterText.trim().length < 3}
            className="p-2 rounded-xl bg-[#1d9bf0] text-white hover:bg-[#1a8cd8] disabled:opacity-40 cursor-pointer shrink-0"
            title="Create custom Jev filter & run instant backfill"
          >
            <Plus className="w-4 h-4" />
          </button>
        </form>
        <p className="text-[10.5px] xc-muted mb-3 leading-snug">
          Filter by <strong className="xc-text">topic, tone, visual media,</strong> or{" "}
          <strong className="xc-text">author username/origin</strong>.
        </p>

        {/* Active Filter List — pure On/Off rows with caught count & Vision toggle */}
        {filters.length === 0 ? (
          <div className="text-center py-4 px-2 rounded-xl border border-dashed xc-border">
            <p className="text-xs xc-muted mb-2">
              No custom Jev filters yet. Type a rule above or pick a 1-click starter preset.
            </p>
            <button
              type="button"
              onClick={onOpenPresets}
              className="px-3 py-1.5 rounded-full text-xs font-bold bg-[#1d9bf0] text-white hover:bg-[#1a8cd8] cursor-pointer"
            >
              Browse 8 Starter Presets
            </button>
          </div>
        ) : (
          <div className="flex flex-col gap-2 max-h-[340px] overflow-y-auto pr-0.5">
            {filters.map((rule) => {
              const caught = caughtByFilter[rule.id] || 0;
              return (
                <div
                  key={rule.id}
                  className={`px-2.5 py-2 rounded-xl border xc-border xc-bg flex items-center justify-between gap-2 transition ${
                    rule.enabled ? "" : "opacity-55"
                  }`}
                >
                  <div className="flex items-center gap-2 min-w-0 flex-1" title={rule.prompt}>
                    <span
                      className="w-2 h-2 rounded-full shrink-0"
                      style={{ backgroundColor: rule.color }}
                    />
                    <span className="text-xs font-bold xc-text truncate">{rule.name}</span>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    <span
                      className={`min-w-[20px] text-center text-[11px] font-semibold px-1.5 py-0.5 rounded-full ${
                        caught > 0 ? "bg-amber-500/15 text-amber-400" : "xc-elevated xc-muted"
                      }`}
                      title="Caught on current timeline"
                    >
                      {caught}
                    </span>

                    <button
                      type="button"
                      onClick={() => onToggleFilterMedia(rule.id, !rule.include_media)}
                      aria-pressed={rule.include_media}
                      aria-label={`Toggle Jev Vision for ${rule.name}`}
                      title={
                        rule.include_media
                          ? "Jev Vision On — evaluating attached images & video thumbnails"
                          : "Enable Jev Vision for attached images & video thumbnails"
                      }
                      className={`p-1 rounded-full border transition cursor-pointer ${
                        rule.include_media
                          ? "bg-violet-500/20 border-violet-500/50 text-violet-300"
                          : "xc-elevated xc-border xc-muted hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <ImageIcon className="w-3.5 h-3.5" />
                    </button>

                    <button
                      type="button"
                      role="switch"
                      aria-checked={rule.enabled}
                      aria-label={`Toggle ${rule.name} filter`}
                      onClick={() => onToggleFilter(rule.id, !rule.enabled)}
                      title={rule.enabled ? "Filter On — click to turn off" : "Filter Off — click to turn on"}
                      className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
                        rule.enabled ? "bg-[#1d9bf0]" : "xc-switch-off"
                      }`}
                    >
                      <span
                        className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform ${
                          rule.enabled ? "translate-x-[19px]" : "translate-x-[3px]"
                        }`}
                      />
                    </button>

                    <button
                      type="button"
                      onClick={() => onDeleteFilter(rule.id)}
                      className="xc-muted opacity-50 hover:opacity-100 hover:text-rose-400 p-0.5 transition cursor-pointer"
                      title="Delete filter"
                      aria-label={`Delete ${rule.name}`}
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {anyVisionEnabled && (
          <p className="mt-2.5 pt-2 border-t xc-border text-[10px] xc-muted leading-snug">
            <span className="font-bold text-violet-300">Jev Vision</span> uses TypeSafe’s opt-in{" "}
            <code className="text-[9.5px]">TypeSafe-Danger-Zone-Images</code> preview and only runs on posts with images or video thumbnails.
          </p>
        )}
      </section>

      {/* Quick Feed Behavior Toggles */}
      <section className="rounded-2xl border xc-border xc-elevated p-3.5 flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-bold xc-text flex items-center gap-1.5">
            <InfinityIcon className="w-3.5 h-3.5 text-[#1d9bf0]" />
            Infinite scroll
          </span>
          <button
            type="button"
            role="switch"
            aria-checked={infiniteScroll}
            onClick={() => onToggleInfiniteScroll(!infiniteScroll)}
            className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border transition cursor-pointer ${
              infiniteScroll
                ? "bg-[#1d9bf0]/15 border-[#1d9bf0]/40 text-[#1d9bf0]"
                : "xc-bg xc-border xc-muted"
            }`}
          >
            {infiniteScroll ? "On" : "Off"}
          </button>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-bold xc-text flex items-center gap-1.5">
            <MessageSquareOff className="w-3.5 h-3.5 text-emerald-400" />
            Filter thread replies
          </span>
          <button
            type="button"
            role="switch"
            aria-checked={filterComments}
            onClick={() => onToggleFilterComments(!filterComments)}
            className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border transition cursor-pointer ${
              filterComments
                ? "bg-emerald-500/15 border-emerald-500/40 text-emerald-400"
                : "xc-bg xc-border xc-muted"
            }`}
          >
            {filterComments ? "On" : "Off"}
          </button>
        </div>
      </section>

      {/* Zero-Cost Native Language Filter Chips */}
      <section className="rounded-2xl border xc-border xc-elevated p-4">
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
            <Globe className="w-4 h-4 text-cyan-400" />
            Hide Languages
          </h3>
          <span className="text-[10px] font-bold uppercase tracking-wider text-emerald-400">
            $0 Local
          </span>
        </div>
        <p className="text-[11px] xc-muted mb-2.5">
          Click to hide posts tagged in these languages before Jev scoring.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {COMMON_LANGUAGES.slice(0, 10).map((lang) => {
            const active = excludedSet.has(lang.code);
            const caught = caughtByLang[lang.code] || 0;
            return (
              <button
                key={lang.code}
                type="button"
                onClick={() => onToggleLang(lang.code)}
                className={`px-2.5 py-1 rounded-full text-xs font-semibold border transition cursor-pointer ${
                  active
                    ? "bg-cyan-500/20 border-cyan-500/50 text-cyan-300"
                    : "xc-bg xc-border xc-muted hover:text-[var(--text-primary)]"
                }`}
                title={lang.label}
              >
                {lang.code.toUpperCase()}
                {caught > 0 ? ` · ${caught}` : ""}
              </button>
            );
          })}
        </div>

        {onToggleAutoTranslate && (
          <div className="mt-3 pt-3 border-t xc-border flex flex-col gap-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-bold xc-text flex items-center gap-1.5 min-w-0">
                <Languages className="w-3.5 h-3.5 text-[#1d9bf0] shrink-0" />
                <span className="truncate">
                  Auto-translate → {(translateTargetLang || "en").toUpperCase()}
                </span>
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={autoTranslate}
                aria-label="Toggle Auto-Translate"
                onClick={() => onToggleAutoTranslate(!autoTranslate)}
                className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border transition cursor-pointer shrink-0 ${
                  autoTranslate
                    ? "bg-[#1d9bf0]/15 border-[#1d9bf0]/40 text-[#1d9bf0]"
                    : "xc-bg xc-border xc-muted"
                }`}
              >
                {autoTranslate ? "On" : "Off"}
              </button>
            </div>
            <p className="text-[10.5px] xc-muted leading-snug">
              Translates allowed non-{(translateTargetLang || "en").toUpperCase()} posts via your AI Digest key (reasoning off, cached in SQLite).
            </p>
            {!translationLlmConfigured && (
              <div className="text-[10.5px] text-amber-400 flex items-center justify-between gap-2">
                <span>AI Digest key required</span>
                {onOpenTranslationSettings && (
                  <button
                    type="button"
                    onClick={onOpenTranslationSettings}
                    className="text-[#1d9bf0] font-semibold hover:underline cursor-pointer shrink-0"
                  >
                    Configure →
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      {/* High-Signal Pulse Mini-Card */}
      <section className="rounded-2xl border xc-border xc-elevated p-4">
        <div className="flex items-center justify-between mb-2.5">
          <h3 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
            <TrendingUp className="w-4 h-4 text-[#1d9bf0]" />
            High-Signal Pulse
          </h3>
          <button
            type="button"
            onClick={onOpenDigest}
            className="text-xs font-bold text-[#1d9bf0] hover:underline cursor-pointer"
          >
            Full Digest
          </button>
        </div>

        {pulseItems.length === 0 ? (
          <p className="text-xs xc-muted leading-relaxed">
            Pick an optional digest preset on the Digests tab and refresh your timeline to surface curated high-signal stories here.
          </p>
        ) : (
          <div className="flex flex-col gap-2.5">
            {pulseItems.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => onOpenThread(item.id)}
                className="text-left p-2.5 rounded-xl xc-bg border xc-border xc-hover transition cursor-pointer"
              >
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span className="font-bold uppercase tracking-wider text-[#1d9bf0] truncate">
                    {item.digest_topic || "Digest"}
                  </span>
                  <span className="xc-muted shrink-0">
                    @{item.author.screenName} · {(item.digest_signal ?? item.scores?.signal ?? 0).toFixed(1)}/3
                  </span>
                </div>
                <p className="mt-1 text-xs xc-text line-clamp-2 leading-snug">
                  {decodeHtmlEntities(item.text)}
                </p>
              </button>
            ))}
          </div>
        )}
      </section>
    </aside>
  );
};
