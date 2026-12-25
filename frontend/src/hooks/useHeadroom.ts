import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

export const DEFAULT_TOP_THRESHOLD = 56;
export const DEFAULT_DOWN_THRESHOLD = 12;
export const DEFAULT_UP_THRESHOLD = 6;
export const DEFAULT_BOTTOM_BOUNCE_GUARD_PX = 2;
export const DEFAULT_MOBILE_BREAKPOINT_PX = 768;

export type ScrollDirection = "up" | "down" | null;

export interface ScrollMetrics {
  scrollTop: number;
  clientHeight: number;
  scrollHeight: number;
}

export interface HeadroomConfig {
  /** Always keep header visible when scrollTop <= topThreshold (default: 56px). */
  topThreshold?: number;
  /** Cumulative downward scroll past topThreshold before hiding (default: 12px). */
  downThreshold?: number;
  /** Cumulative upward scroll required to reveal header (default: 6px). */
  upThreshold?: number;
  /** Ignore upward bounce-back within this distance of the bottom edge (default: 2px). */
  bottomBounceGuardPx?: number;
  /** Initial scrollTop anchor (default: 0). */
  initialScrollTop?: number;
}

export interface UseHeadroomOptions extends HeadroomConfig {
  /** Optional inner scroll container ref (e.g. modal .xc-ios-scroll). Defaults to window scroll. */
  scrollRef?: RefObject<HTMLElement | null>;
  /** Optional header element ref used to keep the bar pinned while inputs/popups inside it are active. */
  headerRef?: RefObject<HTMLElement | null>;
  /** Master enable flag (default: true). When false, header stays visible. */
  enabled?: boolean;
  /** Keep header pinned visible (e.g. search focused, drawer/dropdown open). */
  pinned?: boolean;
  /** Apply auto-hide strictly on mobile (< mobileBreakpointPx) only (default: true). */
  mobileOnly?: boolean;
  /** Desktop breakpoint in pixels matching Tailwind md: (default: 768). */
  mobileBreakpointPx?: number;
  /** Changing this key immediately resets header visibility (tab switch, route change, modal open). */
  resetKey?: string | number | boolean;
}

export interface UseHeadroomResult {
  /** True when the top bar should slide up out of view (mobile only when mobileOnly=true). */
  hidden: boolean;
  /** Most recent scroll direction outside rubber-band overscroll. */
  direction: ScrollDirection;
  /** True when viewport width is >= mobileBreakpointPx. */
  isDesktop: boolean;
  /** True when prefers-reduced-motion: reduce is active. */
  reducedMotion: boolean;
  /** Immediately reveal the header and re-anchor scroll tracking (e.g. on Refresh click). */
  reset: () => void;
}

const PINNED_INPUT_TAGS = new Set(["INPUT", "TEXTAREA", "SELECT"]);
const PINNED_ROLES = new Set([
  "textbox",
  "searchbox",
  "combobox",
  "listbox",
  "menu",
  "spinbutton",
]);

export function isInteractiveHeaderControl(el: Element | null): boolean {
  if (!el) return false;
  const tag = (el.tagName || "").toUpperCase();
  if (PINNED_INPUT_TAGS.has(tag)) {
    const inputType = ((el as HTMLInputElement).type || "").toLowerCase();
    if (tag === "INPUT" && (inputType === "button" || inputType === "submit" || inputType === "reset")) {
      return false;
    }
    return true;
  }
  if ((el as HTMLElement).isContentEditable) return true;
  const role = (el.getAttribute?.("role") || "").toLowerCase();
  if (PINNED_ROLES.has(role)) return true;
  if (el.getAttribute?.("aria-expanded") === "true") return true;
  return false;
}

export function isHeaderInteractiveLocked(
  headerEl: HTMLElement | null,
  activeEl?: Element | null
): boolean {
  if (!headerEl) return false;
  const currentActive =
    activeEl !== undefined ? activeEl : typeof document !== "undefined" ? document.activeElement : null;
  if (currentActive && typeof headerEl.contains === "function" && headerEl.contains(currentActive)) {
    if (isInteractiveHeaderControl(currentActive)) {
      return true;
    }
  }
  if (typeof headerEl.querySelector === "function") {
    if (headerEl.querySelector('[aria-expanded="true"], [data-headroom-pin="true"]')) {
      return true;
    }
  }
  return false;
}

export function detectDesktopViewport(breakpointPx: number = DEFAULT_MOBILE_BREAKPOINT_PX): boolean {
  if (typeof window === "undefined") return false;
  if (typeof window.matchMedia === "function") {
    return Boolean(window.matchMedia(`(min-width: ${breakpointPx}px)`).matches);
  }
  if (typeof window.innerWidth === "number") {
    return window.innerWidth >= breakpointPx;
  }
  return false;
}

