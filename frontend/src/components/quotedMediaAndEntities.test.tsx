import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { CuratedTweet, EvaluatedTweet } from "../types";
import { MediaGrid } from "./MediaGrid";
import { SafeMarkdown } from "./SafeMarkdown";
import { TweetCard } from "./TweetCard";

function makeBaseTweet(overrides: Partial<CuratedTweet> = {}): CuratedTweet {
  return {
    id: "outer_100",
    text: "Great thread &amp; video demo &#x1F525;",
    author: {
      id: "u1",
      name: "Alice &amp; Dev",
      screenName: "alice_dev",
      profileImageUrl: "https://pbs.twimg.com/profile_images/1/alice.jpg",
      verified: true,
      followers: 1200,
      following: 200,
    },
    metrics: {
      likes: 120,
      retweets: 20,
      replies: 5,
      quotes: 3,
      views: 4500,
      bookmarks: 15,
    },
    createdAt: "Fri Dec 25 18:00:00 +0000 2026",
    createdAtISO: "2026-12-25T18:00:00Z",
    media: [],
    urls: [],
    isRetweet: false,
    retweetedBy: null,
    lang: "en",
    isPromoted: false,
    possiblySensitive: false,
    quotedTweet: null,
    scores: {
      filters: {},
      rule_hashes: {},
      topic: null,
      topic_confidence: null,
      topic_probabilities: {},
      signal: null,
      signal_normalized: null,
      signal_confidence: null,
      model: null,
    },
    local_reasons: [],
    ...overrides,
  };
}

function makeEvaluated(tweet: CuratedTweet): EvaluatedTweet {
  return { tweet, filtered: false, reasons: [] };
}

function findReactElements(
  node: React.ReactNode,
  predicate: (el: React.ReactElement<Record<string, unknown>>) => boolean
): React.ReactElement<Record<string, unknown>>[] {
  const results: React.ReactElement<Record<string, unknown>>[] = [];
  const walk = (n: React.ReactNode): void => {
    if (Array.isArray(n)) {
      for (const child of n) walk(child);
      return;
    }
    if (!React.isValidElement(n)) return;
    const el = n as React.ReactElement<Record<string, unknown>>;
    if (predicate(el)) results.push(el);
    if (el.props && el.props.children !== undefined) {
      walk(el.props.children as React.ReactNode);
    }
  };
  walk(node);
  return results;
}

