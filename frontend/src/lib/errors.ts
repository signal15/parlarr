import type { TFunction } from 'i18next';
import { ApiError } from '../api/client';

/** User-facing message: `errors:<code>` when the catalogue knows the code, else the API message. */
export function errorMessage(error: unknown, t: TFunction): string {
  if (error instanceof ApiError) return t(`errors:${error.code}`, { defaultValue: error.message });
  return error instanceof Error ? error.message : String(error);
}

/**
 * 422 `validation_error` details → `{ "remote.baseUrl": "msg" }` keyed by the camelCase field path
 * (`loc` without its leading "body"), for forms to show next to the field (03-ui.md §7.5).
 */
export function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError) || error.code !== 'validation_error' || !Array.isArray(error.details)) return {};
  const out: Record<string, string> = {};
  for (const { loc, msg } of error.details) {
    const path = (loc[0] === 'body' ? loc.slice(1) : loc).join('.');
    out[path] ??= msg;
  }
  return out;
}
