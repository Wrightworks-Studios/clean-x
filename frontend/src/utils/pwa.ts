import { useEffect, useState } from "react";
import type { ThemeMode } from "../types";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

const THEME_COLORS: Record<ThemeMode, string> = {
  "lights-out": "#000000",
  dim: "#15202B",
  light: "#FFFFFF",
};

export function syncThemeColorMeta(theme: ThemeMode): void {
  const color = THEME_COLORS[theme] || "#000000";
  let meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = "theme-color";
    document.head.appendChild(meta);
  }
  meta.setAttribute("content", color);
}

export function detectStandalone(): boolean {
  if (typeof window === "undefined") return false;
  const mq = window.matchMedia?.("(display-mode: standalone)")?.matches;
  const iosStandalone = (window.navigator as Navigator & { standalone?: boolean }).standalone === true;
  return Boolean(mq || iosStandalone);
}

export function syncStandaloneClass(standalone: boolean = detectStandalone()): boolean {
  if (typeof document !== "undefined") {
    document.documentElement.classList.toggle("xc-standalone", standalone);
  }
  return standalone;
}

export function detectIos(): boolean {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent || "";
  return /iPad|iPhone|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export function usePwaInstall() {
  const [deferredPrompt, setDeferredPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [isStandalone, setIsStandalone] = useState<boolean>(() => detectStandalone());
  const [isIos] = useState<boolean>(() => detectIos());
  const [installed, setInstalled] = useState(false);

  useEffect(() => {
    syncStandaloneClass(isStandalone);
  }, [isStandalone]);

  useEffect(() => {
    const onBeforeInstall = (e: Event) => {
      e.preventDefault();
      setDeferredPrompt(e as BeforeInstallPromptEvent);
    };
    const onAppInstalled = () => {
      setDeferredPrompt(null);
      setInstalled(true);
      setIsStandalone(true);
    };

    const media = window.matchMedia?.("(display-mode: standalone)");
    const onMediaChange = () => setIsStandalone(detectStandalone());

    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onAppInstalled);
    media?.addEventListener?.("change", onMediaChange);

    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onAppInstalled);
      media?.removeEventListener?.("change", onMediaChange);
    };
  }, []);

  const promptInstall = async (): Promise<boolean> => {
    if (!deferredPrompt) return false;
    await deferredPrompt.prompt();
    const choice = await deferredPrompt.userChoice;
    setDeferredPrompt(null);
    if (choice.outcome === "accepted") {
      setInstalled(true);
      return true;
    }
    return false;
  };

  return {
    canPromptInstall: Boolean(deferredPrompt) && !isStandalone,
    isStandalone,
    isIos,
    installed,
    promptInstall,
  };
}
