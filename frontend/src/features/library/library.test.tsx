import { notifications } from '@mantine/notifications';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { keys } from '../../api/keys';
import { DEFAULT_UI_SETTINGS } from '../../api/shell-types';
import { connectSocket } from '../../api/ws';
import { apiError, FakeWebSocket, json, mockApi, renderRoutes, renderUi, testQueryClient } from '../../test/utils';
import { TitleBadges } from './Badges';
import { searchLibrary, type TitleResource } from './data';
import { handlers } from './events';
import { LibraryPage } from './LibraryPage';
import { connection, flags, LANGUAGES, listPage, movie, series } from './testing';

const MOVIES = [
  movie({ id: 1, title: 'Le Voyage de Mireille', flags: { ...flags({ generation: 'generated', lastGeneratedAt: '2026-01-14T10:00:00Z' }) } }),
  movie({ id: 2, title: 'Marée Basse', flags: { ...flags({ textTrack: 'forced_only', needsWhisper: true, generation: 'out_of_date' }) }, languageOverride: 'es', effectiveLanguage: 'es' }),
  movie({ id: 3, title: 'Un Été à Pontivy', flags: { ...flags({ blocklisted: true }) }, hasFile: false, file: null }),
];

interface Server {
  titles?: TitleResource[];
  connections?: ReturnType<typeof connection>[];
  list?: Response;
}

function server({ titles = MOVIES, connections = [connection('radarr')], list }: Server = {}) {
  return mockApi({
    'GET /api/v1/movies': () => list?.clone() ?? json(listPage(titles)),
    'GET /api/v1/series': () => json(listPage(titles)),
    'GET /api/v1/connections': json(connections),
    'GET /api/v1/languages': json(LANGUAGES),
    'PUT /api/v1/settings/ui': async (request) => json(await request.clone().json()),
    'PUT /api/v1/movies/editor': async (request) => {
      const body = (await request.clone().json()) as { ids: number[] };
      return json(MOVIES.filter((m) => body.ids.includes(m.id)));
    },
    'POST /api/v1/library/sync': json({ id: 9, created: true, status: 'queued' }),
    'POST /api/v1/library/generate': json({ jobs: [{ id: 40, created: true, status: 'queued' }, { id: 41, created: false, status: 'running' }], skipped: [{ videoPath: '/media/movies/x/x.mkv', reason: 'already generated' }] }),
    'POST /api/v1/estimate': apiError(404, 'not_found'),
    'GET /api/v1/settings/languages': json({ nativeLanguage: 'en', learningLanguages: [{ code: 'fr' }] }),
    'GET /api/v1/costs/summary': json({ todayUsd: 1, monthUsd: 2, totalUsd: 3, dailyLimitUsd: null, monthlyLimitUsd: null, jobLimitUsd: null, byModel: [], unknownPriceCalls: 0 }),
    'GET /api/v1/system/status': json({ transcriptionLeavesLocalNetwork: false }),
    'GET /api/v1/settings/sources': json({ priority: [{ kind: 'hybrid', enabled: true }, { kind: 'whisper', enabled: true }] }),
  });
}

function renderLibrary(path = '/movies', kind: 'movie' | 'series' = 'movie') {
  const queryClient = testQueryClient();
  queryClient.setQueryData(keys.settings('ui'), { ...DEFAULT_UI_SETTINGS });
  return renderRoutes(
    [
      { path: '/movies', element: <LibraryPage kind="movie" /> },
      { path: '/series', element: <LibraryPage kind="series" /> },
      { path: '/movies/:id', element: <p>movie detail</p> },
    ],
    { path: kind === 'series' && path === '/movies' ? '/series' : path, queryClient },
  );
}

const lastList = (calls: Request[]) => new URL(calls.filter((c) => new URL(c.url).pathname === '/api/v1/movies').at(-1)?.url ?? 'http://x').searchParams;
const body = async (calls: Request[], path: string) => calls.find((c) => new URL(c.url).pathname === path)?.clone().json();

