import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { parseSafeMarkdown, sanitizeLinkUrl } from "./safeMarkdown";
import { renderSafeMarkdownTree, SafeMarkdown } from "../components/SafeMarkdown";
import type { SupportingTweetRef } from "../types";

function findElements(
  node: React.ReactNode,
  predicate: (el: React.ReactElement<Record<string, unknown>>) => boolean
): React.ReactElement<Record<string, unknown>>[] {
  const matches: React.ReactElement<Record<string, unknown>>[] = [];
  const walk = (n: React.ReactNode): void => {
    if (Array.isArray(n)) {
      for (const child of n) walk(child);
      return;
    }
    if (!React.isValidElement(n)) return;
    const el = n as React.ReactElement<Record<string, unknown>>;
    if (predicate(el)) matches.push(el);
    if (el.props && el.props.children !== undefined) {
      walk(el.props.children as React.ReactNode);
    }
  };
  walk(node);
  return matches;
}

describe("safeMarkdown parser and SafeMarkdown renderer", () => {
  it("parses headings, lists, blockquotes, bold, inline code, links, and numeric citations", () => {
    const md = [
      "## TL;DR",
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

  it("renders inline citation pills with @handle hover tooltips and triggers onOpenTweet(tweetId) on click", () => {
    const supporting: SupportingTweetRef[] = [
      {
        citation_index: 1,
        index: 1,
        id: "tw_9001",
        author: { name: "Macro Wire", handle: "macro_wire" },
        author_name: "Macro Wire",
        author_handle: "macro_wire",
        text: "Fed signals 25bps cut as inflation cools to 2.1%.",
        url: "https://x.com/macro_wire/status/tw_9001",
        created_at_iso: "2026-12-25T10:00:00Z",
        topic: "Stock Market & Economy",
        digest_prob: 0.96,
        signal_score: 2.9,
        signal: 2.9,
        likes: 3400,
        retweets: 520,
        views: 90000,
      },
      {
        citation_index: 2,
        index: 2,
        id: "tw_9002",
        author: { name: "Chip Desk", handle: "chip_desk" },
        author_name: "Chip Desk",
        author_handle: "chip_desk",
        text: "Next-gen inference clusters cut latency by 40%.",
        url: "https://x.com/chip_desk/status/tw_9002",
        created_at_iso: "2026-12-25T11:00:00Z",
        topic: "AI & Machine Learning",
        digest_prob: 0.93,
        signal_score: 2.7,
        signal: 2.7,
        likes: 1800,
        retweets: 240,
        views: 42000,
      },
    ];

    const onOpenTweet = vi.fn();
    const onCitationClick = vi.fn();
    const md = "## TL;DR\nMarkets rallied on rate guidance [1] alongside chip breakthroughs [2].";

    // Inspect rendered HTML tooltips & attributes
    const html = renderToStaticMarkup(
      React.createElement(SafeMarkdown, {
        markdown: md,
        supportingTweets: supporting,
        onOpenTweet,
        onCitationClick,
      })
    );
    expect(html).toContain('data-citation-index="1"');
    expect(html).toContain('data-tweet-id="tw_9001"');
    expect(html).toContain('title="@macro_wire: Fed signals 25bps cut as inflation cools to 2.1%."');
    expect(html).toContain(">1</button>");
    expect(html).toContain('data-tweet-id="tw_9002"');
    expect(html).toContain(">2</button>");

    // Verify clicking citation buttons invokes onOpenTweet(exactTweetId) directly!
    const tree = renderSafeMarkdownTree({
      markdown: md,
      supportingTweets: supporting,
      onOpenTweet,
      onCitationClick,
    });
    const buttons = findElements(tree, (el) => el.type === "button" && el.props["data-citation-index"] !== undefined);
    expect(buttons).toHaveLength(2);

    (buttons[0].props.onClick as () => void)();
    (buttons[1].props.onClick as () => void)();
    expect(onOpenTweet).toHaveBeenCalledTimes(2);
    expect(onOpenTweet).toHaveBeenNthCalledWith(1, "tw_9001");
    expect(onOpenTweet).toHaveBeenNthCalledWith(2, "tw_9002");
    expect(onCitationClick).not.toHaveBeenCalled();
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
    expect(html).toContain('data-citation-index="3"');
    expect(html).toContain(">3</button>");
  });
});
