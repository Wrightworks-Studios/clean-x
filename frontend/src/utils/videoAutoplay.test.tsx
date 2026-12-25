import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { MediaGrid } from "../components/MediaGrid";
import type { TweetMedia } from "../types";
import {
  isSafeTwitterPosterUrl,
  isSafeTwitterVideoUrl,
  VideoAutoplayCoordinator,
  type ManagedVideoLike,
} from "./videoAutoplay";

function createMockVideo(top: number, height: number): ManagedVideoLike & {
  playCalls: number;
  pauseCalls: number;
  setRect: (nextTop: number, nextHeight?: number) => void;
} {
  let currentTop = top;
  let currentHeight = height;
  const video = {
    muted: false,
    defaultMuted: false,
    paused: true,
    playCalls: 0,
    pauseCalls: 0,
    play() {
      video.playCalls += 1;
      video.paused = false;
      return Promise.resolve();
    },
    pause() {
      video.pauseCalls += 1;
      video.paused = true;
    },
    getBoundingClientRect() {
      return {
        top: currentTop,
        bottom: currentTop + currentHeight,
        width: 520,
        height: currentHeight,
      };
    },
    setRect(nextTop: number, nextHeight?: number) {
      currentTop = nextTop;
      if (typeof nextHeight === "number") currentHeight = nextHeight;
    },
  };
  return video;
}

describe("Inline video URL validation & MediaGrid rendering", () => {
  it("strictly validates https://video.twimg.com video URLs and rejects unsafe hosts/schemes", () => {
    expect(
      isSafeTwitterVideoUrl("https://video.twimg.com/ext_tw_video/12345/pu/vid/avc1/720x1280/clip.mp4?tag=12")
    ).toBe(true);
    expect(isSafeTwitterVideoUrl("https://video.twimg.com/tweet_video/abc123.mp4")).toBe(true);

    expect(isSafeTwitterVideoUrl("http://video.twimg.com/clip.mp4")).toBe(false);
    expect(isSafeTwitterVideoUrl("https://evil.example/clip.mp4")).toBe(false);
    expect(isSafeTwitterVideoUrl("https://video.twimg.com.evil.example/clip.mp4")).toBe(false);
    expect(isSafeTwitterVideoUrl("https://video.twimg.com:8443/clip.mp4")).toBe(false);
    expect(isSafeTwitterVideoUrl("https://user:pass@video.twimg.com/clip.mp4")).toBe(false);
    expect(isSafeTwitterVideoUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeTwitterVideoUrl("")).toBe(false);
    expect(isSafeTwitterVideoUrl(null)).toBe(false);

    expect(isSafeTwitterPosterUrl("https://pbs.twimg.com/ext_tw_video_thumb/1/img/poster.jpg")).toBe(true);
    expect(isSafeTwitterPosterUrl("https://evil.example/poster.jpg")).toBe(false);
  });

  it("renders inline muted playsInline video for valid video.twimg.com MP4 and loops animated_gif", () => {
    const videoMedia: TweetMedia[] = [
      {
        type: "video",
        url: "https://video.twimg.com/ext_tw_video/1/vid/1280x720/demo.mp4?tag=12",
        posterUrl: "https://pbs.twimg.com/ext_tw_video_thumb/1/img/thumb.jpg",
        width: 1280,
        height: 720,
        durationMs: 42_000,
      },
    ];
    const html = renderToStaticMarkup(
      <MediaGrid media={videoMedia} tweetHref="https://x.com/alice/status/1" onOpenImage={vi.fn()} />
    );

    expect(html).toContain("<video");
    expect(html).toContain('src="https://video.twimg.com/ext_tw_video/1/vid/1280x720/demo.mp4?tag=12"');
    expect(html).toContain('poster="https://pbs.twimg.com/ext_tw_video_thumb/1/img/thumb.jpg"');
    expect(html).toContain("playsInline");
    expect(html).toContain("controls");
    expect(html).toContain('preload="none"');
    expect(html).toContain("max-h-[520px]");
    expect(html).toContain("0:42");
    expect(html).not.toContain("loop");

    const gifMedia: TweetMedia[] = [
      {
        type: "animated_gif",
        url: "https://video.twimg.com/tweet_video/gif123.mp4",
        posterUrl: "https://pbs.twimg.com/tweet_video_thumb/gif123.jpg",
        width: 480,
        height: 360,
      },
    ];
    const gifHtml = renderToStaticMarkup(
      <MediaGrid media={gifMedia} tweetHref="https://x.com/alice/status/2" onOpenImage={vi.fn()} />
    );
    expect(gifHtml).toContain("<video");
    expect(gifHtml).toContain("loop");
    expect(gifHtml).toContain(">GIF</span>");
  });

  it("falls back to external X link when video src fails strict video.twimg.com validation", () => {
    const unsafeMedia: TweetMedia[] = [
      {
        type: "video",
        url: "https://untrusted.example.com/bad.mp4",
        posterUrl: "https://pbs.twimg.com/media/poster.jpg",
      },
    ];
    const html = renderToStaticMarkup(
      <MediaGrid media={unsafeMedia} tweetHref="https://x.com/alice/status/9" onOpenImage={vi.fn()} />
    );
    expect(html).not.toContain("<video");
    expect(html).toContain('href="https://x.com/alice/status/9"');
    expect(html).toContain("Open on X");
  });
});

