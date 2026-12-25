import type {
  CuratedTweet,
  EvaluatedTweet,
  TranslateBatchResponse,
  TranslateTargetLang,
  TranslationMap,
} from "../types";

export const TRANSLATE_TARGET_LANGUAGES: Array<{ code: TranslateTargetLang; label: string }> = [
  { code: "en", label: "English (EN)" },
  { code: "es", label: "Spanish (ES)" },
  { code: "fr", label: "French (FR)" },
  { code: "de", label: "German (DE)" },
  { code: "ja", label: "Japanese (JA)" },
  { code: "ko", label: "Korean (KO)" },
  { code: "zh", label: "Chinese (ZH)" },
  { code: "pt", label: "Portuguese (PT)" },
  { code: "it", label: "Italian (IT)" },
  { code: "ru", label: "Russian (RU)" },
  { code: "ar", label: "Arabic (AR)" },
  { code: "hi", label: "Hindi (HI)" },
];

const TARGET_LANG_SET = new Set<string>(TRANSLATE_TARGET_LANGUAGES.map((l) => l.code));

export const NON_TEXT_LANGS = new Set(["und", "zxx", "qme", "qht", "qam", "art", ""]);
export const MIN_TRANSLATABLE_CHARS = 4;
export const DEFAULT_AUTO_TRANSLATE_BATCH_SIZE = 15;
export const DEFAULT_AUTO_TRANSLATE_DEBOUNCE_MS = 250;

const URL_RE = /https?:\/\/\S+/gi;
const MENTION_RE = /@[A-Za-z0-9_]{1,30}/g;
const WHITESPACE_RE = /\s+/g;

export function normalizeTargetLang(raw?: string | null): TranslateTargetLang {
  const clean = (raw || "").trim().toLowerCase();
  if (TARGET_LANG_SET.has(clean)) {
    return clean as TranslateTargetLang;
  }
  return "en";
}

export function stripNonTranslatableText(text: string): string {
  return (text || "")
    .replace(URL_RE, "")
    .replace(MENTION_RE, "")
    .replace(WHITESPACE_RE, "");
}

export function isTranslatableTweet(
  tweet: Pick<CuratedTweet, "lang" | "text">,
  targetLang: string,
  opts?: { forceSingle?: boolean }
): boolean {
  const normTarget = normalizeTargetLang(targetLang);
  const rawLang = (tweet.lang || "").trim().toLowerCase();
  const baseLang = rawLang.split("-")[0];

  if (baseLang && baseLang === normTarget) {
    return false;
  }
  if (!opts?.forceSingle && NON_TEXT_LANGS.has(rawLang)) {
    return false;
  }
  if (stripNonTranslatableText(tweet.text || "").length < MIN_TRANSLATABLE_CHARS) {
    return false;
  }
  return true;
}

/**
 * Pick up to `maxBatchSize` eligible, visible, NON-FILTERED tweets that do not
 * already have a translation for `targetLang` and have not been attempted yet.
 */
export function selectAutoTranslateCandidates(
  items: EvaluatedTweet[],
  targetLang: string,
  existingTranslations: TranslationMap,
  attemptedIds: ReadonlySet<string>,
  maxBatchSize = DEFAULT_AUTO_TRANSLATE_BATCH_SIZE
): string[] {
  const normTarget = normalizeTargetLang(targetLang);
  const selected: string[] = [];
  const seen = new Set<string>();

  for (const item of items) {
    if (selected.length >= maxBatchSize) break;
    // NEVER auto-translate tweets hidden/caught by active local or Jev filters!
    if (item.filtered) continue;

    const tweet = item.tweet;
    const tid = tweet.id;
    if (!tid || seen.has(tid) || attemptedIds.has(tid)) continue;

    const existing = existingTranslations[tid];
    if (existing && existing.translated_text && existing.target_lang.toLowerCase() === normTarget) {
      continue;
    }

    if (!isTranslatableTweet(tweet, normTarget)) {
      continue;
    }

    seen.add(tid);
    selected.push(tid);
  }

  return selected;
}

export type TranslateBatchFn = (payload: {
  tweet_ids: string[];
  target_lang?: string;
  force_single?: boolean;
}) => Promise<TranslateBatchResponse>;

