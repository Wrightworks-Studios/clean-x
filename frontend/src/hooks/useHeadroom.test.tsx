import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_DOWN_THRESHOLD,
  DEFAULT_MOBILE_BREAKPOINT_PX,
  DEFAULT_TOP_THRESHOLD,
  DEFAULT_UP_THRESHOLD,
  detectDesktopViewport,
  detectReducedMotion,
  HeadroomController,
  isHeaderInteractiveLocked,
  isInteractiveHeaderControl,
  readElementScrollMetrics,
  readWindowScrollMetrics,
  useHeadroom,
  useScrollDirection,
} from "./useHeadroom";

afterEach(() => {
  vi.unstubAllGlobals();
});

const VIEWPORT = { clientHeight: 844, scrollHeight: 2400 };

describe("HeadroomController scroll-aware top-bar state machine", () => {
  it("stays visible near the top (scrollTop <= 56px)", () => {
    const ctrl = new HeadroomController();

    expect(ctrl.hidden).toBe(false);
    expect(ctrl.update({ scrollTop: 0, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 24, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: DEFAULT_TOP_THRESHOLD, ...VIEWPORT })).toBe(false);
    expect(ctrl.hidden).toBe(false);
  });

  it("hides only after cumulative downward scroll past 56px reaches >= 12px", () => {
    const ctrl = new HeadroomController();

    // Reach edge of top zone
    expect(ctrl.update({ scrollTop: 56, ...VIEWPORT })).toBe(false);
    // Small 11px downward scroll past top threshold (< 12px) stays visible
    expect(ctrl.update({ scrollTop: 67, ...VIEWPORT })).toBe(false);
    // 1px more reaches 12px cumulative downward scroll -> hides
    expect(ctrl.update({ scrollTop: 68, ...VIEWPORT })).toBe(true);
    expect(ctrl.direction).toBe("down");

    // Incremental micro-steps from visible state accumulate cleanly
    const ctrl2 = new HeadroomController();
    ctrl2.update({ scrollTop: 56, ...VIEWPORT });
    expect(ctrl2.update({ scrollTop: 60, ...VIEWPORT })).toBe(false); // +4
    expect(ctrl2.update({ scrollTop: 64, ...VIEWPORT })).toBe(false); // +8
    expect(ctrl2.update({ scrollTop: 67, ...VIEWPORT })).toBe(false); // +11
    expect(ctrl2.update({ scrollTop: 68, ...VIEWPORT })).toBe(true); // +12
  });

  it("reveals immediately once upward scroll reaches >= 6px and ignores tiny upward jitter", () => {
    const ctrl = new HeadroomController();

    expect(ctrl.update({ scrollTop: 400, ...VIEWPORT })).toBe(true);

    // 5px upward jitter (< 6px) stays hidden
    expect(ctrl.update({ scrollTop: 395, ...VIEWPORT })).toBe(true);
    // Reversing downward resets upward accumulator
    expect(ctrl.update({ scrollTop: 399, ...VIEWPORT })).toBe(true);
    // 3px + 3px = 6px upward movement -> immediately reveals!
    expect(ctrl.update({ scrollTop: 396, ...VIEWPORT })).toBe(true);
    expect(ctrl.update({ scrollTop: 393, ...VIEWPORT })).toBe(false);
    expect(ctrl.direction).toBe("up");

    // Jumping back inside top threshold (<= 56) also reveals immediately
    expect(ctrl.update({ scrollTop: 500, ...VIEWPORT })).toBe(true);
    expect(ctrl.update({ scrollTop: 50, ...VIEWPORT })).toBe(false);
  });

  it("ignores iOS top rubber-band overscroll (scrollTop < 0)", () => {
    const ctrl = new HeadroomController({ topThreshold: 0 });

    // Pull past top into negative overscroll and bounce back to 0: must never count as downward scroll
    expect(ctrl.update({ scrollTop: 0, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: -45, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: -20, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: -5, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 0, ...VIEWPORT })).toBe(false);
    // 11px downward scroll from 0 still under 12px threshold
    expect(ctrl.update({ scrollTop: 11, ...VIEWPORT })).toBe(false);
    // 12px real downward scroll hides
    expect(ctrl.update({ scrollTop: 12, ...VIEWPORT })).toBe(true);
  });

  it("ignores iOS bottom rubber-band overscroll & upward bounce-back when scrollTop + clientHeight >= scrollHeight - 2", () => {
    const ctrl = new HeadroomController();
    const dims = { clientHeight: 800, scrollHeight: 2000 }; // maxScroll = 1200

    // Scroll down near and onto bottom -> hidden
    expect(ctrl.update({ scrollTop: 900, ...dims })).toBe(true);
    expect(ctrl.update({ scrollTop: 1200, ...dims })).toBe(true);

    // iOS rubber-band overscrolls past bottom (1248) and bounces back 1248 -> 1220 -> 1200 -> 1198
    expect(ctrl.update({ scrollTop: 1248, ...dims })).toBe(true);
    expect(ctrl.update({ scrollTop: 1220, ...dims })).toBe(true);
    expect(ctrl.update({ scrollTop: 1205, ...dims })).toBe(true);
    expect(ctrl.update({ scrollTop: 1200, ...dims })).toBe(true);
    expect(ctrl.update({ scrollTop: 1199, ...dims })).toBe(true);
    expect(ctrl.update({ scrollTop: 1198, ...dims })).toBe(true); // 1198 + 800 = 1998 >= 1998

    // Genuine upward scroll away from bottom edge (1198 -> 1190, -8px >= 6px) immediately reveals
    expect(ctrl.update({ scrollTop: 1190, ...dims })).toBe(false);
  });

  it("stays visible on non-scrollable short content", () => {
    const ctrl = new HeadroomController();
    expect(ctrl.update({ scrollTop: 100, clientHeight: 844, scrollHeight: 844 })).toBe(false);
    expect(ctrl.update({ scrollTop: 100, clientHeight: 844, scrollHeight: 846 })).toBe(false);
  });

  it("stays pinned visible when disabled or pinned (focused input / open drawer / desktop)", () => {
    const ctrl = new HeadroomController();

    // Hide via downward scroll
    expect(ctrl.update({ scrollTop: 500, ...VIEWPORT })).toBe(true);

    // Pinning (e.g. Search input focused or Digest drawer open) immediately reveals and locks visible
    expect(ctrl.setPinned(true, { scrollTop: 500, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 700, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 900, ...VIEWPORT })).toBe(false);

    // Unpinning keeps it visible until new downward scroll >= 12px occurs
    expect(ctrl.setPinned(false, { scrollTop: 900, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 910, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 912, ...VIEWPORT })).toBe(true);

    // Disabling (e.g. desktop >= 768px or modal overlay open) reveals immediately and stays pinned
    expect(ctrl.setEnabled(false, { scrollTop: 912, ...VIEWPORT })).toBe(false);
    expect(ctrl.update({ scrollTop: 1300, ...VIEWPORT })).toBe(false);
    expect(ctrl.hidden).toBe(false);
  });

  it("resets cleanly to visible on view/tab switch or refresh and re-anchors scroll offset", () => {
    const ctrl = new HeadroomController();

    expect(ctrl.update({ scrollTop: 600, ...VIEWPORT })).toBe(true);

    // Switching tabs / clicking Refresh resets hidden=false anchored at restored scrollTop=600
    expect(ctrl.reset({ scrollTop: 600, ...VIEWPORT })).toBe(false);
    expect(ctrl.direction).toBeNull();
    // Same scroll position does not re-hide
    expect(ctrl.update({ scrollTop: 600, ...VIEWPORT })).toBe(false);
    // Subsequent downward scroll >= 12px hides again cleanly
    expect(ctrl.update({ scrollTop: 615, ...VIEWPORT })).toBe(true);
  });
});

