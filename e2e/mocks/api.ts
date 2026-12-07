import path from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { test as base, expect, type Page, type Request, type WebSocketRoute } from '@playwright/test';

/**
 * Screenshot harness shared by every UI PR (03-ui.md §13):
 *   const api = await mockApi(page, [base, [activity, 'error']]);
 *   await page.goto('/activity/queue');
 *   await capture(page, 'activity-queue', 'error');
 */

export type Theme = 'dark' | 'light';
export interface HarnessOptions {
  theme: Theme;
}

export type MockState = 'default' | 'empty' | 'error' | 'loading';
export type Method = 'GET' | 'POST' | 'PUT' | 'DELETE';

export interface MockRequest {
  method: Method;
  url: URL;
  /** `:name` segments of the route path. */
  params: Record<string, string>;
  /** Parsed JSON body (or form fields), if any. */
  body: unknown;
  request: Request;
}

/** JSON reply (a `Buffer` body is sent raw); `'never'` leaves the request pending (loading states). */
export type MockReply = { status?: number; body?: unknown; headers?: Record<string, string> } | 'never';

export interface MockRoute {
  method: Method;
  /** Path below the URL base, e.g. `/initialize.json` or `/api/v1/queue/:id`. */
  path: string;
  reply: (request: MockRequest) => MockReply | Promise<MockReply>;
}

export interface MockContext {
  state: MockState;
  theme: Theme;
  /** Per-test scratch space shared by all handler sets (e.g. `shellState`). */
  store: Record<string, unknown>;
}

/** A handler set (`e2e/mocks/handlers/<area>.ts`): the routes of one area for a state. */
export type HandlerSet = (context: MockContext) => MockRoute[];

export interface MockHandle {
  store: Record<string, unknown>;
  /** Every API request the page made, in order. */
  requests: Request[];
  /** URLs of the WebSockets the page opened. */
  socketUrls: string[];
  /** Requests no handler matched (the fixture fails the test if any). */
  unmocked: string[];
  /** Sends a WebSocket event `{type, data}` to every open socket. */
  push: (type: string, data?: Record<string, unknown>) => void;
  /** Closes every open socket with `code` (1006-like drop: 4000). */
  closeSockets: (code?: number) => Promise<void>;
}

/** Fixed request id of mocked 500 errors (03-ui.md §13.1). */
export const ERROR_REQUEST_ID = 'e2e0f00dcafe';

/** The 01-architecture.md §10 error shape. */
export function errorReply(status = 500, code = 'internal_error', message = 'Something went wrong'): MockReply {
  return { status, body: { code, message, details: null, requestId: ERROR_REQUEST_ID } };
}

const handles = new WeakMap<Page, MockHandle>();

function matcher(routePath: string): (pathname: string) => Record<string, string> | null {
  const names: string[] = [];
  const source = routePath.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/:(\w+)/g, (_, name: string) => {
    names.push(name);
    return '([^/]+)';
  });
  const re = new RegExp(`^${source}$`);
  return (pathname) => {
    const m = re.exec(pathname);
    return m ? Object.fromEntries(names.map((n, i) => [n, decodeURIComponent(m[i + 1])])) : null;
  };
}

function parseBody(request: Request): unknown {
  const raw = request.postData();
  if (!raw) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    return Object.fromEntries(new URLSearchParams(raw));
  }
}

export interface MockOptions {
  /** URL base the app is served under (UX-01), e.g. `/parlarr`. */
  urlBase?: string;
  /** Default state for sets given without one. */
  state?: MockState;
}

/**
 * Installs the API mocks for one page: `{urlBase}/api/v1/**`, `{urlBase}/initialize.json` and the
 * WebSocket (answers `ping`, sends `hello` on connect). With a `urlBase`, the built app is served
 * under that prefix with `<base href>` rewritten as the backend does.
 */