export function detectReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return Boolean(window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

export function readWindowScrollMetrics(): ScrollMetrics {
  if (typeof window === "undefined") {
    return { scrollTop: 0, clientHeight: 0, scrollHeight: 0 };
  }
  const docEl = typeof document !== "undefined" ? document.documentElement : null;
  const body = typeof document !== "undefined" ? document.body : null;
  const scrollTop =
    typeof window.scrollY === "number"
      ? window.scrollY
      : typeof window.pageYOffset === "number"
        ? window.pageYOffset
        : docEl?.scrollTop ?? 0;
  const clientHeight =
    (typeof window.innerHeight === "number" && window.innerHeight > 0 ? window.innerHeight : 0) ||
    docEl?.clientHeight ||
    0;
  const scrollHeight = Math.max(docEl?.scrollHeight ?? 0, body?.scrollHeight ?? 0);
  return { scrollTop, clientHeight, scrollHeight };
}

export function readElementScrollMetrics(el: HTMLElement): ScrollMetrics {
  return {
    scrollTop: el.scrollTop,
    clientHeight: el.clientHeight,
    scrollHeight: el.scrollHeight,
  };
}

/**
 * Pure, deterministic state machine for scroll-aware top-bar hiding with
 * iOS Safari top/bottom rubber-band overscroll guards and hysteresis thresholds.
 */
export class HeadroomController {
  private readonly topThreshold: number;
  private readonly downThreshold: number;
  private readonly upThreshold: number;
  private readonly bottomBounceGuardPx: number;

  private _hidden = false;
  private _direction: ScrollDirection = null;
  private _enabled = true;
  private _pinned = false;
  private lastScrollTop: number;
  private downAccum = 0;
  private upAccum = 0;

  constructor(config: HeadroomConfig = {}) {
    this.topThreshold = config.topThreshold ?? DEFAULT_TOP_THRESHOLD;
    this.downThreshold = config.downThreshold ?? DEFAULT_DOWN_THRESHOLD;
    this.upThreshold = config.upThreshold ?? DEFAULT_UP_THRESHOLD;
    this.bottomBounceGuardPx = config.bottomBounceGuardPx ?? DEFAULT_BOTTOM_BOUNCE_GUARD_PX;
    this.lastScrollTop = Math.max(0, config.initialScrollTop ?? 0);
  }

  get hidden(): boolean {
    return this._hidden;
  }

  get direction(): ScrollDirection {
    return this._direction;
  }

  private clampScrollTop(metrics: ScrollMetrics): number {
    const { scrollTop, clientHeight, scrollHeight } = metrics;
    if (scrollTop <= 0) return 0;
    if (scrollHeight > 0 && clientHeight > 0) {
      const maxScroll = Math.max(0, scrollHeight - clientHeight);
      return Math.min(scrollTop, maxScroll);
    }
    return scrollTop;
  }

  setEnabled(enabled: boolean, metrics?: ScrollMetrics): boolean {
    this._enabled = enabled;
    if (!enabled) {
      this._hidden = false;
      this.downAccum = 0;
      this.upAccum = 0;
    }
    if (metrics) {
      this.lastScrollTop = this.clampScrollTop(metrics);
    }
    return this._hidden;
  }

  setPinned(pinned: boolean, metrics?: ScrollMetrics): boolean {
    this._pinned = pinned;
    if (pinned) {
      this._hidden = false;
      this.downAccum = 0;
      this.upAccum = 0;
    }
    if (metrics) {
      this.lastScrollTop = this.clampScrollTop(metrics);
    }
    return this._hidden;
  }

  reset(metrics?: ScrollMetrics): boolean {
    this._hidden = false;
    this._direction = null;
    this.downAccum = 0;
    this.upAccum = 0;
    this.lastScrollTop = metrics ? this.clampScrollTop(metrics) : 0;
    return this._hidden;
  }

  update(metrics: ScrollMetrics): boolean {
    const { scrollTop: rawScrollTop, clientHeight, scrollHeight } = metrics;

    if (!this._enabled || this._pinned) {
      this._hidden = false;
      this.downAccum = 0;
      this.upAccum = 0;
      this.lastScrollTop = this.clampScrollTop(metrics);
      return this._hidden;
    }

    const hasDimensions = scrollHeight > 0 && clientHeight > 0;
    const maxScroll = hasDimensions
      ? Math.max(0, scrollHeight - clientHeight)
      : Number.POSITIVE_INFINITY;

    // Non-scrollable content: stay visible and ignore scroll jitter
    if (hasDimensions && maxScroll <= this.bottomBounceGuardPx) {
      this._hidden = false;
      this.downAccum = 0;
      this.upAccum = 0;
      this.lastScrollTop = 0;
      return this._hidden;
    }

    // Ignore iOS top rubber-band overscroll (scrollTop < 0) so rebound never counts as downward scroll
    if (rawScrollTop < 0) {
      this._hidden = false;
      this.downAccum = 0;
      this.upAccum = 0;
      this.lastScrollTop = 0;
      return this._hidden;
    }

    // Always stay visible near the top (scrollTop <= topThreshold)
    if (rawScrollTop <= this.topThreshold) {
      if (rawScrollTop < this.lastScrollTop) {
        this._direction = "up";
      } else if (rawScrollTop > this.lastScrollTop) {
        this._direction = "down";
      }
      this._hidden = false;
      this.downAccum = 0;
      this.upAccum = 0;
      this.lastScrollTop = rawScrollTop;
      return this._hidden;
    }

    const clampedTop = hasDimensions ? Math.min(rawScrollTop, maxScroll) : rawScrollTop;
    const delta = clampedTop - this.lastScrollTop;
    const isAtBottom =
      hasDimensions && rawScrollTop + clientHeight >= scrollHeight - this.bottomBounceGuardPx;

    // Ignore iOS bottom rubber-band overscroll & upward bounce-back at the very bottom
    if (isAtBottom && (rawScrollTop > maxScroll || delta <= 0)) {
      if (rawScrollTop > maxScroll && delta > 0) {
        this._direction = "down";
        this.upAccum = 0;
        this.downAccum += delta;
        if (!this._hidden && this.downAccum >= this.downThreshold) {
          this._hidden = true;
          this.downAccum = 0;
        }
      } else {
        this.upAccum = 0;
      }
      this.lastScrollTop = clampedTop;
      return this._hidden;
    }

    if (delta > 0) {
      this._direction = "down";
      this.upAccum = 0;
      this.downAccum += delta;
      if (!this._hidden && this.downAccum >= this.downThreshold) {
        this._hidden = true;
        this.downAccum = 0;
      }
    } else if (delta < 0) {
      this._direction = "up";
      this.downAccum = 0;
      this.upAccum += -delta;
      if (this._hidden && this.upAccum >= this.upThreshold) {
        this._hidden = false;
        this.upAccum = 0;
      }
    }

    this.lastScrollTop = clampedTop;
    return this._hidden;
  }
}

export function useHeadroom(options: UseHeadroomOptions = {}): UseHeadroomResult {
  const {
    scrollRef,
    headerRef,
    enabled = true,
    pinned = false,
    mobileOnly = true,
    mobileBreakpointPx = DEFAULT_MOBILE_BREAKPOINT_PX,
    topThreshold = DEFAULT_TOP_THRESHOLD,
    downThreshold = DEFAULT_DOWN_THRESHOLD,
    upThreshold = DEFAULT_UP_THRESHOLD,
    bottomBounceGuardPx = DEFAULT_BOTTOM_BOUNCE_GUARD_PX,
    resetKey,
  } = options;

  const [isDesktop, setIsDesktop] = useState<boolean>(() =>
    detectDesktopViewport(mobileBreakpointPx)
  );
  const [reducedMotion, setReducedMotion] = useState<boolean>(() => detectReducedMotion());
  const [hidden, setHidden] = useState(false);
  const [direction, setDirection] = useState<ScrollDirection>(null);

  const controllerRef = useRef<HeadroomController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current = new HeadroomController({
      topThreshold,
      downThreshold,
      upThreshold,
      bottomBounceGuardPx,
    });
  }

  const pinnedPropRef = useRef(pinned);
  pinnedPropRef.current = pinned;

  const headerFocusLockedRef = useRef(false);

  const effectiveEnabled = enabled && !(mobileOnly && isDesktop);

  const readMetrics = useCallback((): ScrollMetrics => {
    if (scrollRef) {
      const el = scrollRef.current;
      return el ? readElementScrollMetrics(el) : { scrollTop: 0, clientHeight: 0, scrollHeight: 0 };
    }
    return readWindowScrollMetrics();
  }, [scrollRef]);

  const syncStateFromController = useCallback(() => {
    const ctrl = controllerRef.current;
    if (!ctrl) return;
    setHidden((prev) => (prev === ctrl.hidden ? prev : ctrl.hidden));
    setDirection((prev) => (prev === ctrl.direction ? prev : ctrl.direction));
  }, []);

  const reset = useCallback(() => {
    const ctrl = controllerRef.current;
    if (!ctrl) return;
    ctrl.reset(readMetrics());
    setHidden(false);
    setDirection(null);
  }, [readMetrics]);

  // Track responsive mobile/desktop breakpoint
  useEffect(() => {
    if (typeof window === "undefined") return;
    const syncDesktop = () => setIsDesktop(detectDesktopViewport(mobileBreakpointPx));
    syncDesktop();

    if (typeof window.matchMedia === "function") {
      const mq = window.matchMedia(`(min-width: ${mobileBreakpointPx}px)`);
      const onChange = (ev: MediaQueryListEvent) => setIsDesktop(ev.matches);
      if (typeof mq.addEventListener === "function") {
        mq.addEventListener("change", onChange);
        return () => mq.removeEventListener("change", onChange);
      }
      if (typeof mq.addListener === "function") {
        mq.addListener(onChange);
        return () => mq.removeListener(onChange);
      }
    }

    window.addEventListener("resize", syncDesktop, { passive: true });
    return () => window.removeEventListener("resize", syncDesktop);
  }, [mobileBreakpointPx]);

  // Track prefers-reduced-motion preference
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReducedMotion(mq.matches);
    const onChange = (ev: MediaQueryListEvent) => setReducedMotion(ev.matches);
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", onChange);
      return () => mq.removeEventListener("change", onChange);
    }
    if (typeof mq.addListener === "function") {
      mq.addListener(onChange);
      return () => mq.removeListener(onChange);
    }
    return undefined;
  }, []);

  // Reset visibility on view/tab/modal/refresh changes
  useEffect(() => {
    reset();
  }, [resetKey, reset]);

  // Sync enabled state (including desktop disable)
  useEffect(() => {
    const ctrl = controllerRef.current;
    if (!ctrl) return;
    ctrl.setEnabled(effectiveEnabled, readMetrics());
    syncStateFromController();
  }, [effectiveEnabled, readMetrics, syncStateFromController]);

  // Sync pinned prop
  useEffect(() => {
    const ctrl = controllerRef.current;
    if (!ctrl) return;
    const locked = pinned || isHeaderInteractiveLocked(headerRef?.current ?? null);
    headerFocusLockedRef.current = isHeaderInteractiveLocked(headerRef?.current ?? null);
    ctrl.setPinned(locked, readMetrics());
    syncStateFromController();
  }, [pinned, headerRef, readMetrics, syncStateFromController]);

  // Track interactive controls focused/open inside headerRef
  useEffect(() => {
    const headerEl = headerRef?.current ?? null;
    if (!headerEl || !effectiveEnabled) {
      headerFocusLockedRef.current = false;
      return;
    }

    const updateHeaderLock = (nextActive?: Element | null) => {
      const focusLocked = isHeaderInteractiveLocked(headerEl, nextActive);
      headerFocusLockedRef.current = focusLocked;
      const ctrl = controllerRef.current;
      if (!ctrl) return;
      ctrl.setPinned(pinnedPropRef.current || focusLocked, readMetrics());
      syncStateFromController();
    };

    const onFocusIn = (e: FocusEvent) => {
      updateHeaderLock((e.target as Element | null) ?? undefined);
    };
    const onFocusOut = (e: FocusEvent) => {
      updateHeaderLock((e.relatedTarget as Element | null) ?? null);
    };

    headerEl.addEventListener("focusin", onFocusIn);
    headerEl.addEventListener("focusout", onFocusOut);
    updateHeaderLock();

    return () => {
      headerEl.removeEventListener("focusin", onFocusIn);
      headerEl.removeEventListener("focusout", onFocusOut);
    };
  }, [headerRef, effectiveEnabled, resetKey, readMetrics, syncStateFromController]);

  // Attach passive scroll listener to window or inner scroll container
  useEffect(() => {
    if (typeof window === "undefined" || !effectiveEnabled) return;

    const target: Window | HTMLElement | null = scrollRef ? scrollRef.current : window;
    if (!target) return;

    const ctrl = controllerRef.current;
    if (ctrl) {
      ctrl.setEnabled(true, readMetrics());
    }

    const onScroll = () => {
      const activeCtrl = controllerRef.current;
      if (!activeCtrl) return;
      const headerEl = headerRef?.current ?? null;
      const focusLocked = isHeaderInteractiveLocked(headerEl);
      if (focusLocked !== headerFocusLockedRef.current) {
        headerFocusLockedRef.current = focusLocked;
      }
      const metrics = readMetrics();
      if (pinnedPropRef.current || focusLocked) {
        activeCtrl.setPinned(true, metrics);
      } else {
        activeCtrl.setPinned(false);
        activeCtrl.update(metrics);
      }
      syncStateFromController();
    };

    target.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      target.removeEventListener("scroll", onScroll);
    };
  }, [scrollRef, headerRef, effectiveEnabled, resetKey, readMetrics, syncStateFromController]);

  return {
    hidden: effectiveEnabled ? hidden : false,
    direction,
    isDesktop,
    reducedMotion,
    reset,
  };
}

export const useScrollDirection = useHeadroom;
