import type {
  DigestLLMProvider,
  DigestProfileReasoningEffort,
  DigestReasoningEffort,
} from "../types";

export const REASONING_LEVEL_OPTIONS: Array<{
  value: DigestReasoningEffort;
  label: string;
}> = [
  { value: "default", label: "Auto (Model default)" },
  { value: "none", label: "Off (None)" },
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
  { value: "max", label: "Max" },
];

export const DEFAULT_MODEL_BY_PROVIDER: Record<Exclude<DigestLLMProvider, "">, string> = {
  openai: "gpt-4o-mini",
  deepseek: "deepseek-flash",
  anthropic: "claude-3-5-haiku-latest",
  gemini: "gemini-2.5-flash",
};

export const DEFAULT_BASE_URL_BY_PROVIDER: Record<Exclude<DigestLLMProvider, "">, string> = {
  openai: "https://api.openai.com/v1",
  deepseek: "https://api.deepseek.com/v1",
  anthropic: "https://api.anthropic.com",
  gemini: "https://generativelanguage.googleapis.com",
};

const KNOWN_DEFAULT_MODELS = new Set(Object.values(DEFAULT_MODEL_BY_PROVIDER));
const KNOWN_DEFAULT_BASE_URLS = new Set(Object.values(DEFAULT_BASE_URL_BY_PROVIDER));

export function isKnownDefaultModel(value: string): boolean {
  return KNOWN_DEFAULT_MODELS.has(value.trim());
}

export function isKnownDefaultBaseUrl(value: string): boolean {
  return KNOWN_DEFAULT_BASE_URLS.has(value.trim().replace(/\/+$/, ""));
}

export function modelPlaceholderForProvider(provider: string | null | undefined): string {
  switch ((provider || "").toLowerCase()) {
    case "deepseek":
      return DEFAULT_MODEL_BY_PROVIDER.deepseek;
    case "anthropic":
      return DEFAULT_MODEL_BY_PROVIDER.anthropic;
    case "gemini":
      return DEFAULT_MODEL_BY_PROVIDER.gemini;
    default:
      return DEFAULT_MODEL_BY_PROVIDER.openai;
  }
}

export function baseUrlPlaceholderForProvider(provider: string | null | undefined): string {
  switch ((provider || "").toLowerCase()) {
    case "deepseek":
      return DEFAULT_BASE_URL_BY_PROVIDER.deepseek;
    case "anthropic":
      return DEFAULT_BASE_URL_BY_PROVIDER.anthropic;
    case "gemini":
      return DEFAULT_BASE_URL_BY_PROVIDER.gemini;
    default:
      return DEFAULT_BASE_URL_BY_PROVIDER.openai;
  }
}

export function formatReasoningEffortLabel(
  effort: DigestProfileReasoningEffort | string | null | undefined
): string {
  switch ((effort || "default").toLowerCase()) {
    case "inherit":
      return "Account default";
    case "none":
      return "Off";
    case "low":
      return "Low";
    case "medium":
      return "Medium";
    case "high":
      return "High";
    case "max":
      return "Max";
    default:
      return "Auto";
  }
}
