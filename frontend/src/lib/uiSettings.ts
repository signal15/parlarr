import { useMantineColorScheme } from '@mantine/core';
import { queryOptions, useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { api } from '../api/client';
import { keys } from '../api/keys';
import { DEFAULT_UI_SETTINGS, type Theme, type UiSettings } from '../api/shell-types';

export const uiSettingsQuery = queryOptions({
  queryKey: keys.settings('ui'),
  queryFn: ({ signal }) => api.get<UiSettings>('/settings/ui', undefined, signal),
});

/**
 * The `ui` section with defaults filled in. Only the shell fetches it (`fetch: true`, once the API
 * key is known); everything else observes the cached copy.
 */
export function useUiSettings(fetch = false): UiSettings {
  const { data } = useQuery({ ...uiSettingsQuery, enabled: fetch });
  return { ...DEFAULT_UI_SETTINGS, ...data };
}

/** The server copy of the section, or undefined until it loaded (a PUT must send the full object). */
export function useUiSettingsLoaded(): UiSettings | undefined {
  return useQuery({ ...uiSettingsQuery, enabled: false }).data;
}

/**
 * Applies a theme coming from the server whenever that value changes, and only then, so a local
 * toggle is not undone by a stale copy (`auto` follows prefers-color-scheme).
 */
export function useApplyTheme(theme: Theme | undefined): void {
  const { setColorScheme } = useMantineColorScheme();
  const applied = useRef<Theme | undefined>(undefined);
  useEffect(() => {
    if (!theme || theme === applied.current) return;
    applied.current = theme;
    setColorScheme(theme);
  }, [theme, setColorScheme]);
}
