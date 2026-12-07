import type {
  HealthCheck,
  InitializeResponse,
  JobSummary,
  Page,
  SetupStatus,
  UiSettings,
} from '../../frontend/src/api/shell-types';
import { DEFAULT_UI_SETTINGS } from '../../frontend/src/api/shell-types';
import { errorReply, type HandlerSet, type MockContext, type MockHandle } from './api';
import { library } from './handlers/library';

/** API key of the mocked instance (invented). */
export const API_KEY = '0123456789abcdef0123456789abcdef';

/** What the base mocks serve; specs change it before navigating (`shellState(api).setupRequired = true`). */
export interface ShellState {
  setupRequired: boolean;
  wizardCompleted: boolean;
  /** false → initialize.json answers 401 (no session). */
  authenticated: boolean;
  authMethod: 'forms' | 'basic';
  instanceName: string;
  ui: UiSettings;
  queueCount: number;
  health: HealthCheck[];
  /** Makes setup/status fail with a 500 (boot error state). */
  bootError: boolean;
}

export function shellState(target: Pick<MockContext, 'store'> | Pick<MockHandle, 'store'>, theme: 'dark' | 'light' = 'dark'): ShellState {
  target.store.shell ??= {
    setupRequired: false,
    wizardCompleted: true,
    authenticated: true,
    authMethod: 'forms',
    instanceName: 'Parlarr',
    ui: { ...DEFAULT_UI_SETTINGS, theme },
    queueCount: 3,
    health: [],
    bootError: false,
  } satisfies ShellState;
  return target.store.shell as ShellState;
}

const LANGUAGES = [
  { code: 'en', name: 'English', nativeName: 'English', iso639_2b: 'eng', iso639_3: 'eng', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'fr', name: 'French', nativeName: 'français', iso639_2b: 'fre', iso639_3: 'fra', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'ja', name: 'Japanese', nativeName: '日本語', iso639_2b: 'jpn', iso639_3: 'jpn', script: 'Han', rtl: false, needsTransliteration: true },
];

const SYSTEM_STATUS = {
  appName: 'Parlarr',
  version: '0.1.0',
  pythonVersion: '3.14.0',
  platform: 'Linux-6.8-x86_64',
  isDocker: true,
  startTime: '2026-01-15T08:00:00Z',
  uptimeSeconds: 14400,
  urlBase: '',
  port: 9797,
  configDir: '/config',
  databaseType: 'sqlite',
  databaseVersion: '3.46.1',
  migrationRevision: 'pr03_core',
  ffmpeg: { version: '7.1', hasLibass: true, encoders: [], decoders: [], filters: [] },
  tesseract: { available: true, version: '5.5.0', languages: ['eng', 'fra'] },
  localWhisperAvailable: false,
  transcriptionLeavesLocalNetwork: false,
  translationServerLocal: false,
  setupWizardCompleted: true,
};

/**
 * Routes every page needs (03-ui.md §13.1): setup status, initialize.json, the `ui` section,
 * system status, settings schema, languages and the sidebar badges (queue count, health).
 */
export const base: HandlerSet = (context) => {
  const s = () => shellState(context, context.theme);
  const setupStatus = (): SetupStatus => ({ setupRequired: s().setupRequired, wizardCompleted: s().wizardCompleted, authMethod: s().authMethod });
  return [
    {
      method: 'GET',
      path: '/api/v1/setup/status',
      reply: () => (s().bootError ? errorReply() : { body: setupStatus() }),
    },
    {
      method: 'POST',
      path: '/api/v1/setup/credentials',
      reply: () => {
        Object.assign(s(), { setupRequired: false, authenticated: true });
        return { status: 204 };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/setup/complete',
      reply: () => {
        s().wizardCompleted = true;
        return { body: setupStatus() };
      },
    },
    {
      method: 'GET',
      path: '/initialize.json',
      reply: () => {
        if (!s().authenticated) return errorReply(401, 'unauthorized', 'Not signed in');
        const init: InitializeResponse = {
          apiKey: API_KEY,
          urlBase: '',
          version: '0.1.0',
          instanceName: s().instanceName,
          theme: s().ui.theme,
          authMethod: s().authMethod,
          setupWizardCompleted: s().wizardCompleted,
        };
        return { body: init, headers: { 'cache-control': 'no-store' } };
      },
    },
    { method: 'GET', path: '/api/v1/settings/ui', reply: () => ({ body: s().ui }) },
    {
      method: 'PUT',
      path: '/api/v1/settings/ui',
      reply: ({ body }) => {
        s().ui = body as UiSettings;
        return { body: s().ui };
      },
    },
    { method: 'GET', path: '/api/v1/system/status', reply: () => ({ body: SYSTEM_STATUS }) },
    { method: 'GET', path: '/api/v1/settings/schema', reply: () => ({ body: { tabs: [], sections: [] } }) },
    { method: 'GET', path: '/api/v1/languages', reply: () => ({ body: LANGUAGES }) },
    {
      method: 'GET',
      path: '/api/v1/queue',
      reply: () => ({ body: { page: 1, pageSize: 1, totalRecords: s().queueCount, records: [] } satisfies Page<JobSummary> }),
    },
    { method: 'GET', path: '/api/v1/system/health', reply: () => ({ body: s().health }) },
    // `/`, login and setup land on Movies: its list routes (PR-16) answer for every spec. A spec
    // that lists `library` itself (other states) comes first, so its routes win.
    ...library(context),
  ];
};
