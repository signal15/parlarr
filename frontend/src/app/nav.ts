import { IconActivity, IconMovie, IconServer, IconSettings, IconSparkles, type Icon } from '@tabler/icons-react';

export interface NavItem {
  /** `nav:items.<key>` */
  key: string;
  to: string;
  badge?: 'queue' | 'health';
}

export interface NavGroup {
  /** `nav:groups.<id>` */
  id: string;
  icon: Icon;
  items: NavItem[];
  /** First path segments that belong to the group (detail pages included). */
  sections: string[];
}

/** The PayPal donation page, linked from the sidebar footer (03-ui.md §3.2, issues #210, #94). */
export const DONATE_URL = 'https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ';

/**
 * Where users get the source code of the running Parlarr, linked next to the version in the sidebar
 * footer (AGPL-3.0 section 13, issue #112). The app does not know which commit or tag it was built
 * from, so this is the repository. A modified version offered over a network must point it at the
 * source of that version.
 */
export const SOURCE_URL = 'https://github.com/signal15/parlarr';

/** Sidebar of 03-ui.md §3.2, in order. Settings tabs follow 01-architecture.md §6.2. */
export const NAV: NavGroup[] = [
  {
    id: 'library',
    icon: IconMovie,
    sections: ['movies', 'series', 'cuesets'],
    items: [
      { key: 'movies', to: '/movies' },
      { key: 'series', to: '/series' },
    ],
  },
  {
    id: 'recommendations',
    icon: IconSparkles,
    sections: ['recommendations'],
    items: [
      { key: 'recommended', to: '/recommendations' },
      { key: 'addManually', to: '/recommendations/add' },
      { key: 'rules', to: '/recommendations/rules' },
    ],
  },
  {
    id: 'activity',
    icon: IconActivity,
    sections: ['activity'],
    items: [
      { key: 'queue', to: '/activity/queue', badge: 'queue' },
      { key: 'history', to: '/activity/history' },
      { key: 'failed', to: '/activity/failed' },
      { key: 'blocklist', to: '/activity/blocklist' },
      { key: 'costs', to: '/activity/costs' },
    ],
  },
  {
    id: 'settings',
    icon: IconSettings,
    sections: ['settings'],
    items: [
      { key: 'general', to: '/settings/general' },
      { key: 'languages', to: '/settings/languages' },
      { key: 'mediaManagement', to: '/settings/media-management' },
      { key: 'sources', to: '/settings/sources' },
      { key: 'transcription', to: '/settings/transcription' },
      { key: 'translation', to: '/settings/translation' },
      { key: 'transliteration', to: '/settings/transliteration' },
      { key: 'outputStyle', to: '/settings/output-style' },
      { key: 'connect', to: '/settings/connect' },
      { key: 'ui', to: '/settings/ui' },
    ],
  },
  {
    id: 'system',
    icon: IconServer,
    sections: ['system'],
    items: [
      { key: 'status', to: '/system/status', badge: 'health' },
      { key: 'tasks', to: '/system/tasks' },
      { key: 'logs', to: '/system/logs' },
      { key: 'backup', to: '/system/backup' },
      { key: 'updates', to: '/system/updates' },
    ],
  },
];

export function groupOf(pathname: string): string | undefined {
  const section = pathname.split('/')[1];
  return NAV.find((g) => g.sections.includes(section))?.id;
}