describe("VideoAutoplayCoordinator single most-centered selection & modal surface isolation", () => {
  it("defaults videos to muted and plays ONLY the single visible video closest to viewport center", () => {
    const coord = new VideoAutoplayCoordinator();
    const viewport = { top: 0, bottom: 900 }; // vertical center = 450

    const topVid = createMockVideo(40, 220); // mid = 150 (dist = 300)
    const centerVid = createMockVideo(330, 240); // mid = 450 (dist = 0)
    const bottomVid = createMockVideo(640, 220); // mid = 750 (dist = 300)

    coord.register("v_top", topVid, "timeline", { initialRatio: 0.9 });
    coord.register("v_center", centerVid, "timeline", { initialRatio: 0.9 });
    coord.register("v_bottom", bottomVid, "timeline", { initialRatio: 0.9 });

    // Every registered video is muted by default
    expect(topVid.muted).toBe(true);
    expect(centerVid.muted).toBe(true);
    expect(bottomVid.muted).toBe(true);

    const winner1 = coord.evaluate(viewport);
    expect(winner1).toBe("v_center");
    expect(centerVid.paused).toBe(false);
    expect(topVid.paused).toBe(true);
    expect(bottomVid.paused).toBe(true);

    // Scroll down so v_bottom moves to center and v_center moves near top
    topVid.setRect(-400);
    centerVid.setRect(40);
    bottomVid.setRect(340);
    coord.updateIntersection("v_top", 0);
    coord.updateIntersection("v_center", 0.8);
    coord.updateIntersection("v_bottom", 0.95);

    const winner2 = coord.evaluate(viewport);
    expect(winner2).toBe("v_bottom");
    expect(bottomVid.paused).toBe(false);
    expect(centerVid.paused).toBe(true);
    expect(topVid.paused).toBe(true);
  });

  it("ignores videos below 0.45 intersection ratio, respects manual user pause, and pauses on tab hidden", () => {
    const coord = new VideoAutoplayCoordinator();
    const viewport = { top: 0, bottom: 900 };

    const lowRatioVid = createMockVideo(350, 200);
    coord.register("v1", lowRatioVid, "timeline", { initialRatio: 0.3 });
    expect(coord.evaluate(viewport)).toBeNull();
    expect(lowRatioVid.paused).toBe(true);

    // Bring into view -> plays
    coord.updateIntersection("v1", 0.7);
    expect(coord.evaluate(viewport)).toBe("v1");
    expect(lowRatioVid.paused).toBe(false);

    // User manually pauses -> coordinator does NOT fight them while still in view
    lowRatioVid.paused = true;
    coord.handleUserPause("v1");
    expect(coord.evaluate(viewport)).toBeNull();
    expect(lowRatioVid.paused).toBe(true);

    // Leaves view (< 0.1) then re-enters -> autoplay works again
    coord.updateIntersection("v1", 0.0);
    coord.updateIntersection("v1", 0.8);
    expect(coord.evaluate(viewport)).toBe("v1");
    expect(lowRatioVid.paused).toBe(false);

    // Document hidden immediately pauses active video
    coord.handleVisibilityChange(true);
    expect(lowRatioVid.paused).toBe(true);
    expect(coord.getActiveWinnerId()).toBeNull();

    // Document visible resumes cleanly
    coord.handleVisibilityChange(false);
    expect(coord.evaluate(viewport)).toBe("v1");
    expect(lowRatioVid.paused).toBe(false);
  });

  it("pauses all background timeline videos when a Thread/Profile modal opens and resumes on Back", () => {
    const coord = new VideoAutoplayCoordinator();
    const viewport = { top: 0, bottom: 900 };

    const feedVid = createMockVideo(340, 220);
    const modalVid = createMockVideo(320, 240);

    coord.register("feed_v", feedVid, "timeline", { initialRatio: 0.95 });
    expect(coord.evaluate(viewport)).toBe("feed_v");
    expect(feedVid.paused).toBe(false);

    // Modal opens -> switches activeSurface to "modal" -> feed video immediately pauses!
    coord.setActiveSurface("modal");
    expect(feedVid.paused).toBe(true);

    coord.register("modal_v", modalVid, "modal", { initialRatio: 0.9 });
    expect(coord.evaluate(viewport)).toBe("modal_v");
    expect(modalVid.paused).toBe(false);
    expect(feedVid.paused).toBe(true);

    // Modal closes -> activeSurface back to "timeline" -> modal pauses, feed video resumes!
    coord.unregister("modal_v");
    coord.setActiveSurface("timeline");
    expect(coord.evaluate(viewport)).toBe("feed_v");
    expect(feedVid.paused).toBe(false);
  });
});