describe("useHeadroom viewport, focus, reduced-motion, and container helpers", () => {
  it("disables headroom on desktop (>= 768px) and enables on mobile (< 768px)", () => {
    expect(DEFAULT_MOBILE_BREAKPOINT_PX).toBe(768);
    expect(DEFAULT_TOP_THRESHOLD).toBe(56);
    expect(DEFAULT_DOWN_THRESHOLD).toBe(12);
    expect(DEFAULT_UP_THRESHOLD).toBe(6);

    // Desktop via matchMedia
    vi.stubGlobal("window", {
      matchMedia: (q: string) => ({ matches: q === "(min-width: 768px)" }),
      innerWidth: 1440,
    });
    expect(detectDesktopViewport()).toBe(true);

    // Mobile via matchMedia
    vi.stubGlobal("window", {
      matchMedia: () => ({ matches: false }),
      innerWidth: 390,
    });
    expect(detectDesktopViewport()).toBe(false);

    // Fallback to innerWidth when matchMedia is absent
    vi.stubGlobal("window", { innerWidth: 1024 });
    expect(detectDesktopViewport()).toBe(true);

    vi.stubGlobal("window", { innerWidth: 390 });
    expect(detectDesktopViewport()).toBe(false);
  });

  it("detects prefers-reduced-motion: reduce safely", () => {
    vi.stubGlobal("window", {
      matchMedia: (q: string) => ({ matches: q === "(prefers-reduced-motion: reduce)" }),
    });
    expect(detectReducedMotion()).toBe(true);

    vi.stubGlobal("window", {
      matchMedia: () => ({ matches: false }),
    });
    expect(detectReducedMotion()).toBe(false);
  });

  it("pins header when interactive inputs/dropdowns inside header are focused/open, without locking on plain button clicks", () => {
    const mockElement = (opts: {
      tagName: string;
      type?: string;
      isContentEditable?: boolean;
      attrs?: Record<string, string>;
    }) =>
      ({
        tagName: opts.tagName,
        type: opts.type ?? "",
        isContentEditable: Boolean(opts.isContentEditable),
        getAttribute: (name: string) => opts.attrs?.[name] ?? null,
      }) as unknown as Element;

    const searchInput = mockElement({ tagName: "INPUT", type: "text" });
    const selectEl = mockElement({ tagName: "SELECT" });
    const textareaEl = mockElement({ tagName: "TEXTAREA" });
    const editableEl = mockElement({ tagName: "DIV", isContentEditable: true });
    const expandedBtn = mockElement({ tagName: "BUTTON", attrs: { "aria-expanded": "true" } });
    const plainBtn = mockElement({ tagName: "BUTTON" });
    const submitInput = mockElement({ tagName: "INPUT", type: "submit" });

    expect(isInteractiveHeaderControl(searchInput)).toBe(true);
    expect(isInteractiveHeaderControl(selectEl)).toBe(true);
    expect(isInteractiveHeaderControl(textareaEl)).toBe(true);
    expect(isInteractiveHeaderControl(editableEl)).toBe(true);
    expect(isInteractiveHeaderControl(expandedBtn)).toBe(true);
    expect(isInteractiveHeaderControl(plainBtn)).toBe(false);
    expect(isInteractiveHeaderControl(submitInput)).toBe(false);

    const headerWithFocusedSearch = {
      contains: (node: Node | null) => node === (searchInput as unknown as Node),
      querySelector: () => null,
    } as unknown as HTMLElement;
    expect(isHeaderInteractiveLocked(headerWithFocusedSearch, searchInput)).toBe(true);
    expect(isHeaderInteractiveLocked(headerWithFocusedSearch, plainBtn)).toBe(false);

    const headerWithOpenDropdown = {
      contains: () => false,
      querySelector: (sel: string) => (sel.includes("aria-expanded") ? expandedBtn : null),
    } as unknown as HTMLElement;
    expect(isHeaderInteractiveLocked(headerWithOpenDropdown, null)).toBe(true);
  });

  it("reads metrics from both window scroll and arbitrary scrollable container elements", () => {
    vi.stubGlobal("window", { scrollY: 320, innerHeight: 844 });
    vi.stubGlobal("document", {
      documentElement: { clientHeight: 844, scrollHeight: 2600 },
      body: { scrollHeight: 2600 },
    });
    expect(readWindowScrollMetrics()).toEqual({
      scrollTop: 320,
      clientHeight: 844,
      scrollHeight: 2600,
    });

    const container = {
      scrollTop: 450,
      clientHeight: 790,
      scrollHeight: 3200,
    } as unknown as HTMLElement;
    expect(readElementScrollMetrics(container)).toEqual({
      scrollTop: 450,
      clientHeight: 790,
      scrollHeight: 3200,
    });
  });

  it("renders cleanly during SSR via both useHeadroom and useScrollDirection exports", () => {
    expect(useScrollDirection).toBe(useHeadroom);

    function Probe() {
      const hr = useHeadroom();
      return <div data-hidden={String(hr.hidden)} data-desktop={String(hr.isDesktop)} />;
    }

    const html = renderToStaticMarkup(<Probe />);
    expect(html).toContain('data-hidden="false"');
  });
});
