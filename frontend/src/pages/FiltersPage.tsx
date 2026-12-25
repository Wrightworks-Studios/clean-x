import React, { useRef, useState } from "react";
import {
  Filter,
  Globe,
  Image as ImageIcon,
  Pencil,
  Plus,
  RefreshCw,
  ShieldBan,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api";
import type { FilterRule, UserPublic } from "../types";
import { useHeadroom } from "../hooks/useHeadroom";
import { StandaloneStatusBarScrim } from "../components/StandaloneStatusBarScrim";
import { COMMON_LANGUAGES } from "../utils/format";

interface FiltersPageProps {
  user: UserPublic;
  filters: FilterRule[];
  onRefreshFilters: () => Promise<void>;
  onUpdateUser: (user: UserPublic) => void;
  onToggleFilter: (filterId: string, enabled: boolean) => void;
  onToggleFilterMedia: (filterId: string, includeMedia: boolean) => void;
  onDeleteFilter: (filterId: string) => void;
  onOpenPresets: () => void;
  overlayOpen?: boolean;
  headroomResetKey?: number;
}

const COLORS = ["#ef4444", "#f97316", "#eab308", "#a855f7", "#ec4899", "#06b6d4", "#10b981", "#6366f1"];

interface EditFilterDraft {
  name: string;
  prompt: string;
  examplesText: string;
  exclusionsText: string;
  color: string;
  includeMedia: boolean;
  enabled: boolean;
}

export const FiltersPage: React.FC<FiltersPageProps> = ({
  user,
  filters,
  onRefreshFilters,
  onUpdateUser,
  onToggleFilter,
  onToggleFilterMedia,
  onDeleteFilter,
  onOpenPresets,
  overlayOpen = false,
  headroomResetKey = 0,
}) => {
  const headerRef = useRef<HTMLElement | null>(null);
  const headroom = useHeadroom({
    headerRef,
    enabled: !overlayOpen,
    resetKey: headroomResetKey,
  });
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [examplesText, setExamplesText] = useState("");
  const [exclusionsText, setExclusionsText] = useState("");
  const [color, setColor] = useState(COLORS[0]);
  const [includeMedia, setIncludeMedia] = useState(false);
  const [enabled, setEnabled] = useState(true);
  const [creating, setCreating] = useState(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<EditFilterDraft | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);

  const [rescoring, setRescoring] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const [newHandle, setNewHandle] = useState("");
  const [newKeyword, setNewKeyword] = useState("");

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !prompt.trim()) return;
    setCreating(true);
    setNotice(null);
    try {
      const res = await api.createFilter({
        name: name.trim(),
        prompt: prompt.trim(),
        examples: examplesText.split("\n").map((s) => s.trim()).filter(Boolean),
        exclusions: exclusionsText.split("\n").map((s) => s.trim()).filter(Boolean),
        color,
        enabled,
        include_media: includeMedia,
      });
      setName("");
      setPrompt("");
      setExamplesText("");
      setExclusionsText("");
      setIncludeMedia(false);
      setEnabled(true);
      await onRefreshFilters();
      setNotice(
        res.backfill_job?.status === "running"
          ? `Filter "${res.filter.name}" created — live Jev backfill running across ${res.backfill_job.total} cached posts!`
          : `Filter "${res.filter.name}" created.`
      );
    } finally {
      setCreating(false);
    }
  };

  const startEditing = (rule: FilterRule) => {
    setEditingId(rule.id);
    setEditDraft({
      name: rule.name,
      prompt: rule.prompt,
      examplesText: rule.examples.join("\n"),
      exclusionsText: rule.exclusions.join("\n"),
      color: rule.color || COLORS[0],
      includeMedia: rule.include_media,
      enabled: rule.enabled,
    });
    setNotice(null);
  };

  const cancelEditing = () => {
    setEditingId(null);
    setEditDraft(null);
  };

  const handleSaveEdit = async (e: React.FormEvent, filterId: string) => {
    e.preventDefault();
    if (!editDraft || !editDraft.name.trim() || !editDraft.prompt.trim()) return;
    setSavingEdit(true);
    setNotice(null);
    try {
      const res = await api.updateFilter(filterId, {
        name: editDraft.name.trim(),
        prompt: editDraft.prompt.trim(),
        examples: editDraft.examplesText.split("\n").map((s) => s.trim()).filter(Boolean),
        exclusions: editDraft.exclusionsText.split("\n").map((s) => s.trim()).filter(Boolean),
        color: editDraft.color,
        include_media: editDraft.includeMedia,
        enabled: editDraft.enabled,
      });
      await onRefreshFilters();
      setEditingId(null);
      setEditDraft(null);
      setNotice(
        res.backfill_job?.status === "running"
          ? `Updated "${res.filter.name}" — live Jev backfill running across ${res.backfill_job.total} cached posts!`
          : `Updated "${res.filter.name}".`
      );
    } finally {
      setSavingEdit(false);
    }
  };

  const handleRescore = async () => {
    setRescoring(true);
    setNotice(null);
    try {
      const res = await api.rescoreCached();
      setNotice(
        res.jev_configured
          ? `Rescored ${res.scored_via_api} tweets (${res.cache_hits} household cache hits${res.resolved_model ? ` · ${res.resolved_model}` : ""}).`
          : "Add a TypeSafe API key in Settings to run Jev scoring."
      );
    } finally {
      setRescoring(false);
    }
  };

  const updateLocal = async (patch: Record<string, unknown>) => {
    const res = await api.updateSettings(patch);
    onUpdateUser(res.user);
  };

  const toggleLang = (code: string) => {
    const next = user.excluded_langs.includes(code)
      ? user.excluded_langs.filter((c) => c !== code)
      : [...user.excluded_langs, code];
    updateLocal({ excluded_langs: next });
  };

  const addMutedHandle = (e: React.FormEvent) => {
    e.preventDefault();
    const clean = newHandle.trim().replace(/^@/, "").toLowerCase();
    if (!clean || user.muted_handles.includes(clean)) return;
    setNewHandle("");
    updateLocal({ muted_handles: [...user.muted_handles, clean] });
  };

  const addMutedKeyword = (e: React.FormEvent) => {
    e.preventDefault();
    const clean = newKeyword.trim();
    if (!clean || user.muted_keywords.includes(clean)) return;
    setNewKeyword("");
    updateLocal({ muted_keywords: [...user.muted_keywords, clean] });
  };

  return (
    <div className="flex flex-col min-h-[100dvh] xc-pb-mobile-nav md:pb-8">
      <StandaloneStatusBarScrim visible={headroom.hidden} />
      <header
        ref={headerRef}
        className={`sticky top-0 z-20 xc-header xc-safe-top border-b xc-border xc-headroom md:translate-y-0${
          headroom.hidden ? " xc-headroom-hidden" : ""
        }`}
        data-headroom-hidden={headroom.hidden ? "true" : "false"}
      >
        <div className="px-4 py-3.5 flex items-center justify-between gap-2">
          <div>
            <h1 className="text-lg font-extrabold xc-text flex items-center gap-2">
              <Filter className="w-5 h-5 text-[#1d9bf0]" />
              Custom Filters
            </h1>
            <p className="text-xs xc-muted mt-0.5">
              Simple On/Off rules powered by $0 local fast filters and TypeSafe Jev
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onOpenPresets}
              className="px-3 py-1.5 rounded-full bg-[#1d9bf0] text-white text-xs font-bold flex items-center gap-1 cursor-pointer"
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span>Presets</span>
            </button>
            <button
              type="button"
              disabled={rescoring}
              onClick={() => {
                headroom.reset();
                void handleRescore();
              }}
              className="px-3 py-1.5 rounded-full border xc-border xc-hover text-xs font-bold xc-text flex items-center gap-1 cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${rescoring ? "animate-spin" : ""}`} />
              <span>Rescore</span>
            </button>
          </div>
        </div>
      </header>

      <div className="p-4 flex flex-col gap-5">
        {notice && (
          <div className="px-3.5 py-2.5 rounded-xl bg-[#1d9bf0]/15 border border-[#1d9bf0]/30 text-xs text-[#1d9bf0]">
            {notice}
          </div>
        )}

        {/* Create New Jev Filter */}
        <form onSubmit={handleCreate} className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
          <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
            <Plus className="w-4 h-4 text-[#1d9bf0]" />
            New TypeSafe Jev Noul Filter
          </h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold xc-muted mb-1">Name</label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Superhero / MCU"
                className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold xc-muted mb-1">Badge Color</label>
              <div className="flex items-center gap-2 h-[38px]">
                {COLORS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setColor(c)}
                    style={{ backgroundColor: c }}
                    aria-label={`Select color ${c}`}
                    className={`w-5 h-5 rounded-full cursor-pointer transition ${
                      color === c ? "ring-2 ring-white scale-110" : "opacity-60 hover:opacity-90"
                    }`}
                  />
                ))}
              </div>
            </div>
          </div>

          <div>
            <label className="block text-xs font-semibold xc-muted mb-1">
              What to filter out (plain-English rule)
            </label>
            <textarea
              required
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder='Is this post about Marvel/DC, rage bait, visual memes, or from accounts with usernames/display names from [country]?'
              className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
            />
            <p className="mt-1 text-[11px] xc-muted leading-snug">
              Filter by <strong className="xc-text">topic, tone, visual media,</strong> or{" "}
              <strong className="xc-text">author username/origin</strong>. If a filter catches too much or too little, simply refine the wording or add examples/exclusions below.
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold xc-muted mb-1">Examples to catch (optional, 1 per line)</label>
              <textarea
                rows={2}
                value={examplesText}
                onChange={(e) => setExamplesText(e.target.value)}
                placeholder="New #AvengersDoomsday teaser trailer..."
                className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold xc-muted mb-1">Exclusions to keep (optional, 1 per line)</label>
              <textarea
                rows={2}
                value={exclusionsText}
                onChange={(e) => setExclusionsText(e.target.value)}
                placeholder="General film industry or non-superhero cinema"
                className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 p-2.5 rounded-xl xc-bg border xc-border">
            <div className="flex flex-col gap-0.5">
              <label className="flex items-center gap-2 cursor-pointer text-xs">
                <input
                  type="checkbox"
                  checked={includeMedia}
                  onChange={(e) => setIncludeMedia(e.target.checked)}
                  className="accent-violet-500 w-3.5 h-3.5"
                />
                <ImageIcon className="w-3.5 h-3.5 text-violet-400 shrink-0" />
                <span className="font-semibold xc-text">Evaluate images & video thumbnails (Jev Vision)</span>
              </label>
              <span className="text-[10px] xc-muted pl-5">
                Opt-in <code className="text-violet-300">TypeSafe-Danger-Zone-Images</code> preview · media posts only
              </span>
            </div>

            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold xc-muted">{enabled ? "On" : "Off"}</span>
              <button
                type="button"
                role="switch"
                aria-checked={enabled}
                aria-label="Enable new filter"
                onClick={() => setEnabled((prev) => !prev)}
                className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
                  enabled ? "bg-[#1d9bf0]" : "xc-switch-off"
                }`}
              >
                <span
                  className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform ${
                    enabled ? "translate-x-[19px]" : "translate-x-[3px]"
                  }`}
                />
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={creating}
            className="self-start px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
          >
            {creating ? "Creating & Starting Backfill…" : "Create Filter & Backfill Feed"}
          </button>
        </form>

        {/* Active Custom Filters */}
        <section className="flex flex-col gap-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-extrabold xc-text">Your Jev Filters ({filters.length})</h2>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10.5px] bg-violet-500/10 border border-violet-500/25 text-violet-300">
              <ImageIcon className="w-3 h-3" />
              Vision uses opt-in TypeSafe-Danger-Zone-Images (media posts only)
            </span>
          </div>
          {filters.length === 0 ? (
            <p className="text-xs xc-muted">No custom Jev filters added yet.</p>
          ) : (
            filters.map((rule) => {
              const isEditing = editingId === rule.id && editDraft !== null;
              if (isEditing) {
                return (
                  <form
                    key={rule.id}
                    onSubmit={(e) => void handleSaveEdit(e, rule.id)}
                    className="p-4 rounded-2xl border border-[#1d9bf0]/50 xc-elevated flex flex-col gap-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-extrabold xc-text flex items-center gap-1.5">
                        <Pencil className="w-3.5 h-3.5 text-[#1d9bf0]" />
                        Edit Filter
                      </span>
                      <button
                        type="button"
                        onClick={cancelEditing}
                        className="p-1 rounded-full xc-hover xc-muted cursor-pointer"
                        aria-label="Cancel editing"
                      >
                        <X className="w-4 h-4" />
                      </button>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="block text-xs font-semibold xc-muted mb-1">Name</label>
                        <input
                          type="text"
                          required
                          value={editDraft.name}
                          onChange={(e) => setEditDraft({ ...editDraft, name: e.target.value })}
                          className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-semibold xc-muted mb-1">Badge Color</label>
                        <div className="flex items-center gap-2 h-[38px]">
                          {COLORS.map((c) => (
                            <button
                              key={c}
                              type="button"
                              onClick={() => setEditDraft({ ...editDraft, color: c })}
                              style={{ backgroundColor: c }}
                              aria-label={`Select color ${c}`}
                              className={`w-5 h-5 rounded-full cursor-pointer transition ${
                                editDraft.color === c ? "ring-2 ring-white scale-110" : "opacity-60 hover:opacity-90"
                              }`}
                            />
                          ))}
                        </div>
                      </div>
                    </div>

                    <div>
                      <label className="block text-xs font-semibold xc-muted mb-1">
                        What to filter out (plain-English rule)
                      </label>
                      <textarea
                        required
                        rows={2}
                        value={editDraft.prompt}
                        onChange={(e) => setEditDraft({ ...editDraft, prompt: e.target.value })}
                        className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
                      />
                      <p className="mt-1 text-[11px] xc-muted">
                        Tip: Refine the wording or examples/exclusions if this filter catches too much or too little. Saving a rule change automatically re-scores recent cached posts.
                      </p>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="block text-xs font-semibold xc-muted mb-1">
                          Examples to catch (optional, 1 per line)
                        </label>
                        <textarea
                          rows={2}
                          value={editDraft.examplesText}
                          onChange={(e) => setEditDraft({ ...editDraft, examplesText: e.target.value })}
                          className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-semibold xc-muted mb-1">
                          Exclusions to keep (optional, 1 per line)
                        </label>
                        <textarea
                          rows={2}
                          value={editDraft.exclusionsText}
                          onChange={(e) => setEditDraft({ ...editDraft, exclusionsText: e.target.value })}
                          className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text focus:outline-none focus:border-[#1d9bf0]"
                        />
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 p-2.5 rounded-xl xc-bg border xc-border">
                      <label className="flex items-center gap-2 cursor-pointer text-xs">
                        <input
                          type="checkbox"
                          checked={editDraft.includeMedia}
                          onChange={(e) => setEditDraft({ ...editDraft, includeMedia: e.target.checked })}
                          className="accent-violet-500 w-3.5 h-3.5"
                        />
                        <ImageIcon className="w-3.5 h-3.5 text-violet-400 shrink-0" />
                        <span className="font-semibold xc-text">Evaluate images & video thumbnails (Jev Vision)</span>
                      </label>

                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold xc-muted">{editDraft.enabled ? "On" : "Off"}</span>
                        <button
                          type="button"
                          role="switch"
                          aria-checked={editDraft.enabled}
                          aria-label={`Toggle ${editDraft.name || rule.name}`}
                          onClick={() => setEditDraft({ ...editDraft, enabled: !editDraft.enabled })}
                          className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
                            editDraft.enabled ? "bg-[#1d9bf0]" : "xc-switch-off"
                          }`}
                        >
                          <span
                            className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform ${
                              editDraft.enabled ? "translate-x-[19px]" : "translate-x-[3px]"
                            }`}
                          />
                        </button>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="submit"
                        disabled={savingEdit}
                        className="px-4 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                      >
                        {savingEdit ? "Saving…" : "Save Changes"}
                      </button>
                      <button
                        type="button"
                        onClick={cancelEditing}
                        className="px-4 py-1.5 rounded-full border xc-border xc-hover text-xs font-bold xc-muted cursor-pointer"
                      >
                        Cancel
                      </button>
                    </div>
                  </form>
                );
              }

              return (
                <div
                  key={rule.id}
                  className={`p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-2 transition ${
                    rule.enabled ? "" : "opacity-65"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: rule.color }} />
                      <span className="font-bold text-sm xc-text truncate">{rule.name}</span>
                      {!rule.enabled && (
                        <span className="text-[10px] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded-full xc-bg border xc-border xc-muted">
                          Off
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        type="button"
                        onClick={() => onToggleFilterMedia(rule.id, !rule.include_media)}
                        aria-pressed={rule.include_media}
                        title="Evaluate attached images & video thumbnails with Jev Vision"
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-bold border transition cursor-pointer ${
                          rule.include_media
                            ? "bg-violet-500/20 border-violet-500/50 text-violet-300"
                            : "xc-bg xc-border xc-muted hover:text-[var(--text-primary)]"
                        }`}
                      >
                        <ImageIcon className="w-3.5 h-3.5" />
                        <span>{rule.include_media ? "Vision On" : "Vision"}</span>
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
                        onClick={() => startEditing(rule)}
                        className="p-1.5 rounded-full xc-muted hover:text-[#1d9bf0] xc-hover cursor-pointer"
                        title="Edit wording & options"
                        aria-label={`Edit ${rule.name}`}
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteFilter(rule.id)}
                        className="p-1.5 rounded-full xc-muted hover:text-rose-400 xc-hover cursor-pointer"
                        title="Delete filter"
                        aria-label={`Delete ${rule.name}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                  <p className="text-xs xc-muted leading-relaxed">{rule.prompt}</p>
                  {(rule.examples.length > 0 || rule.exclusions.length > 0) && (
                    <div className="flex flex-wrap items-center gap-2 text-[11px] xc-muted">
                      {rule.examples.length > 0 && (
                        <span>
                          {rule.examples.length} {rule.examples.length === 1 ? "example" : "examples"}
                        </span>
                      )}
                      {rule.examples.length > 0 && rule.exclusions.length > 0 && <span>·</span>}
                      {rule.exclusions.length > 0 && (
                        <span>
                          {rule.exclusions.length} {rule.exclusions.length === 1 ? "exclusion" : "exclusions"}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </section>

        {/* Zero-Cost Local Fast Filters */}
        <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
              <ShieldBan className="w-4 h-4 text-emerald-400" />
              Zero-Cost Local Fast Filters
            </h2>
            <span className="text-[11px] font-semibold text-emerald-400">Runs before Jev ($0)</span>
          </div>

          <label className="flex items-center justify-between gap-3 cursor-pointer">
            <div>
              <div className="text-sm font-semibold xc-text">Filter Promoted / Ad Posts</div>
              <div className="text-xs xc-muted">Automatically hides tweets flagged as promoted</div>
            </div>
            <input
              type="checkbox"
              checked={user.filter_promoted}
              onChange={(e) => updateLocal({ filter_promoted: e.target.checked })}
              className="accent-[#1d9bf0] w-4 h-4"
            />
          </label>

          {/* Language Exclusions */}
          <div>
            <div className="text-xs font-bold xc-text flex items-center gap-1.5 mb-2">
              <Globe className="w-3.5 h-3.5 text-cyan-400" />
              Excluded Languages
            </div>
            <div className="flex flex-wrap gap-1.5">
              {COMMON_LANGUAGES.map((lang) => {
                const active = user.excluded_langs.includes(lang.code);
                return (
                  <button
                    key={lang.code}
                    type="button"
                    onClick={() => toggleLang(lang.code)}
                    className={`px-2.5 py-1 rounded-full text-xs font-semibold border cursor-pointer ${
                      active
                        ? "bg-cyan-500/20 border-cyan-500/50 text-cyan-300"
                        : "xc-bg xc-border xc-muted"
                    }`}
                  >
                    {lang.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Muted Handles */}
          <div>
            <div className="text-xs font-bold xc-text mb-1.5">Muted @handles</div>
            <form onSubmit={addMutedHandle} className="flex gap-2 mb-2">
              <input
                type="text"
                value={newHandle}
                onChange={(e) => setNewHandle(e.target.value)}
                placeholder="@handle"
                className="flex-1 px-3 py-1.5 rounded-xl xc-bg border xc-border text-xs xc-text"
              />
              <button type="submit" className="px-3 py-1.5 rounded-xl bg-[#1d9bf0] text-white text-xs font-bold cursor-pointer">
                Mute
              </button>
            </form>
            <div className="flex flex-wrap gap-1.5">
              {user.muted_handles.map((h) => (
                <span key={h} className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs xc-bg border xc-border xc-text">
                  @{h}
                  <button
                    type="button"
                    onClick={() => updateLocal({ muted_handles: user.muted_handles.filter((x) => x !== h) })}
                    className="xc-muted hover:text-rose-400 cursor-pointer"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          </div>

          {/* Muted Keywords */}
          <div>
            <div className="text-xs font-bold xc-text mb-1.5">Muted Keywords</div>
            <form onSubmit={addMutedKeyword} className="flex gap-2 mb-2">
              <input
                type="text"
                value={newKeyword}
                onChange={(e) => setNewKeyword(e.target.value)}
                placeholder="keyword or phrase"
                className="flex-1 px-3 py-1.5 rounded-xl xc-bg border xc-border text-xs xc-text"
              />
              <button type="submit" className="px-3 py-1.5 rounded-xl bg-[#1d9bf0] text-white text-xs font-bold cursor-pointer">
                Mute
              </button>
            </form>
            <div className="flex flex-wrap gap-1.5">
              {user.muted_keywords.map((kw) => (
                <span key={kw} className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs xc-bg border xc-border xc-text">
                  {kw}
                  <button
                    type="button"
                    onClick={() => updateLocal({ muted_keywords: user.muted_keywords.filter((x) => x !== kw) })}
                    className="xc-muted hover:text-rose-400 cursor-pointer"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          </div>
        </section>
      </div>
    </div>
  );
};
