import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type TouchEvent as ReactTouchEvent,
} from "react";
import { detectReducedMotion } from "./useHeadroom";

export const SWIPE_LOCK_MIN_DX = 14;
export const SWIPE_LOCK_AXIS_RATIO = 1.4;
export const SWIPE_VERTICAL_CANCEL_DY = 10;
export const SWIPE_DISMISS_MAX_DISTANCE = 100;
export const SWIPE_DISMISS_VIEWPORT_RATIO = 0.28;
export const SWIPE_FLICK_MIN_DISTANCE = 50;
export const SWIPE_FLICK_MIN_VELOCITY = 0.45; // px/ms
const SNAP_BACK_DURATION_MS = 220;
const RECENT_FLICK_MAX_AGE_MS = 100;

const IGNORED_SWIPE_TAGS = new Set(["VIDEO", "INPUT", "TEXTAREA", "SELECT"]);
const IGNORED_SWIPE_SELECTOR = "video, input, textarea, select, [data-no-swipe]";

interface DomNodeLike {
  tagName?: string;
  isContentEditable?: boolean;
  getAttribute?: (name: string) => string | null;
  closest?: (selector: string) => unknown;
  parentElement?: unknown;
  parentNode?: unknown;
}

/**
 * Returns true when a touch starts inside an interactive horizontal control
 * (<video>, <input>, <textarea>, <select>, contentEditable, or [data-no-swipe])
 * so scrubbing video timelines or editing fields never triggers swipe-back.
 */
export function shouldIgnoreSwipeTarget(target: EventTarget | null | undefined): boolean {
  if (!target || typeof target !== "object") return false;
  let node = target as DomNodeLike | null;

  // Step from Text / non-element nodes up to parentElement
  if (node && !node.tagName && node.parentElement) {
    node = node.parentElement as DomNodeLike;
  }
  if (!node) return false;

  if (typeof node.closest === "function") {
    try {
      if (node.closest(IGNORED_SWIPE_SELECTOR)) return true;
    } catch {
      // Fall through to ancestor walk
    }
  }

  let cursor: DomNodeLike | null = node;
  let hops = 0;
  while (cursor && hops < 24) {
    const tag = (cursor.tagName || "").toUpperCase();
    if (IGNORED_SWIPE_TAGS.has(tag)) return true;
    if (cursor.isContentEditable) return true;
    if (typeof cursor.getAttribute === "function") {
      if (cursor.getAttribute("data-no-swipe") !== null) return true;
      const ce = cursor.getAttribute("contenteditable");
      if (ce === "" || ce === "true") return true;
    }
    cursor = (cursor.parentElement ?? cursor.parentNode ?? null) as DomNodeLike | null;
    hops += 1;
  }

  return false;
}

export type SwipePhase = "idle" | "tracking" | "swiping" | "cancelled";

export interface SwipeTouchStartInput {
  clientX: number;
  clientY: number;
  timestamp: number;
  target?: EventTarget | null;
  touchCount?: number;
}

export interface SwipeTouchMoveInput {
  clientX: number;
  clientY: number;
  timestamp: number;
  touchCount?: number;
  viewportWidth?: number;
}

export interface SwipeTouchEndInput {
  timestamp: number;
  viewportWidth?: number;
}

export interface SwipeMoveResult {
  phase: SwipePhase;
  dragX: number;
  isSwiping: boolean;
}

export interface SwipeEndResult {
  dismissed: boolean;
  shouldSnapBack: boolean;
  dragX: number;
}

/**
 * Deterministic touch state machine for horizontal rightward swipe-back dismissal.
 * Locks into swipe-back only when rightward movement clearly dominates vertical scroll;
 * if vertical scroll wins first, cancels tracking for the rest of that touch.
 */
export class SwipeBackController {
  private _phase: SwipePhase = "idle";
  private _dragX = 0;
  private startX = 0;
  private startY = 0;
  private startTime = 0;
  private prevX = 0;
  private prevTime = 0;
  private lastX = 0;
  private lastTime = 0;
  private _enabled = true;

  get phase(): SwipePhase {
    return this._phase;
  }

  get dragX(): number {
    return this._dragX;
  }

