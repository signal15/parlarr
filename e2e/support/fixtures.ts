import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test as base, expect, request, type APIRequestContext, type Page } from '@playwright/test';
import type { components } from '../../frontend/src/api/schema';
import { AUTH_FILE, REPO_ROOT, readDemo, type DemoState, type MockName } from './demo';

export { AUTH_FILE };

/** The demo login created by 01-setup.spec.ts. */
export const USERNAME = 'demo';
export const PASSWORD = 'parlarr-demo-password';

export const configDir = (): string => {
  const dir = process.env.PARLARR_E2E_CONFIG_DIR;
  if (!dir) throw new Error('PARLARR_E2E_CONFIG_DIR is not set: run with -c flows.config.ts');
  return dir;
};

let apiKey: string | undefined;

/** The instance's API key, read once through the saved session (initialize.json). */
export async function getApiKey(baseURL: string): Promise<string> {
  if (!apiKey) {
    const context = await request.newContext({ baseURL, storageState: AUTH_FILE });
    const response = await context.get('initialize.json');
    expect(response.ok(), 'initialize.json with the saved session').toBeTruthy();
    apiKey = ((await response.json()) as { apiKey: string }).apiKey;
    await context.dispose();
  }
  return apiKey;
}

/** An API context for `/api/v1/` with the key header. */
export async function apiContext(baseURL: string): Promise<APIRequestContext> {
  return request.newContext({ baseURL: `${baseURL}/api/v1/`, extraHTTPHeaders: { 'X-Api-Key': await getApiKey(baseURL) } });
}

/** A context for a mock's `/__mock/*` control routes (and its own API). */
export const mockContext = (demo: DemoState, name: MockName): Promise<APIRequestContext> =>
  request.newContext({ baseURL: demo.mocks[name].url });

// `any`: settings sections have many shapes and the specs change only a few known fields.
type Json = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

/** GET a settings section, change it, PUT it back (masked secrets stay as they are); returns the section as it was. */
export async function updateSettings(api: APIRequestContext, section: string, change: (values: Json) => void): Promise<Json> {
  const before = (await (await api.get(`settings/${section}`)).json()) as Json;
  const values = structuredClone(before);
  change(values);
  const response = await api.put(`settings/${section}`, { data: values });
  expect(response.ok(), await response.text()).toBeTruthy();
  return before;
}

/** Create a connection unless one of that kind and name exists (specs may be retried). */
export async function ensureConnection(api: APIRequestContext, kind: string, name: string, config: Record<string, unknown>): Promise<number> {
  const existing = ((await (await api.get('connections')).json()) as { id: number; kind: string; name: string }[]).find((c) => c.kind === kind && c.name === name);
  if (existing) return existing.id;
  const created = await api.post('connections', { data: { kind, name, enabled: true, config } });
  expect(created.ok(), await created.text()).toBeTruthy();
  return ((await created.json()) as { id: number }).id;
}

export interface MockCall {
  method: string;
  path: string;
  query: Record<string, string[]>;
  headers: Record<string, string>;
  body: string;
}

/** Calls a mock recorded (`GET /__mock/calls`), bodies decoded, optionally filtered by method and path. */
export async function mockCalls(mock: APIRequestContext, method?: string, path?: string): Promise<MockCall[]> {
  const raw = (await (await mock.get('/__mock/calls')).json()) as (Omit<MockCall, 'body'> & { bodyBase64: string })[];
  return raw
    .map(({ bodyBase64, ...call }) => ({ ...call, body: Buffer.from(bodyBase64, 'base64').toString('utf8') }))
    .filter((call) => (!method || call.method === method) && (!path || call.path === path));
}

/** An invented webhook payload from tests/fixtures/webhooks with `$media_root` filled in. */
export function webhookPayload(demo: DemoState, kind: 'sonarr' | 'radarr' | 'bazarr', name: string): Record<string, unknown> {
  const text = readFileSync(path.join(REPO_ROOT, 'tests', 'fixtures', 'webhooks', kind, `${name}.json`), 'utf8');
  return JSON.parse(text.replaceAll('${media_root}', demo.mediaRoot).replaceAll('$media_root', demo.mediaRoot)) as Record<string, unknown>;
}

/** No horizontal page scroll (clientWidth: mobile emulation zooms out to fit wide content). */
export async function expectNoHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'horizontal page scroll').toBeLessThanOrEqual(0);
}

// API models come from the generated OpenAPI schema, so a field rename fails tsc (CQ-71).
type Schemas = components['schemas'];
export type Job = Schemas['JobSummary'];
export type JobDetail = Schemas['JobDetail'];
export type GeneratedFile = Schemas['GeneratedFileResource'];
export type Episode = Schemas['EpisodeResource'];
export type SeriesDetail = Schemas['SeriesDetail'];
export type MovieDetail = Schemas['MovieDetail'];
export type WebhookResult = Schemas['WebhookResult'];
export type GenerateResponse = Schemas['GenerateResponse'];
export type HealthCheck = Schemas['HealthCheck'];

/** Every job the instance knows (queue and history, newest first). */
export async function allJobs(api: APIRequestContext): Promise<Job[]> {
  const list = async (path: string) => ((await (await api.get(`${path}?pageSize=500`)).json()) as { records: Job[] }).records;
  const jobs = [...(await list('queue')), ...(await list('history'))];
  return jobs.sort((a, b) => b.id - a.id);
}

/** Polls until a job matching `find` reaches one of `statuses`; fails earlier when it ends in another final status. */
export async function waitForJob(api: APIRequestContext, find: (job: Job) => boolean, statuses: string[] = ['completed'], timeout = 120_000): Promise<Job> {
  let found: Job | undefined;
  await expect
    .poll(
      async () => {
        found = (await allJobs(api)).find(find);
        if (found && !statuses.includes(found.status) && ['completed', 'failed', 'cancelled'].includes(found.status)) {
          throw new Error(`job ${found.id} ended ${found.status}: ${found.errorCode ?? ''} ${found.errorMessage ?? ''}`);
        }
        return found?.status;
      },
      { timeout, intervals: [250, 500, 1000], message: `a job reaching ${statuses.join('/')}` },
    )
    .toMatch(new RegExp(`^(${statuses.join('|')})$`));
  return found!;
}

interface Fixtures {
  demo: DemoState;
  api: APIRequestContext;
  resetMocks: void;
}

const LATENCY_MOCKS: MockName[] = ['whisper', 'anthropic', 'openai'];

/** `test` for the demo flows: `baseURL` from the running demo, its `demo.json`, an API context. */
export const test = base.extend<Fixtures>({
  baseURL: async ({}, use) => use(process.env.PARLARR_E2E_BASE_URL),
  demo: async ({}, use) => use(readDemo(configDir())),
  api: async ({ baseURL }, use) => {
    const context = await apiContext(baseURL!);
    await use(context);
    await context.dispose();
  },
  // After every test: clear the mocks' faults, call logs and overrides and restore the demo latency.
  resetMocks: [
    async ({ demo }, use) => {
      await use();
      const latency = Number(process.env.PARLARR_DEMO_LATENCY_MS ?? '300') / 1000;
      for (const name of Object.keys(demo.mocks) as MockName[]) {
        const mock = await mockContext(demo, name);
        await mock.post('/__mock/reset');
        if (LATENCY_MOCKS.includes(name)) await mock.post('/__mock/latency', { data: { seconds: latency } });
        await mock.dispose();
      }
    },
    { auto: true },
  ],
});

export { expect };
