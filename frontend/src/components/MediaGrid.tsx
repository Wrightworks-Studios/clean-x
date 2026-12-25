import React from "react";
import { Play, ExternalLink } from "lucide-react";
import type { TweetMedia } from "../types";

interface MediaGridProps {
  media: TweetMedia[];
  tweetHref: string;
  onOpenImage: (images: string[], startIndex: number) => void;
}

export const MediaGrid: React.FC<MediaGridProps> = ({ media, tweetHref, onOpenImage }) => {
  if (!media || media.length === 0) return null;

  const photos = media.filter((m) => m.type === "photo");
  const photoUrls = photos.map((p) => p.url);

  if (photos.length === 0) {
    // Video or GIF preview
    const vid = media[0];
    return (
      <a
        href={tweetHref}
        target="_blank"
        rel="noopener noreferrer"
        onClick={(e) => e.stopPropagation()}
        className="mt-2.5 block relative rounded-2xl overflow-hidden border xc-border group bg-black/40"
      >
        {vid.posterUrl ? (
          <img
            src={vid.posterUrl}
            alt={vid.altText || "Video preview"}
            referrerPolicy="no-referrer"
            className="w-full max-h-[380px] object-cover group-hover:opacity-90 transition-opacity"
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
          {vid.durationMs ? (
            <span>
              · {Math.floor(vid.durationMs / 60000)}:{String(Math.floor((vid.durationMs % 60000) / 1000)).padStart(2, "0")}
            </span>
          ) : null}
        </div>
        <div className="absolute top-2.5 right-2.5 px-2 py-1 rounded-full bg-black/70 text-white text-xs flex items-center gap-1">
          <span>Open on X</span>
          <ExternalLink className="w-3 h-3" />
        </div>
      </a>
    );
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
    <div
      className={`mt-2.5 grid gap-0.5 rounded-2xl overflow-hidden border xc-border ${gridClass}`}
      onClick={(e) => e.stopPropagation()}
    >
      {photos.slice(0, 4).map((item, idx) => {
        const spanClass = count === 3 && idx === 0 ? "row-span-2" : "";
        return (
          <button
            key={`${item.url}-${idx}`}
            type="button"
            onClick={() => onOpenImage(photoUrls, idx)}
            className={`relative block w-full h-full overflow-hidden bg-black/20 cursor-zoom-in focus:outline-none ${spanClass}`}
          >
            <img
              src={item.url}
              alt={item.altText || "Tweet media"}
              referrerPolicy="no-referrer"
              className={`w-full h-full object-cover hover:brightness-95 transition ${
                count === 1 ? "max-h-[460px]" : ""
              }`}
              loading="lazy"
            />
          </button>
        );
      })}
    </div>
  );
};
