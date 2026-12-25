import React, { useEffect, useId, useRef, useState } from "react";
import { Play, ExternalLink } from "lucide-react";
import type { TweetMedia } from "../types";
import { decodeHtmlEntities } from "../utils/htmlEntities";
import {
  isSafeTwitterImageUrl,
  isSafeTwitterPosterUrl,
  isSafeTwitterVideoUrl,
  useVideoAutoplay,
  useVideoSurface,
} from "../utils/videoAutoplay";

interface MediaGridProps {
  media: TweetMedia[];
  tweetHref: string;
  onOpenImage: (images: string[], startIndex: number) => void;
  compact?: boolean;
}

function formatDurationMs(durationMs?: number | null): string | null {
  if (!durationMs || durationMs <= 0) return null;
  const totalSeconds = Math.floor(durationMs / 1000);
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

const ExternalVideoFallback: React.FC<{
  vid: TweetMedia;
  tweetHref: string;
  compact?: boolean;
}> = ({ vid, tweetHref, compact = false }) => {
  const safePoster = isSafeTwitterPosterUrl(vid.posterUrl) ? vid.posterUrl! : undefined;
  const durationLabel = formatDurationMs(vid.durationMs);
  const decodedAlt = vid.altText ? decodeHtmlEntities(vid.altText) : "Video preview";
  const roundedClass = compact ? "rounded-xl" : "rounded-2xl";
  const maxHeightClass = compact ? "max-h-[360px]" : "max-h-[380px]";

  return (
    <a
      href={tweetHref}
      target="_blank"
      rel="noopener noreferrer"
      onClick={(e) => e.stopPropagation()}
      className={`mt-2.5 block relative ${roundedClass} overflow-hidden border xc-border group bg-black/40`}
    >
      {safePoster ? (
        <img
          src={safePoster}
          alt={decodedAlt}
          referrerPolicy="no-referrer"
          className={`w-full ${maxHeightClass} object-cover group-hover:opacity-90 transition-opacity`}
          loading="lazy"
        />
      ) : (
        <div className="w-full h-48 flex items-center justify-center xc-elevated">
          <span className="text-sm xc-muted">Watch video on X</span>
        </div>
      )}
      <div className="absolute inset-0 flex items-center justify-center">
        <div className="w-14 h-14 rounded-full bg-[#1d9bf0]/90 text-white flex items-center justify-center shadow-lg group-hover:scale-105 transition-transform">
          <Play className="w-6 h-6 fill-current ml-0.5" />
        </div>
      </div>
      <div className="absolute bottom-2.5 left-2.5 px-2 py-0.5 rounded bg-black/75 text-white text-xs font-medium flex items-center gap-1">
        <span>{vid.type === "animated_gif" ? "GIF" : "Video"}</span>
        {durationLabel ? <span>· {durationLabel}</span> : null}
      </div>
      <div className="absolute top-2.5 right-2.5 px-2 py-1 rounded-full bg-black/70 text-white text-xs flex items-center gap-1">
        <span>Open on X</span>
        <ExternalLink className="w-3 h-3" />
      </div>
    </a>
  );
};

export const InlineVideoPlayer: React.FC<{
  vid: TweetMedia;
  tweetHref: string;
  compact?: boolean;
}> = ({ vid, tweetHref, compact = false }) => {
  const reactId = useId();
  const coordinator = useVideoAutoplay();
  const { surface, scrollRootRef } = useVideoSurface();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const [isNearViewport, setIsNearViewport] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [playbackFailed, setPlaybackFailed] = useState(false);

  const safeVideoSrc = isSafeTwitterVideoUrl(vid.url) ? vid.url.trim() : null;
  const safePoster = isSafeTwitterPosterUrl(vid.posterUrl) ? vid.posterUrl!.trim() : undefined;
  const isGif = vid.type === "animated_gif";
  const durationLabel = formatDurationMs(vid.durationMs);
  const decodedAlt = vid.altText ? decodeHtmlEntities(vid.altText) : isGif ? "Animated GIF" : "Video";
  const maxHeightClass = compact ? "max-h-[360px]" : "max-h-[520px]";
  const roundedClass = compact ? "rounded-xl" : "rounded-2xl";

  // Enforce muted default directly on the DOM node (React JSX muted attribute quirk)
  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    el.muted = true;
    el.defaultMuted = true;
  }, [safeVideoSrc]);

  // Register with the single most-centered autoplay coordinator + IntersectionObserver
  useEffect(() => {
    if (!safeVideoSrc || playbackFailed) return;
    const videoEl = videoRef.current;
    const containerEl = containerRef.current;
    if (!videoEl || !containerEl) return;

    const getViewportBounds = () => {
      const rootEl = scrollRootRef?.current;
      if (!rootEl) return null;
      const r = rootEl.getBoundingClientRect();
      return { top: r.top, bottom: r.bottom };
    };

    coordinator?.register(reactId, videoEl, surface, {
      initialRatio: 0,
      getViewportBounds: scrollRootRef ? getViewportBounds : undefined,
    });

    if (typeof IntersectionObserver === "undefined") {
      setIsNearViewport(true);
      return () => {
        coordinator?.unregister(reactId);
      };
    }

    const rootNode = scrollRootRef?.current ?? null;
    const ratioObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.target === containerEl) {
            if (entry.isIntersecting || entry.intersectionRatio > 0) {
              setIsNearViewport(true);
            }
            coordinator?.updateIntersection(reactId, entry.intersectionRatio);
          }
        }
      },
      {
        root: rootNode,
        threshold: [0, 0.1, 0.25, 0.45, 0.6, 0.8, 1.0],
      }
    );

    const preloadObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setIsNearViewport(true);
          }
        }
      },
      {
        root: rootNode,
        rootMargin: "240px 0px",
        threshold: 0,
      }
    );

    ratioObserver.observe(containerEl);
    preloadObserver.observe(containerEl);

    return () => {
      ratioObserver.disconnect();
      preloadObserver.disconnect();
      coordinator?.unregister(reactId);
    };
  }, [coordinator, reactId, safeVideoSrc, playbackFailed, surface, scrollRootRef]);

  if (!safeVideoSrc || playbackFailed) {
    return <ExternalVideoFallback vid={vid} tweetHref={tweetHref} compact={compact} />;
  }

  const aspectStyle: React.CSSProperties | undefined =
    vid.width && vid.height && vid.width > 0 && vid.height > 0
      ? { aspectRatio: `${vid.width} / ${vid.height}` }
      : undefined;

  return (
    <div
      ref={containerRef}
      style={aspectStyle}
      data-no-swipe="true"
      onClick={(e) => e.stopPropagation()}
      className={`mt-2.5 relative w-full ${maxHeightClass} ${roundedClass} overflow-hidden border xc-border bg-black flex items-center justify-center`}
    >
      <video
        ref={videoRef}
        src={safeVideoSrc}
        poster={safePoster}
        muted
        playsInline
        controls
        loop={isGif}
        preload={isNearViewport ? "metadata" : "none"}
        aria-label={decodedAlt}
        onClick={(e) => e.stopPropagation()}
        onPlay={() => {
          setIsPlaying(true);
          coordinator?.handleUserPlay(reactId);
        }}
        onPause={() => {
          setIsPlaying(false);
          coordinator?.handleUserPause(reactId);
        }}
        onError={() => {
          setIsPlaying(false);
          setPlaybackFailed(true);
        }}
        className={`w-full h-full ${maxHeightClass} object-contain bg-black block`}
      />

      {!isPlaying && (
        <div className="pointer-events-none absolute bottom-12 left-2.5 px-2 py-0.5 rounded bg-black/75 text-white text-[11px] font-semibold flex items-center gap-1">
          <span>{isGif ? "GIF" : "Video"}</span>
          {durationLabel ? <span>· {durationLabel}</span> : null}
        </div>
      )}

      {!isPlaying && (
        <a
          href={tweetHref}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
          className="absolute top-2.5 right-2.5 px-2 py-1 rounded-full bg-black/70 hover:bg-black/85 text-white text-[11px] font-medium flex items-center gap-1 transition"
          title="Open video on X"
        >
          <span>Open on X</span>
          <ExternalLink className="w-3 h-3" />
        </a>
      )}
    </div>
  );
};

