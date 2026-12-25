import { useEffect, useRef } from "react";
import { api } from "../api";
import type { EvaluatedTweet, TranslateTargetLang, TranslationMap } from "../types";
import {
  AutoTranslateCoordinator,
  DEFAULT_AUTO_TRANSLATE_BATCH_SIZE,
  DEFAULT_AUTO_TRANSLATE_DEBOUNCE_MS,
  type TranslateBatchFn,
} from "../utils/translation";

export interface UseAutoTranslateOptions {
  items: EvaluatedTweet[];
  enabled: boolean;
  targetLang: string;
  translations: TranslationMap;
  onTranslationsReceived: (incoming: TranslationMap, targetLang: TranslateTargetLang) => void;
  debounceMs?: number;
  maxBatchSize?: number;
  translateBatchFn?: TranslateBatchFn;
}

/**
 * Automatically batches visible, non-filtered non-target-language posts into
 * bounded POST /api/translate/batch requests (~250ms debounce, max 15/batch,
 * zero duplicate retries on failed or empty posts).
 */
export function useAutoTranslate({
  items,
  enabled,
  targetLang,
  translations,
  onTranslationsReceived,
  debounceMs = DEFAULT_AUTO_TRANSLATE_DEBOUNCE_MS,
  maxBatchSize = DEFAULT_AUTO_TRANSLATE_BATCH_SIZE,
  translateBatchFn = api.translateBatch,
}: UseAutoTranslateOptions): void {
  const onReceivedRef = useRef(onTranslationsReceived);
  onReceivedRef.current = onTranslationsReceived;

  const translateFnRef = useRef(translateBatchFn);
  translateFnRef.current = translateBatchFn;

  const coordinatorRef = useRef<AutoTranslateCoordinator | null>(null);
  if (coordinatorRef.current === null) {
    coordinatorRef.current = new AutoTranslateCoordinator({
      translateBatch: (payload) => translateFnRef.current(payload),
      onTranslationsReceived: (incoming, lang) => onReceivedRef.current(incoming, lang),
      debounceMs,
      maxBatchSize,
    });
  }

  useEffect(() => {
    const coordinator = coordinatorRef.current;
    return () => {
      coordinator?.dispose();
    };
  }, []);

  useEffect(() => {
    coordinatorRef.current?.sync({
      items,
      enabled,
      targetLang,
      translations,
    });
  }, [items, enabled, targetLang, translations]);
}