export async function mockApi(
  page: Page,
  sets: (HandlerSet | [HandlerSet, MockState])[],
  options: MockOptions = {},
): Promise<MockHandle> {
  const urlBase = options.urlBase ?? '';
  const theme = (test.info().project.use as Partial<HarnessOptions>).theme ?? 'dark';
  const store: Record<string, unknown> = {};
  const routes = sets.flatMap((entry) => {
    const [set, state] = Array.isArray(entry) ? entry : [entry, options.state ?? 'default'];
    return set({ state, theme, store });
  });
  const compiled = routes.map((route) => ({ route, match: matcher(urlBase + route.path) }));
  const sockets: WebSocketRoute[] = [];
  const handle: MockHandle = {
    store,
    requests: [],
    socketUrls: [],
    unmocked: [],
    push: (type, data = {}) => sockets.forEach((ws) => ws.send(JSON.stringify({ type, data }))),
    closeSockets: async (code = 4000) => {
      await Promise.all(sockets.splice(0).map((ws) => ws.close({ code })));
    },
  };
  handles.set(page, handle);

  const isApi = (url: URL) =>
    url.pathname === `${urlBase}/initialize.json` || url.pathname.startsWith(`${urlBase}/api/v1/`);

  await page.route(isApi, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method() as Method;
    handle.requests.push(request);
    for (const { route: mock, match } of compiled) {
      if (mock.method !== method) continue;
      const params = match(url.pathname);
      if (!params) continue;
      const reply = await mock.reply({ method, url, params, body: parseBody(request), request });
      if (reply === 'never') return; // stays pending: loading state
      await route.fulfill({
        status: reply.status ?? 200,
        headers: { 'content-type': 'application/json', ...reply.headers },
        // A Buffer is sent as is (images such as the style preview PNG); anything else as JSON.
        body: reply.body === undefined ? '' : Buffer.isBuffer(reply.body) ? reply.body : JSON.stringify(reply.body),
      });
      return;
    }
    handle.unmocked.push(`${method} ${url.pathname}`);
    await route.fulfill({ status: 501, contentType: 'application/json', body: JSON.stringify({ code: 'unmocked', message: 'No mock' }) });
  });

  if (urlBase) {
    // Serve the build under the prefix, rewriting <base href> like the backend (03-ui.md §3.5).
    await page.route(
      (url) => url.pathname.startsWith(`${urlBase}/`) && !isApi(url),
      async (route) => {
        const url = new URL(route.request().url());
        url.pathname = url.pathname.slice(urlBase.length);
        const response = await route.fetch({ url: url.toString() });
        const type = response.headers()['content-type'] ?? '';
        if (!type.includes('text/html')) return route.fulfill({ response });
        const body = (await response.text()).replace('<base href="/"', `<base href="${urlBase}/"`);
        return route.fulfill({ response, body });
      },
    );
  }

  await page.routeWebSocket(
    (url) => url.pathname === `${urlBase}/api/v1/ws`,
    (ws) => {
      sockets.push(ws);
      handle.socketUrls.push(ws.url());
      ws.onMessage((message) => {
        if (String(message).includes('"ping"')) ws.send(JSON.stringify({ type: 'pong', data: {} }));
      });
      ws.send(JSON.stringify({ type: 'hello', data: { version: '0.1.0', serverTime: '2026-01-15T12:00:00Z', instanceName: 'Parlarr' } }));
    },
  );
  return handle;
}

const SCREENSHOT_DIR = path.resolve(__dirname, '..', 'output', 'screenshots');

export interface CaptureOptions {
  /** Whole page instead of the viewport (`<pageId>--<state>--full.png`). */
  fullPage?: boolean;
  /** axe scan (serious and critical violations fail); on by default. */
  axe?: boolean;
}

/**
 * Waits for the page to settle, checks it (no horizontal scroll at 390 px, axe), then writes
 * `e2e/output/screenshots/<project>/<pageId>--<state>.png` (03-ui.md §13.3).
 */
export async function capture(page: Page, pageId: string, state: string, options: CaptureOptions = {}): Promise<void> {
  const info = test.info();
  if (state !== 'loading' && !state.endsWith('-loading')) {
    await page.waitForLoadState('networkidle');
    await expect(page.locator('[data-loading]:visible')).toHaveCount(0);
  }
  await page.evaluate(() => document.fonts.ready);
  if (info.project.use.isMobile) {
    // clientWidth, not innerWidth: mobile emulation zooms out to fit wide content, which grows innerWidth.
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, 'horizontal page scroll at 390 px').toBeLessThanOrEqual(0);
  }
  if (options.axe !== false) {
    const results = await new AxeBuilder({ page }).analyze();
    const serious = results.violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(' ')).join(', ')})`);
    expect(serious, 'axe serious/critical violations').toEqual([]);
  }
  const name = `${pageId}--${state}${options.fullPage ? '--full' : ''}.png`;
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, info.project.name, name),
    fullPage: options.fullPage,
    animations: 'disabled',
    caret: 'hide',
  });
}

/**
 * `test` with the harness fixtures: the project's theme in localStorage before the app starts (only
 * when nothing is stored yet, so a toggled theme survives reloads), a fixed clock, and checks
 * that every API request was mocked and that the page logged no errors (04-testing.md §12.3).
 * Chromium's "Failed to load resource" lines are not errors of the app: mocked 401/500 replies
 * cause them on purpose.
 */
export const test = base.extend<HarnessOptions & { harness: void }>({
  theme: ['dark', { option: true }],
  harness: [
    async ({ page, theme }, use) => {
      const errors: string[] = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('console', (message) => {
        if (message.type() === 'error' && !message.text().startsWith('Failed to load resource')) errors.push(message.text());
      });
      await page.addInitScript((value) => {
        if (!localStorage.getItem('parlarr-color-scheme')) localStorage.setItem('parlarr-color-scheme', value);
      }, theme);
      await page.clock.setFixedTime(new Date('2026-01-15T12:00:00Z'));
      await use();
      expect(handles.get(page)?.unmocked ?? [], 'unmocked API requests').toEqual([]);
      expect(errors, 'console errors').toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