  get isSwiping(): boolean {
    return this._phase === "swiping";
  }

  setEnabled(enabled: boolean): void {
    this._enabled = enabled;
    if (!enabled) {
      this.reset();
    }
  }

  reset(): void {
    this._phase = "idle";
    this._dragX = 0;
    this.startX = 0;
    this.startY = 0;
    this.startTime = 0;
    this.prevX = 0;
    this.prevTime = 0;
    this.lastX = 0;
    this.lastTime = 0;
  }

  handleTouchStart(input: SwipeTouchStartInput): SwipeMoveResult {
    const touchCount = input.touchCount ?? 1;
    if (!this._enabled || touchCount !== 1 || shouldIgnoreSwipeTarget(input.target)) {
      this.reset();
      return { phase: this._phase, dragX: 0, isSwiping: false };
    }

    this._phase = "tracking";
    this._dragX = 0;
    this.startX = input.clientX;
    this.startY = input.clientY;
    this.startTime = input.timestamp;
    this.prevX = input.clientX;
    this.prevTime = input.timestamp;
    this.lastX = input.clientX;
    this.lastTime = input.timestamp;
    return { phase: this._phase, dragX: 0, isSwiping: false };
  }

  handleTouchMove(input: SwipeTouchMoveInput): SwipeMoveResult {
    const touchCount = input.touchCount ?? 1;
    if (!this._enabled || touchCount !== 1) {
      this._phase = "cancelled";
      this._dragX = 0;
      return { phase: this._phase, dragX: 0, isSwiping: false };
    }

    if (this._phase === "idle" || this._phase === "cancelled") {
      return { phase: this._phase, dragX: 0, isSwiping: false };
    }

    const viewportWidth = Math.max(1, input.viewportWidth ?? 390);
    const dx = input.clientX - this.startX;
    const dy = input.clientY - this.startY;

    if (this._phase === "tracking") {
      // Lock into horizontal swipe-back ONLY when rightward movement clearly dominates vertical scroll
      if (dx > SWIPE_LOCK_MIN_DX && Math.abs(dx) > Math.abs(dy) * SWIPE_LOCK_AXIS_RATIO) {
        this._phase = "swiping";
        this.prevX = this.lastX;
        this.prevTime = this.lastTime;
        this.lastX = input.clientX;
        this.lastTime = input.timestamp;
        this._dragX = Math.max(0, Math.min(viewportWidth, dx));
        return { phase: this._phase, dragX: this._dragX, isSwiping: true };
      }

      // If vertical scrolling (or leftward dragging) wins first, cancel gesture for this entire touch
      if (
        (Math.abs(dy) >= SWIPE_VERTICAL_CANCEL_DY && Math.abs(dy) >= Math.abs(dx)) ||
        dx <= -SWIPE_VERTICAL_CANCEL_DY
      ) {
        this._phase = "cancelled";
        this._dragX = 0;
        return { phase: this._phase, dragX: 0, isSwiping: false };
      }

      return { phase: this._phase, dragX: 0, isSwiping: false };
    }

    // Active horizontal swipe tracking
    if (input.timestamp > this.lastTime) {
      this.prevX = this.lastX;
      this.prevTime = this.lastTime;
    }
    this.lastX = input.clientX;
    this.lastTime = input.timestamp;
    this._dragX = Math.max(0, Math.min(viewportWidth, dx));
    return { phase: this._phase, dragX: this._dragX, isSwiping: true };
  }

