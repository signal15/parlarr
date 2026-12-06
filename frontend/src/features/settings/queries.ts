import { useQuery } from '@tanstack/react-query';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import type { LanguageResource, LanguageSchemes, SettingsSchema, SystemStatus } from './types';

/**
 * A route of a PR that may not have merged yet answers 404 `not_found`: the feature hides instead
 * of showing an error (03-ui.md §1, "Later-PR endpoints").
 */
export async function orNull<T>(promise: Promise<T>): Promise<T | null> {
  try {
    return await promise;
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/** The settings schema only changes with a new version: cached for the session. */
export function useSettingsSchema() {
  return useQuery({
    queryKey: keys.settingsSchema(),
    queryFn: ({ signal }) => api.get<SettingsSchema>('/settings/schema', undefined, signal),
    staleTime: Infinity,
  });
}

export function useLanguages() {
  return useQuery({
    queryKey: keys.languages(),
    queryFn: ({ signal }) => api.get<LanguageResource[]>('/languages', undefined, signal),
    staleTime: Infinity,
  });
}

export function useSystemStatus() {
  return useQuery({
    queryKey: keys.systemStatus(),
    queryFn: ({ signal }) => api.get<SystemStatus>('/system/status', undefined, signal),
  });
}

/** `null` until PR-22 adds the route. */
export function useTransliterationSchemes() {
  return useQuery({
    queryKey: keys.transliterationSchemes(),
    queryFn: ({ signal }) => orNull(api.get<LanguageSchemes[]>('/transliteration/schemes', undefined, signal)),
    staleTime: Infinity,
  });
}

/** "French · français · fr" (03-ui.md §7.3). */
export function languageLabel(language: LanguageResource): string {
  const native = language.nativeName && language.nativeName !== language.name ? ` · ${language.nativeName}` : '';
  return `${language.name}${native} · ${language.code}`;
}
