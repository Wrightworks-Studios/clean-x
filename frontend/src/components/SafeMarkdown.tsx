import React, { useMemo } from "react";
import type { SupportingTweetRef } from "../types";
import { decodeHtmlEntities } from "../utils/htmlEntities";
import { parseSafeMarkdown, type InlineToken } from "../utils/safeMarkdown";

export interface SafeMarkdownProps {
  markdown: string;
  supportingTweets?: SupportingTweetRef[];
  onOpenTweet?: (tweetId: string) => void;
  onCitationClick?: (index: number) => void;
}

export function renderSafeMarkdownTree({
  markdown,
  supportingTweets,
  onOpenTweet,
  onCitationClick,
}: SafeMarkdownProps): React.ReactElement {
  const blocks = parseSafeMarkdown(markdown);
  const citationMap = new Map<number, SupportingTweetRef>();
  for (const ref of supportingTweets || []) {
    const idx = ref.citation_index ?? ref.index;
    if (typeof idx === "number" && idx >= 1) {
      citationMap.set(idx, ref);
    }
  }

  const renderInline = (tokens: InlineToken[]) =>
    tokens.map((tok, idx) => {
      switch (tok.type) {
        case "bold":
          return (
            <strong key={idx} className="font-bold xc-text">
              {decodeHtmlEntities(tok.text)}
            </strong>
          );
        case "italic":
          return (
            <em key={idx} className="italic">
              {decodeHtmlEntities(tok.text)}
            </em>
          );
        case "code":
          return (
            <code
              key={idx}
              className="px-1.5 py-0.5 rounded xc-bg border xc-border font-mono text-[12px] xc-text"
            >
              {decodeHtmlEntities(tok.text)}
            </code>
          );
        case "link":
          return (
            <a
              key={idx}
              href={tok.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-[#1d9bf0] hover:underline break-words"
            >
              {decodeHtmlEntities(tok.label)}
            </a>
          );
        case "citation": {
          const ref = citationMap.get(tok.index);
          const handle = ref?.author?.handle || ref?.author_handle || "";
          const decodedRefText = ref?.text ? decodeHtmlEntities(ref.text) : "";
          const snippet = decodedRefText
            ? decodedRefText.length > 130
              ? `${decodedRefText.slice(0, 129).trimEnd()}…`
              : decodedRefText
            : "";
          const tooltip = ref
            ? `@${handle}: ${snippet}`
            : `View supporting post [${tok.index}]`;
          const ariaLabel = ref
            ? `Open cited post ${tok.index} by @${handle}`
            : `View supporting post ${tok.index}`;

          return (
            <button
              key={idx}
              type="button"
              data-citation-index={tok.index}
              data-tweet-id={ref?.id || undefined}
              onClick={() => {
                if (ref?.id && onOpenTweet) {
                  onOpenTweet(ref.id);
                } else {
                  onCitationClick?.(tok.index);
                }
              }}
              className="inline-flex items-center justify-center align-super mx-0.5 min-w-[18px] h-[18px] px-1.5 rounded-full bg-[#1d9bf0]/15 text-[#1d9bf0] hover:bg-[#1d9bf0] hover:text-white border border-[#1d9bf0]/30 text-[10px] font-extrabold leading-none cursor-pointer transition"
              title={tooltip}
              aria-label={ariaLabel}
            >
              {tok.index}
            </button>
          );
        }
        default:
          return <React.Fragment key={idx}>{decodeHtmlEntities(tok.text)}</React.Fragment>;
      }
    });

  return (
    <div className="flex flex-col gap-3 text-[15px] leading-[1.68] xc-text">
      {blocks.map((block, bIdx) => {
        if (block.type === "hr") {
          return <hr key={bIdx} className="my-1 border-0 border-t xc-border" />;
        }
        if (block.type === "heading") {
          if (block.level === 1) {
            return (
              <h2 key={bIdx} className="text-[18px] font-extrabold tracking-tight xc-text pt-1">
                {renderInline(block.tokens)}
              </h2>
            );
          }
          if (block.level === 2) {
            return (
              <h3
                key={bIdx}
                className="text-[15.5px] font-extrabold tracking-tight xc-text pt-2 border-b xc-border pb-1"
              >
                {renderInline(block.tokens)}
              </h3>
            );
          }
          return (
            <h4 key={bIdx} className="text-[14px] font-extrabold text-[#1d9bf0] pt-1">
              {renderInline(block.tokens)}
            </h4>
          );
        }
        if (block.type === "blockquote") {
          return (
            <blockquote
              key={bIdx}
              className="pl-3.5 py-1 border-l-2 border-[#1d9bf0]/70 xc-muted text-[14px] italic"
            >
              {renderInline(block.tokens)}
            </blockquote>
          );
        }
        if (block.type === "ul") {
          return (
            <ul key={bIdx} className="list-disc pl-5 flex flex-col gap-2">
              {block.items.map((itemTokens, iIdx) => (
                <li key={iIdx} className="xc-text pl-0.5">
                  {renderInline(itemTokens)}
                </li>
              ))}
            </ul>
          );
        }
        if (block.type === "ol") {
          return (
            <ol key={bIdx} className="list-decimal pl-5 flex flex-col gap-2">
              {block.items.map((itemTokens, iIdx) => (
                <li key={iIdx} className="xc-text pl-0.5">
                  {renderInline(itemTokens)}
                </li>
              ))}
            </ol>
          );
        }
        return (
          <p key={bIdx} className="xc-text">
            {renderInline(block.tokens)}
          </p>
        );
      })}
    </div>
  );
}

export const SafeMarkdown: React.FC<SafeMarkdownProps> = ({
  markdown,
  supportingTweets,
  onOpenTweet,
  onCitationClick,
}) => {
  return useMemo(
    () =>
      renderSafeMarkdownTree({
        markdown,
        supportingTweets,
        onOpenTweet,
        onCitationClick,
      }),
    [markdown, supportingTweets, onOpenTweet, onCitationClick]
  );
};
