import { describe, expect, it } from "vitest";
import {
  DEFAULT_INFINITE_SCROLL_COOLDOWN_MS,
  InfiniteScrollGuard,
  MAX_CONSECUTIVE_AUTO_LOADS,
} from "./infiniteScroll";

describe("InfiniteScrollGuard anti-spam and anti-loop protections", () => {
  it("enforces enabled flag, cursor presence, in-flight mutex, and duplicate cursor dedup", () => {
    let now = 10_000;
    const guard = new InfiniteScrollGuard({ cooldownMs: 2500, now: () => now });

    expect(guard.canTrigger(false, "c1")).toEqual({ allow: false, reason: "disabled" });
    expect(guard.canTrigger(true, null)).toEqual({ allow: false, reason: "no_cursor" });
    expect(guard.canTrigger(true, "c1")).toEqual({ allow: true });

    // Strict in-flight mutex blocks concurrent loads
    expect(guard.begin("c1")).toBe(true);
    expect(guard.begin("c1")).toBe(false);
    expect(guard.canTrigger(true, "c1")).toEqual({ allow: false, reason: "in_flight" });
    expect(guard.canTrigger(true, "c2")).toEqual({ allow: false, reason: "in_flight" });

    // Finishing with unchanged cursor exhausts pagination cleanly
    guard.finishSuccess("c1", "c1", 5);
    expect(guard.state.exhausted).toBe(true);
    expect(guard.canTrigger(true, "c1")).toEqual({ allow: false, reason: "exhausted" });
  });

  it("prevents runaway auto-fetch loops when filtered batches leave sentinel visible", () => {
    let now = 10_000;
    const guard = new InfiniteScrollGuard({ cooldownMs: DEFAULT_INFINITE_SCROLL_COOLDOWN_MS, now: () => now });

    // Batch 1 succeeds with 3 visible posts -> sentinel stays visible, user has NOT scrolled yet
    expect(guard.canTrigger(true, "c1")).toEqual({ allow: true });
    guard.begin("c1");
    guard.finishSuccess("c1", "c2", 3);

    // Even after waiting 10 seconds, auto-load MUST NOT re-fire without new user scroll movement
    now += 10_000;
    expect(guard.canTrigger(true, "c2")).toEqual({ allow: false, reason: "awaiting_scroll" });

    // User scrolls again, but test cooldown enforcement too
    let now2 = 20_000;
    const guard2 = new InfiniteScrollGuard({ cooldownMs: 2500, now: () => now2 });
    guard2.begin("c1");
    guard2.finishSuccess("c1", "c2", 4);
    guard2.noteUserScroll();
    now2 += 1000;
    const cool = guard2.canTrigger(true, "c2");
    expect(cool.allow).toBe(false);
    if (!cool.allow) {
      expect(cool.reason).toBe("cooldown");
      expect(cool.retryAfterMs).toBe(1500);
    }
    now2 += 1600;
    expect(guard2.canTrigger(true, "c2")).toEqual({ allow: true });
  });

  it("immediately pauses auto-loading when a newly fetched batch yields 0 visible tweets", () => {
    let now = 10_000;
    const guard = new InfiniteScrollGuard({ cooldownMs: 2500, now: () => now });

    guard.begin("c1", { auto: true });
    guard.finishSuccess("c1", "c2", 0, { auto: true });

    expect(guard.state.pausedReason).toMatch(/0 visible/i);
    expect(guard.state.isErrorPause).toBe(false);
    guard.noteUserScroll();
    now += 5000;
    expect(guard.canTrigger(true, "c2")).toEqual({ allow: false, reason: "paused" });

    // Manual "Load next batch" resets pause and loads cleanly
    guard.clearForManualLoad();
    expect(guard.canTrigger(true, "c2")).toEqual({ allow: true });
  });

  it("caps consecutive auto-loads at 5 and pauses until manual Load next batch", () => {
    let now = 10_000;
    const guard = new InfiniteScrollGuard({
      cooldownMs: 2500,
      maxConsecutiveAutoLoads: MAX_CONSECUTIVE_AUTO_LOADS,
      now: () => now,
    });

    for (let i = 1; i <= MAX_CONSECUTIVE_AUTO_LOADS; i++) {
      const cur = `c${i}`;
      const next = `c${i + 1}`;
      expect(guard.canTrigger(true, cur)).toEqual({ allow: true });
      guard.begin(cur, { auto: true });
      guard.finishSuccess(cur, next, 5, { auto: true });
      guard.noteUserScroll();
      now += 3000;
    }

    expect(guard.state.consecutiveAutoLoads).toBe(5);
    expect(guard.state.pausedReason).toMatch(/5 auto-loaded/i);
    expect(guard.canTrigger(true, "c6")).toEqual({ allow: false, reason: "paused" });

    // Manual click resets consecutive counter
    guard.clearForManualLoad();
    expect(guard.canTrigger(true, "c6")).toEqual({ allow: true });
  });

  it("stops cleanly on errors / HTTP 429 rate limits and resumes only after explicit retry", () => {
    let now = 10_000;
    const guard = new InfiniteScrollGuard({ cooldownMs: 2500, now: () => now });

    guard.begin("c1", { auto: true });
    guard.finishError("HTTP 429 rate limited");

    expect(guard.state.isErrorPause).toBe(true);
    expect(guard.state.pausedReason).toBe("HTTP 429 rate limited");
    guard.noteUserScroll();
    now += 10_000;
    expect(guard.canTrigger(true, "c1")).toEqual({ allow: false, reason: "paused" });

    // Retry clears error and allows retrying the same cursor c1
    guard.clearForManualLoad();
    expect(guard.canTrigger(true, "c1")).toEqual({ allow: true });
  });
});
