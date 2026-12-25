import React, {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
} from "react";

export type VideoSurface = "timeline" | "modal";

const ALLOWED_POSTER_HOSTS = new Set([
  "pbs.twimg.com",
  "abs.twimg.com",
  "ton.twimg.com",
]);

/**
 * Strictly validate that an embedded video/GIF URL uses https:// and exact host `video.twimg.com`
 * with no embedded credentials or non-standard port.
 */
export function isSafeTwitterVideoUrl(rawUrl: string | null | undefined): boolean {
  if (!rawUrl || typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:") return false;
    if (parsed.hostname.toLowerCase() !== "video.twimg.com") return false;
    if (parsed.username || parsed.password) return false;
    if (parsed.port) return false;
    if (!parsed.pathname || parsed.pathname === "/") return false;
    return true;
  } catch {
    return false;
  }
}

/**
 * Validate poster image URLs against the CSP-allowlisted twimg image hosts.
 */
export function isSafeTwitterPosterUrl(rawUrl: string | null | undefined): boolean {
  if (!rawUrl || typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:") return false;
    if (!ALLOWED_POSTER_HOSTS.has(parsed.hostname.toLowerCase())) return false;
    if (parsed.username || parsed.password) return false;
    if (parsed.port) return false;
    return true;
  } catch {
    return false;
  }
}

/**
 * Validate embedded tweet photo URLs against the CSP-allowlisted twimg image hosts.
 */
export function isSafeTwitterImageUrl(rawUrl: string | null | undefined): boolean {
  return isSafeTwitterPosterUrl(rawUrl);
}

export interface VideoRectLike {
  top: number;
  bottom: number;
  width: number;
  height: number;
}

export interface ManagedVideoLike {
  muted: boolean;
  defaultMuted?: boolean;
  paused: boolean;
  play: () => Promise<void> | void;
  pause: () => void;
  getBoundingClientRect: () => VideoRectLike;
}

export interface VideoViewportBounds {
  top: number;
  bottom: number;
}

interface RegisteredVideo {
  id: string;
  element: ManagedVideoLike;
  surface: VideoSurface;
  ratio: number;
  getViewportBounds?: () => VideoViewportBounds | null;
}

export const MIN_AUTOPLAY_INTERSECTION_RATIO = 0.45;
const RESET_MANUAL_PAUSE_RATIO = 0.1;

/**
 * Coordinates inline video/GIF playback so AT MOST ONE video plays at any time:
 * the single sufficiently-visible video whose vertical center is closest to the
 * active viewport center. Respects manual user pause/play, document visibility,
 * and pauses all background timeline videos whenever a modal surface is active.
 */
export class VideoAutoplayCoordinator {
  private entries = new Map<string, RegisteredVideo>();
  private activeSurface: VideoSurface = "timeline";
  private activeWinnerId: string | null = null;
  private userPausedIds = new Set<string>();
  private manualPlayId: string | null = null;
  private programmaticPauses = new Set<string>();
  private programmaticPlays = new Set<string>();
  private documentHidden = false;
  private rafId: number | null = null;
  private listenersAttached = false;
  private scrollTargets = new Set<EventTarget>();

  private readonly onScrollOrResize = (): void => {
    this.scheduleEvaluate();
  };

  private readonly onVisibilityChange = (): void => {
    const hidden = typeof document !== "undefined" ? Boolean(document.hidden) : false;
    this.handleVisibilityChange(hidden);
  };

  register(
    id: string,
    element: ManagedVideoLike,
    surface: VideoSurface,
    options?: {
      initialRatio?: number;
      getViewportBounds?: () => VideoViewportBounds | null;
    }
  ): void {
    // Always default new videos to muted; users opt in to audio explicitly.
    element.muted = true;
    if ("defaultMuted" in element) {
      element.defaultMuted = true;
    }
    this.entries.set(id, {
      id,
      element,
      surface,
      ratio: options?.initialRatio ?? 0,
      getViewportBounds: options?.getViewportBounds,
    });
    this.scheduleEvaluate();
  }

  unregister(id: string): void {
    this.entries.delete(id);
    this.userPausedIds.delete(id);
    this.programmaticPauses.delete(id);
    this.programmaticPlays.delete(id);
    if (this.manualPlayId === id) this.manualPlayId = null;
    if (this.activeWinnerId === id) this.activeWinnerId = null;
    this.scheduleEvaluate();
  }

