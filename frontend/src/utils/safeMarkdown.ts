/**
 * Safe, zero-HTML-injection Markdown parser for AI-generated Digests.
 * Never produces raw HTML; outputs typed AST blocks and inline tokens rendered via React JSX.
 */

export type InlineToken =
  | { type: "text"; text: string }
  | { type: "bold"; text: string }
  | { type: "italic"; text: string }
  | { type: "code"; text: string }
  | { type: "link"; label: string; href: string }
  | { type: "citation"; index: number };

export type MarkdownBlock =
  | { type: "heading"; level: 1 | 2 | 3; tokens: InlineToken[] }
  | { type: "paragraph"; tokens: InlineToken[] }
  | { type: "ul"; items: InlineToken[][] }
  | { type: "ol"; items: InlineToken[][] }
  | { type: "blockquote"; tokens: InlineToken[] }
  | { type: "hr" };

/** Strictly allow only http:// and https:// URLs; reject javascript:, data:, vbscript:, etc. */
export function sanitizeLinkUrl(rawUrl: string): string | null {
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
    return null;
  } catch {
    return null;
  }
}

const INLINE_PATTERN =
  /(\[([^\]]+)\]\(([^)\s]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*\n]+)\*|\[(\d{1,3})\])/g;

export function parseInlineMarkdown(line: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  let lastIdx = 0;

  INLINE_PATTERN.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = INLINE_PATTERN.exec(line)) !== null) {
    if (match.index > lastIdx) {
      tokens.push({ type: "text", text: line.slice(lastIdx, match.index) });
    }

    if (match[2] !== undefined && match[3] !== undefined) {
      const safeHref = sanitizeLinkUrl(match[3]);
      if (safeHref) {
        tokens.push({ type: "link", label: match[2], href: safeHref });
      } else {
        // Neutralize unsafe link schemes as plain text
        tokens.push({ type: "text", text: match[2] });
      }
    } else if (match[4] !== undefined) {
      tokens.push({ type: "code", text: match[4] });
    } else if (match[5] !== undefined || match[6] !== undefined) {
      tokens.push({ type: "bold", text: (match[5] ?? match[6]) || "" });
    } else if (match[7] !== undefined) {
      tokens.push({ type: "italic", text: match[7] });
    } else if (match[8] !== undefined) {
      const num = Number.parseInt(match[8], 10);
      if (Number.isFinite(num) && num >= 1) {
        tokens.push({ type: "citation", index: num });
      } else {
        tokens.push({ type: "text", text: match[0] });
      }
    }

    lastIdx = match.index + match[0].length;
  }

  if (lastIdx < line.length) {
    tokens.push({ type: "text", text: line.slice(lastIdx) });
  }
  return tokens.length > 0 ? tokens : [{ type: "text", text: "" }];
}

export function parseSafeMarkdown(markdown: string): MarkdownBlock[] {
  const lines = (markdown || "").replace(/\r\n/g, "\n").split("\n");
  const blocks: MarkdownBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i];
    const trimmed = rawLine.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^(?:---+|\*\*\*+|___+)$/.test(trimmed)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    // Headings (#, ##, ###)
    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      const level = Math.min(3, headingMatch[1].length) as 1 | 2 | 3;
      blocks.push({ type: "heading", level, tokens: parseInlineMarkdown(headingMatch[2].trim()) });
      i += 1;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({ type: "blockquote", tokens: parseInlineMarkdown(quoteLines.join(" ")) });
      continue;
    }

    // Unordered list
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: InlineToken[][] = [];
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(parseInlineMarkdown(lines[i].trim().replace(/^[-*•]\s+/, "")));
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items: InlineToken[][] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(parseInlineMarkdown(lines[i].trim().replace(/^\d+\.\s+/, "")));
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Paragraph (join contiguous plain lines)
    const paraLines: string[] = [trimmed];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !/^(#{1,3}\s+|[-*•]\s+|\d+\.\s+|>\s?|---+|\*\*\*+|___+)/.test(lines[i].trim())
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }
    blocks.push({ type: "paragraph", tokens: parseInlineMarkdown(paraLines.join(" ")) });
  }

  return blocks;
}
