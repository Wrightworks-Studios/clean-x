import React from "react";
import { Eye, EyeOff, Filter, Sparkles } from "lucide-react";
import type { PeekMode } from "../types";

interface PeekControlBarProps {
  peekMode: PeekMode;
  onChangeMode: (mode: PeekMode) => void;
  shownCount: number;
  filteredCount: number;
  progressLabel?: string | null;
  progressPct?: number | null;
}

export const PeekControlBar: React.FC<PeekControlBarProps> = ({
  peekMode,
  onChangeMode,
  shownCount,
  filteredCount,
  progressLabel,
  progressPct,
}) => {
  const buttons: Array<{ mode: PeekMode; label: string; icon: React.ReactNode }> = [
    { mode: "clean", label: "Clean", icon: <EyeOff className="w-3.5 h-3.5" /> },
    { mode: "peek", label: "Peek Filtered", icon: <Eye className="w-3.5 h-3.5" /> },
    { mode: "only", label: "Only Filtered", icon: <Filter className="w-3.5 h-3.5" /> },
  ];

  return (
    <div className="px-4 py-2 border-b xc-border flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div
          className="inline-flex items-center p-0.5 rounded-full border xc-border xc-elevated"
          role="group"
          aria-label="Filter visibility mode"
        >
          {buttons.map((btn) => {
            const active = peekMode === btn.mode;
            return (
              <button
                key={btn.mode}
                type="button"
                onClick={() => onChangeMode(btn.mode)}
                className={`px-3 py-1 rounded-full text-xs font-semibold flex items-center gap-1.5 transition cursor-pointer ${
                  active
                    ? "bg-[#1d9bf0] text-white shadow-sm"
                    : "xc-muted hover:text-[var(--text-primary)]"
                }`}
              >
                {btn.icon}
                <span>{btn.label}</span>
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-2 text-xs">
          <span className="xc-muted font-medium">
            <strong className="xc-text">{shownCount}</strong> shown ·{" "}
            <strong className={filteredCount > 0 ? "text-amber-400" : "xc-text"}>
              {filteredCount}
            </strong>{" "}
            filtered
          </span>
          <kbd
            title="Press F to cycle Clean / Peek Filtered / Only Filtered"
            className="hidden sm:inline-flex items-center justify-center px-1.5 py-0.5 text-[10px] font-mono rounded border xc-border xc-muted"
          >
            F
          </kbd>
        </div>
      </div>

      {progressLabel ? (
        <div className="flex items-center gap-2 text-xs text-[#1d9bf0]">
          <Sparkles className="w-3.5 h-3.5 animate-pulse shrink-0" />
          <span className="truncate">{progressLabel}</span>
          {typeof progressPct === "number" && (
            <div className="flex-1 h-1.5 rounded-full bg-white/10 overflow-hidden max-w-[140px] ml-auto">
              <div
                className="h-full bg-[#1d9bf0] transition-all duration-300"
                style={{ width: `${Math.min(100, Math.max(4, progressPct))}%` }}
              />
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
};
