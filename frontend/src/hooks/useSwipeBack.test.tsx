import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  shouldIgnoreSwipeTarget,
  SwipeBackController,
  useSwipeBack,
} from "./useSwipeBack";

afterEach(() => {
  vi.unstubAllGlobals();
});

function makeMockElement(opts: {
  tagName?: string;
  attrs?: Record<string, string>;
  isContentEditable?: boolean;
  parentElement?: unknown;
  closestMatch?: boolean;
}): EventTarget {
  return {
    tagName: opts.tagName,
    isContentEditable: Boolean(opts.isContentEditable),
    parentElement: opts.parentElement ?? null,
    getAttribute: (name: string) => opts.attrs?.[name] ?? null,
    closest: opts.closestMatch !== undefined ? () => (opts.closestMatch ? {} : null) : undefined,
  } as unknown as EventTarget;
}

describe("SwipeBackController touch gesture state machine", () => {
  it("dismisses when horizontal rightward drag reaches threshold Math.min(100, width * 0.28)", () => {
    const ctrl = new SwipeBackController();

    ctrl.handleTouchStart({ clientX: 20, clientY: 200, timestamp: 1000 });
    expect(ctrl.isSwiping).toBe(false);

    // Move rightward past 14px lock with dominant horizontal ratio
    const m1 = ctrl.handleTouchMove({
      clientX: 45,
      clientY: 204,
      timestamp: 1050,
      viewportWidth: 390,
    });
    expect(m1.isSwiping).toBe(true);
    expect(m1.dragX).toBe(25);

    // Continue past 100px (min(100, 390 * 0.28 = 109.2) = 100)
    const m2 = ctrl.handleTouchMove({
      clientX: 128,
      clientY: 210,
      timestamp: 1300,
      viewportWidth: 390,
    });
    expect(m2.isSwiping).toBe(true);
    expect(m2.dragX).toBe(108);

    const end = ctrl.handleTouchEnd({ timestamp: 1320, viewportWidth: 390 });
    expect(end.dismissed).toBe(true);
    expect(end.shouldSnapBack).toBe(false);
    expect(ctrl.phase).toBe("idle");
    expect(ctrl.dragX).toBe(0);
  });

  it("dismisses on a quick rightward flick (dragX >= 50 && velocity >= 0.45 px/ms)", () => {
    const ctrl = new SwipeBackController();

    ctrl.handleTouchStart({ clientX: 20, clientY: 300, timestamp: 1000 });
    const move = ctrl.handleTouchMove({
      clientX: 80, // dx = 60px in 90ms -> 0.67 px/ms
      clientY: 306,
      timestamp: 1090,
      viewportWidth: 390,
    });
    expect(move.isSwiping).toBe(true);
    expect(move.dragX).toBe(60);

    const end = ctrl.handleTouchEnd({ timestamp: 1100, viewportWidth: 390 });
    expect(end.dismissed).toBe(true);
  });

  it("snaps back smoothly on a short, slow drag that misses both distance and velocity thresholds", () => {
    const ctrl = new SwipeBackController();

    ctrl.handleTouchStart({ clientX: 20, clientY: 300, timestamp: 1000 });
    ctrl.handleTouchMove({ clientX: 50, clientY: 304, timestamp: 1150, viewportWidth: 390 });
    const move = ctrl.handleTouchMove({
      clientX: 85, // dx = 65px (< 100px) over 450ms -> 0.14 px/ms (< 0.45)
      clientY: 308,
      timestamp: 1450,
      viewportWidth: 390,
    });
    expect(move.isSwiping).toBe(true);
    expect(move.dragX).toBe(65);

    const end = ctrl.handleTouchEnd({ timestamp: 1480, viewportWidth: 390 });
    expect(end.dismissed).toBe(false);
    expect(end.shouldSnapBack).toBe(true);
    expect(ctrl.dragX).toBe(0);
  });

  it("does NOT trigger swipe-back when vertical scrolling dominates first, even if finger drifts right later", () => {
    const ctrl = new SwipeBackController();

    ctrl.handleTouchStart({ clientX: 100, clientY: 300, timestamp: 1000 });

    // Vertical scroll starts first (dy = 18, dx = 4) -> cancels tracking for the entire touch
    const m1 = ctrl.handleTouchMove({
      clientX: 104,
      clientY: 318,
      timestamp: 1030,
      viewportWidth: 390,
    });
    expect(m1.phase).toBe("cancelled");
    expect(m1.isSwiping).toBe(false);
    expect(m1.dragX).toBe(0);

    // Subsequent rightward drift during the same vertical scroll MUST stay ignored
    const m2 = ctrl.handleTouchMove({
      clientX: 260,
      clientY: 340,
      timestamp: 1120,
      viewportWidth: 390,
    });
    expect(m2.phase).toBe("cancelled");
    expect(m2.isSwiping).toBe(false);
    expect(m2.dragX).toBe(0);

    const end = ctrl.handleTouchEnd({ timestamp: 1150, viewportWidth: 390 });
    expect(end.dismissed).toBe(false);
    expect(end.shouldSnapBack).toBe(false);
  });

  it("ignores touches starting inside <video>, <input>, <textarea>, <select>, or [data-no-swipe]", () => {
    const videoEl = makeMockElement({ tagName: "VIDEO" });
    const inputEl = makeMockElement({ tagName: "INPUT" });
    const textareaEl = makeMockElement({ tagName: "TEXTAREA" });
    const selectEl = makeMockElement({ tagName: "SELECT" });
    const noSwipeParent = makeMockElement({ tagName: "DIV", attrs: { "data-no-swipe": "true" } });
    const childInsideNoSwipe = makeMockElement({ tagName: "SPAN", parentElement: noSwipeParent });
    const editableEl = makeMockElement({ tagName: "DIV", isContentEditable: true });
    const normalDiv = makeMockElement({ tagName: "DIV" });

    expect(shouldIgnoreSwipeTarget(videoEl)).toBe(true);
    expect(shouldIgnoreSwipeTarget(inputEl)).toBe(true);
    expect(shouldIgnoreSwipeTarget(textareaEl)).toBe(true);
    expect(shouldIgnoreSwipeTarget(selectEl)).toBe(true);
    expect(shouldIgnoreSwipeTarget(childInsideNoSwipe)).toBe(true);
    expect(shouldIgnoreSwipeTarget(editableEl)).toBe(true);
    expect(shouldIgnoreSwipeTarget(normalDiv)).toBe(false);

    // Verify controller ignores a full rightward drag starting on <video>
    const ctrl = new SwipeBackController();
    ctrl.handleTouchStart({ clientX: 20, clientY: 200, timestamp: 1000, target: videoEl });
    const move = ctrl.handleTouchMove({
      clientX: 200,
      clientY: 202,
      timestamp: 1100,
      viewportWidth: 390,
    });
    expect(move.isSwiping).toBe(false);
    expect(move.dragX).toBe(0);
    expect(ctrl.handleTouchEnd({ timestamp: 1120, viewportWidth: 390 }).dismissed).toBe(false);
  });

  it("cancels cleanly on touchcancel or multi-touch pinch without dismissing", () => {
    const ctrl = new SwipeBackController();

    ctrl.handleTouchStart({ clientX: 20, clientY: 200, timestamp: 1000 });
    ctrl.handleTouchMove({ clientX: 140, clientY: 205, timestamp: 1100, viewportWidth: 390 });
    expect(ctrl.isSwiping).toBe(true);

    const cancelled = ctrl.handleTouchCancel();
    expect(cancelled.dismissed).toBe(false);
    expect(cancelled.shouldSnapBack).toBe(true);
    expect(ctrl.phase).toBe("idle");

    // Multi-touch ignored
    ctrl.handleTouchStart({ clientX: 20, clientY: 200, timestamp: 2000, touchCount: 2 });
    const multiMove = ctrl.handleTouchMove({
      clientX: 160,
      clientY: 200,
      timestamp: 2080,
      touchCount: 2,
      viewportWidth: 390,
    });
    expect(multiMove.isSwiping).toBe(false);
  });

  it("renders cleanly during SSR via useSwipeBack hook", () => {
    function Probe() {
      const swipe = useSwipeBack({ enabled: true, onClose: vi.fn(), resetKey: "t1" });
      return (
        <div
          data-swiping={String(swipe.isSwiping)}
          data-dragx={String(swipe.dragX)}
          {...swipe.touchHandlers}
        />
      );
    }

    const html = renderToStaticMarkup(<Probe />);
    expect(html).toContain('data-swiping="false"');
    expect(html).toContain('data-dragx="0"');
  });
});
