import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { browser } from '../api/client';
import { DEFAULT_UI_SETTINGS, type UiSettings } from '../api/shell-types';
import { apiError, FakeWebSocket, json, mockApi, renderRoutes } from '../test/utils';
import { bannerStore } from './banners';
import { NAV } from './nav';
import { buildRoutes, featureRoutes } from './router';

const KEY = 'f'.repeat(32);

interface Server {
  setupRequired?: boolean;
  wizardCompleted?: boolean;
  authenticated?: boolean;
  theme?: UiSettings['theme'];
  queue?: number | 'missing';
}

function server({ setupRequired = false, wizardCompleted = true, authenticated = true, theme = 'dark', queue = 2 }: Server = {}) {
  let ui: UiSettings = { ...DEFAULT_UI_SETTINGS, theme };
  const puts: UiSettings[] = [];
  const mock = mockApi({
    'GET /api/v1/setup/status': () => json({ setupRequired, wizardCompleted, authMethod: 'forms' }),
    'GET /initialize.json': () =>
      authenticated
        ? json({ apiKey: KEY, urlBase: '', version: '0.1.0', instanceName: 'Parlarr', theme: ui.theme, authMethod: 'forms', setupWizardCompleted: true })
        : apiError(401, 'unauthorized'),
    'GET /api/v1/settings/ui': () => json(ui),
    'PUT /api/v1/settings/ui': async (request) => {
      ui = (await request.json()) as UiSettings;
      puts.push(ui);
      return json(ui);
    },
    'GET /api/v1/queue': () => (queue === 'missing' ? apiError(404, 'not_found') : json({ page: 1, pageSize: 1, totalRecords: queue, records: [] })),
    'GET /api/v1/system/health': apiError(404, 'not_found'),
  });
  return { ...mock, puts };
}

const renderApp = (path: string) => renderRoutes(buildRoutes(), { path });