  handleTouchEnd(input: SwipeTouchEndInput): SwipeEndResult {
    if (this._phase !== "swiping") {
      this.reset();
      return { dismissed: false, shouldSnapBack: false, dragX: 0 };
    }

    const viewportWidth = Math.max(1, input.viewportWidth ?? 390);
    const currentDrag = this._dragX;
    const distanceThreshold = Math.min(
      SWIPE_DISMISS_MAX_DISTANCE,
      viewportWidth * SWIPE_DISMISS_VIEWPORT_RATIO
    );

    const totalElapsed = Math.max(1, input.timestamp - this.startTime);
    const totalVelocity = currentDrag / totalElapsed;
    const recentDt = this.lastTime - this.prevTime;
    const recentDx = this.lastX - this.prevX;
    const isFreshRelease = input.timestamp - this.lastTime <= RECENT_FLICK_MAX_AGE_MS;
    const recentVelocity = recentDt > 0 ? recentDx / recentDt : totalVelocity;

    // If user reversed leftward right before lifting finger, do not treat as a flick
    const effectiveVelocity =
      recentDx < 0
        ? 0
        : isFreshRelease
          ? Math.max(totalVelocity, recentVelocity)
          : totalVelocity;

    const dismissed =
      currentDrag >= distanceThreshold ||
      (currentDrag >= SWIPE_FLICK_MIN_DISTANCE && effectiveVelocity >= SWIPE_FLICK_MIN_VELOCITY);

    this.reset();
    return {
      dismissed,
      shouldSnapBack: !dismissed && currentDrag > 0,
      dragX: 0,
    };
  }

  handleTouchCancel(): SwipeEndResult {
    const shouldSnapBack = this._phase === "swiping" && this._dragX > 0;
    this.reset();
    return { dismissed: false, shouldSnapBack, dragX: 0 };
  }
}

export interface UseSwipeBackOptions {
  enabled: boolean;
  onClose: () => void;
  resetKey?: string | number | null;
}

export interface UseSwipeBackResult {
  dragX: number;
  isSwiping: boolean;
  isSnappingBack: boolean;
  progress: number;
  reducedMotion: boolean;
  sheetStyle: CSSProperties | undefined;
  backdropStyle: CSSProperties | undefined;
  touchHandlers: {
    onTouchStart: (e: ReactTouchEvent<HTMLElement>) => void;
    onTouchMove: (e: ReactTouchEvent<HTMLElement>) => void;
    onTouchEnd: (e: ReactTouchEvent<HTMLElement>) => void;
    onTouchCancel: () => void;
  };
}

function getViewportWidth(): number {
  if (typeof window !== "undefined" && typeof window.innerWidth === "number" && window.innerWidth > 0) {
    return window.innerWidth;
  }
  return 390;
}