describe('Library', () => {
  let toast: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    toast = vi.spyOn(notifications, 'show').mockImplementation(() => '');
  });
  afterEach(() => vi.restoreAllMocks());

  it('shows posters with year, language, override marker and status strip; cards link to the detail', async () => {
    server();
    renderLibrary();
    const grid = await screen.findByTestId('poster-grid');
    const link = within(grid).getByRole('link', { name: /Le Voyage de Mireille/ });
    expect(link).toHaveAttribute('href', '/movies/1');
    expect(within(grid).getByRole('img', { name: 'Generated' })).toBeInTheDocument();
    expect(within(grid).getByRole('img', { name: 'Language set by you (override)' })).toBeInTheDocument();
    expect(within(grid).getAllByText('2021').length).toBe(3);
    expect(screen.getByRole('heading', { level: 1, name: 'Movies' })).toBeInTheDocument();
  });

  it('acceptance 3: the view switch updates the URL, localStorage and ui.libraryView', async () => {
    const { calls } = server();
    const { router } = renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('radio', { name: 'Table' }));
    expect(await screen.findByRole('table', { name: 'Movies' })).toBeInTheDocument();
    expect(router.state.location.search).toContain('view=table');
    expect(localStorage.getItem('parlarr.view.movies')).toBe('"table"');
    await waitFor(async () => expect(await body(calls, '/api/v1/settings/ui')).toMatchObject({ libraryView: 'table' }));
    await userEvent.click(screen.getByRole('radio', { name: 'Overview' }));
    expect(await screen.findByTestId('overview-list')).toHaveTextContent('Two invented neighbours argue about bread.');
  });

  it('the stored view wins over ui.libraryView, ?view= over both', async () => {
    server();
    localStorage.setItem('parlarr.view.movies', '"overview"');
    renderLibrary();
    expect(await screen.findByTestId('overview-list')).toBeInTheDocument();
  });

  it('table: columns of 03-ui.md §6.1, sortable headers, column options and row generate', async () => {
    const { calls } = server();
    renderLibrary('/movies?view=table');
    const table = await screen.findByRole('table', { name: 'Movies' });
    for (const header of ['Status', 'Title', 'Year', 'Original language', 'Learning in', 'Text track', 'Needs Whisper', 'Quality', 'Size', 'Last generated']) {
      expect(within(table).getByRole('columnheader', { name: new RegExp(header) })).toBeInTheDocument();
    }
    expect(within(table).getByText('Forced only')).toBeInTheDocument();
    expect(within(table).getByText('Out of date')).toBeInTheDocument();
    await userEvent.click(within(table).getByRole('button', { name: /Year/ }));
    await waitFor(() => expect(lastList(calls).get('sortKey')).toBe('year'));
    await userEvent.click(screen.getByRole('button', { name: 'Options' }));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Quality: shown' }));
    await waitFor(() => expect(within(table).queryByRole('columnheader', { name: 'Quality' })).not.toBeInTheDocument());
    expect(JSON.parse(localStorage.getItem('parlarr.columns.movies') ?? '[]')).toEqual(['quality']);
    await userEvent.keyboard('{Escape}');
    await userEvent.click(within(table).getAllByRole('button', { name: 'Generate' })[0]);
    expect(await screen.findByRole('dialog', { name: 'Generate: Le Voyage de Mireille' })).toBeInTheDocument();
  });

  it('acceptance 3: presets, custom filters, chips and search narrow the request', async () => {
    const { calls } = server();
    const { router } = renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Out of date' }));
    await waitFor(() => expect(lastList(calls).get('generation')).toBe('out_of_date'));
    expect(screen.getByText('Generation: Out of date')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Remove filter Generation' }));
    await waitFor(() => expect(router.state.location.search).not.toContain('generation'));
    if (!screen.queryByRole('button', { name: 'Monitored' })) await userEvent.click(screen.getByRole('button', { name: 'Filter' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Monitored' }));
    await waitFor(() => expect(lastList(calls).get('monitored')).toBe('true'));
    await userEvent.type(screen.getByRole('textbox', { name: 'Search movies' }), 'mar');
    await waitFor(() => expect(lastList(calls).get('search')).toBe('mar'), { timeout: 2000 });
    expect(router.state.location.search).toContain('search=mar');
    await userEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    await waitFor(() => expect(router.state.location.search).toBe(''));
    expect(screen.getByRole('textbox', { name: 'Search movies' })).toHaveValue('');
  });

  it('hides flag filters until the API returns flags (PR-17)', async () => {
    server({ titles: [movie({ id: 9 })] });
    renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }));
    expect(await screen.findByRole('button', { name: 'Monitored' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Out of date' })).not.toBeInTheDocument();
    expect(screen.queryByText('Text track')).not.toBeInTheDocument();
  });

  it('empty: no Radarr connection links to Connect; no titles offers Sync; filtered offers Clear', async () => {
    server({ titles: [], connections: [] });
    const first = renderLibrary();
    expect(await screen.findByRole('link', { name: 'Connect Radarr' })).toHaveAttribute('href', '/settings/connect');
    first.unmount();

    const { calls } = server({ titles: [] });
    const second = renderLibrary();
    await userEvent.click(await screen.findByRole('button', { name: 'Sync library' }));
    await waitFor(async () => expect(await body(calls, '/api/v1/library/sync')).toEqual({ full: false }));
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'Library sync queued' }));
    second.unmount();

    server({ titles: [] });
    renderLibrary('/movies?search=nothing');
    expect(await screen.findByText('No titles match')).toBeInTheDocument();
  });

  it('error: shows the message and request id with Retry', async () => {
    server({ list: apiError(500, 'internal_error', 'Database is locked') });
    renderLibrary();
    const error = await screen.findByTestId('error-state');
    expect(error).toHaveTextContent('req-test-1');
  });

  it('bulk: select mode toggles cards, sets overrides with the editor and opens generate', async () => {
    const { calls } = server();
    renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Le Voyage de Mireille' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Un Été à Pontivy' }));
    expect(screen.getByText('2 movies selected')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Set language override' }));
    const dialog = await screen.findByRole('dialog', { name: 'Set language override' });
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Language to learn' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Spanish (es)' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect(await body(calls, '/api/v1/movies/editor')).toEqual({ ids: [1, 3], languageOverride: 'es' }));

    await userEvent.click(screen.getByRole('button', { name: 'Clear overrides' }));
    await waitFor(() => expect(calls.filter((c) => new URL(c.url).pathname === '/api/v1/movies/editor')).toHaveLength(2));
    expect(await calls.filter((c) => new URL(c.url).pathname === '/api/v1/movies/editor')[1].clone().json()).toEqual({
      ids: [1, 3],
      languageOverride: null,
      layoutOverride: null,
      sourcePriorityOverride: null,
    });

    await userEvent.click(within(screen.getByRole('region', { name: 'Bulk actions' })).getByRole('button', { name: 'Generate' }));
    const generate = await screen.findByRole('dialog', { name: 'Generate: 2 movies' });
    expect(within(generate).getByText('Replace existing outputs')).toBeInTheDocument(); // one has outputs
    await userEvent.click(within(generate).getByRole('button', { name: 'Generate' }));
    await waitFor(async () => expect(await body(calls, '/api/v1/library/generate')).toMatchObject({ movieIds: [1, 3], onlyMissing: true, priority: 0 }));
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: '1 job queued' }));
    await userEvent.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Select' })).toBeInTheDocument();
  });

  it('bulk: a cancelled choice never leaks into the other override field', async () => {
    const { calls } = server();
    renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Le Voyage de Mireille' }));

    await userEvent.click(screen.getByRole('button', { name: 'Set language override' }));
    let dialog = await screen.findByRole('dialog', { name: 'Set language override' });
    await userEvent.click(within(dialog).getByRole('combobox', { name: 'Language to learn' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Spanish (es)' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Set language override' })).toBeNull());

    await userEvent.click(screen.getByRole('button', { name: 'Set layout override' }));
    dialog = await screen.findByRole('dialog', { name: 'Set layout override' });
    expect(within(dialog).getByRole('combobox', { name: 'Layout' })).toHaveValue('');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect(await body(calls, '/api/v1/movies/editor')).toEqual({ ids: [1], layoutOverride: null }));
  });

  it('bulk: Set source priority sends a custom order, or null to remove it', async () => {
    const { calls } = server();
    renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Le Voyage de Mireille' }));
    await userEvent.click(screen.getByRole('button', { name: 'Set source priority' }));
    let dialog = await screen.findByRole('dialog', { name: 'Set source priority' });
    expect(within(dialog).getByText('Applies to 1 selected title. Switch the custom order off to remove the override.')).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('switch', { name: 'Use a custom source order for the selected titles' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Move Whisper only up' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () =>
      expect(await body(calls, '/api/v1/movies/editor')).toEqual({
        ids: [1],
        sourcePriorityOverride: [
          { kind: 'whisper', enabled: true },
          { kind: 'hybrid', enabled: true },
          { kind: 'embedded', enabled: false },
          { kind: 'sidecar', enabled: false },
          { kind: 'bazarr', enabled: false },
          { kind: 'ocr', enabled: false },
        ],
      }),
    );
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Set source priority' })).toBeNull());
    await userEvent.click(screen.getByRole('button', { name: 'Set source priority' }));
    dialog = await screen.findByRole('dialog', { name: 'Set source priority' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    const editor = () => calls.filter((c) => new URL(c.url).pathname === '/api/v1/movies/editor');
    await waitFor(() => expect(editor()).toHaveLength(2));
    expect(await editor()[1].clone().json()).toEqual({ ids: [1], sourcePriorityOverride: null });
  });

  it('bulk: the sticky bar selects the page and clears the selection', async () => {
    server();
    renderLibrary();
    await screen.findByTestId('poster-grid');
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    const bar = screen.getByRole('region', { name: 'Bulk actions' });
    expect(bar.parentElement?.className).toMatch(/bulkSticky/);
    await userEvent.click(within(bar).getByRole('button', { name: 'Select page' }));
    expect(screen.getByText('3 movies selected')).toBeInTheDocument();
    await userEvent.click(within(bar).getByRole('button', { name: 'Clear' }));
    expect(screen.getByText('0 movies selected')).toBeInTheDocument();
    expect(within(bar).getByRole('button', { name: 'Select page' })).toBeEnabled();
    expect(within(bar).getByRole('button', { name: 'Generate' })).toBeDisabled();
  });

  it('series: episodes generated from flags.fileCounts, the series search box', async () => {
    server({ titles: [series({ id: 21, title: 'Rue des Cerisiers', flags: { ...flags({ fileCounts: { generated: 4 } }) } })], connections: [connection('sonarr')] });
    renderLibrary('/series?view=overview', 'series');
    expect(await screen.findByText('2 seasons · 4 of 12 episode files generated')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Search series' })).toBeInTheDocument();
  });
});

describe('acceptance 7: badges', () => {
  it.each(['full', 'forced_only', 'image_only', 'none', 'unknown'] as const)('text track %s', (value) => {
    renderUi(<TitleBadges flags={flags({ textTrack: value })} />);
    const labels = { full: 'Full text track', forced_only: 'Forced only', image_only: 'Image only', none: 'No text track', unknown: 'Not probed' };
    expect(screen.getByText(labels[value as keyof typeof labels])).toBeInTheDocument();
  });

  it.each(['none', 'queued', 'running', 'generated', 'out_of_date', 'failed'] as const)('generation %s', (value) => {
    renderUi(<TitleBadges flags={flags({ generation: value })} />);
    const labels = { none: 'Not generated', queued: 'Queued', running: 'Generating', generated: 'Generated', out_of_date: 'Out of date', failed: 'Failed' };
    expect(screen.getByText(labels[value as keyof typeof labels])).toBeInTheDocument();
  });

  it('flags, learning language, nothing before PR-17, and +N on poster cards', async () => {
    const all = flags({ needsWhisper: true, blocklisted: true });
    const { unmount } = renderUi(<TitleBadges flags={all} />);
    for (const label of ['Needs Whisper', 'Foreign', 'Blocklisted']) expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.getByText('Learning · fr')).toBeInTheDocument();
    unmount();
    const none = renderUi(<TitleBadges flags={null} />);
    expect(none.container.querySelector('[data-testid="title-badges"]')).toBeNull();
    none.unmount();
    renderUi(<TitleBadges flags={all} max={4} />);
    await userEvent.click(screen.getByRole('button', { name: 'Show 3 more badges' }));
    expect(await screen.findByText('Blocklisted')).toBeInTheDocument();
  });
});

describe('library events and search', () => {
  beforeEach(() => {
    vi.stubGlobal('WebSocket', FakeWebSocket);
    FakeWebSocket.instances = [];
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('sync_finished toasts the counts and refreshes the lists; item_changed refreshes the item', async () => {
    vi.useFakeTimers();
    const toast = vi.spyOn(notifications, 'show').mockImplementation(() => '');
    const queryClient = testQueryClient();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const close = connectSocket({ queryClient, url: () => 'ws://test/api/v1/ws', handlers: [handlers] });
    FakeWebSocket.last.open();
    FakeWebSocket.last.message('library.sync_finished', { added: 2, updated: 1, removed: 0, errors: ['Radarr: timed out'] });
    FakeWebSocket.last.message('library.item_changed', { kind: 'movie', id: 4, change: 'updated' });
    FakeWebSocket.last.message('library.item_changed', { kind: 'series', id: 5, change: 'updated' });
    FakeWebSocket.last.message('library.item_changed', { kind: 'episode', id: 6, change: 'added' });
    FakeWebSocket.last.message('output.written', { videoPath: '/media/x.mkv' });
    await act(() => vi.advanceTimersByTimeAsync(300));
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Library sync finished', message: '2 added, 1 updated, 0 removed. 1 error: Radarr: timed out' }));
    const invalidated = invalidate.mock.calls.map(([filters]) => JSON.stringify(filters?.queryKey));
    for (const key of ['["movies"]', '["series"]', '["recommendations"]', '["movies",4]', '["series",5]', '["mediafiles"]', '["outputs"]']) {
      expect(invalidated).toContain(key);
    }
    close();
    vi.useRealTimers();
  });

  it('searchLibrary asks for 8 results and makes poster paths absolute', async () => {
    const { calls } = mockApi({ 'GET /api/v1/library/search': json([{ kind: 'movie', id: 1, title: 'A', year: 2020, posterUrl: '/mediacover/movie/1/poster' }]) });
    const results = await searchLibrary('le v', new AbortController().signal);
    expect(results[0].posterUrl).toBe('/api/v1/mediacover/movie/1/poster');
    expect(new URL(calls[0].url).searchParams.get('limit')).toBe('8');
  });
});
