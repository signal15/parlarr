import { apiError, json, mockApi, renderRoutes } from '../../test/utils';
import { modelList } from './fixtures/models';
import { MOCK_LANGUAGES, mockSectionValues, mockSettingsSchema } from './fixtures/schema';
import { routes } from './routes';
import type { SettingsSchema, SystemStatus } from './types';

/** Test helpers of the Settings suites: a fake settings API and the tab routes. */

// jsdom has no document.fonts, which Mantine's autosizing Textarea listens to.
if (!('fonts' in document)) {
  Object.defineProperty(document, 'fonts', { value: { addEventListener: () => undefined, removeEventListener: () => undefined, ready: Promise.resolve() } });
}

type Values = Record<string, unknown>;
type Handler = Response | ((request: Request) => Response | Promise<Response>);

export const SYSTEM_STATUS: SystemStatus = {
  appName: 'Parlarr',
  version: '0.1.0',
  pythonVersion: '3.14.0',
  platform: 'Linux',
  isDocker: true,
  startTime: '2026-01-15T08:00:00Z',
  uptimeSeconds: 3600,
  urlBase: '',
  port: 9797,
  configDir: '/config',
  databaseType: 'sqlite',
  databaseVersion: '3.46.1',
  migrationRevision: 'pr03_core',
  ffmpeg: {},
  tesseract: {},
  localWhisperAvailable: false,
  transcriptionLeavesLocalNetwork: false,
  translationServerLocal: false,
  setupWizardCompleted: true,
};

/** Write-only rules of 01-architecture.md §7 for stored values: typed → Set, "" → cleared. */
function mask(body: Values, previous: Values = {}): Values {
  const out: Values = { ...body };
  for (const [key, flag] of Object.entries(previous)) {
    if (key.endsWith('Set') && typeof flag === 'boolean') {
      const field = key.slice(0, -3);
      out[key] = typeof body[field] === 'string' ? body[field] !== '' : flag;
      out[field] = null;
    } else if (previous[key] && typeof previous[key] === 'object' && !Array.isArray(previous[key]) && out[key] && typeof out[key] === 'object') {
      out[key] = mask(out[key] as Values, previous[key] as Values);
    }
  }
  return out;
}

/** Fake settings API over `fetch`: every section of the mocked schema, PUT and Test recorded. */
export function settingsServer(overrides: Record<string, Handler> = {}, schema: SettingsSchema = mockSettingsSchema()) {
  const values = mockSectionValues();
  const puts: { section: string; body: Values }[] = [];
  const tests: { section: string; body: Values }[] = [];
  const handlers: Record<string, Handler> = {
    'GET /api/v1/settings/schema': () => json(schema),
    'GET /api/v1/languages': () => json(MOCK_LANGUAGES),
    'GET /api/v1/system/status': () => json(SYSTEM_STATUS),
    'GET /api/v1/transliteration/schemes': () => apiError(404, 'not_found'),
    'POST /api/v1/settings/translation/models': (request) => json(modelList(new URL(request.url).searchParams.get('provider') ?? 'anthropic')),
  };
  for (const { name } of schema.sections) {
    values[name] ??= {};
    handlers[`GET /api/v1/settings/${name}`] = () => json(values[name]);
    handlers[`PUT /api/v1/settings/${name}`] = async (request) => {
      const body = (await request.json()) as Values;
      puts.push({ section: name, body });
      values[name] = mask(body, values[name]);
      return json(values[name]);
    };
    handlers[`POST /api/v1/settings/${name}/test`] = async (request) => {
      tests.push({ section: name, body: (await request.json()) as Values });
      return json({ ok: true, message: `${name} works`, details: { audioLeavesLocalNetwork: false } });
    };
  }
  return { ...mockApi({ ...handlers, ...overrides }), values, puts, tests };
}

/** The Settings routes in a memory router, opened at `/settings/<slug>`. */
export function renderSettings(slug: string) {
  return renderRoutes([...routes, { path: '*', element: null }], { path: `/settings/${slug}` });
}