export function useSwipeBack({
  enabled,
  onClose,
  resetKey,
}: UseSwipeBackOptions): UseSwipeBackResult {
  const controllerRef = useRef<SwipeBackController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current = new SwipeBackController();
  }

  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const snapTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [dragX, setDragX] = useState(0);
  const [isSwiping, setIsSwiping] = useState(false);
  const [isSnappingBack, setIsSnappingBack] = useState(false);
  const [reducedMotion, setReducedMotion] = useState<boolean>(() => detectReducedMotion());

  const clearSnapTimer = useCallback(() => {
    if (snapTimerRef.current !== null) {
      clearTimeout(snapTimerRef.current);
      snapTimerRef.current = null;
    }
  }, []);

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

  useEffect(() => {
    controllerRef.current?.setEnabled(enabled);
    if (!enabled) {
      clearSnapTimer();
      setDragX(0);
      setIsSwiping(false);
      setIsSnappingBack(false);
    }
  }, [enabled, clearSnapTimer]);

  useEffect(() => {
    controllerRef.current?.reset();
    clearSnapTimer();
    setDragX(0);
    setIsSwiping(false);
    setIsSnappingBack(false);
  }, [resetKey, clearSnapTimer]);

  useEffect(() => {
    return () => clearSnapTimer();
  }, [clearSnapTimer]);

  const triggerSnapBack = useCallback(() => {
    setDragX(0);
    setIsSwiping(false);
    if (reducedMotion) {
      setIsSnappingBack(false);
      return;
    }
    clearSnapTimer();
    setIsSnappingBack(true);
    snapTimerRef.current = setTimeout(() => {
      snapTimerRef.current = null;
      setIsSnappingBack(false);
    }, SNAP_BACK_DURATION_MS + 20);
  }, [reducedMotion, clearSnapTimer]);

  const onTouchStart = useCallback(
    (e: ReactTouchEvent<HTMLElement>) => {
      const ctrl = controllerRef.current;
      if (!ctrl || !enabled) return;
      clearSnapTimer();
      setIsSnappingBack(false);
      const touch = e.touches[0];
      if (!touch) return;
      ctrl.handleTouchStart({
        clientX: touch.clientX,
        clientY: touch.clientY,
        timestamp: Date.now(),
        target: e.target,
        touchCount: e.touches.length,
      });
    },
    [enabled, clearSnapTimer]
  );

  const onTouchMove = useCallback(
    (e: ReactTouchEvent<HTMLElement>) => {
      const ctrl = controllerRef.current;
      if (!ctrl || !enabled) return;
      const touch = e.touches[0];
      if (!touch) return;
      const res = ctrl.handleTouchMove({
        clientX: touch.clientX,
        clientY: touch.clientY,
        timestamp: Date.now(),
        touchCount: e.touches.length,
        viewportWidth: getViewportWidth(),
      });
      if (res.isSwiping) {
        setIsSwiping(true);
        setDragX(res.dragX);
      } else if (res.phase === "cancelled") {
        setIsSwiping(false);
        setDragX(0);
      }
    },
    [enabled]
  );

  const onTouchEnd = useCallback(
    (_e: ReactTouchEvent<HTMLElement>) => {
      const ctrl = controllerRef.current;
      if (!ctrl || !enabled) return;
      const res = ctrl.handleTouchEnd({
        timestamp: Date.now(),
        viewportWidth: getViewportWidth(),
      });
      if (res.dismissed) {
        clearSnapTimer();
        setDragX(0);
        setIsSwiping(false);
        setIsSnappingBack(false);
        onCloseRef.current();
      } else if (res.shouldSnapBack) {
        triggerSnapBack();
      } else {
        setDragX(0);
        setIsSwiping(false);
      }
    },
    [enabled, clearSnapTimer, triggerSnapBack]
  );

  const onTouchCancel = useCallback(() => {
    const ctrl = controllerRef.current;
    if (!ctrl) return;
    const res = ctrl.handleTouchCancel();
    if (res.shouldSnapBack) {
      triggerSnapBack();
    } else {
      setDragX(0);
      setIsSwiping(false);
    }
  }, [triggerSnapBack]);

  const viewportWidth = getViewportWidth();
  const progress = viewportWidth > 0 ? Math.min(1, dragX / viewportWidth) : 0;

  const sheetStyle = useMemo<CSSProperties | undefined>(() => {
    if (isSwiping) {
      if (reducedMotion) {
        return { transition: "none" };
      }
      return {
        transform: `translateX(${dragX}px)`,
        transition: "none",
        willChange: "transform",
        boxShadow: "-12px 0 32px rgba(0, 0, 0, 0.45)",
      };
    }
    if (isSnappingBack && !reducedMotion) {
      return {
        transform: "translateX(0px)",
        transition: `transform ${SNAP_BACK_DURATION_MS}ms cubic-bezier(0.22, 1, 0.36, 1)`,
        willChange: "transform",
      };
    }
    return undefined;
  }, [isSwiping, isSnappingBack, dragX, reducedMotion]);

  const backdropStyle = useMemo<CSSProperties | undefined>(() => {
    if (isSwiping) {
      const alpha = Math.max(0.14, 0.7 * (1 - progress * (reducedMotion ? 0.45 : 0.72)));
      return {
        backgroundColor: `rgba(0, 0, 0, ${alpha.toFixed(3)})`,
        transition: "none",
      };
    }
    if (isSnappingBack && !reducedMotion) {
      return {
        backgroundColor: "rgba(0, 0, 0, 0.7)",
        transition: `background-color ${SNAP_BACK_DURATION_MS}ms cubic-bezier(0.22, 1, 0.36, 1)`,
      };
    }
    return undefined;
  }, [isSwiping, isSnappingBack, progress, reducedMotion]);

  const touchHandlers = useMemo(
    () => ({
      onTouchStart,
      onTouchMove,
      onTouchEnd,
      onTouchCancel,
    }),
    [onTouchStart, onTouchMove, onTouchEnd, onTouchCancel]
  );

  return {
    dragX,
    isSwiping,
    isSnappingBack,
    progress,
    reducedMotion,
    sheetStyle,
    backdropStyle,
    touchHandlers,
  };
}
