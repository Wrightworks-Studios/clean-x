export function formatCompactNumber(n: number | undefined | null): string {
  const num = Number(n || 0);
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1).replace(/\.0$/, "")}K`;
  return String(num);
}

export function formatRelativeTime(iso: string | undefined | null, fallback?: string): string {
  if (!iso) return fallback || "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return fallback || "";
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (diffSec < 60) return `${diffSec}s`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 7) return `${diffDay}d`;
  return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function formatPercent(prob: number): string {
  return `${Math.round(prob * 100)}%`;
}

export interface TextSegment {
  type: "text" | "url" | "mention" | "hashtag" | "cashtag";
  value: string;
  href?: string;
}

const TOKEN_RE = /(https?:\/\/[^\s]+|@[A-Za-z0-9_]{1,30}|#[A-Za-z0-9_]{1,60}|\$[A-Za-z]{1,8}\b)/g;

export function tokenizeTweetText(text: string): TextSegment[] {
  const segments: TextSegment[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  TOKEN_RE.lastIndex = 0;

  while ((match = TOKEN_RE.exec(text)) !== null) {
    if (match.index > lastIndex) {
      segments.push({ type: "text", value: text.slice(lastIndex, match.index) });
    }
    const token = match[0];
    if (token.startsWith("http://") || token.startsWith("https://")) {
      const cleaned = token.replace(/[),.;!?]+$/, "");
      const trailing = token.slice(cleaned.length);
      segments.push({ type: "url", value: cleaned.replace(/^https?:\/\//, "").slice(0, 42) + (cleaned.length > 50 ? "…" : ""), href: cleaned });
      if (trailing) segments.push({ type: "text", value: trailing });
    } else if (token.startsWith("@")) {
      segments.push({ type: "mention", value: token });
    } else if (token.startsWith("#")) {
      segments.push({ type: "hashtag", value: token });
    } else if (token.startsWith("$")) {
      segments.push({ type: "cashtag", value: token });
    }
    lastIndex = match.index + token.length;
  }
  if (lastIndex < text.length) {
    segments.push({ type: "text", value: text.slice(lastIndex) });
  }
  return segments;
}

export function tweetUrl(screenName: string, tweetId: string): string {
  const handle = (screenName || "i").replace(/^@/, "");
  return `https://x.com/${handle}/status/${tweetId}`;
}

export const COMMON_LANGUAGES: Array<{ code: string; label: string }> = [
  { code: "es", label: "Spanish (es)" },
  { code: "pt", label: "Portuguese (pt)" },
  { code: "fr", label: "French (fr)" },
  { code: "de", label: "German (de)" },
  { code: "hi", label: "Hindi (hi)" },
  { code: "ja", label: "Japanese (ja)" },
  { code: "ko", label: "Korean (ko)" },
  { code: "ar", label: "Arabic (ar)" },
  { code: "tr", label: "Turkish (tr)" },
  { code: "ru", label: "Russian (ru)" },
  { code: "zh", label: "Chinese (zh)" },
  { code: "it", label: "Italian (it)" },
];
