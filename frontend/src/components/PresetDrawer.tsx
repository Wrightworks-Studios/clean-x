import React, { useState } from "react";
import { Check, Plus, Sparkles, X } from "lucide-react";
import type { FilterPreset, FilterRule } from "../types";

interface PresetDrawerProps {
  open: boolean;
  presets: FilterPreset[];
  existingFilters: FilterRule[];
  onClose: () => void;
  onAddPreset: (presetKey: string) => Promise<void>;
}

export const PresetDrawer: React.FC<PresetDrawerProps> = ({
  open,
  presets,
  existingFilters,
  onClose,
  onAddPreset,
}) => {
  const [addingKey, setAddingKey] = useState<string | null>(null);
  if (!open) return null;

  const activeKeys = new Set(existingFilters.map((f) => f.preset_key).filter(Boolean));

  const handleAdd = async (key: string) => {
    setAddingKey(key);
    try {
      await onAddPreset(key);
    } finally {
      setAddingKey(null);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[60] bg-black/70 backdrop-blur-xs flex items-center justify-center px-4 pt-[calc(1rem+var(--xc-safe-top)+var(--xc-safe-top-extra))] pb-[calc(1rem+var(--xc-safe-bottom))]"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl max-h-[85vh] flex flex-col rounded-2xl border xc-border xc-bg shadow-2xl overflow-hidden"
      >
        <div className="px-5 py-4 border-b xc-border flex items-center justify-between">
          <div>
            <h2 className="text-lg font-extrabold xc-text flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-[#1d9bf0]" />
              Starter Preset Library
            </h2>
            <p className="text-xs xc-muted mt-0.5">
              1-click TypeSafe Jev Noul rules. Shared household cache means everyone using a preset scores each tweet once.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full xc-hover xc-muted cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-4 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 gap-3">
          {presets.map((preset) => {
            const added = activeKeys.has(preset.preset_key);
            const busy = addingKey === preset.preset_key;
            return (
              <div
                key={preset.preset_key}
                className="p-3.5 rounded-xl border xc-border xc-elevated flex flex-col justify-between gap-3"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className="inline-block w-2.5 h-2.5 rounded-full shrink-0"
                      style={{ backgroundColor: preset.color }}
                    />
                    <span className="font-bold text-sm xc-text flex-1 truncate">{preset.name}</span>
                    <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full border xc-border xc-muted">
                      {preset.category}
                    </span>
                  </div>
                  <p className="text-xs xc-muted mt-2 leading-relaxed">{preset.description}</p>
                </div>

                <div className="flex items-center justify-between pt-2 border-t xc-border">
                  <span className="text-[11px] xc-muted">
                    1-click On/Off · Shared cache
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleAdd(preset.preset_key)}
                    className={`px-3 py-1 rounded-full text-xs font-bold flex items-center gap-1 cursor-pointer transition ${
                      added
                        ? "bg-emerald-500/15 text-emerald-400 border border-emerald-500/30"
                        : "bg-[#1d9bf0] text-white hover:bg-[#1a8cd8]"
                    }`}
                  >
                    {added ? (
                      <>
                        <Check className="w-3.5 h-3.5" />
                        <span>Added</span>
                      </>
                    ) : busy ? (
                      <span>Adding…</span>
                    ) : (
                      <>
                        <Plus className="w-3.5 h-3.5" />
                        <span>Add</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
