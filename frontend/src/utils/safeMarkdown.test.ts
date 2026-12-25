import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { parseSafeMarkdown, sanitizeLinkUrl } from "./safeMarkdown";
import { SafeMarkdown } from "../components/SafeMarkdown";

describe("safeMarkdown parser and SafeMarkdown renderer", () => {
  it("parses headings, lists, blockquotes, bold, inline code, links, and numeric citations", () => {
    const md = [
      "## AI & Models",
      "- **Open weights:** Major release discussed by 4 accounts [1] [2]",
      "- Read `paper.pdf` at [OpenAI](https://openai.com/research)",
      "",
      "> Key takeaway for busy readers.",
    ].join("\n");

    const blocks = parseSafeMarkdown(md);
    expect(blocks.map((b) => b.type)).toEqual(["heading", "ul", "blockquote"]);
    if (blocks[1].type === "ul") {
      expect(blocks[1].items).toHaveLength(2);
      expect(blocks[1].items[0].some((t) => t.type === "bold" && t.text === "Open weights:")).toBe(true);
      expect(blocks[1].items[0].some((t) => t.type === "citation" && t.index === 1)).toBe(true);
      expect(blocks[1].items[1].some((t) => t.type === "link" && t.href === "https://openai.com/research")).toBe(true);
    }
  });

  it("blocks XSS payloads and unsafe link schemes (javascript:, data:, raw HTML tags)", () => {
    expect(sanitizeLinkUrl("javascript:alert(1)")).toBeNull();
    expect(sanitizeLinkUrl("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(sanitizeLinkUrl("https://example.com/ok")).toBe("https://example.com/ok");

    const maliciousMd = [
      "# Briefing <script>alert('xss')</script>",
      "- Click [bad link](javascript:alert(1)) or [safe](https://example.com)",
      "- <img src=x onerror=alert(1)> [3]",
    ].join("\n");

    const html = renderToStaticMarkup(React.createElement(SafeMarkdown, { markdown: maliciousMd }));
    // Raw HTML tags MUST be escaped as text, never rendered as executable elements
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img ");
    expect(html).not.toContain("javascript:");
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain('href="https://example.com/"');
    expect(html).toContain(">[3]</button>");
  });
});
