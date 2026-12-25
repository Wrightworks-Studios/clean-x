import React from "react";
import { Bookmark, Home, Search, Settings, SlidersHorizontal, Sparkles } from "lucide-react";
import type { NavSection } from "../types";

interface MobileNavProps {
  activeSection: NavSection;
  onSelect: (section: NavSection) => void;
  onOpenFilterSheet: () => void;
}

export const MobileNav: React.FC<MobileNavProps> = ({
  activeSection,
  onSelect,
  onOpenFilterSheet,
}) => {
  const items: Array<{ id: NavSection; label: string; icon: React.ReactNode }> = [
    { id: "home", label: "Home", icon: <Home className="w-5 h-5" /> },
    { id: "digest", label: "Digest", icon: <Sparkles className="w-5 h-5" /> },
    { id: "bookmarks", label: "Saved", icon: <Bookmark className="w-5 h-5" /> },
    { id: "search", label: "Search", icon: <Search className="w-5 h-5" /> },
    { id: "settings", label: "Settings", icon: <Settings className="w-5 h-5" /> },
  ];

  return (
    <nav className="md:hidden fixed bottom-0 inset-x-0 z-30 xc-header border-t xc-border xc-safe-bottom flex items-center justify-around pt-2 pb-2 px-1">
      {items.map((item) => {
        const active = activeSection === item.id;
        return (
          <button
            key={item.id}
            type="button"
            onClick={() => onSelect(item.id)}
            className={`flex flex-col items-center gap-0.5 px-2.5 py-1 rounded-lg cursor-pointer ${
              active ? "text-[#1d9bf0]" : "xc-muted"
            }`}
          >
            {item.icon}
            <span className="text-[10px] font-medium">{item.label}</span>
          </button>
        );
      })}
      <button
        type="button"
        onClick={onOpenFilterSheet}
        className="flex flex-col items-center gap-0.5 px-2.5 py-1 rounded-lg xc-muted cursor-pointer"
      >
        <SlidersHorizontal className="w-5 h-5" />
        <span className="text-[10px] font-medium">Filters</span>
      </button>
    </nav>
  );
};