export interface AutoTranslateCoordinatorOptions {
  translateBatch: TranslateBatchFn;
  onTranslationsReceived: (incoming: TranslationMap, targetLang: TranslateTargetLang) => void;
  debounceMs?: number;
  maxBatchSize?: number;
}

/**
 * Debounced, deduplicating, cost-controlled auto-translation batch coordinator.
 * - Tracks attempted tweet IDs per target language so failed/empty posts never retry in a loop.
 * - Batches up to 15 visible non-filtered eligible tweets per request with ~250ms debounce.
 * - Ignores stale responses if target language changes or the coordinator is disposed.
 */
export class AutoTranslateCoordinator {
  private readonly translateBatch: TranslateBatchFn;
  private readonly onTranslationsReceived: (incoming: TranslationMap, targetLang: TranslateTargetLang) => void;
  private readonly debounceMs: number;
  private readonly maxBatchSize: number;

  private targetLang: TranslateTargetLang = "en";
  private attemptedIds = new Set<string>();
  private inFlight = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private generation = 0;
  private disposed = false;

  private latestItems: EvaluatedTweet[] = [];
  private latestTranslations: TranslationMap = {};
  private latestEnabled = false;

  constructor(options: AutoTranslateCoordinatorOptions) {
    this.translateBatch = options.translateBatch;
    this.onTranslationsReceived = options.onTranslationsReceived;
    this.debounceMs = options.debounceMs ?? DEFAULT_AUTO_TRANSLATE_DEBOUNCE_MS;
    this.maxBatchSize = options.maxBatchSize ?? DEFAULT_AUTO_TRANSLATE_BATCH_SIZE;
  }

  getAttemptedCount(): number {
    return this.attemptedIds.size;
  }

  sync(params: {
    items: EvaluatedTweet[];
    enabled: boolean;
    targetLang: string;
    translations: TranslationMap;
  }): void {
    if (this.disposed) return;

    const normTarget = normalizeTargetLang(params.targetLang);
    if (normTarget !== this.targetLang) {
      this.targetLang = normTarget;
      this.attemptedIds.clear();
      this.generation += 1;
      this.clearTimer();
      this.inFlight = false;
    }

    this.latestItems = params.items;
    this.latestTranslations = params.translations;
    this.latestEnabled = params.enabled;

    if (!params.enabled) {
      this.clearTimer();
      return;
    }

    this.scheduleIfNeeded();
  }

  dispose(): void {
    this.disposed = true;
    this.generation += 1;
    this.clearTimer();
  }

  private clearTimer(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }

  private scheduleIfNeeded(): void {
    if (this.disposed || !this.latestEnabled || this.inFlight) return;
    const candidates = selectAutoTranslateCandidates(
      this.latestItems,
      this.targetLang,
      this.latestTranslations,
      this.attemptedIds,
      this.maxBatchSize
    );
    if (candidates.length === 0) {
      this.clearTimer();
      return;
    }
    if (this.timer !== null) {
      return;
    }
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.flushBatch();
    }, this.debounceMs);
  }

  private async flushBatch(): Promise<void> {
    if (this.disposed || !this.latestEnabled || this.inFlight) return;

    const batch = selectAutoTranslateCandidates(
      this.latestItems,
      this.targetLang,
      this.latestTranslations,
      this.attemptedIds,
      this.maxBatchSize
    );
    if (batch.length === 0) return;

    // Mark every ID attempted BEFORE sending so duplicates & retry loops are impossible.
    for (const id of batch) {
      this.attemptedIds.add(id);
    }

    const activeGen = this.generation;
    const activeTarget = this.targetLang;
    this.inFlight = true;

    let succeeded = false;
    try {
      const res = await this.translateBatch({
        tweet_ids: batch,
        target_lang: activeTarget,
      });
      if (this.disposed || this.generation !== activeGen) return;
      succeeded = true;
      if (res.translations && Object.keys(res.translations).length > 0) {
        this.latestTranslations = { ...this.latestTranslations, ...res.translations };
        this.onTranslationsReceived(res.translations, activeTarget);
      }
    } catch {
      // Failed batches stay marked in attemptedIds so we never retry in a loop.
    } finally {
      if (this.generation === activeGen) {
        this.inFlight = false;
        if (succeeded && !this.disposed && this.latestEnabled) {
          this.scheduleIfNeeded();
        }
      }
    }
  }
}