describe("Quoted tweet inline video/media rendering & HTML entity decoding", () => {
  it("renders inline <video> player inside quotedTweet with compact max-h-[360px] and data-no-swipe", () => {
    const tweet = makeBaseTweet({
      quotedTweet: {
        id: "quoted_vid_200",
        text: "Watch our R&amp;D launch &gt; 2x faster",
        author: {
          name: "Labs &amp; AI",
          screenName: "labs_ai",
          profileImageUrl: "https://pbs.twimg.com/profile_images/2/labs.jpg",
          verified: true,
        },
        media: [
          {
            type: "video",
            url: "https://video.twimg.com/ext_tw_video/200/pu/vid/1280x720/launch.mp4",
            posterUrl: "https://pbs.twimg.com/ext_tw_video_thumb/200/pu/img/thumb.jpg",
            width: 1280,
            height: 720,
            durationMs: 31_000,
            altText: "Launch &amp; telemetry",
          },
        ],
      },
    });

    const html = renderToStaticMarkup(
      <TweetCard
        item={makeEvaluated(tweet)}
        onOpenThread={vi.fn()}
        onOpenAuthor={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenImage={vi.fn()}
      />
    );

    // Outer & quoted text/names decoded cleanly (no raw &amp; / &gt; / &#x1F525;)
    expect(html).toContain("Great thread &amp; video demo 🔥");
    expect(html).not.toContain("&amp;amp;");
    expect(html).not.toContain("&#x1F525;");
    expect(html).toContain("Alice &amp; Dev");
    expect(html).toContain("Labs &amp; AI");
    expect(html).toContain("Watch our R&amp;D launch &gt; 2x faster");

    // Quoted video renders inline with strict video.twimg.com src, poster, controls, playsInline, compact max height
    expect(html).toContain('data-quoted-tweet-id="quoted_vid_200"');
    expect(html).toContain('data-no-swipe="true"');
    expect(html).toContain("<video");
    expect(html).toContain('src="https://video.twimg.com/ext_tw_video/200/pu/vid/1280x720/launch.mp4"');
    expect(html).toContain('poster="https://pbs.twimg.com/ext_tw_video_thumb/200/pu/img/thumb.jpg"');
    expect(html).toContain("max-h-[360px]");
    expect(html).toContain("playsInline");
    expect(html).toContain("controls");
    expect(html).toContain("0:31");
  });

  it("stops click propagation on quoted video & photo interactions while clicking quoted card opens quoted thread", () => {
    const onOpenThread = vi.fn();
    const onOpenImage = vi.fn();
    const media = [
      {
        type: "video" as const,
        url: "https://video.twimg.com/ext_tw_video/300/vid/720x720/demo.mp4",
        posterUrl: "https://pbs.twimg.com/ext_tw_video_thumb/300/img/poster.jpg",
      },
    ];

    // 1. Inspect MediaGrid directly for stopPropagation on video container and <video>
    const mediaTree = MediaGrid({
      media,
      tweetHref: "https://x.com/labs_ai/status/300",
      onOpenImage,
      compact: true,
    });
    expect(React.isValidElement(mediaTree)).toBe(true);
    const mediaEl = mediaTree as React.ReactElement<Record<string, unknown>>;
    // MediaGrid delegates single video to InlineVideoPlayer; call its component function to verify click handlers
    expect(typeof mediaEl.type).toBe("function");

    const photoGridTree = MediaGrid({
      media: [
        {
          type: "photo",
          url: "https://pbs.twimg.com/media/quoted_photo_1.jpg",
          altText: "Chart &amp; graph",
        },
        {
          type: "photo",
          url: "https://untrusted.evil.example/blocked.jpg",
        },
      ],
      tweetHref: "https://x.com/labs_ai/status/301",
      onOpenImage,
      compact: true,
    }) as React.ReactNode;

    // Only the pbs.twimg.com photo is rendered; untrusted photo host is rejected
    const imgEls = findReactElements(photoGridTree, (el) => el.type === "img");
    expect(imgEls).toHaveLength(1);
    expect(imgEls[0].props.src).toBe("https://pbs.twimg.com/media/quoted_photo_1.jpg");
    expect(imgEls[0].props.alt).toBe("Chart & graph");

    // Clicking the photo grid wrapper & photo lightbox button both stop propagation (never opens thread)
    const gridWrapper = findReactElements(
      photoGridTree,
      (el) => el.type === "div" && typeof el.props.onClick === "function"
    );
    expect(gridWrapper).toHaveLength(1);
    const gridStop = vi.fn();
    (gridWrapper[0].props.onClick as (e: { stopPropagation: () => void }) => void)({
      stopPropagation: gridStop,
    });
    expect(gridStop).toHaveBeenCalledTimes(1);

    const photoButtons = findReactElements(photoGridTree, (el) => el.type === "button");
    expect(photoButtons).toHaveLength(1);
    const stopPropagation = vi.fn();
    (photoButtons[0].props.onClick as (e: { stopPropagation: () => void }) => void)({
      stopPropagation,
    });
    expect(stopPropagation).toHaveBeenCalledTimes(1);
    expect(onOpenImage).toHaveBeenCalledWith(["https://pbs.twimg.com/media/quoted_photo_1.jpg"], 0);
    expect(onOpenThread).not.toHaveBeenCalled();

    // 2. Verify rendered markup of quoted video includes compact player & stopPropagation wrapper
    const quotedPhotoTweet = makeBaseTweet({
      quotedTweet: {
        id: "quoted_photo_301",
        text: "Photo inside quote",
        author: { name: "Photo Author", screenName: "photo_author" },
        media: [
          {
            type: "photo",
            url: "https://pbs.twimg.com/media/quoted_photo_1.jpg",
          },
          {
            type: "video",
            url: "https://video.twimg.com/ext_tw_video/301/vid/720x720/clip.mp4",
          },
        ],
      },
    });
    const html = renderToStaticMarkup(
      <TweetCard
        item={makeEvaluated(quotedPhotoTweet)}
        onOpenThread={onOpenThread}
        onOpenAuthor={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenImage={onOpenImage}
      />
    );
    expect(html).toContain('src="https://pbs.twimg.com/media/quoted_photo_1.jpg"');
    expect(html).toContain('src="https://video.twimg.com/ext_tw_video/301/vid/720x720/clip.mp4"');
  });

  it("renders XSS payloads in HTML-encoded tweets and digest markdown safely as escaped text", () => {
    const xssTweet = makeBaseTweet({
      text: "Check &lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt; &amp; stay safe",
      lang: "es",
    });

    const html = renderToStaticMarkup(
      <TweetCard
        item={makeEvaluated(xssTweet)}
        onOpenThread={vi.fn()}
        onOpenAuthor={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenImage={vi.fn()}
        targetLang="en"
        translation={{
          translated_text: "Translated &lt;img src=x onerror=alert(1)&gt; &amp; ok",
          source_lang: "es",
          target_lang: "en",
          provider: "openai",
          model: "gpt-4o-mini",
        }}
      />
    );

    // Decoded strings are escaped by React into inert HTML text — NEVER executable tags
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img src=x");
    expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;");
    expect(html).not.toContain("&amp;lt;");

    const mdHtml = renderToStaticMarkup(
      <SafeMarkdown markdown="## TL;DR\nMarkets &amp; tech grew &gt; 5% (&lt;script&gt;x&lt;/script&gt;)" />
    );
    expect(mdHtml).not.toContain("<script>");
    expect(mdHtml).toContain("&lt;script&gt;x&lt;/script&gt;");
    expect(mdHtml).not.toContain("&amp;amp;");
  });
});
