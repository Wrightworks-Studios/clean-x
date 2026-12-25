import React from "react";
import {
  Bookmark,
  Download,
  Home,
  LogOut,
  Moon,
  Search,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Sunset,
} from "lucide-react";
import type { NavSection, ThemeMode, UserPublic } from "../types";

interface LeftRailProps {
  activeSection: NavSection;
  onSelect: (section: NavSection) => void;
  user: UserPublic;
  theme: ThemeMode;
  onChangeTheme: (theme: ThemeMode) => void;
  onLogout: () => void;
  activeFilterCount: number;
  canPromptInstall?: boolean;
  onInstallApp?: () => Promise<boolean>;
}

export const LeftRail: React.FC<LeftRailProps> = ({
  activeSection,
  onSelect,
  user,
  theme,
  onChangeTheme,
  onLogout,
  activeFilterCount,
  canPromptInstall = false,
  onInstallApp,
}) => {
  const navItems: Array<{ id: NavSection; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: "home", label: "Home", icon: <Home className="w-6 h-6" /> },
    { id: "digest", label: "Digest", icon: <Sparkles className="w-6 h-6" /> },
    { id: "bookmarks", label: "Bookmarks", icon: <Bookmark className="w-6 h-6" /> },
    { id: "search", label: "Search", icon: <Search className="w-6 h-6" /> },
    {
      id: "filters",
      label: "Filters",
      icon: <SlidersHorizontal className="w-6 h-6" />,
      badge: activeFilterCount,
    },
    { id: "settings", label: "Settings", icon: <Settings className="w-6 h-6" /> },
  ];

  const cycleTheme = () => {
    const next: ThemeMode = theme === "lights-out" ? "dim" : theme === "dim" ? "light" : "lights-out";
    onChangeTheme(next);
  };

  const themeLabel = theme === "lights-out" ? "Lights Out" : theme === "dim" ? "Dim" : "Light";
  const ThemeIcon = theme === "lights-out" ? Moon : theme === "dim" ? Sunset : Sun;

  return (
    <aside className="hidden md:flex flex-col justify-between sticky top-0 h-[100dvh] self-start overflow-y-auto overscroll-contain xc-subtle-scroll w-[72px] xl:w-[248px] px-2 xl:px-4 py-3 shrink-0 border-r xc-border">
      <div className="flex flex-col gap-1">
        {/* Brand Logo */}
        <button
          type="button"
          onClick={() => onSelect("home")}
          className="flex items-center gap-3 px-3 py-2.5 rounded-full xc-hover w-fit cursor-pointer mb-1"
          title="Clean-X"
        >
          <div className="w-8 h-8 rounded-lg bg-[#1d9bf0]/15 border border-[#1d9bf0]/30 flex items-center justify-center shrink-0">
            <svg viewBox="0 0 24 24" className="w-5 h-5 fill-[#1d9bf0]">
              <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
            </svg>
          </div>
          <div className="hidden xl:flex flex-col text-left leading-none">
            <span className="font-extrabold text-[17px] tracking-tight xc-text">Clean-X</span>
            <span className="text-[10px] font-semibold text-[#1d9bf0] mt-0.5">Jev Powered</span>
          </div>
        </button>

        {/* Nav Items */}
        <nav className="flex flex-col gap-1 mt-1">
          {navItems.map((item) => {
            const active = activeSection === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelect(item.id)}
                className={`flex items-center justify-center xl:justify-start gap-4 px-3 py-3 rounded-full xc-hover transition cursor-pointer ${
                  active ? "font-extrabold xc-text" : "font-normal xc-text/90"
                }`}
                title={item.label}
              >
                <span className={active ? "text-[#1d9bf0]" : "xc-text"}>{item.icon}</span>
                <span className="hidden xl:inline text-[19px]">{item.label}</span>
                {typeof item.badge === "number" && item.badge > 0 && (
                  <span className="hidden xl:inline-flex ml-auto px-2 py-0.5 rounded-full text-xs font-bold bg-[#1d9bf0]/15 text-[#1d9bf0]">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Theme Switcher */}
        <button
          type="button"
          onClick={cycleTheme}
          className="mt-3 flex items-center justify-center xl:justify-start gap-3 px-3 py-2.5 rounded-full border xc-border xc-hover text-sm xc-muted hover:text-[var(--text-primary)] transition cursor-pointer"
          title={`Theme: ${themeLabel} (click to switch)`}
        >
          <ThemeIcon className="w-4 h-4 shrink-0" />
          <span className="hidden xl:inline font-medium">Theme: {themeLabel}</span>
        </button>

        {/* Subtle PWA Install App button when browser supports beforeinstallprompt */}
        {canPromptInstall && onInstallApp && (
          <button
            type="button"
            onClick={() => onInstallApp()}
            className="mt-2 flex items-center justify-center xl:justify-start gap-3 px-3 py-2.5 rounded-full bg-[#1d9bf0]/15 border border-[#1d9bf0]/30 text-sm text-[#1d9bf0] hover:bg-[#1d9bf0]/25 transition cursor-pointer"
            title="Install Clean-X App"
          >
            <Download className="w-4 h-4 shrink-0" />
            <span className="hidden xl:inline font-bold">Install App</span>
          </button>
        )}
      </div>

      {/* Bottom User Pill */}
      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2 p-2.5 rounded-full xc-elevated border xc-border">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-full bg-[#1d9bf0]/20 text-[#1d9bf0] font-bold flex items-center justify-center shrink-0">
              {user.x_profile_image_url ? (
                <img
                  src={user.x_profile_image_url}
                  alt={user.display_name}
                  referrerPolicy="no-referrer"
                  className="w-full h-full rounded-full object-cover"
                />
              ) : (
                user.display_name.slice(0, 1).toUpperCase()
              )}
            </div>
            <div className="hidden xl:flex flex-col min-w-0">
              <span className="text-sm font-bold xc-text truncate">{user.display_name}</span>
              <span className="text-xs xc-muted truncate">
                {user.x_screen_name ? `@${user.x_screen_name}` : `@${user.username}`}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={onLogout}
            title="Sign out"
            className="hidden xl:flex p-1.5 rounded-full xc-muted hover:text-rose-400 xc-hover cursor-pointer"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </div>
        <button
          type="button"
          onClick={onLogout}
          title="Sign out"
          className="xl:hidden mx-auto p-2 rounded-full xc-muted hover:text-rose-400 xc-hover cursor-pointer"
        >
          <LogOut className="w-4 h-4" />
        </button>
      </div>
    </aside>
  );
};
