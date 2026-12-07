import { json, renderRoutes } from '../../test/utils';
import { settingsServer, SYSTEM_STATUS } from '../settings/testUtils';
import { MOCK_KINDS, MOCK_ROOT_FOLDERS } from '../settings/fixtures/connections';
import type { ConnectionResource } from '../settings/types';
import { routes } from './routes';

/** Test helpers of the wizard suites: a fake API for a fresh instance and the setup routes. */

export const KEY = 'c'.repeat(32);
export const INIT = { apiKey: KEY, urlBase: '', version: '1', instanceName: 'Parlarr', theme: 'dark', authMethod: 'forms', setupWizardCompleted: false };

type Handler = Response | ((request: Request) => Response | Promise<Response>);
type Values = Record<string, unknown>;

/**
 * Settings server seeded as a fresh install plus setup status, initialize.json, connections, root
 * folders, webhooks and library sync. `account: false` starts before the account exists.
 */
export function wizardServer({ account = true, localWhisper = false, overrides = {} }: { account?: boolean; localWhisper?: boolean; overrides?: Record<string, Handler> } = {}) {
  const state = { setupRequired: !account, wizardCompleted: false };
  const connections: ConnectionResource[] = [];
  const posted: Values[] = [];
  const server = settingsServer({
    'GET /api/v1/setup/status': () => json({ ...state, authMethod: 'forms' }),
    'POST /api/v1/setup/credentials': () => {
      state.setupRequired = false;
      return json(null, 204);
    },
    'POST /api/v1/setup/complete': () => {
      state.wizardCompleted = true;
      return json({ ...state, authMethod: 'forms' });
    },
    'GET /initialize.json': () => json(INIT),
    'GET /api/v1/system/status': () => json({ ...SYSTEM_STATUS, localWhisperAvailable: localWhisper }),
    'GET /api/v1/connections/schema': () => json(MOCK_KINDS),
    'GET /api/v1/connections': () => json(connections),
    'POST /api/v1/connections/test': () => json({ ok: true, message: 'Sonarr 4.0.15 answered', details: {} }),
    'POST /api/v1/connections': async (request) => {
      const body = (await request.json()) as { kind: string; name: string; config: Values };
      posted.push(body);
      const created = { id: connections.length + 1, kind: body.kind, category: 'library', name: body.name, enabled: true, config: { ...body.config, apiKey: null, apiKeySet: true }, createdAt: '', updatedAt: '' };
      connections.push(created);
      return json(created, 201);
    },
    'GET /api/v1/connections/1/rootfolders': () => json(MOCK_ROOT_FOLDERS),
    'GET /api/v1/connections/1/webhook': () => json({ url: `http://parlarr.lan:9797/api/v1/webhook/sonarr?apikey=${KEY}`, events: ['Download'], instructions: '' }),
    'POST /api/v1/library/sync': () => json({ id: 7, created: true, status: 'queued' }, 202),
    ...overrides,
  });
  const { values } = server;
  values.languages = { nativeLanguage: 'en', learningLanguages: [], flagAudioLanguages: true };
  values.media_management = { ...values.media_management, libraryRoots: [], pathMappings: [] };
  values.transcription = { ...values.transcription, remote: { ...(values.transcription.remote as Values), baseUrl: '', apiKeySet: false } };
  return { ...server, state, connections, posted };
}

/** Non-GET requests as "METHOD /path" (the order the wizard saved things in); the model list is a read. */
export const writes = (calls: Request[]) =>
  calls
    .map((c) => `${c.method} ${new URL(c.url).pathname.replace('/api/v1', '')}`)
    .filter((call) => !call.startsWith('GET ') && call !== 'POST /settings/translation/models');

export function renderSetup(path = '/setup') {
  return renderRoutes([...routes, { path: '/movies', element: null }, { path: '/', element: null }], { path });
}
