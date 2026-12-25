import React, { useMemo } from "react";
import { parseSafeMarkdown, type InlineToken } from "../utils/safeMarkdown";

interface SafeMarkdownProps {
  markdown: string;
  onCitationClick?: (index: number) => void;
}

export const SafeMarkdown: React.FC<SafeMarkdownProps> = ({ markdown, onCitationClick }) => {
  const blocks = useMemo(() => parseSafeMarkdown(markdown), [markdown]);

  const renderInline = (tokens: InlineToken[]) =>
    tokens.map((tok, idx) => {
      switch (tok.type) {
        case "bold":
          return (
            <strong key={idx} className="font-bold xc-text">
              {tok.text}
            </strong>
          );
        case "italic":
          return (
            <em key={idx} className="italic">
              {tok.text}
            </em>
          );
        case "code":
          return (
            <code
              key={idx}
              className="px-1.5 py-0.5 rounded xc-bg border xc-border font-mono text-[12px] xc-text"
            >
              {tok.text}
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
              {tok.label}
            </a>
          );
        case "citation":
          return (
            <button
              key={idx}
              type="button"
              onClick={() => onCitationClick?.(tok.index)}
              className="inline-flex items-center justify-center mx-0.5 px-1.5 py-0.2 rounded bg-[#1d9bf0]/15 text-[#1d9bf0] hover:bg-[#1d9bf0]/25 text-[11px] font-bold align-baseline cursor-pointer transition"
              title={`View supporting post [${tok.index}]`}
            >
              [{tok.index}]
            </button>
          );
        default:
          return <React.Fragment key={idx}>{tok.text}</React.Fragment>;
      }
    });

  return (
    <div className="flex flex-col gap-2.5 text-[14px] leading-relaxed xc-text">
      {blocks.map((block, bIdx) => {
        if (block.type === "hr") {
          return <hr key={bIdx} className="my-1 border-0 border-t xc-border" />;
        }
        if (block.type === "heading") {
          if (block.level === 1) {
            return (
              <h2 key={bIdx} className="text-base font-extrabold xc-text pt-1">
                {renderInline(block.tokens)}
              </h2>
            );
          }
          if (block.level === 2) {
            return (
              <h3 key={bIdx} className="text-[15px] font-extrabold xc-text pt-1.5 border-b xc-border pb-1">
                {renderInline(block.tokens)}
              </h3>
            );
          }
          return (
            <h4 key={bIdx} className="text-sm font-bold text-[#1d9bf0] pt-1">
              {renderInline(block.tokens)}
            </h4>
          );
        }
        if (block.type === "blockquote") {
          return (
            <blockquote
              key={bIdx}
              className="pl-3 border-l-2 border-[#1d9bf0]/60 xc-muted text-[13px] italic"
            >
              {renderInline(block.tokens)}
            </blockquote>
          );
        }
        if (block.type === "ul") {
          return (
            <ul key={bIdx} className="list-disc pl-5 flex flex-col gap-1.5">
              {block.items.map((itemTokens, iIdx) => (
                <li key={iIdx} className="xc-text">
                  {renderInline(itemTokens)}
                </li>
              ))}
            </ul>
          );
        }
        if (block.type === "ol") {
          return (
            <ol key={bIdx} className="list-decimal pl-5 flex flex-col gap-1.5">
              {block.items.map((itemTokens, iIdx) => (
                <li key={iIdx} className="xc-text">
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
};