export const MediaGrid: React.FC<MediaGridProps> = ({
  media,
  tweetHref,
  onOpenImage,
  compact = false,
}) => {
  if (!media || media.length === 0) return null;

  const photos = media.filter((m) => m.type === "photo" && isSafeTwitterImageUrl(m.url));
  const videos = media.filter((m) => m.type === "video" || m.type === "animated_gif");
  const photoUrls = photos.map((p) => p.url);
  const roundedClass = compact ? "rounded-xl" : "rounded-2xl";
  const singlePhotoMaxHeight = compact ? "max-h-[360px]" : "max-h-[460px]";

  if (photos.length === 0) {
    if (videos.length === 0) return null;
    const vid = videos[0];
    return <InlineVideoPlayer vid={vid} tweetHref={tweetHref} compact={compact} />;
  }

  const count = Math.min(photos.length, 4);
  const gridClass =
    count === 1
      ? "grid-cols-1"
      : count === 2
        ? "grid-cols-2 aspect-[16/9]"
        : count === 3
          ? "grid-cols-2 grid-rows-2 aspect-[16/9]"
          : "grid-cols-2 grid-rows-2 aspect-[16/9]";

  return (
    <>
      <div
        className={`mt-2.5 grid gap-0.5 ${roundedClass} overflow-hidden border xc-border ${gridClass}`}
        onClick={(e) => e.stopPropagation()}
      >
        {photos.slice(0, 4).map((item, idx) => {
          const spanClass = count === 3 && idx === 0 ? "row-span-2" : "";
          const decodedAlt = item.altText ? decodeHtmlEntities(item.altText) : "Tweet media";
          return (
            <button
              key={`${item.url}-${idx}`}
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenImage(photoUrls, idx);
              }}
              className={`relative block w-full h-full overflow-hidden bg-black/20 cursor-zoom-in focus:outline-none ${spanClass}`}
            >
              <img
                src={item.url}
                alt={decodedAlt}
                referrerPolicy="no-referrer"
                className={`w-full h-full object-cover hover:brightness-95 transition ${
                  count === 1 ? singlePhotoMaxHeight : ""
                }`}
                loading="lazy"
              />
            </button>
          );
        })}
      </div>
      {videos.length > 0 && (
        <InlineVideoPlayer vid={videos[0]} tweetHref={tweetHref} compact={compact} />
      )}
    </>
  );
};
