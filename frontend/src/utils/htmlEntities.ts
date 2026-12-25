/**
 * Pure-string, 100% XSS-safe HTML entity decoder (ZERO innerHTML / DOMParser usage).
 * Decodes standard named entities (&amp;, &lt;, &gt;, &quot;, &apos;, &nbsp;, etc.)
 * and valid decimal / hexadecimal Unicode code points (including emojis like &#x1F525;).
 * Single-pass replacement guarantees double-encoded entities are never over-decoded.
 */

const NAMED_ENTITIES: Record<string, string> = {
  amp: "&",
  AMP: "&",
  lt: "<",
  LT: "<",
  gt: ">",
  GT: ">",
  quot: '"',
  QUOT: '"',
  apos: "'",
  nbsp: "\u00A0",
  mdash: "\u2014",
  ndash: "\u2013",
  hellip: "\u2026",
  lsquo: "\u2018",
  rsquo: "\u2019",
  ldquo: "\u201C",
  rdquo: "\u201D",
  copy: "\u00A9",
  reg: "\u00AE",
  trade: "\u2122",
};

const HTML_ENTITY_RE =
  /&(?:#([0-9]{1,7})|#[xX]([0-9a-fA-F]{1,6})|([a-zA-Z][a-zA-Z0-9]{1,10}));/g;

function decodeCodePoint(rawValue: string, radix: 10 | 16, fallback: string): string {
  const cp = Number.parseInt(rawValue, radix);
  // Reject NUL, UTF-16 surrogates, and out-of-range code points
  if (!Number.isFinite(cp) || cp < 1 || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) {
    return fallback;
  }
  try {
    return String.fromCodePoint(cp);
  } catch {
    return fallback;
  }
}

export function decodeHtmlEntities(text: string | null | undefined): string {
  if (!text) return "";
  if (!text.includes("&")) return text;
  return text.replace(
    HTML_ENTITY_RE,
    (match: string, dec: string | undefined, hex: string | undefined, named: string | undefined) => {
      if (dec !== undefined) {
        return decodeCodePoint(dec, 10, match);
      }
      if (hex !== undefined) {
        return decodeCodePoint(hex, 16, match);
      }
      if (named !== undefined && Object.prototype.hasOwnProperty.call(NAMED_ENTITIES, named)) {
        return NAMED_ENTITIES[named];
      }
      return match;
    }
  );
}
