import { describe, expect, it } from "vitest";
import { decodeHtmlEntities } from "./htmlEntities";

describe("decodeHtmlEntities (pure-string, XSS-safe)", () => {
  it("decodes standard named HTML entities accurately", () => {
    expect(decodeHtmlEntities("AT&amp;T &amp; R&amp;D")).toBe("AT&T & R&D");
    expect(decodeHtmlEntities("1 &lt; 2 &amp;&amp; 3 &gt; 2")).toBe("1 < 2 && 3 > 2");
    expect(decodeHtmlEntities("&quot;hello&quot; &apos;world&apos; &#39;ok&#39;")).toBe(
      '"hello" \'world\' \'ok\''
    );
    expect(decodeHtmlEntities("a&nbsp;b &mdash; c &hellip;")).toBe("a\u00A0b — c …");
  });

  it("decodes decimal and hex numeric entities including astral Unicode emojis", () => {
    expect(decodeHtmlEntities("Launch day &#x1F525; &#128640;")).toBe("Launch day 🔥 🚀");
    expect(decodeHtmlEntities("Heart &#x2764;&#xFE0F; and uppercase &#X1F44D;")).toBe(
      "Heart ❤️ and uppercase 👍"
    );
  });

  it("performs single-pass decoding without over-decoding double-encoded entities", () => {
    expect(decodeHtmlEntities("Use &amp;amp; or &amp;lt; in HTML")).toBe(
      "Use &amp; or &lt; in HTML"
    );
  });

  it("preserves unknown entities and invalid/surrogate/zero code points safely without throwing", () => {
    expect(decodeHtmlEntities("Keep &notreal; and &#0; and &#xD800; and &#99999999;")).toBe(
      "Keep &notreal; and &#0; and &#xD800; and &#99999999;"
    );
    expect(decodeHtmlEntities("")).toBe("");
    expect(decodeHtmlEntities(null)).toBe("");
    expect(decodeHtmlEntities(undefined)).toBe("");
    expect(decodeHtmlEntities("Plain text without ampersands 🚀")).toBe(
      "Plain text without ampersands 🚀"
    );
  });

  it("decodes escaped HTML tags to plain text strings only (no DOM/HTML execution)", () => {
    const decoded = decodeHtmlEntities("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;");
    expect(decoded).toBe('<script>alert("xss")</script>');
  });
});