  setActiveSurface(surface: VideoSurface): void {
    if (this.activeSurface === surface) return;
    this.activeSurface = surface;
    if (this.manualPlayId) {
      const entry = this.entries.get(this.manualPlayId);
      if (!entry || entry.surface !== surface) {
        this.manualPlayId = null;
      }
    }
    // Pause any videos belonging to the now-inactive surface immediately
    for (const entry of this.entries.values()) {
      if (entry.surface !== surface) {
        this.pauseProgrammatically(entry);
      }
    }
    this.evaluate();
  }

  getActiveSurface(): VideoSurface {
    return this.activeSurface;
  }

  getActiveWinnerId(): string | null {
    return this.activeWinnerId;
  }

  updateIntersection(id: string, ratio: number): void {
    const entry = this.entries.get(id);
    if (!entry) return;
    const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
    entry.ratio = clamped;
    if (clamped < RESET_MANUAL_PAUSE_RATIO) {
      // Once a video leaves view, clear manual overrides so re-entry autoplays cleanly
      this.userPausedIds.delete(id);
      if (this.manualPlayId === id) {
        this.manualPlayId = null;
      }
    }
    this.scheduleEvaluate();
  }

  handleUserPause(id: string): void {
    if (this.programmaticPauses.delete(id)) {
      return;
    }
    const entry = this.entries.get(id);
    if (!entry) return;
    if (this.documentHidden) return;
    if (entry.surface === this.activeSurface && entry.ratio >= MIN_AUTOPLAY_INTERSECTION_RATIO) {
      this.userPausedIds.add(id);
      if (this.manualPlayId === id) {
        this.manualPlayId = null;
      }
      if (this.activeWinnerId === id) {
        this.activeWinnerId = null;
      }
    }
  }

  handleUserPlay(id: string): void {
    if (this.programmaticPlays.delete(id)) {
      return;
    }
    const entry = this.entries.get(id);
    if (!entry) return;
    this.userPausedIds.delete(id);
    this.manualPlayId = id;
    this.activeWinnerId = id;
    for (const other of this.entries.values()) {
      if (other.id !== id) {
        this.pauseProgrammatically(other);
      }
    }
  }

  handleVisibilityChange(hidden: boolean): void {
    this.documentHidden = hidden;
    if (hidden) {
      this.activeWinnerId = null;
      for (const entry of this.entries.values()) {
        this.pauseProgrammatically(entry);
      }
    } else {
      this.evaluate();
    }
  }

  scheduleEvaluate(): void {
    if (typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") {
      this.evaluate();
      return;
    }
    if (this.rafId !== null) return;
    this.rafId = window.requestAnimationFrame(() => {
      this.rafId = null;
      this.evaluate();
    });
  }

  evaluate(viewportOverride?: VideoViewportBounds): string | null {
    const hidden =
      this.documentHidden || (typeof document !== "undefined" && Boolean(document.hidden));
    if (hidden) {
      this.activeWinnerId = null;
      for (const entry of this.entries.values()) {
        this.pauseProgrammatically(entry);
      }
      return null;
    }

    const defaultViewport: VideoViewportBounds = viewportOverride ?? {
      top: 0,
      bottom: typeof window !== "undefined" ? window.innerHeight || 800 : 800,
    };

    let winner: RegisteredVideo | null = null;
    let bestDistance = Number.POSITIVE_INFINITY;
    let manualCandidate: RegisteredVideo | null = null;

    for (const entry of this.entries.values()) {
      if (entry.surface !== this.activeSurface) continue;
      if (entry.ratio < MIN_AUTOPLAY_INTERSECTION_RATIO) continue;
      if (this.userPausedIds.has(entry.id)) continue;

      const rect = entry.element.getBoundingClientRect();
      if (!rect || rect.width <= 0 || rect.height <= 0) continue;

      if (this.manualPlayId === entry.id) {
        manualCandidate = entry;
      }

      const bounds = entry.getViewportBounds?.() ?? defaultViewport;
      const viewportMidY = (bounds.top + bounds.bottom) / 2;
      const rectMidY = (rect.top + rect.bottom) / 2;
      const dist = Math.abs(rectMidY - viewportMidY);

      if (dist < bestDistance) {
        bestDistance = dist;
        winner = entry;
      }
    }

    if (manualCandidate) {
      winner = manualCandidate;
    } else if (this.manualPlayId) {
      this.manualPlayId = null;
    }

    const winnerId = winner ? winner.id : null;
    this.activeWinnerId = winnerId;

    for (const entry of this.entries.values()) {
      if (entry.id !== winnerId) {
        this.pauseProgrammatically(entry);
      }
    }

    if (winner && winner.element.paused) {
      this.programmaticPlays.add(winner.id);
      try {
        const res = winner.element.play();
        if (res && typeof (res as Promise<void>).catch === "function") {
          (res as Promise<void>).catch(() => {
            this.programmaticPlays.delete(winner!.id);
          });
        }
      } catch {
        this.programmaticPlays.delete(winner.id);
      }
    }

    return winnerId;
  }

