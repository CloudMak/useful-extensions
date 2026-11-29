import type { TFunction } from 'i18next';
import { ApiError, isNetworkError } from '../api/client';

/** Human-readable, translated error message (API error codes map to `errors.<code>`). */
export function errorMessage(e: unknown, t: TFunction): string {
  if (isNetworkError(e)) return t('errors.network');
  if (e instanceof ApiError) {
    const key = `errors.${e.code}`;
    const translated = t(key);
    return translated !== key ? translated : e.message || t('errors.unknown');
  }
  return e instanceof Error ? e.message : t('errors.unknown');
}

export function errorDetails(e: unknown): string[] {
  return e instanceof ApiError ? e.details : [];
}