describe('app shell', () => {
  let assign: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
    assign = vi.spyOn(browser, 'assign').mockImplementation(() => undefined);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('routes: every sidebar item has a route, plus the detail pages of the route map', () => {
    const paths = featureRoutes.flatMap((r) => [r.path, ...(r.children ?? []).map((c) => `${r.path}/${c.path ?? ''}`)]);
    for (const item of NAV.flatMap((g) => g.items)) expect(paths).toContain(item.to.slice(1));
    expect(paths).toEqual(expect.arrayContaining(['movies/:movieId', 'series/:seriesId', 'series/:seriesId/files/:mediaFileId', 'cuesets/:cueSetId/review', 'login', 'setup/account']));
  });

  it('layout: header, sidebar groups, skip link, page and the API key on requests', async () => {
    const { calls } = server();
    renderApp('/activity/history');
    expect(await screen.findByRole('heading', { level: 1, name: 'History' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Skip to content' })).toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: 'Main' });
    for (const group of ['Library', 'Recommendations', 'Activity', 'Settings', 'System']) {
      expect(within(nav).getByRole('button', { name: group })).toBeInTheDocument();
    }
    expect(within(nav).getByRole('button', { name: 'Activity' })).toHaveAttribute('aria-expanded', 'true');
    expect(within(nav).getByRole('button', { name: 'Library' })).toHaveAttribute('aria-expanded', 'false');
    expect(within(nav).getByRole('link', { name: 'History' })).toHaveAttribute('aria-current', 'page');
    expect(await within(nav).findByRole('link', { name: 'Queue 2' })).toBeInTheDocument();
    expect(within(nav).getByText('Version 0.1.0')).toBeInTheDocument();
    expect(document.title).toBe('History · Parlarr');
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    expect(FakeWebSocket.last.url).toContain(`/api/v1/ws?apikey=${KEY}`);
    const keyed = calls.filter((c) => c.url.includes('/api/v1/') && !c.url.includes('/setup/'));
    expect(keyed.length).toBeGreaterThan(0);
    for (const call of keyed) expect(call.headers.get('X-Api-Key')).toBe(KEY);
  });

  it('sidebar: a group header opens its first page; collapsing the active group is remembered', async () => {
    server({ queue: 'missing' });
    const { router } = renderApp('/activity/history');
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    await screen.findByRole('heading', { level: 1, name: 'History' });
    expect(within(nav).getByRole('link', { name: 'Queue' })).toBeInTheDocument(); // badge hidden on 404
    await userEvent.click(within(nav).getByRole('button', { name: 'System' }));
    expect(router.state.location.pathname).toBe('/system/status');
    expect(await screen.findByRole('heading', { level: 1, name: 'Status' })).toHaveFocus();
    await userEvent.click(within(nav).getByRole('button', { name: 'System' }));
    expect(within(nav).getByRole('button', { name: 'System' })).toHaveAttribute('aria-expanded', 'false');
    expect(JSON.parse(localStorage.getItem('parlarr.nav.collapsed') ?? '[]')).toEqual(['system']);
  });

  it('sidebar: the Donate link opens PayPal in a new tab, after the navigation (#210, #94)', async () => {
    server();
    renderApp('/activity/history');
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    const donate = within(nav).getByRole('link', { name: 'Donate with PayPal (opens in a new tab)' });
    expect(donate).toHaveAttribute('href', 'https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ');
    expect(donate).toHaveAttribute('target', '_blank');
    expect(donate).toHaveAttribute('rel', 'noopener noreferrer');
    expect(donate).toHaveTextContent('Donate');
    // Below the last nav item in DOM (and tab) order, outside the scrolling list.
    const last = within(nav).getByRole('link', { name: 'Costs' });
    expect(last.compareDocumentPosition(donate) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(last.closest('.mantine-ScrollArea-root')).not.toBeNull();
    expect(donate.closest('.mantine-ScrollArea-root')).toBeNull();
  });

  it('sidebar: a Source code link next to the version opens the repository in a new tab (#112)', async () => {
    server();
    renderApp('/activity/history');
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    const version = await within(nav).findByText('Version 0.1.0');
    const source = within(nav).getByRole('link', { name: 'Source code (opens in a new tab)' });
    expect(source).toHaveAttribute('href', 'https://github.com/signal15/parlarr');
    expect(source).toHaveAttribute('target', '_blank');
    expect(source).toHaveAttribute('rel', 'noopener noreferrer');
    expect(source).toHaveTextContent('Source code');
    // In the same footer row as the version, right after it.
    expect(source.parentElement).toBe(version.parentElement);
    expect(version.compareDocumentPosition(source) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('sidebar: a collapsed group shows its item badge on the header', async () => {
    server({ queue: 2 });
    renderApp('/system/status');
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    expect(await within(nav).findByRole('button', { name: 'Activity 2' })).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(within(nav).getByRole('button', { name: 'Activity 2' }));
    expect(await within(nav).findByRole('link', { name: 'Queue 2' })).toBeInTheDocument();
    expect(within(nav).getByRole('button', { name: 'Activity' })).toHaveAttribute('aria-expanded', 'true');
  });

  it('job drawer: ?job=<id> opens it on any page; closing drops only that parameter', async () => {
    server();
    const { router } = renderApp('/activity/history?page=2&job=12');
    expect(await screen.findByRole('dialog', { name: 'Job 12' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(router.state.location.search).toBe('?page=2'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await act(() => router.navigate('/movies?job=abc'));
    expect(await screen.findByRole('heading', { level: 1, name: 'Movies' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('redirects / to /movies and section roots to their first page', async () => {
    server();
    const { router } = renderApp('/settings');
    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/general'));
    await act(() => router.navigate('/'));
    await waitFor(() => expect(router.state.location.pathname).toBe('/movies'));
  });

  it('guard: setup required → /setup/account', async () => {
    server({ setupRequired: true, wizardCompleted: false });
    const { router } = renderApp('/system/logs');
    await waitFor(() => expect(router.state.location.pathname).toBe('/setup/account'));
    expect(await screen.findByRole('button', { name: 'Create account' })).toBeInTheDocument();
  });

  it('guard: no session → full-page login with returnUrl', async () => {
    server({ authenticated: false });
    renderApp('/movies');
    await waitFor(() => expect(assign).toHaveBeenCalledWith(expect.stringMatching(/^\/login\?returnUrl=/)));
  });

  it('guard: setup status failure shows the error with Retry', async () => {
    mockApi({ 'GET /api/v1/setup/status': apiError(500, 'internal_error', 'boom', 'rid-1') });
    renderApp('/movies');
    expect(await screen.findByText('rid-1')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('theme: the server value wins on start; the toggle applies, persists locally and saves ui.theme', async () => {
    localStorage.setItem('parlarr-color-scheme', 'dark');
    const { calls, puts } = server({ theme: 'light' });
    renderApp('/movies');
    await waitFor(() => expect(document.documentElement).toHaveAttribute('data-mantine-color-scheme', 'light'));
    expect(localStorage.getItem('parlarr-color-scheme')).toBe('light');
    await screen.findByRole('heading', { level: 1, name: 'Movies' });
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/settings/ui'))).toBe(true));
    await userEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }));
    expect(document.documentElement).toHaveAttribute('data-mantine-color-scheme', 'dark');
    expect(localStorage.getItem('parlarr-color-scheme')).toBe('dark');
    await waitFor(() => expect(puts).toEqual([{ ...DEFAULT_UI_SETTINGS, theme: 'dark' }]));
    // The saved value comes back unchanged and does not flip the scheme again.
    await new Promise((r) => setTimeout(r, 20));
    expect(document.documentElement).toHaveAttribute('data-mantine-color-scheme', 'dark');
  });

  it('banners: restart, shut down, connection lost and the banner store', async () => {
    server();
    renderApp('/movies');
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    const ws = FakeWebSocket.last;
    act(() => ws.open());
    act(() => ws.message('system.shutdown', { restart: true }));
    expect(await screen.findByText('Parlarr is restarting…')).toBeInTheDocument();
    act(() => ws.message('system.shutdown', { restart: false }));
    expect(await screen.findByText('Parlarr has shut down.')).toBeInTheDocument();
    act(() => bannerStore.show({ id: 'budget', tone: 'warning', message: 'Daily budget reached', dismissible: true }));
    expect(await screen.findByText('Daily budget reached')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText('Daily budget reached')).not.toBeInTheDocument();
  });

  it('banners: "Connection lost" after 5 s with a countdown; header dot while disconnected', async () => {
    server();
    renderApp('/movies');
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    act(() => FakeWebSocket.last.open());
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      act(() => FakeWebSocket.last.drop());
      expect(await screen.findByRole('status', { name: 'Reconnecting…' })).toBeInTheDocument();
      expect(screen.queryByText(/Connection lost/)).not.toBeInTheDocument();
      // Keep the socket down: every reconnect attempt fails at once.
      for (let i = 0; i < 4; i++) {
        await act(() => vi.advanceTimersByTimeAsync(2000));
        act(() => FakeWebSocket.last.drop());
      }
      expect(await screen.findByText(/Connection lost\. Reconnecting/)).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(screen.getByRole('status', { name: 'Connection lost' })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('library sync indicator follows sync events', async () => {
    server();
    renderApp('/movies');
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    act(() => FakeWebSocket.last.message('library.sync_started', { full: false }));
    expect(await screen.findByRole('status', { name: 'Library sync running' })).toBeInTheDocument();
    act(() => FakeWebSocket.last.message('library.sync_finished', { added: 0 }));
    await waitFor(() => expect(screen.queryByRole('status', { name: 'Library sync running' })).not.toBeInTheDocument());
  });

  it('404 inside the shell names the path', async () => {
    server();
    renderApp('/nope/here');
    expect(await screen.findByRole('heading', { level: 1, name: 'Page not found' })).toBeInTheDocument();
    expect(screen.getByText('/nope/here')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to Movies' })).toHaveAttribute('href', '/movies');
  });
});