  attachWindowListeners(): void {
    if (this.listenersAttached || typeof window === "undefined") return;
    this.listenersAttached = true;
    window.addEventListener("scroll", this.onScrollOrResize, { passive: true });
    window.addEventListener("resize", this.onScrollOrResize, { passive: true });
    if (typeof document !== "undefined") {
      this.documentHidden = Boolean(document.hidden);
      document.addEventListener("visibilitychange", this.onVisibilityChange);
    }
  }

  detachWindowListeners(): void {
    if (!this.listenersAttached || typeof window === "undefined") return;
    this.listenersAttached = false;
    window.removeEventListener("scroll", this.onScrollOrResize);
    window.removeEventListener("resize", this.onScrollOrResize);
    if (typeof document !== "undefined") {
      document.removeEventListener("visibilitychange", this.onVisibilityChange);
    }
    for (const target of this.scrollTargets) {
      target.removeEventListener("scroll", this.onScrollOrResize);
    }
    this.scrollTargets.clear();
    if (this.rafId !== null && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  attachScrollContainer(el: HTMLElement | null): () => void {
    if (!el) return () => {};
    el.addEventListener("scroll", this.onScrollOrResize, { passive: true });
    this.scrollTargets.add(el);
    return () => {
      el.removeEventListener("scroll", this.onScrollOrResize);
      this.scrollTargets.delete(el);
    };
  }

  private pauseProgrammatically(entry: RegisteredVideo): void {
    if (entry.element.paused) return;
    this.programmaticPauses.add(entry.id);
    try {
      entry.element.pause();
    } catch {
      this.programmaticPauses.delete(entry.id);
    }
  }
}

interface VideoSurfaceContextValue {
  surface: VideoSurface;
  scrollRootRef?: React.RefObject<HTMLElement | null>;
}

const VideoAutoplayContext = createContext<VideoAutoplayCoordinator | null>(null);
const VideoSurfaceContext = createContext<VideoSurfaceContextValue>({
  surface: "timeline",
});

export const VideoAutoplayProvider: React.FC<{
  activeSurface: VideoSurface;
  children: React.ReactNode;
}> = ({ activeSurface, children }) => {
  const coordinatorRef = useRef<VideoAutoplayCoordinator | null>(null);
  if (coordinatorRef.current === null) {
    coordinatorRef.current = new VideoAutoplayCoordinator();
  }
  const coordinator = coordinatorRef.current;

  useEffect(() => {
    coordinator.attachWindowListeners();
    return () => coordinator.detachWindowListeners();
  }, [coordinator]);

  useEffect(() => {
    coordinator.setActiveSurface(activeSurface);
  }, [coordinator, activeSurface]);

  return (
    <VideoAutoplayContext.Provider value={coordinator}>
      {children}
    </VideoAutoplayContext.Provider>
  );
};

export const VideoSurfaceProvider: React.FC<{
  surface: VideoSurface;
  scrollRootRef?: React.RefObject<HTMLElement | null>;
  children: React.ReactNode;
}> = ({ surface, scrollRootRef, children }) => {
  const coordinator = useContext(VideoAutoplayContext);

  useEffect(() => {
    if (!coordinator || !scrollRootRef?.current) return;
    return coordinator.attachScrollContainer(scrollRootRef.current);
  }, [coordinator, scrollRootRef]);

  const value = useMemo<VideoSurfaceContextValue>(
    () => ({ surface, scrollRootRef }),
    [surface, scrollRootRef]
  );

  return (
    <VideoSurfaceContext.Provider value={value}>
      {children}
    </VideoSurfaceContext.Provider>
  );
};

export function useVideoAutoplay(): VideoAutoplayCoordinator | null {
  return useContext(VideoAutoplayContext);
}

export function useVideoSurface(): VideoSurfaceContextValue {
  return useContext(VideoSurfaceContext);
}
