import type { RouteObject } from 'react-router';
import { SettingsTab } from './SettingsPage';

/** Settings tabs of 01-architecture.md §6.2; the route slug is the tab id with "_" → "-". */
export const SETTINGS_TABS = [
  'general',
  'languages',
  'media_management',
  'sources',
  'transcription',
  'translation',
  'transliteration',
  'output_style',
  'connect',
  'ui',
] as const;

// `key` gives every tab its own form state: switching tabs never carries edits across.
export const routes: RouteObject[] = SETTINGS_TABS.map((tab) => ({
  path: `settings/${tab.replace(/_/g, '-')}`,
  element: <SettingsTab key={tab} tab={tab} />,
}));
